"""Clean badly named / personal-home / non-guest-house titles in `maison d'hote` rows
of all-tunisie-filtered-v3.csv (keeps `salle de fete` and `espace` 100% untouched).

Updates all-tunisie-filtered-v3.csv in place (or writes all-tunisie-filtered-v4.csv if locked)
and saves removed maison d'hote rows to all-tunisie-v3-removed-maison-hote.csv.
"""

import csv
import re
import unicodedata
from collections import Counter

INPUT_FILE = "all-tunisie-filtered-v3.csv"
OUTPUT_FILE = "all-tunisie-filtered-v3.csv"
FALLBACK_OUTPUT = "all-tunisie-filtered-v4.csv"
REMOVED_FILE = "all-tunisie-v3-removed-maison-hote.csv"

ARABIC_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def norm(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    s = ARABIC_DIACRITICS.sub("", s)
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    s = s.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    s = re.sub(r"[^a-z0-9\u0600-\u06ff&]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# Explicit commercial guest house / hospitality keywords (always protected unless bare generic or civic)
EXPLICIT_HOSPITALITY_RE = re.compile(
    r"\b(?:maison(?:s)?\s+d\s*hote(?:s)?|chambre(?:s)?\s+d\s*hote(?:s)?|table\s+d\s*hote(?:s)?|"
    r"guest\s*house|guesthouse|gite|auberge|riad|lodge|ecolodge|eco\s+lodge|dhiafa|"
    r"bed\s+and\s+breakfast|\bb\s*b\b|campement|agritourisme|de\s+charme|avec\s+piscine|"
    r"osteria|pension|hostel|kasbah|casbah|bungalow|glamping|boutique\s+house|villa\s+d\s*hote)\b|"
    r"(?<![\u0600-\u06ff])(?:ال)?(?:ضيافه|مبيت\s+و\s*افطار|ماوي\s*ريفي|رياض|نزل\s*بيئي|مخيم)(?![\u0600-\u06ff])"
)

# Broader commercial / poetic / touristic venue words (valid guest house names even without phone)
GOOD_GUESTHOUSE_SIGNAL_RE = re.compile(
    r"\b(?:hote|hotes|guest|gite|auberge|riad|lodge|ecolodge|dhiafa|chalet|domaine|"
    r"camp|campement|charme|piscine|plage|beach|mer|sea|jardin|garden|oasis|palais|palace|"
    r"ksar|suite|suites|jasmin|yasmine|olivier|oliviers|palmier|palmiers|soleil|paradis|"
    r"paradise|legende|bonheur|plaisance|medina|bougainvillier|oranger|orangers|citronnier|"
    r"etoile|etoiles|lune|azur|bleu|bleue|blanche|vert|verte|dunes|sahara|desert|montagne|"
    r"foret|source|fontaine|arcades|patio|terrasse|vue|panoramique|luxe|luxury|prestige|"
    r"royal|royale|sultan|sultana|princesse|diar|osteria|casa|manoir|chateau|"
    r"djerba|jerba|hammamet|tozeur|sousse|sidi\s+bou\s+said|tabarka|kelibia|nabeul|"
    r"mahdia|bizerte|tunis|carthage|gammarth|marsa|douz|matmata|testour|zaghouan|"
    r"ain\s+draham|kerkennah|ghar\s+el\s+melh|haouaria|korba|monastir|sfax|kairouan|kef|"
    r"tataouine|chenini|zarzis|nefta|tamerza|chebika|midoun|houmt\s+souk|agh?ir|rafraf|korbous)\b|"
    r"(?<![\u0600-\u06ff])(?:ال)?(?:ضيافه|شاليه|ضيعه|مسبح|شاطئ|حديقه|واحه|قصر|ياسمين|زيتون|نخيل|شمس|جنه|اسطوره|سعاده|مدينه|جربه|الحمامات|توزر|سوسه|طبرقه|نابل|المهديه|بنزرت|تونس|قرطاج|تستور|زغوان|قرقنه)(?![\u0600-\u06ff])"
)

# Civic / non-guesthouse / apartment-block titles inside maison d'hote
NON_GUESTHOUSE_RE = re.compile(
    r"\b(?:association|ligue|citoyennete|syndicat|syndicats|peuple|artisanat|services|"
    r"stations\s+et\s+des\s+circuits|maison\s+du\s+miel|maison\s+de\s+la\s+femme|"
    r"maison\s+de\s+l\s*environnement|maison\s+de\s+la\s+presse|maison\s+de\s+l\s*avocat|"
    r"maison\s+du\s+medecin|maison\s+de\s+l\s*ingenieur|maison\s+des\s+associations|"
    r"maison\s+des\s+arts|maison\s+des\s+metiers|maison\s+du\s+citoyen|maison\s+du\s+coran|"
    r"maison\s+familiale|bloc\s+[a-z0-9]+|immeuble|residence\s+.*bloc|borj\s+louizir|"
    r"en\s+construction|abandonne|detruite|est\s+parti|coute\s+cher)\b|"
    r"جمعيه|رابطه|مواطنه|دار\s*الخدمات|دار\s*العسل|بيت\s*العسل|دار\s*العائله|بيت\s*العائله|"
    r"دار\s*الشعب|دار\s*الصناعات|دار\s*الجمعيات|دار\s*المراه|دار\s*المصائف|بلوك\s+"
)

# Bare generic titles with no actual brand name
BARE_GENERIC_MH = {
    "maison d hote", "maison d hotes", "maisons d hotes", "maison hote", "maison hotes",
    "chambre d hote", "chambres d hotes", "guest house", "guesthouse", "gite", "gite rural",
    "auberge", "riad", "chalet", "villa", "residence", "henchir", "ferme", "domaine",
    "dar", "maison", "dar dhiafa", "dar el dhiafa", "دار ضيافه", "دار الضيافه",
    "منزل الضيف", "بيت الضيافه", "هنشير", "فيلا", "اقامه", "شاليه", "مزرعه",
}

# Personal-name markers inside Dar / Maison / Villa / Henchir titles
PERSONAL_MARKER_RE = re.compile(
    r"\b(?:si|haj|hadj|el\s+haj|haja|hadja|cheikh|chikh|abou|abo|abu|oum|om|ould|weld|"
    r"ben|bin|ibn|b\s+|el\s+haj|hajj|mme|mr|monsieur|madame|famille|family|chez)\b|"
    r"\s&\s|\set\s|"
    r"(?<![\u0600-\u06ff])(?:سي|حاج|الحاج|حاجه|الحاجه|ابو|ام|ولد|بن|عائله)(?![\u0600-\u06ff])"
)

# Arabizi digits or exaggerated repeated letters inside words (e.g., "l7esssss", "3omda")
SLANG_OR_ARABIZI_RE = re.compile(r"[a-z]+[235789][a-z]+|[235789][a-z]{2,}|([a-z])\1{3,}", re.I)

# Personal house phrasing in FR ("La maison de X" / "Maison de X") and AR ("بيت X" / "منزل X")
PERSONAL_PHRASE_FR_RE = re.compile(r"^(?:la\s+)?maison\s+(?:de|d)\s+")
PERSONAL_PHRASE_AR_RE = re.compile(r"^(?:بيت|منزل)\s+")

# Common Tunisian first names (when title is just "Dar <FirstName>" or "Maison <FirstName>" with no phone)
COMMON_TN_FIRST_NAMES = {
    "ahmed", "mohamed", "mohammed", "mehdi", "mahdi", "ali", "sami", "rami", "aymen", "amine",
    "amin", "youssef", "yousri", "yassine", "yassin", "oussema", "oussama", "achraf", "ashraf",
    "anis", "aziz", "adel", "bilel", "bilal", "chokri", "dali", "fadi", "fathi", "faycel",
    "faycal", "foued", "ghassen", "habib", "hichem", "hedi", "hamdi", "hamza", "hatem", "haythem",
    "houssem", "hussein", "ibrahim", "imed", "iskander", "issam", "jaber", "jalel", "kamel",
    "karim", "khaled", "khalil", "lotfi", "maher", "majdi", "malek", "marouane", "marwen",
    "moncef", "mohsen", "mourad", "nabil", "nader", "nasser", "nizar", "omar", "raouf", "ramadan",
    "riadh", "ridha", "saber", "salah", "salem", "slim", "slah", "sofiane", "sofiene", "soufiane",
    "taher", "tarek", "taoufik", "walid", "wassim", "wissem", "yasser", "zied", "ziad", "zouhair",
    "zouheir", "abdessamad", "abdallah", "abdelaziz", "abdelkader", "abdelkrim", "abdelmajid",
    "abdelrahman", "abderrahmen", "bechir", "bashir", "lassaad", "mokhtar", "mounir", "mongi",
    "najeh", "noureddine", "rachid", "rafik", "sadok", "saif", "seif", "skander", "taieb", "tijani",
    "amal", "amira", "asma", "aya", "chahd", "emna", "farah", "fatma", "faten", "hana", "hanen",
    "hend", "houda", "imen", "ines", "jihen", "khadija", "khawla", "leila", "lilia", "mariem",
    "marwa", "meriem", "mona", "mouna", "nadia", "najet", "nesrine", "nour", "olfa", "ons",
    "rajaa", "rania", "rim", "sabrine", "salma", "samia", "samira", "sana", "sarra", "sihem",
    "sonia", "souad", "souhir", "wafa", "wejden", "wiem", "yasmine", "yosra", "yousra", "zeineb",
    "zohra",
}


def evaluate_maison_hote(row: dict) -> str | None:
    t_fr = norm(row["title_fr"])
    t_ar = norm(row["title_ar"])
    combined = f"{t_fr} {t_ar}".strip()
    has_phone = bool(row["phone"].strip())

    # 1. Bare generic name (e.g. literally "Maison D'hote", "Henchir", "Villa")
    if t_fr in BARE_GENERIC_MH or t_ar in BARE_GENERIC_MH:
        return "mh_bad_title:generic_no_name"

    # 2. Civic / association / apartment block / weird literal phrases
    if NON_GUESTHOUSE_RE.search(combined):
        return "mh_bad_title:non_guesthouse_or_bloc"

    # 3. Slang / Arabizi digits / repeated-letter spam ("Dar Roufa l7esssss", "Villa 3omda chiha")
    if SLANG_OR_ARABIZI_RE.search(row["title_fr"]):
        return "mh_bad_title:slang_or_arabizi"

    # 4. Explicit commercial hospitality keyword -> KEEP!
    if EXPLICIT_HOSPITALITY_RE.search(combined):
        return None

    # 5. "Dar/Maison/Villa/Henchir" + personal-home markers ("&", "Si ...", "Ben ...", "Abou ...", "Famille ...")
    #    Keep ONLY if it ALSO has a strong touristic/hospitality signal (e.g. "Dar Ben Gacem Medina")
    if PERSONAL_MARKER_RE.search(combined):
        if not GOOD_GUESTHOUSE_SIGNAL_RE.search(combined):
            return "mh_bad_title:personal_family_name"

    # 6. "La maison de <X>" / "Maison de <X>" or Arabic "بيت <X>" / "منزل <X>" without hospitality/poetic signal
    if PERSONAL_PHRASE_FR_RE.search(t_fr) or PERSONAL_PHRASE_AR_RE.search(t_ar):
        if not GOOD_GUESTHOUSE_SIGNAL_RE.search(combined):
            return "mh_bad_title:personal_home_phrase"

    # 7. "Henchir <X>" without hospitality keyword or phone (usually rural land/farm pin, not a guesthouse)
    if re.match(r"^(?:henchir|henshir)\b", t_fr) and not has_phone:
        return "mh_bad_title:henchir_land_pin"

    # 8. "Dar/Maison/Villa <FirstName> [<LastName>]" with NO phone & NO touristic/poetic signal
    m_prefix = re.match(r"^(?:dar|maison|villa)\s+(.+)$", t_fr)
    if m_prefix and not has_phone and not GOOD_GUESTHOUSE_SIGNAL_RE.search(combined):
        rest_words = m_prefix.group(1).split()
        # Any 2+ word person name (e.g. "Dar Al-Nasser Al-Diwani", "Dar wejden saidani", "Maison faycel boulabi")
        # OR single common Tunisian first name ("Dar aymen", "Dar Achraf", "Dar oussema")
        if len(rest_words) >= 2 or (len(rest_words) == 1 and rest_words[0] in COMMON_TN_FIRST_NAMES):
            return "mh_bad_title:private_house_no_phone"
        # Even 1-word "Maison <Surname/City>" without phone or hospitality signal (e.g. "Maison Dridi", "Maison Schneider", "Maison Msaken")
        if t_fr.startswith("maison "):
            return "mh_bad_title:private_maison_no_phone"

    # 9. Even WITH phone: 3+ word full personal name after Dar/Maison/Villa with no hospitality word
    #    (e.g. "Dar Mohamed Ali Ben Salah" with no hospitality word)
    if m_prefix and not GOOD_GUESTHOUSE_SIGNAL_RE.search(combined):
        rest_words = m_prefix.group(1).split()
        if len(rest_words) >= 3 and rest_words[0] in COMMON_TN_FIRST_NAMES:
            return "mh_bad_title:full_personal_name"

    return None


def main() -> None:
    with open(INPUT_FILE, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    kept = []
    removed = []
    for r in rows:
        if r["type"] == "maison d'hote":
            reason = evaluate_maison_hote(r)
            if reason:
                rem = dict(r)
                rem["removal_reason"] = reason
                removed.append(rem)
                continue
        kept.append(r)

    out_path = OUTPUT_FILE
    try:
        with open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(kept)
    except PermissionError:
        out_path = FALLBACK_OUTPUT
        with open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(kept)

    rem_fields = ["removal_reason"] + fieldnames
    with open(REMOVED_FILE, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=rem_fields)
        w.writeheader()
        w.writerows(removed)

    print(f"Saved cleaned file to: {out_path}")
    print(f"Input rows:    {len(rows)}")
    print(f"Kept rows:     {len(kept)}")
    print(f"Removed (MH):  {len(removed)}")
    print("\nKept by type:", dict(Counter(r["type"] for r in kept)))
    print("\nRemoved maison d'hote by reason:")
    for reason, cnt in Counter(r["removal_reason"] for r in removed).most_common():
        print(f"  {reason}: {cnt}")


if __name__ == "__main__":
    main()
