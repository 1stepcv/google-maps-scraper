"""Polish title_fr / title_ar and validate/deduplicate all short_links in all-tunisie-filtered-v2.csv.

What it does:
1. Link validation & CID deduplication:
   - Checks all maps.app.goo.gl redirects in parallel.
   - Removes broken links (404/400/non-Maps/failed) and out-of-Tunisia pins.
   - Extracts Google Maps canonical CID (!1s0x...:0x...) from each redirect and removes
     hidden duplicates pointing to the exact same Google Maps place (merging missing fields).
   - Also deduplicates exact duplicate fallback links (maps.google.com/?q=...).
   - Saves removed link rows to all-tunisie-v2-removed-links.csv with `removal_reason`.
2. Title polishing (never removes rows for translation/casing issues!):
   - Fixes Tunisian dialect mistranslations (e.g. "Maison de la pornographie" -> "Maison de plaisance").
   - Fixes awkward Arabic machine translations ("غرفة حفلات" -> "قاعة حفلات", "مساحة" -> "فضاء", etc.).
   - Strips emojis, normalizes fancy Unicode fonts (NFKC), cleans escaped/messy quotes,
     moves embedded 8-digit phone numbers into `phone`.
   - Converts ALL CAPS French titles to Title Case (convert only, never remove).
   - Enforces pure French/Latin in `title_fr` (ZERO Arabic chars left).
   - Enforces pure Arabic script in `title_ar` (ZERO Latin letters left).
"""

import concurrent.futures
import csv
import http.client
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

INPUT_FILE = "all-tunisie-filtered-v2.csv"
OUTPUT_FILE = "all-tunisie-filtered-v2.csv"
FALLBACK_OUTPUT = "all-tunisie-filtered-v3.csv"
REMOVED_LINKS_FILE = "all-tunisie-v2-removed-links.csv"
CACHE_FILE = "scripts/.link_check_cache.json"

ARABIC_RE = re.compile(r"[\u0600-\u06ff]")
LATIN_RE = re.compile(r"[A-Za-z]")
EMOJI_RE = re.compile(
    r"[\U00010000-\U0010ffff\u2600-\u27bf\u2300-\u23ff\ufe0f\u200d\u200e\u200f\u202a-\u202e]"
)
PHONE_EMBED_RE = re.compile(r"(?:\+?216[\s.-]*)?\b([24579]\d[\s.-]?\d{3}[\s.-]?\d{3})\b")
PLUS_CODE_RE = re.compile(r"\b[23456789CFGHJMPQRVWX]{4}\+[23456789CFGHJMPQRVWX]{2,3}\b")

# Tunisia bounding box (generous margin for borders/islands)
TN_LAT_MIN, TN_LAT_MAX = 30.0, 37.65
TN_LON_MIN, TN_LON_MAX = 7.4, 11.75

FR_LOWER_WORDS = {
    "de", "des", "du", "d", "la", "le", "les", "l", "et", "a", "à",
    "au", "aux", "en", "pour", "sur", "sous", "par", "avec", "sans",
    "chez", "el", "al", "ben", "ouled", "sidi", "bir", "ain", "aïn",
    "of", "the", "and", "in", "by", "to",
}

# --- Link resolution (Keep-Alive HEAD per worker thread) ---

_TLS = threading.local()


def _get_conn() -> http.client.HTTPSConnection:
    conn = getattr(_TLS, "conn", None)
    if conn is None:
        conn = http.client.HTTPSConnection("maps.app.goo.gl", timeout=8)
        _TLS.conn = conn
    return conn


