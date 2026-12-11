"""Enrich all-tunisie-filtered-v2.csv using Google Maps links, reverse geocoding, and translation.

What it fills:
1. Missing Governorate, Municipality, Delegation, City, Imada, Post locality:
   - Resolves `short_link` (maps.app.goo.gl) 302 redirects -> exact (lat, lng).
   - Reverse-geocodes (lat, lng) via BigDataCloud (admin levels 4/5/6 + city + postcode).
   - Maps results onto canonical Tunisia spellings & fills remaining Imada / Post locality /
     Municipality via lookup tables built from the 33,200+ populated rows in all-tunisie-cleaned.csv
     (plus postal codes from the original *-cleaned.csv files).
   - For rows without short_link that are missing admin columns, matches City / postal code /
     address text (and ArcGIS forward geocoding if needed).
2. Missing title_ar (fr->ar) and title_fr (ar->fr) via batch translation.
3. Missing short_link: builds a direct clickable https://maps.google.com/?q=... link using
   Plus Code / title + address so no links remain empty.
"""

import concurrent.futures
import csv
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

INPUT_FILE = "all-tunisie-filtered-v2.csv"
REF_FILE = "all-tunisie-cleaned.csv"
OUTPUT_FILE = "all-tunisie-filtered-v2.csv"
FALLBACK_OUTPUT = "all-tunisie-filtered-v2-enriched.csv"

ADMIN_COLS = ["Governorate", "Municipality", "Delegation", "City", "Imada", "Post locality"]
PLUS_CODE_RE = re.compile(r"\b([23456789CFGHJMPQRVWX]{4}\+[23456789CFGHJMPQRVWX]{2,3})\b")
POSTAL_RE = re.compile(r"\b([1-9]\d{3})\b")


