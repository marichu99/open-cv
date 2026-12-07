"""Builds the drill-down map boundaries in public/geo/ from geoBoundaries'
Kenya ADM1/ADM2/ADM3 layers (47 counties, 290 constituencies, 1,452 wards),
keyed to the exact county/constituency/ward *names* the backend imports
from backend/seed_data/kenya_geography.json.

Names are the join key between the two because the DB's ids are UUIDs
minted at import time — they differ on every deployment, names don't.

geoBoundaries' ADM2/ADM3 features carry no parent attribute, so each one is
placed under its parent by testing a guaranteed-interior point against the
parent layer's polygons, then name-matched only among that parent's own
children in the seed data. That matters for wards: plenty of ward names
("Township", "Central", "Kaloleni", ...) recur across constituencies.

Stdlib only — run once whenever the boundaries or the seed geography change:

    python3 scripts/build_geo.py <dir containing adm1/2/3 .geojson>

Sources (attribution is also rendered under the map):
  ADM1  geoBoundaries KEN ADM1 — RCMRD GeoPortal / Africa GeoPortal, public domain
  ADM2  geoBoundaries KEN ADM2 — IEBC / OCHA ROSEA, CC BY 3.0 IGO
  ADM3  geoBoundaries KEN ADM3 — Benedict Aboki Omare & George Omare, CC BY 4.0
"""

import difflib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = os.path.join(HERE, "..", "..", "backend", "seed_data", "kenya_geography.json")
OUT = os.path.join(HERE, "..", "public", "geo")

#: geoBoundaries spelling -> seed spelling, for the handful a normaliser
#: and fuzzy match can't settle on their own.
COUNTY_ALIASES = {"tharaka": "tharakanithi", "nairobi": "nairobicity"}


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def polygons(geometry):
    if geometry["type"] == "Polygon":
        return [geometry["coordinates"]]
    return geometry["coordinates"]


def ring_area(ring):
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:])) / 2