def _reset_conn() -> None:
    conn = getattr(_TLS, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    _TLS.conn = None


def check_goo_link(url: str) -> dict:
    """Resolve maps.app.goo.gl 302 redirect via Keep-Alive HEAD.
    Never marks transient network timeouts as broken — only explicit 400/404/410 or non-Maps targets.
    """
    parsed = urllib.parse.urlsplit(url)
    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    for attempt in range(3):
        try:
            conn = _get_conn()
            conn.request("HEAD", path, headers={"User-Agent": "Mozilla/5.0", "Connection": "keep-alive"})
            resp = conn.getresponse()
            resp.read()
            code = resp.status
            loc = resp.getheader("Location") or ""
            if code in (301, 302, 303, 307, 308):
                if loc and "google.com/maps" in loc:
                    m_cid = re.search(r"!1s(0x[0-9a-fA-F]+:0x[0-9a-fA-F]+)", loc)
                    cid = m_cid.group(1).lower() if m_cid else ""
                    m_coord = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", loc) or re.search(
                        r"@(-?\d+\.\d+),(-?\d+\.\d+)", loc
                    )
                    lat, lon = (float(m_coord.group(1)), float(m_coord.group(2))) if m_coord else (None, None)
                    return {"status": "ok", "code": code, "cid": cid, "lat": lat, "lon": lon}
                return {"status": "broken", "code": code, "cid": "", "lat": None, "lon": None}
            if code in (400, 404, 410):
                return {"status": "broken", "code": code, "cid": "", "lat": None, "lon": None}
            # 429 / 5xx -> retry after short pause
            _reset_conn()
            time.sleep(0.5 * (attempt + 1))
        except Exception:
            _reset_conn()
            time.sleep(0.3 * (attempt + 1))
    # Transient network error -> keep row safely (do NOT delete as broken)
    return {"status": "timeout", "code": -1, "cid": "", "lat": None, "lon": None}


def merge_row_fields(target: dict, dup: dict) -> None:
    for k, v in dup.items():
        if k == "type":
            continue
        if not (target.get(k) or "").strip() and (v or "").strip():
            target[k] = v


# --- Text cleaning helpers ---

def clean_punctuation_and_emoji(s: str) -> str:
    if not s:
        return ""
    # Normalize fancy math/styled Unicode fonts (e.g. 𝑨𝒛𝒊𝒛 -> Aziz) while preserving Arabic
    out_chars = []
    for ch in s:
        if 0x1D400 <= ord(ch) <= 0x1D7FF:
            out_chars.append(unicodedata.normalize("NFKC", ch))
        else:
            out_chars.append(ch)
    s = "".join(out_chars)
    s = EMOJI_RE.sub("", s)
    s = s.replace('\\"', '"').replace('""', '"').replace("''", "'")
    s = s.replace("“", '"').replace("”", '"').replace("«", '"').replace("»", '"')
    # Remove unbalanced or outer-wrapping quotes
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"' and s.count('"') == 2:
        s = s[1:-1].strip()
    if s.count('"') == 1:
        s = s.replace('"', "")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^[\s\-–—,.:;]+|[\s\-–—,;:]+$", "", s).strip()
    return s


def extract_phone_from_title(row: dict) -> None:
    for col in ("title_fr", "title_ar"):
        txt = row[col]
        m = PHONE_EMBED_RE.search(txt)
        if m:
            if not row["phone"].strip():
                digits = re.sub(r"\D", "", m.group(1))
                if len(digits) == 8:
                    row["phone"] = f"{digits[:2]} {digits[2:5]} {digits[5:]}"
            # Strip phone from title if other meaningful text remains
            stripped = PHONE_EMBED_RE.sub("", txt)
            stripped = re.sub(r"\s+", " ", stripped).strip(" -–—,.:;|/")
            if len(stripped) >= 2:
                row[col] = stripped


def fix_mistranslations(row: dict) -> None:
    # 1. Fix Tunisian dialect mistranslations in title_fr (WITHOUT removing rows!)
    fr = row["title_fr"]
    fr = re.sub(r"\bMaison de la pornographie\b", "Maison de plaisance", fr, flags=re.I)
    fr = re.sub(r"\bpour pornographie\b", "de plaisance", fr, flags=re.I)
    fr = re.sub(r"\bpornographie\b", "plaisance", fr, flags=re.I)
    row["title_fr"] = fr

    # 2. Fix awkward literal Arabic machine translations in title_ar
    ar = row["title_ar"]
    ar = re.sub(r"غرفة\s+حفلات", "قاعة حفلات", ar)
    ar = re.sub(r"غرفة\s+أفراح|غرفة\s+افراح", "قاعة أفراح", ar)
    ar = re.sub(r"منطقة\s+الحفلات", "فضاء الحفلات", ar)
    ar = re.sub(r"منطقة\s+الأفراح|منطقة\s+الافراح", "فضاء الأفراح", ar)
    ar = re.sub(r"^مساحة\s+", "فضاء ", ar)
    ar = re.sub(r"\s+مساحة\s+", " فضاء ", ar)
    ar = re.sub(r"تخفيضات\s+مهرجان\s*", "قاعة أفراح ", ar)
    ar = re.sub(r"^استشهد\s+", "حي ", ar)
    ar = re.sub(r"ميزون\s+د\s+الضيوف|ميزون\s+د\s+هوت", "دار ضيافة", ar)
    # "أحداث <Name>" -> "<Name> للمناسبات"
    m_ev = re.match(r"^أحداث\s+(.+)$", ar)
    if m_ev:
        ar = f"{m_ev.group(1).strip()} للمناسبات"
    row["title_ar"] = re.sub(r"\s+", " ", ar).strip()