def norm(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"^(?:gouvernorat|delegation|commune|municipalite)\s+(?:de\s+|du\s+|des\s+|d\s*')?", "", s)
    s = re.sub(r"[^a-z0-9\u0600-\u06ff]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def build_reference_lookups():
    """Build Tunisia admin lookup tables from already-populated rows in all-tunisie-cleaned.csv."""
    # Canonical name maps
    canon_gov = {}
    canon_del = {}
    canon_mun = {}
    canon_imada = {}

    # Cross-field counters
    by_gov_del_imada = defaultdict(Counter)  # (ngov, ndel, nimada) -> Counter((Gov, Mun, Del, City, Imada, Post))
    by_gov_del = defaultdict(Counter)        # (ngov, ndel) -> Counter((Gov, Mun, Del, City, Imada, Post))
    by_gov_mun = defaultdict(Counter)        # (ngov, nmun) -> Counter((Gov, Mun, Del, City, Imada, Post))
    by_gov_city = defaultdict(Counter)       # (ngov, ncity) -> Counter((Gov, Mun, Del, City, Imada, Post))
    by_city = defaultdict(Counter)           # ncity -> Counter((Gov, Mun, Del, City, Imada, Post))
    by_postcode = defaultdict(Counter)       # postcode -> Counter((Gov, Mun, Del, City, Imada, Post))
    by_imada_only = defaultdict(Counter)     # nimada -> Counter((Gov, Mun, Del, City, Imada, Post))
    by_gov_only = defaultdict(Counter)       # ngov -> Counter((Gov, Mun, Del, City, Imada, Post))

    # Also collect postal codes from original *-cleaned.csv complete_address
    postcode_by_short_link = {}
    for src in ["espace-tunisie-cleaned.csv", "salles-fetes-tunisie-cleaned.csv", "maison-hote-tunisie-cleaned.csv"]:
        try:
            with open(src, encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    ca = (r.get("complete_address") or "").strip()
                    pc = ""
                    if ca.startswith("{"):
                        try:
                            pc = (json.loads(ca).get("postal_code") or "").strip()
                        except Exception:
                            pass
                    if pc and re.fullmatch(r"\d{4}", pc):
                        sl = (r.get("short_link") or "").strip()
                        if sl:
                            postcode_by_short_link[sl] = pc
                        tup = tuple((r.get(c) or "").strip() for c in ADMIN_COLS)
                        if all(tup):
                            by_postcode[pc][tup] += 1
        except FileNotFoundError:
            pass

    with open(REF_FILE, encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            gov = r["Governorate"].strip()
            mun = r["Municipality"].strip()
            deleg = r["Delegation"].strip()
            city = r["City"].strip()
            imada = r["Imada"].strip()
            post = r["Post locality"].strip()
            addr = r["address"].strip()

            if gov:
                canon_gov.setdefault(norm(gov), gov)
            if deleg:
                canon_del.setdefault((norm(gov), norm(deleg)), deleg)
            if mun:
                canon_mun.setdefault((norm(gov), norm(mun)), mun)
            if imada:
                canon_imada.setdefault((norm(gov), norm(imada)), imada)

            if not (gov and deleg and imada and post):
                continue
            tup = (gov, mun, deleg, city, imada, post)
            ng, nm, nd, nc, ni = norm(gov), norm(mun), norm(deleg), norm(city), norm(imada)
            if mun:
                by_gov_del_imada[(ng, nd, ni)][tup] += 1
                by_gov_del[(ng, nd)][tup] += 1
                by_gov_mun[(ng, nm)][tup] += 1
                if nc:
                    by_gov_city[(ng, nc)][tup] += 1
                    by_city[nc][tup] += 1
                by_imada_only[ni][tup] += 1
                by_gov_only[ng][tup] += 1
                m = POSTAL_RE.search(addr)
                if m:
                    by_postcode[m.group(1)][tup] += 1

    return {
        "canon_gov": canon_gov,
        "canon_del": canon_del,
        "canon_mun": canon_mun,
        "canon_imada": canon_imada,
        "by_gov_del_imada": by_gov_del_imada,
        "by_gov_del": by_gov_del,
        "by_gov_mun": by_gov_mun,
        "by_gov_city": by_gov_city,
        "by_city": by_city,
        "by_postcode": by_postcode,
        "by_imada_only": by_imada_only,
        "by_gov_only": by_gov_only,
        "postcode_by_short_link": postcode_by_short_link,
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIR_OPENER = urllib.request.build_opener(_NoRedirect)


def resolve_maps_link(url: str) -> tuple[float | None, float | None, str]:
    """Resolve maps.app.goo.gl 302 Location -> (lat, lng, decoded_place_name)."""
    if not url or "goo.gl" not in url:
        return None, None, ""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            _NO_REDIR_OPENER.open(req, timeout=10)
            return None, None, ""
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location", "")
            if loc:
                m = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", loc) or re.search(
                    r"@(-?\d+\.\d+),(-?\d+\.\d+)", loc
                )
                lat, lon = (float(m.group(1)), float(m.group(2))) if m else (None, None)
                pm = re.search(r"/maps/place/([^/@]+)", loc)
                place_name = urllib.parse.unquote_plus(pm.group(1)) if pm else ""
                return lat, lon, place_name
            return None, None, ""
        except Exception:
            time.sleep(0.3 * (attempt + 1))
    return None, None, ""


def reverse_geocode_bdc(lat: float, lon: float) -> dict:
    """Reverse geocode via BigDataCloud (French)."""
    url = (
        f"https://api.bigdatacloud.net/data/reverse-geocode-client"
        f"?latitude={lat:.6f}&longitude={lon:.6f}&localityLanguage=fr"
    )
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "3ersna-tunisia-cleaner/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("countryCode") != "TN":
                return {"country": data.get("countryCode", "")}

            gov = (data.get("principalSubdivision") or "").strip()
            city = (data.get("city") or data.get("locality") or "").strip()
            postcode = (data.get("postcode") or "").strip()
            mun = ""
            deleg = ""
            imada = ""
            for a in data.get("localityInfo", {}).get("administrative", []):
                lvl = a.get("adminLevel")
                name = (a.get("name") or "").strip()
                if not name:
                    continue
                if lvl == 4 and not gov:
                    gov = name
                elif lvl == 5:
                    if re.match(r"^(?:d[ée]l[ée]gation)\b", name, re.IGNORECASE):
                        deleg = re.sub(r"^d[ée]l[ée]gation\s+(?:de\s+|du\s+|des\s+|d\s*')?", "", name, flags=re.IGNORECASE).strip()
                    elif not mun:
                        mun = name
                elif lvl == 6 and not imada:
                    imada = name
            return {
                "country": "TN",
                "gov": gov,
                "mun": mun,
                "deleg": deleg,
                "city": city,
                "imada": imada,
                "postcode": postcode,
            }
        except Exception:
            time.sleep(0.4 * (attempt + 1))
    return {}


def forward_geocode_arcgis(query: str) -> tuple[float | None, float | None]:
    """Forward geocode an address in Tunisia via ArcGIS public geocoder."""
    params = urllib.parse.urlencode(
        {"SingleLine": f"{query}, Tunisia", "countryCode": "TUN", "maxLocations": 1, "f": "pjson"}
    )
    url = f"https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates?{params}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "3ersna-tunisia-cleaner/1.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        cands = data.get("candidates") or []
        if cands and cands[0].get("score", 0) >= 70:
            loc = cands[0]["location"]
            return float(loc["y"]), float(loc["x"])
    except Exception:
        pass
    return None, None


def fill_admin_from_geo(row: dict, geo: dict, ref: dict) -> None:
    """Fill missing ADMIN_COLS on `row` using reverse-geocoded `geo` + Tunisia reference tables."""
    # Start with what's already in row or geo
    gov_raw = row["Governorate"].strip() or geo.get("gov", "")
    mun_raw = row["Municipality"].strip() or geo.get("mun", "")
    del_raw = row["Delegation"].strip() or geo.get("deleg", "")
    city_raw = row["City"].strip() or geo.get("city", "")
    imada_raw = row["Imada"].strip() or geo.get("imada", "")
    post_raw = row["Post locality"].strip()
    pc = geo.get("postcode", "") or ref["postcode_by_short_link"].get(row["short_link"].strip(), "")
    if not pc:
        m = POSTAL_RE.search(row["address"] or "")
        if m:
            pc = m.group(1)

    ng = norm(gov_raw)
    nd = norm(del_raw)
    nm = norm(mun_raw)
    nc = norm(city_raw)
    ni = norm(imada_raw)

    # Canonicalize Governorate first
    if ng in ref["canon_gov"]:
        gov_raw = ref["canon_gov"][ng]
        ng = norm(gov_raw)

    # Try exact lookup from most specific to least specific
    best = None
    if ng and nd and ni and (ng, nd, ni) in ref["by_gov_del_imada"]:
        best = ref["by_gov_del_imada"][(ng, nd, ni)].most_common(1)[0][0]
    elif pc and pc in ref["by_postcode"]:
        cands = ref["by_postcode"][pc].most_common(5)
        # Prefer candidate matching governorate if known
        if ng:
            matched = [t for t, _ in cands if norm(t[0]) == ng]
            best = matched[0] if matched else cands[0][0]
        else:
            best = cands[0][0]
    elif ng and nd and (ng, nd) in ref["by_gov_del"]:
        best = ref["by_gov_del"][(ng, nd)].most_common(1)[0][0]
    elif ng and nm and (ng, nm) in ref["by_gov_mun"]:
        best = ref["by_gov_mun"][(ng, nm)].most_common(1)[0][0]
    elif ng and nc and (ng, nc) in ref["by_gov_city"]:
        best = ref["by_gov_city"][(ng, nc)].most_common(1)[0][0]
    elif nc and nc in ref["by_city"]:
        best = ref["by_city"][nc].most_common(1)[0][0]
    elif ni and ni in ref["by_imada_only"]:
        best = ref["by_imada_only"][ni].most_common(1)[0][0]
    elif ng and ng in ref["by_gov_only"]:
        best = ref["by_gov_only"][ng].most_common(1)[0][0]

    # Fill ONLY missing columns (never overwrite already-populated values!)
    # Prefer direct geo values for Gov/Mun/Del/City/Imada when canonicalized, and use `best` for anything still missing
    vals = {
        "Governorate": gov_raw or (best[0] if best else ""),
        "Municipality": (ref["canon_mun"].get((ng, nm), mun_raw) if nm else "") or (best[1] if best else ""),
        "Delegation": (ref["canon_del"].get((ng, nd), del_raw) if nd else "") or (best[2] if best else ""),
        "City": city_raw or (best[3] if best else ""),
        "Imada": (ref["canon_imada"].get((ng, ni), imada_raw) if ni else "") or (best[4] if best else ""),
        "Post locality": post_raw or (best[5] if best else ""),
    }

    # Final canonical pass on Gov/Del/Mun if best has exact same normalized value
    if best:
        if norm(vals["Governorate"]) == norm(best[0]):
            vals["Governorate"] = best[0]
        if norm(vals["Municipality"]) == norm(best[1]):
            vals["Municipality"] = best[1]
        if norm(vals["Delegation"]) == norm(best[2]):
            vals["Delegation"] = best[2]

    for col in ADMIN_COLS:
        if not row[col].strip() and vals[col]:
            row[col] = vals[col]


def translate_single(text: str, tl: str) -> str:
    url = (
        f"https://translate.googleapis.com/translate_a/single"
        f"?client=gtx&sl=auto&tl={tl}&dt=t&q={urllib.parse.quote(text)}"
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


def translate_batch(texts: list[str], tl: str) -> list[str]:
    """Translate a batch of texts separated by newlines; fallback to single if line count mismatches."""
    clean_texts = [re.sub(r"[\r\n]+", " ", t).strip() for t in texts]
    joined = "\n".join(clean_texts)
    url = (
        f"https://translate.googleapis.com/translate_a/single"
        f"?client=gtx&sl=auto&tl={tl}&dt=t&q={urllib.parse.quote(joined)}"
    )
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            out = "".join(seg[0] for seg in data[0] if seg[0])
            lines = [ln.strip() for ln in out.split("\n")]
            if len(lines) == len(clean_texts):
                return lines
            break
        except Exception:
            time.sleep(0.5 * (attempt + 1))
    # Fallback: translate individually
    return [translate_single(t, tl) for t in clean_texts]


def build_maps_fallback_link(row: dict) -> str:
    """Create a direct Google Maps link from Plus Code or title + address when short_link is empty."""
    addr = row["address"].strip()
    title = (row["title_fr"].strip() or row["title_ar"].strip())
    gov = row["Governorate"].strip()
    city = row["City"].strip()

    pm = PLUS_CODE_RE.search(addr)
    if pm:
        loc_hint = city or gov or "Tunisia"
        q = f"{pm.group(1)} {loc_hint}, Tunisia"
    else:
        parts = [p for p in [title, addr, gov] if p]
        # Avoid repeating title if already inside addr
        if title and addr and title.lower() in addr.lower():
            parts = [p for p in [addr, gov] if p]
        q = ", ".join(parts)
        if "tunisi" not in q.lower():
            q = f"{q}, Tunisia" if q else "Tunisia"
    return f"https://maps.google.com/?q={urllib.parse.quote_plus(q)}"


def main() -> None:
    t0 = time.time()
    print("1/4 Building Tunisia reference lookup tables...")
    ref = build_reference_lookups()

    with open(INPUT_FILE, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    # Identify rows missing any admin column
    need_admin_indices = [i for i, r in enumerate(rows) if any(not r[c].strip() for c in ADMIN_COLS)]
    print(f"2/4 Resolving & geocoding {len(need_admin_indices)} rows with missing admin fields...")

    # First, fast local fill for rows ONLY missing Municipality (already have Gov + Del + Imada)
    still_need_geo = []
    local_only_filled = 0
    for idx in need_admin_indices:
        r = rows[idx]
        if r["Governorate"].strip() and r["Delegation"].strip() and r["Imada"].strip() and r["Post locality"].strip():
            fill_admin_from_geo(r, {}, ref)
            if all(r[c].strip() for c in ADMIN_COLS):
                local_only_filled += 1
                continue
        still_need_geo.append(idx)
    print(f"    Filled {local_only_filled} rows locally; resolving/geocoding {len(still_need_geo)} remaining rows...")

    # Resolve short_link -> (lat, lon) in parallel, or forward geocode if no short_link
    coords_map: dict[int, tuple[float | None, float | None, str]] = {}

    def _resolve_one(idx: int):
        r = rows[idx]
        sl = r["short_link"].strip()
        if sl and "goo.gl" in sl:
            return idx, resolve_maps_link(sl)
        # No short_link: try forward geocode from address/city
        q = r["address"].strip() or r["City"].strip() or r["title_fr"].strip() or r["title_ar"].strip()
        if q:
            lat, lon = forward_geocode_arcgis(q)
            return idx, (lat, lon, "")
        return idx, (None, None, "")

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        for idx, res in ex.map(_resolve_one, still_need_geo):
            coords_map[idx] = res

    resolved_coords = [idx for idx, (lat, lon, _) in coords_map.items() if lat is not None and lon is not None]
    print(f"    Resolved coordinates for {len(resolved_coords)}/{len(still_need_geo)} rows ({time.time() - t0:.1f}s)")

    # Reverse geocode all resolved coords in parallel via BigDataCloud
    geo_map: dict[int, dict] = {}

    def _rev_one(idx: int):
        lat, lon, _ = coords_map[idx]
        return idx, reverse_geocode_bdc(lat, lon)

    with concurrent.futures.ThreadPoolExecutor(max_workers=15) as ex:
        for idx, g in ex.map(_rev_one, resolved_coords):
            geo_map[idx] = g

    # Apply geo + reference lookup to all still_need_geo rows
    for idx in still_need_geo:
        r = rows[idx]
        g = geo_map.get(idx, {})
        fill_admin_from_geo(r, g, ref)
        # If still missing Governorate (e.g. failed geocode), try matching city/address tokens
        if not r["Governorate"].strip():
            # Check if address ends with a known city or governorate
            addr_parts = [p.strip() for p in re.split(r"[,،\-]", r["address"] or "") if p.strip()]
            for part in reversed(addr_parts):
                np = norm(part)
                if np in ref["canon_gov"]:
                    fill_admin_from_geo(r, {"gov": ref["canon_gov"][np]}, ref)
                    break
                if np in ref["by_city"]:
                    fill_admin_from_geo(r, {"city": part}, ref)
                    break
                if np in ref["by_imada_only"]:
                    fill_admin_from_geo(r, {"imada": part}, ref)
                    break

    print(f"    Finished admin enrichment ({time.time() - t0:.1f}s)")

    # 3/4 Translate missing title_ar and title_fr in parallel batches
    need_ar_map: dict[str, list[int]] = defaultdict(list)
    need_fr_map: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        if not r["title_ar"].strip() and r["title_fr"].strip():
            need_ar_map[r["title_fr"].strip()].append(i)
        elif not r["title_fr"].strip() and r["title_ar"].strip():
            need_fr_map[r["title_ar"].strip()].append(i)

    print(f"3/4 Translating {len(need_ar_map)} unique FR->AR titles and {len(need_fr_map)} unique AR->FR titles...")

    def _run_translations(unique_map: dict[str, list[int]], tl: str, target_col: str):
        keys = list(unique_map.keys())
        batch_size = 20
        batches = [keys[i : i + batch_size] for i in range(0, len(keys), batch_size)]

        def _do_batch(b):
            return b, translate_batch(b, tl)

        done = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            for b, translated in ex.map(_do_batch, batches):
                for src, dst in zip(b, translated):
                    if dst:
                        for row_idx in unique_map[src]:
                            rows[row_idx][target_col] = dst
                done += len(b)
        print(f"    Translated {done} -> {target_col} ({time.time() - t0:.1f}s)")

    if need_ar_map:
        _run_translations(need_ar_map, "ar", "title_ar")
    if need_fr_map:
        _run_translations(need_fr_map, "fr", "title_fr")

    # 4/4 Fill empty short_link with clickable Google Maps URL
    filled_links = 0
    for r in rows:
        if not r["short_link"].strip():
            r["short_link"] = build_maps_fallback_link(r)
            filled_links += 1
    print(f"4/4 Filled {filled_links} empty short_link values with direct Google Maps links.")

    out_path = OUTPUT_FILE
    try:
        with open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
    except PermissionError:
        out_path = FALLBACK_OUTPUT
        with open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    print(f"\nSaved enriched CSV to: {out_path} (total time: {time.time() - t0:.1f}s)")
    print("Remaining empty counts:")
    for c in ["short_link", "title_fr", "title_ar"] + ADMIN_COLS:
        emp = sum(1 for r in rows if not r[c].strip())
        print(f"  empty {c:15s}: {emp}")


if __name__ == "__main__":
    main()
