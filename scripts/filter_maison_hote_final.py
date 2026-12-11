"""Final precision filtering of `maison d'hote` rows in all-tunisie-final.csv.

Combines:
- #4: Remove sneaky civic/non-guesthouse titles (Maison de la jeunesse, Delegation,
      Port de, Accueil, Les fils d'...) + deduplicate Booking room variants
      (e.g., "- Family Room" / "- Double Room" duplicates of the same guesthouse).
- #3: Remove full 2-word personal names ("Dar/Maison <FirstName> <LastName>")
      without an explicit hospitality keyword.
- #2 + #5: Drop no-phone `Dar <Name>` / `Maison <Name>` private houses that lack
      both an explicit hospitality keyword AND a poetic/touristic heritage signal.

Keeps `salle de fete` and `espace` 100% untouched.
Saves removed rows to all-tunisie-final-removed-mh2.csv with `removal_reason`.
"""

import csv
import re
import unicodedata
from collections import Counter

INPUT_FILE = "all-tunisie-final.csv"
OUTPUT_FILE = "all-tunisie-final.csv"
FALLBACK_OUTPUT = "all-tunisie-final-v2.csv"
REMOVED_FILE = "all-tunisie-final-removed-mh2.csv"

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


# Explicit commercial hospitality keywords (keep even without phone)
EXPLICIT_HOSP_RE = re.compile(
    r"\b(?:hote|hotes|guest|guesthouse|gite|auberge|riad|riadh|lodge|ecolodge|"
    r"dhiafa|bed\s+and\s+breakfast|\bb\s*b\b|agritourisme|chalet|domaine|ferme|"
    r"camp|campement|osteria|de\s+charme|piscine|suites|suite|palais|palace|manoir|chateau)\b|"
    r"(?<![\u0600-\u06ff])(?:ال)?(?:ضيافه|شاليه|رياض|ضيعه|مزرعه|مخيم|نزل|اجنحه|قصر|مبيت\s+و\s*افطار)(?![\u0600-\u06ff])"
)

# Sneaky non-guesthouse titles spotted in bucket audit
SNEAKY_NON_MH_RE = re.compile(
    r"\b(?:maison\s+de\s+la\s+jeunesse|delegation|port\s+de\s+|les\s+fils\s+d|fils\s+de|"
    r"hospitalite\s+d\s*honneur|centre\s+des?\s+jeunes|maison\s+des?\s+jeunes|"
    r"maison\s+de\s+la\s+culture|maison\s+culturelle|office\s+de|direction\s+|"
    r"administration|ministere|tribunal|commissariat|bureau\s+de)\b|"
    r"^accueil$|^home$|^house$|^dar\s+[a-z]{1,2}$|"
    r"مركز\s*الشباب|دار\s*الشباب|وفد\s+|بورت\s*الدار|اولاد\s+|دار\s*اولاد"
)

# Booking/Google room suffix stripper for deduplicating same guesthouse listed per room type
ROOM_SUFFIX_RE = re.compile(
    r"\s*[-–—:,]\s*(?:family|double|twin|single|triple|quadruple|standard|deluxe|superior|"
    r"traditional|classic|junior|executive|king|queen|budget|economy|comfort|private|"
    r"chambre|les\s+suites|suite|room|one\s+bedroom|two\s+bedroom|three\s+bedroom).*$",
    re.I,
)

# Strong poetic / touristic / brand signals for no-phone Villa/Casa/Diar/Maison/Dar
POETIC_OR_TOURISTIC_WORD_RE = re.compile(
    r"\b(?:medina|jasmin|yasmine|olivier|oliviers|palmier|palmiers|mer|plage|beach|"
    r"soleil|paradis|paradise|legende|bonheur|plaisance|lella|lalla|el\s+hana|arcades|"
    r"patio|terrasse|etoile|lune|azur|bleue|blanche|dunes|sahara|desert|oasis|source|"
    r"jardin|garden|refuge|belvedere|hadrien|carthage|cartagh|djerba|jerba|hammamet|"
    r"tozeur|sidi\s+bou\s+said|tabarka|kelibia|nabeul|mahdia|bizerte|sousse|tunis|"
    r"testour|zaghouan|ain\s+draham|kerkennah|ghar\s+el\s+melh|haouaria|korba|douz|matmata)\b"
)

COMMON_TN_FIRST_NAMES = {
    "ahmed", "mohamed", "mohammed", "mehdi", "mahdi", "ali", "sami", "rami", "aymen", "amine",
    "amin", "youssef", "yousri", "yassine", "yassin", "oussema", "oussama", "achraf", "ashraf",
    "anis", "aziz", "adel", "bilel", "bilal", "chokri", "dali", "fadi", "fathi", "faycel",
    "faycal", "foued", "ghassen", "habib", "hichem", "hedi", "hamdi", "hamza", "hatem", "haythem",
    "houssem", "hosny", "hosni", "hussein", "ibrahim", "imed", "iskander", "issam", "jaber",
    "jalel", "kamel", "karim", "khaled", "khalil", "lotfi", "maher", "majdi", "malek", "marouane",
    "marwen", "moncef", "mohsen", "mourad", "nabil", "nader", "nasser", "nizar", "omar", "raouf",
    "ramadan", "riadh", "ridha", "saber", "salah", "salem", "slim", "slah", "sofiane", "sofiene",
    "soufiane", "soufien", "shuaib", "chouaib", "taher", "tarek", "taoufik", "walid", "wassim",
    "wissem", "yasser", "zied", "ziad", "zouhair", "zouheir", "abdessamad", "abdallah",
    "abdelaziz", "abdelkader", "abdelkrim", "abdelmajid", "abdelrahman", "abderrahmen",
    "bechir", "bashir", "lassaad", "mokhtar", "mounir", "mongi", "najeh", "noureddine",
    "rachid", "rafik", "sadok", "saif", "seif", "skander", "taieb", "tijani", "ammar", "hamed",
    "hamadi", "hammadi", "khemais", "mansour", "nejib", "othman", "ramzi", "sabri", "selem",
    "tahar", "wahid", "younes", "younis", "zohir", "farhat", "ferid", "habib", "hatem",
}