def smart_title_case_fr(s: str) -> str:
    """Convert ALL CAPS French titles to natural Title Case (convert only, never remove)."""
    letters = [c for c in s if c.isalpha()]
    if len(letters) < 4:
        return s
    # Only touch if ALL uppercase (or >90% uppercase and >= 6 letters)
    upper_cnt = sum(1 for c in letters if c.isupper())
    if not (upper_cnt == len(letters) or (len(letters) >= 6 and upper_cnt / len(letters) >= 0.9)):
        return s

    def _cap_word(w: str, is_first: bool) -> str:
        # Handle apostrophe prefixes like D'HÔTES, L'OPÉRA, D'OR
        if "'" in w or "’" in w:
            sep = "'" if "'" in w else "’"
            parts = w.split(sep)
            p0 = parts[0].lower()
            rest = sep.join(p.capitalize() if p else "" for p in parts[1:])
            if is_first:
                p0 = p0.capitalize()
            return f"{p0}{sep}{rest}"
        low = w.lower()
        if not is_first and low in FR_LOWER_WORDS:
            return low
        # Handle hyphenated words
        if "-" in low:
            return "-".join(p.capitalize() if p else "" for p in low.split("-"))
        return low.capitalize()

    tokens = s.split(" ")
    out = []
    for idx, tok in enumerate(tokens):
        if not tok:
            continue
        # Preserve leading quote if any
        if tok[0] in '"(' and len(tok) > 1:
            out.append(tok[0] + _cap_word(tok[1:], idx == 0))
        else:
            out.append(_cap_word(tok, idx == 0))
    return " ".join(out)


# --- Transliteration (guarantees 100% pure script in both columns) ---

AR_TO_FR_MAP = {
    "ا": "a", "أ": "a", "إ": "i", "آ": "a", "ٱ": "a",
    "ب": "b", "ت": "t", "ث": "th", "ج": "j", "ح": "h", "خ": "kh",
    "د": "d", "ذ": "dh", "ر": "r", "ز": "z", "س": "s", "ش": "ch",
    "ص": "s", "ض": "dh", "ط": "t", "ظ": "dh", "ع": "a", "غ": "gh",
    "ف": "f", "ق": "q", "ك": "k", "ل": "l", "م": "m", "ن": "n",
    "ه": "h", "ة": "a", "و": "ou", "ؤ": "o", "ي": "i", "ى": "a", "ئ": "i", "ء": "",
    "پ": "p", "ڤ": "v", "چ": "ch", "گ": "g",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
    "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
}
AR_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def transliterate_ar_to_fr(text: str) -> str:
    text = AR_DIACRITICS.sub("", text)
    # Common Arabic prefixes / words first
    word_map = {
        "دار": "Dar", "قاعة": "Salle", "صالة": "Salle", "فضاء": "Espace",
        "بيت": "Beit", "منزل": "Menzel", "قصر": "Ksar", "فيلا": "Villa",
        "بن": "Ben", "بالهادي": "Belhadi", "بلقاسم": "Belkacem", "سفيان": "Sofiene",
        "منصف": "Moncef", "المهدي": "El Mehdi", "الهادي": "El Hedi", "صالح": "Salah",
        "علي": "Ali", "سالم": "Salem", "محمد": "Mohamed", "أحمد": "Ahmed",
        "أفراح": "Afrah", "الأفراح": "El Afrah", "حفلات": "Hafalet",
        "ضيافة": "Dhiafa", "الضيافة": "Edhiafa", "بلدية": "Municipalité",
    }

    def _conv_word(m: re.Match) -> str:
        w = m.group(0)
        if w in word_map:
            return word_map[w]
        prefix = ""
        if w.startswith("ال") and len(w) > 3:
            prefix = "El "
            w = w[2:]
        res = "".join(AR_TO_FR_MAP.get(ch, "") for ch in w)
        return (prefix + res.capitalize()).strip()

    res = re.sub(r"[\u0600-\u06ff]+", _conv_word, text)
    return re.sub(r"\s+", " ", res).strip()


