"""Final precision cleanup on all-tunisie-final.csv:
1. For `espace`:
   - Remove zone / governorate / delegation / municipality / commune / town / neighborhood /
     historical fort / kasbah / ksar / borj / menzel / public or national park / beach / lake /
     oasis / residence / private-house / civic pins.
   - Keep actual single event spaces / wedding & reception venues.
2. For `maison d'hote`:
   - Remove all Résidences, Séjours, Appartements, Étages de villa, Studios, Duplex/Triplex,
     Vacances/Rentals, public parks/gardens, towns/neighborhoods (Borj/Menzel/Ksar),
     municipalités/communes, event spaces/clubs, and non-guesthouse titles.
   - Keep real maisons d'hôtes, chambres d'hôtes, dars, villas, riads, gîtes, auberges,
     chalets, lodges, domaines.

Updates all-tunisie-final.csv in place (fallback: all-tunisie-final-clean.csv if locked)
and saves removed rows to all-tunisie-final-removed-extra.csv with `removal_reason`.
"""

import csv
import re
import unicodedata
from collections import Counter

INPUT_FILE = "all-tunisie-final.csv"
OUTPUT_FILE = "all-tunisie-final.csv"
FALLBACK_OUTPUT = "all-tunisie-final-clean.csv"
REMOVED_FILE = "all-tunisie-final-removed-extra.csv"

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


# --- ESPACE rules ---

ESPACE_SINGLE_VENUE_RE = re.compile(
    r"\b(?:espace|espaces|space|event|events|evenement|evenements|mariage|mariages|mariee|"
    r"fete|fetes|afrah|salle|salles|palais|palace|lounge|rooftop|terrasse|wedding|"
    r"ceremonie|reception|hall|pavillon|domaine|jardin|garden|villa|prestige|royal|majestic)\b|"
    r"(?<![\u0600-\u06ff])(?:ال|لل)?(?:فضاء|فضاءات|قاعه|صاله|مناسبات|افراح|حفلات|قصر|حديقه|فيلا|ضيعه|لاونج|تراس)(?![\u0600-\u06ff])"
)

ESPACE_STRONG_VENUE_RE = re.compile(
    r"\b(?:espace\s+(?!vert|public|urbain|commercial|citoyen|jeune|jeunes|enfant|enfants|entreprendre|initiative|sante|sport|culturel)|"
    r"events?|evenements?|mariages?|fetes?|afrah|salle\s+des?\s+fete|wedding|lounge|rooftop)\b|"
    r"(?<![\u0600-\u06ff])(?:فضاء\s+(?:ال)?(?:افراح|حفلات|مناسبات)|قاعه\s*(?:ال)?افراح|للمناسبات)(?![\u0600-\u06ff])"
)

ESPACE_EXCLUDE_RE = [
    (
        "espace:zone_gov_delegation_commune",
        re.compile(
            r"\b(?:zone|zones|gouvernorat|governorate|delegation|commune|municipalite|mairie|"
            r"municipal|municipale|etat\s+civil|district|quartier|secteur|arrondissement|"
            r"region|wilaya|village|cite|fourriere|centre\s+municipal|cdis|colonie|health\s+center|"
            r"cemetery|cimetiere|basilica|basilique|tourisme|coran|scouts|scout|marche|souk)\b|"
            r"بلديه|دائره\s*بلديه|منطقه|ولايه|معتمديه|سوق\s+|دار\s*القران|الكشاف|كنيسه|مقبره"
        ),
    ),
    (
        "espace:town_fort_borj_ksar_menzel",
        re.compile(
            r"^(?:menzel|manzel|borj|bordj|ksar|kasbah|casbah|el\s+kasbah|kalaa|sebkha|tour\s+|oasis$)\b|"
            r"\b(?:fort|forteresse|citadelle|lake|lac|beach|plage|national\s+park|parc\s+national|"
            r"parc\s+urbain|parc\s+de\s+la\s+jeunesse|parc\s+de\s+campagne|aire\s+de\s+jeux|"
            r"parc\s+d\s*activite|parc\s+somatra|jardin\s+public|jardin\s+d\s*enfant|farhat\s+hached\s+park|"
            r"parc\s+de\s+hedi\s+nouira|medina\s+de|oasis\s+de|tamaghza\s+oasis|mrah\s+lahouar\s+oasis|neflayette\s+oasis)\b|"
            r"بحيره|شاطئ|قلعه\s*برج|حديقه\s*وطنيه|منتزه\s*وطني|القصبه"
        ),
    ),
    (
        "espace:residence_or_private_house",
        re.compile(
            r"\b(?:residence|residences|immeuble|bloc\s+|sprols|s\s+house$|my\s+house$|"
            r"espace\s+(?:vert|public|urbain|citoyen|jeune|jeunes|enfant|enfants|famille|familial\s+public|commercial|culturel|sante|medical))\b|"
            r"(?<![\u0600-\u06ff])(?:اقامه|ريزيدنس|فضاء\s*المواطنه)(?![\u0600-\u06ff])"
        ),
    ),
]


