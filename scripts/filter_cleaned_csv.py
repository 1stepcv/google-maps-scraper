"""Filter and deduplicate all-tunisie-cleaned.csv without dropping venues missing phone/image/email.

Pipeline:
1. Auto-reclassify obvious cross-category rows & multi-key deduplication
   (short_link, thumbnail, normalized title+Governorate, phone+Governorate),
   merging non-empty fields into the most complete row (keeps 1 copy of every unique place).
2. Clean FR/AR/EN blacklist to remove clearly unrelated businesses (gyms/sports,
   restaurants/cafes, rental/travel/real-estate companies & agencies, schools/hospitals/
   pharmacies/mosques, dorms/youth centers, shops/gas stations/hammams/beaches, gaming,
   coworking, wedding vendors, apartments, hotels/resorts) while KEEPING municipalites
   and protecting explicit wedding/guest-house venues.
3. Minimal junk cleanup (empty titles, purely generic 1-word pins like "Dar"/"Salle",
   and explicit English "'s home" / "my home" pins). Never drops a row just for missing
   phone, thumbnail, or email.

Outputs:
- all-tunisie-filtered.csv : clean, deduplicated venues
- all-tunisie-removed.csv  : removed rows with `removal_reason` column
"""

import csv
import re
import unicodedata
from collections import Counter

INPUT_FILE = "all-tunisie-cleaned.csv"
OUTPUT_KEPT = "all-tunisie-filtered.csv"
OUTPUT_REMOVED = "all-tunisie-removed.csv"

TYPE_PRIORITY = {
    "salle de fete": 3,
    "maison d'hote": 2,
    "espace": 1,
}