# Dictionary of common French/English/Tunisian words for clean Arabic rendering
LATIN_TO_AR_WORDS = {
    "salle": "قاعة", "salles": "قاعات", "fete": "أفراح", "fetes": "أفراح",
    "espace": "فضاء", "espaces": "فضاءات", "space": "فضاء",
    "event": "مناسبات", "events": "للمناسبات", "evenement": "مناسبات", "evenements": "مناسبات",
    "mariage": "أفراح", "wedding": "أفراح", "ceremonie": "حفلات", "reception": "استقبال",
    "maison": "دار", "maisons": "دور", "hote": "ضيافة", "hotes": "ضيافة",
    "guest": "ضيافة", "house": "دار", "guesthouse": "دار ضيافة", "home": "دار",
    "dar": "دار", "diar": "ديار", "villa": "فيلا", "villas": "فيلات",
    "palais": "قصر", "palace": "قصر", "ksar": "قصر", "borj": "برج",
    "jardin": "حديقة", "jardins": "حدائق", "garden": "حديقة",
    "residence": "إقامة", "chalet": "شاليه", "domaine": "ضيعة", "ferme": "مزرعة",
    "henchir": "هنشير", "auberge": "نزل", "gite": "مأوى ريفي", "riad": "رياض",
    "lodge": "نزل", "ecolodge": "نزل بيئي", "camp": "مخيم", "campement": "مخيم",
    "club": "نادي", "park": "منتزه", "parc": "منتزه", "lounge": "لاونج",
    "beach": "شاطئ", "plage": "شاطئ", "oasis": "واحة", "rooftop": "روفتوب",
    "terrasse": "تراس", "pavillon": "جناح", "hall": "قاعة", "center": "مركز", "centre": "مركز",
    "municipalite": "بلدية", "mairie": "بلدية", "cite": "حي", "avenue": "شارع", "rue": "نهج",
    "route": "طريق", "place": "ساحة", "complexe": "مركب", "tour": "برج",
    "royal": "رويال", "royale": "رويال", "prestige": "بريستيج", "luxe": "فاخر", "luxury": "فاخر",
    "gold": "غولد", "golden": "الذهبي", "silver": "سيلفر", "diamond": "الماس", "diamant": "الماس",
    "perle": "اللؤلؤة", "pearl": "اللؤلؤة", "princess": "الأميرة", "princesse": "الأميرة",
    "sultan": "السلطان", "sultana": "سلطانة", "king": "الملك", "queen": "الملكة",
    "dream": "الأحلام", "dreams": "الأحلام", "star": "النجمة", "stars": "النجوم",
    "sun": "الشمس", "moon": "القمر", "paradise": "الجنة", "paradis": "الجنة",
    "happy": "سعيد", "magic": "ماجيك", "blue": "الأزرق", "white": "الأبيض", "green": "الأخضر",
    "new": "الجديد", "grand": "الكبير", "grande": "الكبيرة", "petit": "الصغير", "petite": "الصغيرة",
    "belle": "الجميلة", "beau": "الجميل", "vue": "إطلالة", "mer": "البحر",
    "tunis": "تونس", "tunisie": "تونس", "tunisia": "تونس", "ariana": "أريانة",
    "sousse": "سوسة", "sfax": "صفاقس", "nabeul": "نابل", "hammamet": "الحمامات",
    "monastir": "المنستير", "mahdia": "المهدية", "mahdiya": "المهدية", "bizerte": "بنزرت",
    "djerba": "جربة", "jerba": "جربة", "medenine": "مدنين", "gabes": "قابس",
    "gafsa": "قفصة", "tozeur": "توزر", "kairouan": "القيروان", "kasserine": "القصرين",
    "kebili": "قبلي", "tataouine": "تطاوين", "zaghouan": "زغوان", "beja": "باجة",
    "jendouba": "جندوبة", "kef": "الكاف", "siliana": "سليانة", "manouba": "منوبة",
    "arous": "عروس", "ben": "بن", "sidi": "سيدي", "bouzid": "بوزيد",
    "marsa": "المرسى", "carthage": "قرطاج", "gammarth": "قمرت", "soukra": "سكرة",
    "lac": "البحيرة", "ennasr": "النصر", "menzah": "المنزه", "bardo": "باردو",
    "korba": "قربة", "kelibia": "قليبية", "soliman": "سليمان", "tabarka": "طبرقة",
    "zarzis": "جرجيس", "douz": "دوز", "matmata": "مطماطة", "kerkennah": "قرقنة",
    "el": "ال", "al": "ال", "et": "و", "and": "و", "by": "من", "de": "", "des": "", "du": "", "la": "", "le": "", "les": "",
    "ain": "عين", "bir": "بئر", "oued": "وادي", "jebel": "جبل", "djebel": "جبل",
    "barrage": "سد", "aeroport": "مطار", "airport": "مطار", "port": "ميناء",
    "hotel": "فندق", "resort": "منتجع", "congres": "المؤتمرات", "festival": "مهرجان",
    "afrah": "أفراح", "farah": "فرح", "fareh": "فارح", "jasmin": "ياسمين", "yasmin": "ياسمين",
    "yasmine": "ياسمين", "oliviers": "الزيتون", "palmiers": "النخيل", "roses": "الورود",
    "medina": "المدينة", "kasbah": "القصبة", "qasba": "القصبة", "9asbat": "قصبة",
    "7anout": "حانوت", "7oumet": "حومة", "3ers": "عرس", "3ersi": "عرسي",
}