def evaluate_espace(row: dict, admin_names: set[str]) -> str | None:
    t_fr = norm(row["title_fr"])
    t_ar = norm(row["title_ar"])
    combined = f"{t_fr} {t_ar}".strip()

    # Exact match with any Tunisian governorate / delegation / municipality / place name
    if t_fr in admin_names:
        return "espace:admin_zone_name"

    has_strong = bool(ESPACE_STRONG_VENUE_RE.search(combined))

    for reason, rx in ESPACE_EXCLUDE_RE:
        if rx.search(combined):
            # Allow "Espace Mariées Dreams - Menzel Abderrahmen" (strong event phrase mentioning town)
            if reason == "espace:town_fort_borj_ksar_menzel" and has_strong and not re.match(r"^(?:menzel|manzel|borj|ksar|kasbah)\b", t_fr):
                continue
            return reason

    # Must contain a real single-venue / event space keyword (drops "Dar <person>", "Henchir ...", "Camp Nou", "Olympia Menzel Temime", etc.)
    if not ESPACE_SINGLE_VENUE_RE.search(combined):
        return "espace:not_event_space"

    # Drop generic "Espace" + underscore junk or bare "Palais/Villa/Jardin" that's a public/historical place
    if re.search(r"espace\s*_", row["title_fr"], re.I):
        return "espace:junk_title"

    return None


# --- MAISON D'HOTE rules ---

MH_EXPLICIT_RE = re.compile(
    r"\b(?:maison(?:s)?\s+d\s*hote(?:s)?|chambre(?:s)?\s+d\s*hote(?:s)?|table\s+d\s*hote(?:s)?|"
    r"guest\s*house|guesthouse|dar\s+(?:el\s+|al\s+)?dhiafa|gite|riad|riadh|auberge|ecolodge|lodge|"
    r"bed\s+and\s+breakfast|\bb\s*b\b|agritourisme)\b|"
    r"(?<![\u0600-\u06ff])(?:ال)?(?:ضيافه|مبيت\s+و\s*افطار|رياض)(?![\u0600-\u06ff])"
)

MH_EXCLUDE_RE = [
    (
        "mh:residence",
        re.compile(
            r"\b(?:residence|residences|res\s+|immeuble|bloc\s+|sprols|apparthotel|apart\s*hotel)\b|"
            r"(?<![\u0600-\u06ff])(?:اقامه|الاقامه|ريزيدنس)(?![\u0600-\u06ff])"
        ),
    ),
    (
        "mh:sejour_vacances_rental",
        re.compile(
            r"\b(?:sejour|sejours|vacance|vacances|vacational|holiday|holidays|etage\s+de\s+villa|"
            r"appartement|appartements|apartment|apartments|studio|duplex|triplex|penthouse|flat|condo|"
            r"location|louer|rent|rental|airbnb|booking\d*|caribbean\s+world)\b|"
            r"طابق\s*فيلا|شقه|شقق|ستوديو|دوبلكس|للكراء|للايجار|عطله|عطلات"
        ),
    ),
    (
        "mh:not_maison_hote_venue",
        re.compile(
            r"\b(?:municipalite|mairie|commune|district|quartier|espace|event|events|evenement|evenements|"
            r"salle|mariage|fete|fetes|club|beach\s+club|parc|park|jardin\s+d\s*enfant|jardin\s+public|"
            r"jardin\s+cite|borj\s+cedria|borj\s+louzir|borj\s+barca|borj\s+el|menzel\s+|ksar\s+|"
            r"hostel|motel|coran|scouts|fourriere|tourisme|association|centre\s+)\b|"
            r"بلديه|فضاء|قاعه|منتزه|نادي|للمناسبات|برج\s*(?:السدريه|الوزير|لوزير)"
        ),
    ),
]