ARABIC_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def normalize_text(text: str) -> str:
    if not text:
        return ""
    s = unicodedata.normalize("NFKD", text)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = ARABIC_DIACRITICS.sub("", s)
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    s = s.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    s = re.sub(r"[^a-z0-9\u0600-\u06ff]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 8:
        return ""
    if digits.startswith("00216") and len(digits) == 13:
        return digits[5:]
    if digits.startswith("216") and len(digits) == 11:
        return digits[3:]
    if len(digits) == 8:
        return digits
    return digits


# Only truly meaningless standalone generic titles (note: keep "salle des fetes" if it has location/info, only drop bare 1-word generic)
GENERIC_BARE_TITLES = {
    "salle",
    "espace",
    "dar",
    "maison",
    "villa",
    "قاعه",
    "صاله",
    "دار",
    "بيت",
    "منزل",
    "فضاء",
    "فيلا",
}

# For dedup: don't dedup two different venues that both just have title "Salle des fetes" in the same governorate
DEDUP_GENERIC_TITLES = GENERIC_BARE_TITLES | {
    "salle des fetes",
    "salle de fete",
    "salle de fetes",
    "salles des fetes",
    "espace des fetes",
    "espace de fete",
    "maison d hote",
    "maison d hotes",
    "قاعه افراح",
    "قاعه حفلات",
    "قاعه الافراح",
    "قاعه الحفلات",
    "صاله افراح",
}

# Strong venue phrases that clearly belong to our target categories
STRONG_SALLE_RE = re.compile(
    r"(?:"
    r"salle(?:s)?\s+(?:des?\s+|d\s+)?fete(?:s)?|"
    r"palais\s+(?:des?\s+)?(?:fete|mariage|ceremonie|afrah)|"
    r"espace\s+(?:des?\s+|de\s+|d\s+)?(?:fete|mariage|ceremonie|evenement|event|afrah)|"
    r"maison\s+de\s+joie|dar\s+(?:el\s+|al\s+)?far[ae]h|"
    r"wedding\s+(?:venue|hall|palace|garden)|"
    r"banquet\s+hall|"
    r"قاعه\s*(?:ال)?افراح|قاعه\s*(?:ال)?حفلات|قاعه\s*للافراح|قاعه\s*للحفلات|"
    r"صاله\s*(?:ال)?افراح|صاله\s*(?:ال)?حفلات|صاله\s*للافراح|"
    r"قصر\s*(?:ال)?افراح|قصر\s*(?:ال)?حفلات|قلعه\s*(?:ال)?افراح|قلعه\s*(?:ال)?حفلات|"
    r"فضاء\s*(?:ال)?افراح|فضاء\s*(?:ال)?حفلات|فضاء\s*للافراح|فضاء\s*للحفلات|"
    r"غرفه\s*(?:ال)?حفلات|غرفه\s*(?:ال)?افراح|"
    r"منطقه\s*(?:ال)?حفلات|منطقه\s*(?:ال)?افراح|"
    r"دار\s*(?:ال)?فرحه?|بيت\s*(?:ال)?فرح|"
    r"للافراح\s*و\s*(?:ال)?مناسبات|افراح\s*و\s*مناسبات"
    r")"
)

STRONG_MAISON_HOTE_RE = re.compile(
    r"(?:"
    r"maison(?:s)?\s+d\s*hote(?:s)?|"
    r"chambre(?:s)?\s+d\s*hote(?:s)?|"
    r"table\s+d\s*hote(?:s)?|"
    r"guest\s*house|"
    r"dar\s+(?:el\s+|al\s+)?dhiafa|"
    r"دار\s*(?:ال)?ضيافه|بيت\s*(?:ال)?ضيافه|منزل\s*(?:ال)?ضيافه|"
    r"gite\s+rural|ecolodge|eco\s+lodge|bed\s+and\s+breakfast|\bb\s*b\b"
    r")"
)

# Municipalite (civil marriage / sdaq venue in Tunisia) -> ALWAYS KEEP
MUNICIPALITE_RE = re.compile(r"\b(?:municipalite|mairie|palais\s+municipal)\b|بلديه|قصر\s*(?:ال)?بلديه")

# Hard blacklist: clearly unrelated businesses (NOT municipalites)
HARD_BLACKLIST = [
    (
        "gym_sport",
        re.compile(
            r"\b(?:gym|gymnase|sport|sports|sportif|sportive|fitness|crossfit|musculation|"
            r"bodybuilding|boxe|boxing|karate|judo|taekwondo|kickboxing|mma|pilates|yoga|"
            r"zumba|aerobic|stade|stadium|multisport|multisports|omnisport|omnisports|"
            r"salle\s+couverte|complexe\s+sportif|terrain\s+(?:de\s+)?(?:foot|sport)|football|basket|"
            r"handball|volley|tennis|padel|remise\s+en\s+forme|athletisme|natation|"
            r"club\s+sportif|salle\s+de\s+sport|espace\s+sportif)\b|"
            r"نادي\s*رياضي|قاعه\s*(?:ال)?رياض|القاعه\s*(?:ال)?مغطاه|قاعه\s*مغطاه|"
            r"الالعاب\s*الرياضيه|قاعه\s*العاب\s*رياضيه|الرياضيه|للرياضه|جيم|كمال\s*اجسام|"
            r"ملعب|لياقه\s*بدنيه|للرياضات\s*المتعدده"
        ),
    ),
    (
        "gaming_arcade",
        re.compile(
            r"\b(?:salle\s+de\s+jeux|salles\s+de\s+jeux|games\s+room|gaming|gamer|esport|"
            r"playstation|ps4|ps5|billard|bowling|arcade|cyber\s*cafe|publinet|space\s+game|"
            r"game\s+zone|laser\s+game|escape\s+game|jeux\s+video|espace\s+de\s+jeux)\b|"
            r"قاعه\s*(?:ال)?العاب|صاله\s*(?:ال)?العاب|بلياردو|بلايستيشن"
        ),
    ),
    (
        "coworking_office",
        re.compile(
            r"\b(?:coworking|co\s+working|espace\s+de\s+travail|espace\s+bureaux|"
            r"business\s+center|centre\s+d\s*affaires|domiciliation|startup\s+hub|"
            r"incubateur|tech\s+hub|workspace)\b|"
            r"العمل\s*المشترك|مساحه\s*عمل\s*مشتركه|مركز\s*اعمال"
        ),
    ),
    (
        "school_mosque_health_admin",
        re.compile(
            r"\b(?:poste\s+tunisienne|post\s+office|bureau\s+de\s+poste|police|garde\s+nationale|"
            r"protection\s+civile|tribunal|ministere|recette\s+des\s+finances|steg|sonede|cnss|cnam|douane|"
            r"hopital|clinique|dispensaire|polyclinique|pharmacie|medecin|docteur|dentiste|"
            r"kine|kinesitherapie|laboratoire|radiologie|optique|opticien|veterinaire|"
            r"ecole|school|lycee|college|institut|universite|faculte|prepa|preparatoire|"
            r"centre\s+de\s+formation|academie|academy|creche|garderie|jardin\s+d\s*enfants?|"
            r"kids\s+(?:space|land|club|zone)|kindergarten|mosquee?|masjid|jamaa|cimetiere|"
            r"musee|museum|bibliotheque|theatre|cinema|croissant\s+rouge|syndicat|"
            r"maison\s+de\s+retraite|ehpad|convalescence|palais\s+des\s+sciences|"
            r"gare\s+ferroviaire|train\s+station|train\s+satation|dar\s+el\s+ittihad|maison\s+al\s+ittihad)\b|"
            r"بريد|مكتب\s*بريد|شرطه|حرس\s*وطني|محكمه|وزاره|"
            r"مستشفي|مصحه|مستوصف|صيدليه|طبيب|مخبر|عياده|مدرسه|معهد|كليه|جامعه|"
            r"مركز\s*تكوين|اكاديميه|روضه|حضانه|مسجد|جامع|مقبره|متحف|مكتبه|مسرح|سينما|"
            r"دار\s*التقاعد|دار\s*المسنين|قصر\s*العلوم|دار\s*الاتحاد|محطه\s*القطار"
        ),
    ),
    (
        "dorm_youth_culture",
        re.compile(
            r"\b(?:foyer|dortoir|mabit|residence\s+universitaire|cite\s+universitaire|"
            r"student\s+accommodation|students\s+accommodation|auberge\s+de\s+jeunesse|"
            r"maison\s+des\s+jeunes|maison\s+de\s+(?:la\s+)?culture|dar\s+(?:el\s+|al\s+)?chabeb|"
            r"dar\s+(?:el\s+|al\s+)?thakafa|complexe\s+(?:de\s+la\s+)?jeunesse|"
            r"complexe\s+culturel|centre\s+culturel|maison\s+de\s+l\s*enfant|club\s+d\s*enfant)\b|"
            r"دار\s*(?:ال)?شباب|دار\s*(?:ال)?ثقافه|المركب\s*الثقافي|مركب\s*ثقافي|"
            r"المركز\s*الثقافي|مركز\s*ثقافي|نادي\s*(?:ال)?اطفال|نادي\s*(?:ال)?شباب|"
            r"المبيت\s*الجامعي|مبيت\s*جامعي|مبيت\s*طالبات|مبيت\s*طلبه|نزل\s*الشباب"
        ),
    ),
    (
        "rental_agency_company",
        re.compile(
            r"\b(?:location\s+(?:de\s+|d\s+)?(?:voiture|auto|vehicule|materiel|robe|robes|"
            r"costume|sono|sonorisation|chaise|table|tente|chapiteau|equipement|bache|vaisselle)|"
            r"rent\s+a\s+car|car\s+rental|location\s+voiture|societe\s+de\s+location|"
            r"\bagence\b|\bagency\b|wedding\s+planner|event\s+planner|\bplanner\b|"
            r"voyage|voyages|travel|auto\s+ecole|immobilier|immobiliere|"
            r"promotion\s+immobiliere|societe|sarl|suarl|\bste\b|entreprise|transport|"
            r"logistique|assurance|banque|bank|credit|comptable|avocat|notaire|huissier|"
            r"bureau\s+d\s*etude|consulting|solutions|digital\s+services|marketing|"
            r"location\s+evenement|location\s+mariage)\b|"
            r"كراء\s*(?:سيارات|السيارات|فساتين|معدات|خيام|كراسي|طاولات)|"
            r"وكاله\s*(?:اسفار|عقاريه|كراء|سفر)|شركه|عقاريه|للاسفار|للسفر|تامين|بنك|مدرسه\s*تعليم\s*السياقه"
        ),
    ),
    (
        "wedding_vendor_not_venue",
        re.compile(
            r"\b(?:traiteur|catering|photographe|photographie|photography|studio\s+photo|videaste|"
            r"robe(?:s)?\s+(?:de\s+|en\s+)?(?:mariee|soiree|fete|mariage)|haute\s+couture|couture|couturier|"
            r"couturiere|caftan|negafa|coiffure|coiffeur|coiffeuse|salon\s+de\s+beaute|"
            r"esthetique|maquillage|makeup|fleuriste|decoration|\bdeco\b|"
            r"sonorisation|orchestre|troupe\s+musicale|patisserie|patissier|"
            r"gateaux\s+de\s+mariage|dragees|faire\s+part)\b|"
            r"حلاق|حلاقه|قاعه\s*حلاقه|مركز\s*تجميل|تجميل|مصور|استوديو\s*تصوير|"
            r"فساتين\s*افراح|كراء\s*فساتين|خياطه|حلويات|مرطبات|ديكور|متعهد\s*حفلات"
        ),
    ),
    (
        "shop_service_gas_beach",
        re.compile(
            r"\b(?:magasin|boutique|supermarche|superette|hypermarche|\bmarket\b|epicerie|"
            r"boucherie|poissonnerie|primeur|quincaillerie|droguerie|imprimerie|librairie|"
            r"papeterie|bazar|marche\s+(?:central|municipal)|souk|centre\s+commercial|mall|"
            r"garage|mecanique|tolerie|pneumatique|lavage\s+auto|station\s+(?:service|agil|oil|shell|total|oilibya|ola)|"
            r"pressing|blanchisserie|atelier|menuiserie|aluminium|ferronnerie|plomberie|"
            r"electricite|informatique|telecom|gsm|electromenager|meuble|meubles|tapis|"
            r"ceramique|salle\s+de\s+bain|sanitaire|"
            r"hammam|quad\s+|excursion|plage\s+de|beach\s+public|parking|kiosque|tabac|"
            r"vente\s+(?:de\s+|d\s+)?|showroom|grossiste|usine|fabrique|entrepot|depot)\b|"
            r"محطه\s*(?:عجيل|وقود|بنزين|خدمات|غسيل)|متجر|محل\s*(?:بيع|تجاري)|ورشه|"
            r"سوق\s*(?:بلدي|مركزي)|مكتبه|حمام\s*(?:تقليدي|عمومي|تركي)|شاطئ|موقف\s*سيارات|"
            r"مغسله|نجاره|حداده|ميكانيك|بيع\s*و\s*شراء|مصنع|معمل|مستودع|كشك"
        ),
    ),
]

# Soft blacklist: exclude UNLESS the title has a strong venue phrase or municipalite
SOFT_BLACKLIST = [
    (
        "restaurant_cafe",
        re.compile(
            r"\b(?:restaurant|resto|pizzeria|pizza|cafe|coffee|salon\s+de\s+the|fast\s+food|"
            r"snack|boulangerie|grill|grillade|chawarma|makloub|creperie|glacier|sandwich|"
            r"burger|tacos|sushi|brasserie|bistro|bistrot|pub|bar\s+a|rotisserie|gargote|"
            r"kebab|chapati|mlawi|fricass)\b|"
            r"مطعم|مقهي|قهوه|مخبزه|بيتزيريا|وجبات\s*سريعه|شاورما|مقلوب"
        ),
    ),
    (
        "hotel_resort",
        re.compile(
            r"\b(?:hotel|hotels|resort|motel|apart\s*hotel|apparthotel|thalasso)\b|"
            r"فندق|نزل\s+(?!الشباب)"
        ),
    ),
    (
        "apartment_rental",
        re.compile(
            r"\b(?:two\s+bedroom|one\s+bedroom|three\s+bedroom|four\s+bedroom|"
            r"bedroom\s+apartment|apartment|appartement|studio\s+(?:a\s+louer|meuble|confort|joli)|"
            r"joli\s+studio|s\+[1234]|a\s+louer|for\s+rent|location\s+(?:saisonniere|vacances|appartement))\b|"
            r"شقه|ستوديو|للكراء|للايجار"
        ),
    ),
    (
        "generic_location_word",
        re.compile(r"\b(?:location|louer|rental)\b|كراء|ايجار"),
    ),
]

# Only obvious personal-home English pins (NOT "Maison de joie"!)
EXPLICIT_PERSONAL_PIN_RE = re.compile(r"(?:\bs\s+home$|\bmy\s+home$|^home\s+of\b)")


def completeness_score(row: dict) -> tuple:
    return (
        TYPE_PRIORITY.get(row["type"], 0),
        1 if row["short_link"].strip() else 0,
        1 if row["phone"].strip() else 0,
        1 if row["title_fr"].strip() and row["title_ar"].strip() else 0,
        1 if row["thumbnail"].strip() else 0,
        1 if row["emails"].strip() else 0,
        1 if row["address"].strip() else 0,
        1 if row["Governorate"].strip() else 0,
    )


def merge_into(target: dict, dup: dict) -> None:
    for k, v in dup.items():
        if k == "type":
            continue
        if not target.get(k, "").strip() and (v or "").strip():
            target[k] = v


def reclassify(row: dict) -> str:
    combined = f"{normalize_text(row['title_fr'])} {normalize_text(row['title_ar'])}".strip()
    if STRONG_SALLE_RE.search(combined):
        return "salle de fete"
    if STRONG_MAISON_HOTE_RE.search(combined):
        return "maison d'hote"
    return row["type"]


def evaluate_row(row: dict) -> str | None:
    """Return None to keep the row, or a removal_reason string."""
    t_fr = normalize_text(row["title_fr"])
    t_ar = normalize_text(row["title_ar"])
    combined = f"{t_fr} {t_ar}".strip()

    # 1. Empty or bare 1-word generic title (e.g., literally "Dar" or "Salle")
    if not combined:
        return "empty_title"
    if (not t_fr or t_fr in GENERIC_BARE_TITLES) and (not t_ar or t_ar in GENERIC_BARE_TITLES):
        return "generic_bare_title"
    if re.search(r"_{2,}", row["title_fr"] or ""):
        return "junk_username_title"

    # Municipalites are explicitly wanted (civil marriage venues)
    if MUNICIPALITE_RE.search(combined):
        return None

    is_strong_venue = bool(STRONG_SALLE_RE.search(combined) or STRONG_MAISON_HOTE_RE.search(combined))

    # 2. Hard blacklist
    for reason, rx in HARD_BLACKLIST:
        if rx.search(combined):
            return f"blacklist:{reason}"

    # 3. Soft blacklist (unless explicit strong venue)
    if not is_strong_venue:
        for reason, rx in SOFT_BLACKLIST:
            if rx.search(combined):
                return f"blacklist:{reason}"

    # 4. Explicit personal pin ("Chahd's home", "My home")
    if not is_strong_venue and EXPLICIT_PERSONAL_PIN_RE.search(t_fr):
        return "personal_home_pin"

    return None


def main() -> None:
    with open(INPUT_FILE, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    # Step 0: Reclassify obvious cross-type placements
    reclassified_count = 0
    for r in rows:
        new_t = reclassify(r)
        if new_t != r["type"]:
            r["type"] = new_t
            reclassified_count += 1

    # Step 1: Sort by completeness so best row is kept during deduplication
    rows.sort(key=completeness_score, reverse=True)

    kept_dedup = []
    removed = []

    seen_link: dict[str, dict] = {}
    seen_thumb: dict[str, dict] = {}
    seen_title_gov: dict[tuple[str, str], dict] = {}
    seen_phone_gov: dict[tuple[str, str], dict] = {}
    seen_phone_any: dict[str, list[dict]] = {}

    for r in rows:
        link = r["short_link"].strip()
        thumb = r["thumbnail"].strip()
        t_fr = normalize_text(r["title_fr"])
        t_ar = normalize_text(r["title_ar"])
        gov = normalize_text(r["Governorate"])
        phone = normalize_phone(r["phone"])

        dup_target = None
        dup_reason = None

        if link and link in seen_link:
            dup_target = seen_link[link]
            dup_reason = "duplicate:short_link"
        elif thumb and thumb in seen_thumb:
            dup_target = seen_thumb[thumb]
            dup_reason = "duplicate:thumbnail"
        elif t_fr and t_fr not in DEDUP_GENERIC_TITLES and (t_fr, gov) in seen_title_gov:
            dup_target = seen_title_gov[(t_fr, gov)]
            dup_reason = "duplicate:title_fr_gov"
        elif t_ar and t_ar not in DEDUP_GENERIC_TITLES and (t_ar, gov) in seen_title_gov:
            dup_target = seen_title_gov[(t_ar, gov)]
            dup_reason = "duplicate:title_ar_gov"
        elif phone and gov and (phone, gov) in seen_phone_gov:
            dup_target = seen_phone_gov[(phone, gov)]
            dup_reason = "duplicate:phone_gov"
        elif phone and phone in seen_phone_any:
            cur_tokens = {w for w in (t_fr + " " + t_ar).split() if len(w) >= 3}
            for cand in seen_phone_any[phone]:
                cand_tokens = {
                    w
                    for w in (normalize_text(cand["title_fr"]) + " " + normalize_text(cand["title_ar"])).split()
                    if len(w) >= 3
                }
                if not cur_tokens or not cand_tokens or (cur_tokens & cand_tokens):
                    dup_target = cand
                    dup_reason = "duplicate:phone_title"
                    break

        if dup_target is not None:
            merge_into(dup_target, r)
            rem = dict(r)
            rem["removal_reason"] = dup_reason
            removed.append(rem)
            continue

        kept_dedup.append(r)
        if link:
            seen_link[link] = r
        if thumb:
            seen_thumb[thumb] = r
        if t_fr and t_fr not in DEDUP_GENERIC_TITLES:
            seen_title_gov[(t_fr, gov)] = r
        if t_ar and t_ar not in DEDUP_GENERIC_TITLES:
            seen_title_gov[(t_ar, gov)] = r
        if phone and gov:
            seen_phone_gov[(phone, gov)] = r
        if phone:
            seen_phone_any.setdefault(phone, []).append(r)

    # Step 2: Blacklist + minimal junk cleanup (NO phone/image/email requirement!)
    final_kept = []
    for r in kept_dedup:
        reason = evaluate_row(r)
        if reason is not None:
            rem = dict(r)
            rem["removal_reason"] = reason
            removed.append(rem)
        else:
            final_kept.append(r)

    final_kept.sort(key=lambda x: (x["type"], x["Governorate"], x["title_fr"] or x["title_ar"]))

    kept_out = OUTPUT_KEPT
    try:
        with open(kept_out, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(final_kept)
    except PermissionError:
        kept_out = "all-tunisie-filtered-v2.csv"
        with open(kept_out, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(final_kept)

    rem_fields = ["removal_reason"] + fieldnames
    rem_out = OUTPUT_REMOVED
    try:
        with open(rem_out, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=rem_fields)
            writer.writeheader()
            writer.writerows(removed)
    except PermissionError:
        rem_out = "all-tunisie-removed-v2.csv"
        with open(rem_out, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=rem_fields)
            writer.writeheader()
            writer.writerows(removed)

    print(f"Kept file:         {kept_out}")
    print(f"Removed file:      {rem_out}")

    print(f"Input rows:        {len(rows)}")
    print(f"Reclassified:      {reclassified_count}")
    print(f"After dedup:       {len(kept_dedup)} (removed {len(rows) - len(kept_dedup)} duplicates)")
    print(f"Final kept:        {len(final_kept)}")
    print(f"Total removed:     {len(removed)}")
    print("\nKept by type:", dict(Counter(r["type"] for r in final_kept)))
    print("\nRemoved by reason:")
    for reason, cnt in Counter(r["removal_reason"] for r in removed).most_common():
        print(f"  {reason}: {cnt}")


if __name__ == "__main__":
    main()