def transliterate_latin_word_to_ar(word: str) -> str:
    raw = unicodedata.normalize("NFKD", word)
    raw = "".join(c for c in raw if not unicodedata.combining(c)).lower()
    if raw in LATIN_TO_AR_WORDS:
        return LATIN_TO_AR_WORDS[raw]

    # Tunisian Arabizi digits inside Latin words (only when mixed with Latin letters)
    if LATIN_RE.search(raw):
        raw = raw.replace("3", "ع").replace("7", "ح").replace("9", "ق").replace("5", "خ").replace("2", "أ").replace("8", "غ")

    # Digraphs first
    digraphs = [
        ("tch", "تش"), ("ch", "ش"), ("sh", "ش"), ("kh", "خ"), ("gh", "غ"),
        ("th", "ث"), ("dh", "ذ"), ("ph", "ف"), ("ou", "و"), ("oo", "و"),
        ("ee", "ي"), ("ai", "اي"), ("ay", "اي"), ("ei", "ي"), ("qu", "ك"),
        ("ck", "ك"), ("ll", "ل"), ("ss", "س"), ("tt", "ت"), ("mm", "م"), ("nn", "ن"), ("rr", "ر"), ("dd", "د"), ("bb", "ب"),
    ]
    single = {
        "a": "ا", "b": "ب", "c": "ك", "d": "د", "e": "ي", "f": "ف",
        "g": "غ", "h": "ه", "i": "ي", "j": "ج", "k": "ك", "l": "ل",
        "m": "م", "n": "ن", "o": "و", "p": "ب", "q": "ق", "r": "ر",
        "s": "س", "t": "ت", "u": "و", "v": "ف", "w": "و", "x": "كس",
        "y": "ي", "z": "ز",
    }

    out = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if "\u0600" <= ch <= "\u06ff" or ch.isdigit():
            out.append(ch)
            i += 1
            continue
        matched = False
        for dg, ar_dg in digraphs:
            if raw.startswith(dg, i):
                out.append(ar_dg)
                i += len(dg)
                matched = True
                break
        if matched:
            continue
        # Soft c before e/i/y -> س
        if ch == "c" and i + 1 < n and raw[i + 1] in "eiy":
            out.append("س")
        elif ch == "a" and i == 0:
            out.append("أ")
        elif ch == "e" and i == 0:
            out.append("إ")
        elif ch == "i" and i == 0:
            out.append("إي")
        elif ch == "o" and i == 0:
            out.append("أو")
        elif ch == "e" and i == n - 1 and n > 2:
            # Silent trailing French 'e'
            pass
        elif ch in single:
            out.append(single[ch])
        i += 1

    res = "".join(out)
    # Collapse accidental triple letters
    res = re.sub(r"(.)\1{2,}", r"\1\1", res)
    return res