def point_in_ring(x, y, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def point_in_geometry(x, y, geometry):
    for poly in polygons(geometry):
        if point_in_ring(x, y, poly[0]) and not any(point_in_ring(x, y, hole) for hole in poly[1:]):
            return True
    return False


def interior_point(geometry):
    """A point guaranteed to fall inside the feature's largest polygon: the
    midpoint of the widest interior span of a horizontal scanline through
    its bounding-box middle. (A plain centroid can land outside a concave
    shape — a crescent-shaped ward would then get assigned to its
    neighbour.)"""
    poly = max(polygons(geometry), key=lambda p: abs(ring_area(p[0])))
    ys = [pt[1] for pt in poly[0]]
    y = (min(ys) + max(ys)) / 2
    xs = []
    for ring in poly:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            if (y1 > y) != (y2 > y):
                xs.append((x2 - x1) * (y - y1) / (y2 - y1) + x1)
    xs.sort()
    spans = [(xs[i], xs[i + 1]) for i in range(0, len(xs) - 1, 2)]
    a, b = max(spans, key=lambda s: s[1] - s[0])
    return (a + b) / 2, y


def rewind(geometry):
    """d3-geo winding: exterior rings clockwise, holes counter-clockwise.
    geoBoundaries ships the RFC 7946 (opposite) order, which d3's spherical
    maths reads as "the whole globe minus this county" and fills the map."""
    def fix(poly):
        out = []
        for i, ring in enumerate(poly):
            clockwise = ring_area(ring) < 0  # shoelace in lon/lat: negative = clockwise
            want_clockwise = i == 0
            out.append(ring if clockwise == want_clockwise else ring[::-1])
        return out

    if geometry["type"] == "Polygon":
        return {"type": "Polygon", "coordinates": fix(geometry["coordinates"])}
    return {"type": "MultiPolygon", "coordinates": [fix(p) for p in geometry["coordinates"]]}


def round_geometry(geometry, places):
    def r(coords):
        if isinstance(coords[0], (int, float)):
            return [round(coords[0], places), round(coords[1], places)]
        out = [r(c) for c in coords]
        # Rounding can collapse consecutive vertices onto each other — drop
        # the repeats, they're pure bytes.
        if out and isinstance(out[0][0], (int, float)):
            out = [p for i, p in enumerate(out) if i == 0 or p != out[i - 1]]
        return out

    return {"type": geometry["type"], "coordinates": r(geometry["coordinates"])}


def match(name: str, candidates: dict[str, str], aliases=None) -> str | None:
    """Seed name for a boundary feature's name, among `candidates`
    (normalised -> seed name), or None."""
    key = norm(name)
    key = (aliases or {}).get(key, key)
    if key in candidates:
        return candidates[key]
    # "Kiomo/Kyethani" in one source, "Kiomo Kyethani" or "Kiomo-Kyethani"
    # in the other is already handled by norm(); what's left is genuine
    # spelling drift ("Kapckok" vs "Kapchok").
    close = difflib.get_close_matches(key, list(candidates), n=1, cutoff=0.75)
    return candidates[close[0]] if close else None


def by_ward_name_for(seed, constituency: str) -> list[tuple[str, str]]:
    return [
        (k["name"], w["name"])
        for c in seed for k in c["constituencies"] if k["name"] == constituency
        for w in k["wards"]
    ]


def feature(name, geometry, places):
    return {"type": "Feature", "properties": {"name": name}, "geometry": rewind(round_geometry(geometry, places))}


def write(path, features):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump({"type": "FeatureCollection", "features": features}, fh, separators=(",", ":"))


def main(src: str):
    seed = json.load(open(SEED))
    adm = {level: json.load(open(os.path.join(src, f"adm{level}.geojson")))["features"] for level in (1, 2, 3)}

    # --- counties -------------------------------------------------------
    seed_counties = {norm(c["name"]): c for c in seed}
    county_of = {}  # seed county name -> ADM1 geometry
    for f in adm[1]:
        c = match(f["properties"]["shapeName"], {k: v["name"] for k, v in seed_counties.items()}, COUNTY_ALIASES)
        if not c:
            sys.exit(f"unmatched county: {f['properties']['shapeName']}")
        county_of[c] = f["geometry"]

    # --- wards, pass 1: every seed ward each boundary ward could be -------
    # Ward names are NOT unique nationally ("Township", "Central", ...), so
    # a name alone yields a list of candidate (constituency, ward) pairs.
    by_ward_name: dict[str, list[tuple[str, str]]] = {}
    for c in seed:
        for k in c["constituencies"]:
            for w in k["wards"]:
                by_ward_name.setdefault(norm(w["name"]), []).append((k["name"], w["name"]))

    wards = []
    for f in adm[3]:
        raw = re.sub(r"\s*\(.*?\)", "", f["properties"]["shapeName"])  # "Township (Kiambu)"
        options = by_ward_name.get(norm(raw), [])
        if not options:
            close = difflib.get_close_matches(norm(raw), list(by_ward_name), n=1, cutoff=0.8)
            options = by_ward_name[close[0]] if close else []
        wards.append({"feature": f, "raw": raw, "point": interior_point(f["geometry"]), "options": options})

    # --- constituencies -------------------------------------------------
    # Identified by the wards inside them, not by their own label: the ADM2
    # layer still uses some pre-2013 names (Dujis, Gachoka, Nithi, ...) and
    # has a few outright swapped labels (its "Laikipia East" shape holds
    # Rumuruti, Marmanet and Igwamiti — Laikipia West's wards). Each ward
    # inside a shape votes for the seed constituencies it could belong to;
    # the label is only the fallback for a shape no ward votes for.
    unmatched = []
    seed_consts = {norm(k["name"]): (c["name"], k["name"]) for c in seed for k in c["constituencies"]}
    proposals = []
    for f in adm[2]:
        votes: dict[str, float] = {}
        for w in wards:
            if w["options"] and point_in_geometry(*w["point"], f["geometry"]):
                for const, _ in w["options"]:
                    votes[const] = votes.get(const, 0) + 1 / len(w["options"])
        label = seed_consts.get(norm(f["properties"]["shapeName"]))
        if label and label[1] in votes:
            # Tie-breaker only: Bondo and Awendo both have North/South/West/
            # Central Sakwa wards, so those four votes split evenly.
            votes[label[1]] += 0.5
        if votes:
            best = max(votes, key=votes.get)
            proposals.append((votes[best], best, f))
        else:
            proposals.append((0, label[1] if label else None, f))

    const_county = {k["name"]: c["name"] for c in seed for k in c["constituencies"]}
    const_geom = {}  # seed constituency name -> geometry
    for score, name, f in sorted(proposals, key=lambda p: -p[0]):
        if not name or name in const_geom:
            unmatched.append(("constituency", f["properties"]["shapeName"], "no match" if not name else f"lost {name} to a better-supported shape"))
            continue
        const_geom[name] = f["geometry"]

    # --- wards, pass 2: pick the candidate inside its own constituency ----
    ward_geom: dict[str, dict[str, dict]] = {}
    for w in wards:
        x, y = w["point"]
        home = next((k for k, g in const_geom.items() if point_in_geometry(x, y, g)), None)
        options = [o for o in w["options"] if o[0] == home]
        if not options and home:
            # Spelling drift the national lookup missed ("Kapckok" vs
            # "Kapchok") — retry fuzzily among just this constituency's wards.
            local = {norm(o[1]): o for o in by_ward_name_for(seed, home)}
            close = difflib.get_close_matches(norm(w["raw"]), list(local), n=1, cutoff=0.7)
            options = [local[close[0]]] if close else []
        if not options and len(w["options"]) == 1:
            # Its interior point fell just across a constituency line, but
            # the name exists exactly once in the country — it's that ward.
            options = w["options"]
        options = [o for o in options if o[0] in const_geom and o[1] not in ward_geom.get(o[0], {})]
        if not options:
            unmatched.append(("ward", w["feature"]["properties"]["shapeName"], home or "outside every constituency"))
            continue
        const, name = options[0]
        ward_geom.setdefault(const, {})[name] = w["feature"]["geometry"]

    # --- write ------------------------------------------------------------
    write(os.path.join(OUT, "counties.json"), [feature(n, g, 3) for n, g in sorted(county_of.items())])
    for county in county_of:
        write(
            os.path.join(OUT, "county", f"{slug(county)}.json"),
            [feature(n, g, 4) for n, g in sorted(const_geom.items()) if const_county[n] == county],
        )
    for const, wards in ward_geom.items():
        write(os.path.join(OUT, "constituency", f"{slug(const)}.json"), [feature(n, g, 4) for n, g in sorted(wards.items())])

    total_wards = sum(len(k["wards"]) for c in seed for k in c["constituencies"])
    print(f"counties       {len(county_of)}/{len(seed)}")
    print(f"constituencies {len(const_geom)}/{sum(len(c['constituencies']) for c in seed)}")
    print(f"wards          {sum(len(w) for w in ward_geom.values())}/{total_wards}")
    for kind, name, parent in unmatched:
        print(f"  unmatched {kind}: {name} ({parent})")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