MH_VALID_NOUN_RE = re.compile(
    r"\b(?:dar|diar|maison|maisons|casa|villa|villas|hote|hotes|dhiafa|guest|guesthouse|"
    r"gite|auberge|riad|riadh|lodge|ecolodge|chalet|chalets|domaine|ferme|henchir|camp|campement|"
    r"osteria|manoir|chateau|palais|suite|suites|house|home|b\s*b|bed\s+and\s+breakfast)\b|"
    r"(?<![\u0600-\u06ff])(?:ال)?(?:دار|ديار|فيلا|ضيافه|شاليه|رياض|ضيعه|مزرعه|نزل|مخيم|قصر|بيت\s*الضيافه)(?![\u0600-\u06ff])"
)


def evaluate_maison_hote(row: dict, admin_names: set[str]) -> str | None:
    t_fr = norm(row["title_fr"])
    t_ar = norm(row["title_ar"])
    combined = f"{t_fr} {t_ar}".strip()

    if t_fr in admin_names:
        return "mh:admin_zone_name"

    is_explicit_mh = bool(MH_EXPLICIT_RE.search(combined))

    for reason, rx in MH_EXCLUDE_RE:
        if rx.search(combined):
            # Always drop residence / sejour / etage / municipalite / parc / espace even if mixed
            # Exception: "BDar Stay Maison d'hôtes..." or "Maison d'hôtes ... - Double Room" stays kept!
            if reason == "mh:sejour_vacances_rental" and is_explicit_mh and not re.search(r"\b(?:sejour|sejours|residence|etage\s+de\s+villa|appartement|studio|duplex|triplex)\b", combined):
                continue
            return reason

    if not MH_VALID_NOUN_RE.search(combined):
        return "mh:no_guesthouse_noun"

    return None


def main() -> None:
    # Build full set of Tunisian Governorate / Municipality / Delegation / City / Imada names from v3
    admin_names: set[str] = set()
    try:
        with open("all-tunisie-cleaned.csv", encoding="utf-8-sig", newline="") as rfh:
            for r in csv.DictReader(rfh):
                for col in ("Governorate", "Municipality", "Delegation", "City", "Imada"):
                    nv = norm(r.get(col, ""))
                    if nv and len(nv) >= 3:
                        admin_names.add(nv)
    except FileNotFoundError:
        pass

    with open(INPUT_FILE, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    kept = []
    removed = []
    for r in rows:
        reason = None
        if r["type"] == "espace":
            reason = evaluate_espace(r, admin_names)
        elif r["type"] == "maison d'hote":
            reason = evaluate_maison_hote(r, admin_names)

        if reason:
            rem = dict(r)
            rem["removal_reason"] = reason
            removed.append(rem)
        else:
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

    print(f"Saved refined CSV to: {out_path}")
    print(f"Input rows:    {len(rows)}")
    print(f"Kept rows:     {len(kept)}")
    print(f"Removed rows:  {len(removed)}")
    print("\nKept by type:", dict(Counter(r["type"] for r in kept)))
    print("\nRemoved by reason:")
    for reason, cnt in Counter(r["removal_reason"] for r in removed).most_common():
        print(f"  {reason}: {cnt}")


if __name__ == "__main__":
    main()