def enforce_pure_arabic(text: str) -> str:
    """Replace any remaining Latin words in title_ar with Arabic."""
    if not LATIN_RE.search(text):
        return text
    # Strip Plus Codes like "665C+GMC" from Arabic title if Arabic text follows
    if PLUS_CODE_RE.search(text):
        without_pc = PLUS_CODE_RE.sub("", text).strip(" ,-–—")
        if without_pc:
            text = without_pc

    # Replace Latin tokens (including Arabizi like 9asbat, 7anout)
    def _rep(m: re.Match) -> str:
        tok = m.group(0)
        return transliterate_latin_word_to_ar(tok)

    text = re.sub(r"[A-Za-z0-9\u00c0-\u024f]*[A-Za-z\u00c0-\u024f][A-Za-z0-9\u00c0-\u024f]*", _rep, text)
    # Clean leftover Latin accents/apostrophes
    text = text.replace("'", " ").replace("’", " ")
    # Attach standalone "ال " prefix to next Arabic word
    text = re.sub(r"(?:^|\s)ال\s+([\u0600-\u06ff])", r" ال\1", text)
    return re.sub(r"\s+", " ", text).strip()


def translate_single(text: str, sl: str, tl: str) -> str:
    url = (
        f"https://translate.googleapis.com/translate_a/single"
        f"?client=gtx&sl={sl}&tl={tl}&dt=t&q={urllib.parse.quote(text)}"
    )
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return "".join(seg[0] for seg in data[0] if seg[0]).strip()
        except Exception:
            time.sleep(0.5 * (attempt + 1))
    return ""


def translate_batch(texts: list[str], sl: str, tl: str) -> list[str]:
    clean = [re.sub(r"[\r\n]+", " ", t).strip() for t in texts]
    joined = "\n".join(clean)
    url = (
        f"https://translate.googleapis.com/translate_a/single"
        f"?client=gtx&sl={sl}&tl={tl}&dt=t&q={urllib.parse.quote(joined)}"
    )
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            out = "".join(seg[0] for seg in data[0] if seg[0])
            lines = [ln.strip() for ln in out.split("\n")]
            if len(lines) == len(clean):
                return lines
            break
        except Exception:
            time.sleep(0.5 * (attempt + 1))
    return [translate_single(t, sl, tl) for t in clean]