def evaluate_mh(row: dict) -> str | None:
    t_fr = norm(row["title_fr"])
    t_ar = norm(row["title_ar"])
    combined = f"{t_fr} {t_ar}".strip()
    has_phone = bool(row["phone"].strip())

    # 1. Sneaky non-guesthouse titles
    if SNEAKY_NON_MH_RE.search(combined):
        return "mh2:sneaky_non_guesthouse"

    # 2. Explicit hospitality keyword -> KEEP
    if EXPLICIT_HOSP_RE.search(combined):
        return None

    # 3. Full personal name ("Dar/Maison <FirstName> <LastName>") even WITH a phone
    #    (e.g., "Dar Ahmed Chouchene", "Maison Mohamed Bouazza", "Dar hosny hmidi", "Maison Ammar Perrin")
    m_dm = re.match(r"^(?:dar|maison|villa)\s+(.+)$", t_fr)
    if m_dm and not POETIC_OR_TOURISTIC_WORD_RE.search(combined):
        words = m_dm.group(1).split()
        if len(words) >= 2 and words[0] in COMMON_TN_FIRST_NAMES:
            return "mh2:full_personal_name"

    # 4. No phone & no explicit hospitality keyword:
    if not has_phone:
        # Drop bare "Dar <anything>" with no phone unless it has a clear touristic/poetic word
        if t_fr.startswith("dar "):
            if not POETIC_OR_TOURISTIC_WORD_RE.search(combined):
                return "mh2:dar_no_phone_no_signal"
        # Drop bare "Maison <anything>" with no phone unless clear poetic/touristic word
        elif t_fr.startswith("maison ") or t_fr.startswith("la maison "):
            if not POETIC_OR_TOURISTIC_WORD_RE.search(combined):
                return "mh2:maison_no_phone_no_signal"
        # Drop "Casa/Villa/Diar <person name>" with no phone unless poetic/touristic word
        elif re.match(r"^(?:casa|villa|diar)\s+", t_fr):
            words = t_fr.split()[1:]
            if not POETIC_OR_TOURISTIC_WORD_RE.search(combined) and (
                not words or words[0] in COMMON_TN_FIRST_NAMES or len(words) == 1 and len(words[0]) <= 3
            ):
                return "mh2:villa_casa_no_phone_personal"
        else:
            # Other no-phone rows without hospitality keyword
            if not POETIC_OR_TOURISTIC_WORD_RE.search(combined):
                return "mh2:other_no_phone_no_signal"

    return None


def main() -> None:
    with open(INPUT_FILE, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    kept_non_mh = [r for r in rows if r["type"] != "maison d'hote"]
    mh_rows = [r for r in rows if r["type"] == "maison d'hote"]

    kept_mh = []
    removed = []

    # Step 1: Rule filtering on maison d'hote
    for r in mh_rows:
        reason = evaluate_mh(r)
        if reason:
            rem = dict(r)
            rem["removal_reason"] = reason
            removed.append(rem)
        else:
            kept_mh.append(r)

    # Step 2: Deduplicate Booking room variants (prefer row WITH phone and shorter/cleaner main title)
    kept_mh.sort(
        key=lambda r: (
            1 if r["phone"].strip() else 0,
            0 if ROOM_SUFFIX_RE.search(r["title_fr"]) else 1,
            -len(r["title_fr"]),
        ),
        reverse=True,
    )
    dedup_mh = []
    seen_base: dict[tuple[str, str], dict] = {}
    for r in kept_mh:
        base_raw = ROOM_SUFFIX_RE.sub("", r["title_fr"]).strip()
        base = norm(base_raw)
        gov = norm(r["Governorate"])
        key = (base, gov)
        if base and len(base) >= 5 and key in seen_base:
            target = seen_base[key]
            if not target["phone"].strip() and r["phone"].strip():
                target["phone"] = r["phone"]
            if not target["emails"].strip() and r["emails"].strip():
                target["emails"] = r["emails"]
            rem = dict(r)
            rem["removal_reason"] = "mh2:booking_room_duplicate"
            removed.append(rem)
            continue
        if base and len(base) >= 5:
            seen_base[key] = r
        dedup_mh.append(r)

    final_rows = kept_non_mh + dedup_mh
    final_rows.sort(key=lambda x: (x["type"], x["Governorate"], x["title_fr"]))

    out_path = OUTPUT_FILE
    try:
        with open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(final_rows)
    except PermissionError:
        out_path = FALLBACK_OUTPUT
        with open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(final_rows)

    rem_fields = ["removal_reason"] + fieldnames
    with open(REMOVED_FILE, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=rem_fields)
        w.writeheader()
        w.writerows(removed)

    print(f"Saved refined CSV to: {out_path}")
    print(f"Input rows:    {len(rows)}")
    print(f"Final kept:    {len(final_rows)}")
    print(f"Removed (MH):  {len(removed)}")
    print("\nFinal counts by type:", dict(Counter(r["type"] for r in final_rows)))
    print("\nRemoved by reason:")
    for reason, cnt in Counter(r["removal_reason"] for r in removed).most_common():
        print(f"  {reason}: {cnt}")


if __name__ == "__main__":
    main()
