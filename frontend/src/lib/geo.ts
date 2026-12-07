import { useEffect, useState } from "react";
import type { Feature, FeatureCollection, Geometry } from "geojson";
import type { Breadcrumb, MapLevel } from "@/types";

/** Boundary features carry exactly one property: the region's name, spelled
 * exactly as the backend's geography import spells it — names are the join
 * key, because DB ids are minted per deployment. Built by
 * scripts/build_geo.py into public/geo/. */
export type RegionFeature = Feature<Geometry, { name: string }>;

/** Same as scripts/build_geo.py's slug(). */
export function geoSlug(name: string) {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

export const BOUNDARY_ATTRIBUTION =
  "Boundaries: geoBoundaries (RCMRD; IEBC/OCHA ROSEA, CC BY 3.0 IGO; B. A. Omare & G. Omare, CC BY 4.0)";

/** Names of the regions above the one being drawn, from the race's own
 * scope plus the drill-down breadcrumbs. */
export interface GeoAncestors {
  county?: string | null;
  constituency?: string | null;
  ward?: string | null;
}

export function ancestorsFrom(
  crumbs: Breadcrumb[],
  scope: { level: string; name: string } | null | undefined,
): GeoAncestors {
  const out: GeoAncestors = {};
  if (scope && (scope.level === "county" || scope.level === "constituency" || scope.level === "ward")) {
    out[scope.level] = scope.name;
  }
  for (const c of crumbs) {
    if (c.level !== "station") out[c.level] = c.name;
  }
  return out;
}

/** Which boundary file draws `level`, and (for station level, which has no
 * polygons of its own) which single ward to outline instead. */
function fileFor(level: MapLevel, a: GeoAncestors): { path: string; only?: string } | null {
  const base = `${import.meta.env.BASE_URL}geo`;
  switch (level) {
    case "county":
      return { path: `${base}/counties.json` };
    case "constituency":
      return a.county ? { path: `${base}/county/${geoSlug(a.county)}.json` } : null;
    case "ward":
      return a.constituency ? { path: `${base}/constituency/${geoSlug(a.constituency)}.json` } : null;
    case "station":
      return a.constituency && a.ward
        ? { path: `${base}/constituency/${geoSlug(a.constituency)}.json`, only: a.ward }
        : null;
  }
}

const cache = new Map<string, Promise<RegionFeature[]>>();

function load(path: string): Promise<RegionFeature[]> {
  let p = cache.get(path);
  if (!p) {
    p = fetch(path)
      .then((r) => (r.ok ? r.json() : { features: [] }))
      .then((fc: FeatureCollection<Geometry, { name: string }>) => fc.features ?? [])
      // A missing file comes back as the SPA's index.html from nginx's
      // fallback, which fails to parse — treat it as "no boundaries".
      .catch(() => []);
    cache.set(path, p);
  }
  return p;
}

/** Boundary features for one drill-down view. `null` while loading; an
 * empty array when no boundaries exist for it (the list beside the map
 * still works). */
export function useRegionFeatures(level: MapLevel | null, ancestors: GeoAncestors) {
  const target = level ? fileFor(level, ancestors) : null;
  const key = target ? `${target.path}#${target.only ?? ""}` : null;
  const [state, setState] = useState<{ key: string | null; features: RegionFeature[] | null }>({ key: null, features: null });

  useEffect(() => {
    if (!target || !key) return;
    let cancelled = false;
    load(target.path).then((features) => {
      if (cancelled) return;
      setState({ key, features: target.only ? features.filter((f) => f.properties.name === target.only) : features });
    });
    return () => {
      cancelled = true;
    };
    // `key` captures everything `target` depends on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  if (!key) return [] as RegionFeature[];
  return state.key === key ? state.features : null;
}