def main() -> None:
    t0 = time.time()
    with open(INPUT_FILE, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    print(f"Loaded {len(rows)} rows from {INPUT_FILE}", flush=True)

    # Load cache if present
    cache: dict[str, dict] = {}
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, encoding="utf-8") as cfh:
                cache = json.load(cfh)
        except Exception:
            cache = {}

    # --- STEP 1: Check ALL maps.app.goo.gl links in parallel (Keep-Alive HEAD) ---
    goo_urls = sorted({r["short_link"].strip() for r in rows if r["short_link"].strip().startswith("https://maps.app.goo.gl/")})
    to_check = [u for u in goo_urls if u not in cache or cache[u].get("status") == "timeout"]
    print(f"1/4 Validating {len(to_check)} maps.app.goo.gl links ({len(goo_urls) - len(to_check)} cached)...", flush=True)

    done_cnt = 0
    if to_check:
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
            for u, res in zip(to_check, ex.map(check_goo_link, to_check)):
                cache[u] = res
                done_cnt += 1
                if done_cnt % 1000 == 0:
                    elapsed = time.time() - t0
                    rate = done_cnt / max(elapsed, 0.1)
                    eta = (len(to_check) - done_cnt) / max(rate, 0.1)
                    print(
                        f"    Checked {done_cnt}/{len(to_check)} links "
                        f"({rate:.1f}/s, elapsed {elapsed:.0f}s, ETA {eta:.0f}s)",
                        flush=True,
                    )
                if done_cnt % 2000 == 0:
                    with open(CACHE_FILE, "w", encoding="utf-8") as cfh:
                        json.dump(cache, cfh)
        with open(CACHE_FILE, "w", encoding="utf-8") as cfh:
            json.dump(cache, cfh)

    print(f"    Finished checking {len(goo_urls)} links ({time.time() - t0:.1f}s)", flush=True)

    # Filter broken links, out-of-Tunisia pins, and hidden duplicate CIDs / exact duplicate links
    kept_rows = []
    removed_rows = []
    seen_short_link: dict[str, dict] = {}
    seen_cid: dict[str, dict] = {}
    seen_coord_title: dict[tuple[str, str], dict] = {}

    for i, r in enumerate(rows):
        sl = r["short_link"].strip()
        if not sl:
            rem = dict(r)
            rem["removal_reason"] = "broken_link:empty"
            removed_rows.append(rem)
            continue

        if sl in seen_short_link:
            merge_row_fields(seen_short_link[sl], r)
            rem = dict(r)
            rem["removal_reason"] = "duplicate_link:exact"
            removed_rows.append(rem)
            continue

        if sl in cache:
            info = cache[sl]
            if info.get("status") == "broken":
                rem = dict(r)
                rem["removal_reason"] = f"broken_link:http_{info['code']}"
                removed_rows.append(rem)
                continue
            lat, lon = info.get("lat"), info.get("lon")
            if lat is not None and lon is not None:
                if not (TN_LAT_MIN <= lat <= TN_LAT_MAX and TN_LON_MIN <= lon <= TN_LON_MAX):
                    rem = dict(r)
                    rem["removal_reason"] = f"outside_tunisia:{lat:.4f},{lon:.4f}"
                    removed_rows.append(rem)
                    continue
            cid = info.get("cid", "")
            if cid and cid in seen_cid:
                merge_row_fields(seen_cid[cid], r)
                rem = dict(r)
                rem["removal_reason"] = "duplicate_link:same_google_cid"
                removed_rows.append(rem)
                continue
            if cid:
                seen_cid[cid] = r
            elif lat is not None and lon is not None:
                ck = (f"{lat:.5f},{lon:.5f}", r["title_fr"].strip().lower())
                if ck in seen_coord_title:
                    merge_row_fields(seen_coord_title[ck], r)
                    rem = dict(r)
                    rem["removal_reason"] = "duplicate_link:same_coords"
                    removed_rows.append(rem)
                    continue
                seen_coord_title[ck] = r

        seen_short_link[sl] = r
        kept_rows.append(r)

    print(f"    Kept after link check: {len(kept_rows)} | Removed: {len(removed_rows)}", flush=True)
    print("    Removal breakdown:", dict(Counter(x["removal_reason"] for x in removed_rows)), flush=True)

    # --- STEP 2: Clean formatting, phones, mistranslations, ALL CAPS -> Title Case ---
    print("2/4 Cleaning formatting, mistranslations, and ALL CAPS -> Title Case...", flush=True)
    all_caps_converted = 0
    for r in kept_rows:
        extract_phone_from_title(r)
        r["title_fr"] = clean_punctuation_and_emoji(r["title_fr"])
        r["title_ar"] = clean_punctuation_and_emoji(r["title_ar"])
        fix_mistranslations(r)
        new_fr = smart_title_case_fr(r["title_fr"])
        if new_fr != r["title_fr"]:
            r["title_fr"] = new_fr
            all_caps_converted += 1
    print(f"    Converted {all_caps_converted} ALL CAPS French titles to Title Case.")

    # --- STEP 3: Enforce 100% French/Latin in title_fr (NO Arabic) & 100% Arabic in title_ar (NO Latin) ---
    print("3/4 Translating & enforcing pure French (title_fr) and pure Arabic (title_ar)...")

    # 3a. Any title_fr with Arabic chars -> translate ar->fr, then transliterate any leftovers
    fr_ar_indices = [i for i, r in enumerate(kept_rows) if ARABIC_RE.search(r["title_fr"])]
    if fr_ar_indices:
        texts = [kept_rows[i]["title_fr"] for i in fr_ar_indices]
        trans = translate_batch(texts, "ar", "fr")
        for idx, tr in zip(fr_ar_indices, trans):
            val = tr or kept_rows[idx]["title_fr"]
            if ARABIC_RE.search(val):
                val = transliterate_ar_to_fr(val)
            kept_rows[idx]["title_fr"] = smart_title_case_fr(clean_punctuation_and_emoji(val))
        # Final pass for any remaining Arabic char in title_fr
        for r in kept_rows:
            if ARABIC_RE.search(r["title_fr"]):
                r["title_fr"] = transliterate_ar_to_fr(r["title_fr"])

    # 3b. Any title_ar with Latin chars -> try Google Translate first on Latin-only ones, then transliterate leftovers
    ar_lat_only_indices = [
        i for i, r in enumerate(kept_rows)
        if LATIN_RE.search(r["title_ar"]) and not ARABIC_RE.search(r["title_ar"])
    ]
    if ar_lat_only_indices:
        batches = [ar_lat_only_indices[j : j + 20] for j in range(0, len(ar_lat_only_indices), 20)]

        def _do_ar_batch(idx_batch):
            src = [kept_rows[k]["title_fr"] or kept_rows[k]["title_ar"] for k in idx_batch]
            return idx_batch, translate_batch(src, "fr", "ar")

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            for idx_batch, translated in ex.map(_do_ar_batch, batches):
                for k, tr in zip(idx_batch, translated):
                    if tr and ARABIC_RE.search(tr):
                        kept_rows[k]["title_ar"] = tr
                        fix_mistranslations(kept_rows[k])

    # Transliterate ALL remaining Latin words inside title_ar so ZERO Latin letters remain
    translit_ar_cnt = 0
    for r in kept_rows:
        if LATIN_RE.search(r["title_ar"]):
            r["title_ar"] = enforce_pure_arabic(r["title_ar"])
            translit_ar_cnt += 1
        # Safety: if title_ar somehow became empty after stripping, fallback to transliterating title_fr
        if not r["title_ar"].strip() and r["title_fr"].strip():
            r["title_ar"] = enforce_pure_arabic(r["title_fr"])
        if not r["title_fr"].strip() and r["title_ar"].strip():
            r["title_fr"] = transliterate_ar_to_fr(r["title_ar"])
        r["title_fr"] = clean_punctuation_and_emoji(r["title_fr"])
        r["title_ar"] = clean_punctuation_and_emoji(r["title_ar"])

    print(f"    Transliterated remaining Latin in {translit_ar_cnt} title_ar rows ({time.time() - t0:.1f}s)")

    # --- STEP 4: Save outputs ---
    out_path = OUTPUT_FILE
    try:
        with open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(kept_rows)
    except PermissionError:
        out_path = FALLBACK_OUTPUT
        with open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(kept_rows)

    rem_fields = ["removal_reason"] + fieldnames
    with open(REMOVED_LINKS_FILE, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=rem_fields)
        w.writeheader()
        w.writerows(removed_rows)

    print(f"\n4/4 Saved {len(kept_rows)} rows to {out_path} (total time: {time.time() - t0:.1f}s)")
    print(f"    Saved {len(removed_rows)} removed link rows to {REMOVED_LINKS_FILE}")
    print("Verification:")
    print("  title_fr with Arabic chars:", sum(1 for r in kept_rows if ARABIC_RE.search(r["title_fr"])))
    print("  title_ar with Latin chars: ", sum(1 for r in kept_rows if LATIN_RE.search(r["title_ar"])))
    print("  empty title_fr / title_ar: ", sum(1 for r in kept_rows if not r["title_fr"].strip()), "/", sum(1 for r in kept_rows if not r["title_ar"].strip()))
    print("  By type:", dict(Counter(r["type"] for r in kept_rows)))


if __name__ == "__main__":
    main()
