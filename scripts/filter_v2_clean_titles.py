"""Remove non-venue junk titles (person names, towns, zones, zoos, construction shops, etc.)
from all-tunisie-filtered-v2.csv while keeping all legitimate venues (including municipalites,
Maison de joie, Dar ..., and venues with no phone/image/email).

Outputs:
- all-tunisie-filtered-v3.csv          : clean venues only
- all-tunisie-v3-removed-titles.csv    : removed rows with `removal_reason`
"""

import csv
import re
import unicodedata
from collections import Counter

INPUT_FILE = "all-tunisie-filtered-v2.csv"
OUTPUT_KEPT = "all-tunisie-filtered-v3.csv"
OUTPUT_REMOVED = "all-tunisie-v3-removed-titles.csv"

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
    s = re.sub(r"[^a-z0-9\u0600-\u06ff]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# Explicit non-venue categories spotted in v2 (always remove unless strong salle/maison d'hote phrase)
EXTRA_BLACKLIST = [
    (
        "zone_area",
        re.compile(
            r"^(?:zone|zones)\b|\b(?:zone\s+industrielle|zone\s+touristique|zone\s+verte?|"
            r"zone\s+dangereu|zone\s+soug|zone\s+agricole|zone\s+urbaine|zone\s+militaire|"
            r"zone\s+franche|zone\s+d\s*activite|z\s*i\s+)\b|"
            r"^(?:منطقه|مناطق)\s+(?:صناعيه|سياحيه|خضراء|خطيره|سوق|\d+)|"
            r"المنطقه\s+(?:الصناعيه|السياحيه|الخضراء)"
        ),
    ),
    (
        "zoo_animals",
        re.compile(r"\b(?:zoo|zoologique|safari\s+park)\b|حديقه\s*حيوان|حديقه\s*الحيوان"),
    ),
    (
        "horse_riding_club",
        re.compile(r"\b(?:horse\s+riding|equitation|equestre|centre\s+equestre|poney\s+club)\b|ركوب\s*الخيل|فروسيه"),
    ),
    (
        "construction_materials",
        re.compile(
            r"\b(?:materiaux\s+de\s+construction|construction|batiment|beton|ciment|ferraille|"
            r"carriere|briqueterie|marbrerie|travaux\s+publics|genie\s+civil|promoteur|"
            r"architecture|architecte|topographe|geometre)\b|"
            r"مواد\s*(?:ال)?بناء|مقاولات|اشغال\s*عامه|خرسانه|اسمنت"
        ),
    ),
    (
        "infrastructure_nature_landmark",
        re.compile(
            r"\b(?:chateau\s+d\s*eau|barrage\s+de|barrage\s+|aeroport|airport|fortress|forteresse|"
            r"ruines|archeologique|amphitheatre|aqueduc|phare\s+de|port\s+de\s+peche|"
            r"gare\s+routiere|station\s+louage|station\s+bus|station\s+metro|station\s+train|"
            r"rond\s+point|echangeur|peage|pont\s+de|barrage|cimetiere|decharge|station\s+d\s*epuration|"
            r"centrale\s+electrique|poste\s+de\s+garde|commissariat|administration\s+du|delegue\s+regional|"
            r"chambre\s+de\s+commerce|espace\s+entreprendre|espace\s+d\s*initiative)\b|"
            r"مطار|سد\s+|خزان\s*ماء|قلعه\s*بيزنطيه|آثار|محطه\s*(?:لواج|حافلات|مترو|نقل)|"
            r"غرفه\s*التجاره|مندوبيه\s*جهويه|فضاء\s*المبادره|اداره\s*المرحله"
        ),
    ),
    (
        "street_neighborhood_pin",
        re.compile(
            r"^(?:cite|lotissement|rue|avenue|av|route|boulevard|bd|impasse|passage|place\s+des?\s+martyrs|"
            r"km\s*\d+|carrefour\s+de|entree\s+de|sortie\s+de|village\s+de|quartier)\b|"
            r"^(?:حي|نهج|شارع|طريق|تقسيم|ساحه\s*الشهداء|مفترق|مدخل)\s+"
        ),
    ),
    (
        "arabizi_shop_or_junk",
        re.compile(
            r"\b(?:7anout|hanout|mazel\s+mahlou|ekrili|oponento|myparty)\b|"
            r"^\d+$|^[23456789cfghjmpqrvwx]{4}\s+[23456789cfghjmpqrvwx]{2,3}\b"
        ),
    ),
]

# Strong venue phrases that override street/neighborhood prefixes (e.g., "Salle des fêtes Cité X")
STRONG_VENUE_OVERRIDE = re.compile(
    r"\b(?:salle\s+(?:des?\s+)?fete|maison\s+d\s*hote|chambre\s+d\s*hote|maison\s+de\s+joie|"
    r"espace\s+(?:des?\s+)?(?:fete|mariage|evenement|event)|palais\s+(?:des?\s+)?fete|"
    r"dar\s+(?:el\s+|al\s+)?dhiafa|dar\s+(?:el\s+|al\s+)?far[ae]h|guest\s*house|municipalite|mairie)\b|"
    r"قاعه\s*(?:ال)?افراح|قاعه\s*(?:ال)?حفلات|دار\s*(?:ال)?ضيافه|دار\s*(?:ال)?فرح|فضاء\s*(?:ال)?افراح|بلديه"
)

# Positive venue / hospitality / event / municipal keywords (FR + AR + EN)
# Required so random person names ("Zied Mohsen", "Zouhair trabelsi") and towns ("Zouaouine", "Zriba") are removed!
VENUE_KEYWORD_RE = re.compile(
    r"\b(?:"
    # Salles / Events / Celebrations
    r"salle|salles|fete|fetes|afrah|farah|fareh|joie|mariage|wedding|event|events|"
    r"evenement|evenements|ceremonie|ceremonies|reception|hall|banquet|congres|"
    r"palais|palace|ksar|qasr|espace|espaces|space|lounge|rooftop|terrasse|pavillon|"
    r"prestige|royal|royale|majestic|elysee|opera|diamant|perle|sultan|sultana|"
    r"princesse|princess|imperial|imperiale|paradise|paradis|dream|dreams|celebration|"
    # Maisons d'hotes / Stays / Villas / Domains / Gardens
    r"dar|diar|maison|maisons|casa|villa|villas|hote|hotes|dhiafa|guest|guesthouse|"
    r"gite|auberge|riad|lodge|ecolodge|chalet|chalets|residence|residences|"
    r"domaine|ferme|henchir|camp|campement|bivouac|borj|bordj|manoir|chateau|"
    r"jardin|jardins|garden|gardens|oasis|parc|pension|hostel|kasbah|casbah|"
    r"suite|suites|osteria|agritourisme|bed\s+and\s+breakfast|b\s*b|menzel|beit|beyt|fondok|foundouk|"
    # Municipalite (civil marriage)
    r"municipalite|mairie"
    r")\b|"
    # Arabic equivalents (with strict Arabic word boundaries so surnames like فرحات don't match فرح)
    r"(?<![\u0600-\u06ff])(?:ال|لل|بال|وال|كال)?(?:"
    r"قاعه|قاعات|صاله|صالات|فضاء|فضاءات|افراح|حفلات|حفله|فرح|فرحه|فارحه|عرس|عروسه|"
    r"مناسبات|احتفالات|قصر|قلعه|دار|ديار|بيت|منزل|فيلا|فيلات|شاليه|اقامه|رياض|"
    r"ضيعه|مزرعه|هنشير|برج|مخيم|حديقه|حدائق|واحه|ضيافه|نزل|ماوي|بلديه|فندق|منتزه|تراس|لاونج"
    r")(?![\u0600-\u06ff])"
)


def evaluate(row: dict, geo_names: set[str]) -> str | None:
    t_fr = norm(row["title_fr"])
    t_ar = norm(row["title_ar"])
    combined = f"{t_fr} {t_ar}".strip()

    if not combined or len(t_fr) <= 2:
        return "too_short_or_empty"

    # Plus code in title_fr (e.g. "665C+GMC Habira")
    if re.search(r"\b[23456789CFGHJMPQRVWX]{4}\+[23456789CFGHJMPQRVWX]{2,3}\b", row["title_fr"]):
        return "plus_code_title"

    has_strong = bool(STRONG_VENUE_OVERRIDE.search(combined))

    # 1. Explicit non-venue blacklist (zones, zoos, horse riding, construction, landmarks, streets)
    if not has_strong:
        for reason, rx in EXTRA_BLACKLIST:
            if rx.search(combined):
                return f"non_venue:{reason}"

    # 2. Title is just a Tunisian city / governorate / delegation / imada / locality name
    if not has_strong and (t_fr in geo_names or (t_ar and t_ar in geo_names)):
        return "place_or_town_name"

    # 3. Require at least ONE venue / hospitality / event / municipal keyword
    #    (removes person names like "Zied Mohsen", "Zouhair trabelsi", random words like "Zrelli", "Zoom Tunisia")
    if not VENUE_KEYWORD_RE.search(combined):
        return "no_venue_keyword"

    return None


def main() -> None:
    with open(INPUT_FILE, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    # Collect known Tunisian geographic names from the CSV itself (excluding ones containing venue words like "Ksar ...")
    geo_names: set[str] = set()
    for r in rows:
        for col in ("Governorate", "Municipality", "Delegation", "City", "Imada", "Post locality"):
            nv = norm(r[col])
            if nv and len(nv) >= 3 and not VENUE_KEYWORD_RE.search(nv):
                geo_names.add(nv)

    kept = []
    removed = []
    for r in rows:
        reason = evaluate(r, geo_names)
        if reason:
            rem = dict(r)
            rem["removal_reason"] = reason
            removed.append(rem)
        else:
            kept.append(r)

    with open(OUTPUT_KEPT, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(kept)

    rem_fields = ["removal_reason"] + fieldnames
    with open(OUTPUT_REMOVED, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=rem_fields)
        w.writeheader()
        w.writerows(removed)

    print(f"Input rows:    {len(rows)}")
    print(f"Kept (v3):     {len(kept)}")
    print(f"Removed:       {len(removed)}")
    print("\nKept by type:", dict(Counter(r["type"] for r in kept)))
    print("\nRemoved by reason:")
    for reason, cnt in Counter(r["removal_reason"] for r in removed).most_common():
        print(f"  {reason}: {cnt}")


if __name__ == "__main__":
    main()
