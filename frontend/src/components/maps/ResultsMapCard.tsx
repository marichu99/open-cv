import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, ChevronUp } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { DrilldownMap, KeySwatch, MapBreadcrumbs, type RegionFill } from "@/components/maps/DrilldownMap";
import { useResultsMap } from "@/lib/hooks";
import { ancestorsFrom, BOUNDARY_ATTRIBUTION, useRegionFeatures } from "@/lib/geo";
import { cn, formatNumber, formatPct } from "@/lib/utils";
import { CHILD, PLURAL, TOP_LEVEL } from "@/lib/map-levels";
import type { Breadcrumb, MapLevel, PositionWithData, ResultsRegion, TallySummary } from "@/types";

/** Same palette, same order, as the Totals bars and the time-series chart:
 * a candidate is the same colour everywhere on the page. */
const COLORS = ["var(--color-cand-1)", "var(--color-cand-2)", "var(--color-cand-3)", "var(--color-cand-4)"];
const OTHER = "var(--color-muted-foreground)";
/** Leader colour at reduced strength while some stations are still out. */
const PARTIAL_OPACITY = 0.72;


const LIST_PREVIEW = 6;

function pct(n: number, of: number) {
  return of > 0 ? (n / of) * 100 : 0;
}

/** The "Stations reported" card, grown into a drill-down results map:
 * progress across the race on top; the map (each region filled with its
 * front-runner's colour, hatched where nothing has reported yet) with its
 * key underneath on the left; the regions as a ranked, clickable list on
 * the right. Clicking a region on either side drills into it. Render it
 * with a `key` of the race + scope: a different race is a different map,
 * starting back at the top. */
export function ResultsMapCard({
  position,
  scopeId,
  summary,
}: {
  position: PositionWithData;
  scopeId: string | null;
  summary: TallySummary;
}) {
  const top = TOP_LEVEL[position.level];
  const [crumbs, setCrumbs] = useState<Breadcrumb[]>([]);
  const [expanded, setExpanded] = useState(false);

  const level: MapLevel = crumbs.length ? (CHILD[crumbs[crumbs.length - 1].level] ?? "station") : top;
  const parentId = crumbs.length ? crumbs[crumbs.length - 1].id : null;
  const data = useResultsMap(position.id, scopeId, position.level !== "national", level, parentId);

  const scope = position.scopes.find((s) => s.id === scopeId);
  const features = useRegionFeatures(
    level,
    ancestorsFrom(crumbs, scope ? { level: position.level, name: scope.name } : null),
  );

  // Candidate colour by overall standing in the race (summary is sorted).
  const colorOf = useMemo(() => {
    const m = new Map<string, string>();
    summary.candidates.forEach((c, i) => m.set(c.candidate_id, i < COLORS.length ? COLORS[i] : OTHER));
    return (id: string) => m.get(id) ?? OTHER;
  }, [summary.candidates]);
  const nameOf = useMemo(() => {
    const m = new Map((data?.candidates ?? []).map((c) => [c.candidate_id, c]));
    summary.candidates.forEach((c) => m.set(c.candidate_id, { candidate_id: c.candidate_id, full_name: c.full_name, party: c.party }));
    return (id: string) => m.get(id);
  }, [data?.candidates, summary.candidates]);

  const regions = useMemo(() => data?.regions ?? [], [data]);
  const byName = useMemo(() => new Map(regions.map((r) => [r.name, r])), [regions]);

  // At station level the map outlines the ward itself (stations have no
  // polygons); its fill/hover is the ward's total across those stations.
  const wardTotal: ResultsRegion | null = useMemo(() => {
    if (level !== "station" || !crumbs.length) return null;
    const votes: Record<string, number> = {};
    for (const r of regions) for (const [cid, n] of Object.entries(r.votes)) votes[cid] = (votes[cid] ?? 0) + n;
    const leader = Object.entries(votes).sort((a, b) => b[1] - a[1])[0];
    return {
      id: crumbs[crumbs.length - 1].id,
      name: crumbs[crumbs.length - 1].name,
      stations_total: regions.reduce((s, r) => s + r.stations_total, 0),
      stations_reported: regions.reduce((s, r) => s + r.stations_reported, 0),
      votes,
      total_votes: Object.values(votes).reduce((a, b) => a + b, 0),
      leader_id: leader && leader[1] > 0 ? leader[0] : null,
    };
  }, [level, crumbs, regions]);

  const regionFor = (name: string) => (wardTotal && name === wardTotal.name ? wardTotal : byName.get(name));

  function fill(name: string): RegionFill {
    const r = regionFor(name);
    if (!r || !r.leader_id) return "nodata";
    return { color: colorOf(r.leader_id), opacity: r.stations_reported >= r.stations_total ? 1 : PARTIAL_OPACITY };
  }

  function drill(r: ResultsRegion) {
    if (level === "station") return;
    setCrumbs((c) => [...c, { level, id: r.id, name: r.name }]);
    setExpanded(false);
  }

  function tooltip(name: string) {
    const r = regionFor(name);
    if (!r) return <div className="font-medium">{name}</div>;
    const ranked = Object.entries(r.votes).sort((a, b) => b[1] - a[1]);
    return (
      <div className="flex flex-col gap-2">
        <div>
          <div className="font-medium text-foreground">{r.name}</div>
          <div className="text-muted-foreground">
            {formatNumber(r.stations_reported)} of {formatNumber(r.stations_total)} stations reported (
            {formatPct(pct(r.stations_reported, r.stations_total))})
          </div>
        </div>
        {ranked.length === 0 ? (
          <div className="text-muted-foreground">No results yet</div>
        ) : (
          <div className="flex flex-col gap-1">
            {ranked.slice(0, 3).map(([cid, votes]) => (
              <div key={cid} className="flex items-center gap-2">
                <span className="size-2 shrink-0 rounded-full" style={{ background: colorOf(cid) }} />
                <span className="flex-1 truncate">{nameOf(cid)?.full_name ?? "Unknown"}</span>
                <span className="font-mono tabular-nums">{formatNumber(votes)}</span>
                <span className="w-12 text-right font-mono tabular-nums text-muted-foreground">
                  {formatPct(pct(votes, r.total_votes))}
                </span>
              </div>
            ))}
            {ranked.length > 3 && <div className="text-muted-foreground">+{ranked.length - 3} more</div>}
            <div className="border-t border-border pt-1 text-muted-foreground">{formatNumber(r.total_votes)} votes counted</div>
          </div>
        )}
        {level !== "station" && byName.has(name) && (
          <div className="text-primary">Click to see {PLURAL[CHILD[level]!].toLowerCase()}</div>
        )}
      </div>
    );
  }

  const listed = [...regions].sort((a, b) => b.total_votes - a.total_votes || a.name.localeCompare(b.name));
  const shown = expanded ? listed : listed.slice(0, LIST_PREVIEW);
  const reportingRegions = regions.filter((r) => r.stations_reported > 0).length;
  const progressPct = pct(summary.stations_reported, summary.stations_total);
  const leadersInKey = summary.candidates.slice(0, COLORS.length).filter((c) => c.votes > 0);

  return (
    <Card>
      <CardContent className="flex flex-col gap-5 pt-5">
        <div>
          <div className="mb-2 flex items-center justify-between text-sm">
            <span className="text-muted-foreground">Stations reported</span>
            <span className="font-mono tabular-nums">
              {formatNumber(summary.stations_reported)} / {formatNumber(summary.stations_total)} ({formatPct(progressPct)})
            </span>
          </div>
          <Progress value={progressPct} />
        </div>

        <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          <div className="flex min-w-0 flex-col gap-3">
            <MapBreadcrumbs
              rootLabel={scope ? scope.name : `All ${PLURAL[top].toLowerCase()}`}
              crumbs={crumbs}
              onNavigate={(depth) => setCrumbs((c) => c.slice(0, depth))}
            />
            <DrilldownMap
              features={features}
              fill={fill}
              tooltip={tooltip}
              ariaLabel={`Results map — ${PLURAL[level].toLowerCase()}`}
              canSelect={(name) => level !== "station" && byName.has(name)}
              onSelect={(name) => {
                const r = byName.get(name);
                if (r) drill(r);
              }}
            />
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                {leadersInKey.map((c, i) => (
                  <KeySwatch key={c.candidate_id} color={COLORS[i]} label={c.full_name} />
                ))}
                {summary.candidates.length > COLORS.length && <KeySwatch color={OTHER} label="Others" />}
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                <KeySwatch color="var(--color-cand-1)" opacity={PARTIAL_OPACITY} label="Leading, partly reported" />
                <KeySwatch hatched label="No results yet" />
              </div>
            </div>
            <p className="text-[11px] leading-tight text-muted-foreground/80">{BOUNDARY_ATTRIBUTION}</p>
          </div>

          <div className="flex min-w-0 flex-col gap-3 lg:border-l lg:border-border lg:pl-6">
            <div>
              <h3 className="font-medium">{PLURAL[level]}</h3>
              <p className="text-xs text-muted-foreground">
                {data ? `${reportingRegions} of ${regions.length} with results` : "Loading…"} · front-runner and vote share
              </p>
            </div>
            <div className="flex flex-col divide-y divide-border">
              {shown.map((r) => {
                const leader = r.leader_id ? nameOf(r.leader_id) : null;
                const share = r.leader_id ? pct(r.votes[r.leader_id] ?? 0, r.total_votes) : 0;
                const drillable = level !== "station";
                const Row = drillable ? "button" : "div";
                return (
                  <Row
                    key={r.id}
                    type={drillable ? "button" : undefined}
                    onClick={drillable ? () => drill(r) : undefined}
                    className={cn(
                      "flex items-center gap-3 py-2.5 text-left",
                      drillable && "rounded-sm hover:bg-muted/60 focus-visible:bg-muted/60 focus-visible:outline-none",
                    )}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm font-medium">{r.name}</div>
                      <div className="truncate text-xs text-muted-foreground">
                        {leader ? `${leader.full_name}${leader.party ? ` · ${leader.party}` : ""}` : "No results yet"}
                      </div>
                    </div>
                    <div
                      className={cn(
                        "w-24 shrink-0 rounded px-2 py-1 text-right",
                        !r.leader_id && "bg-muted text-muted-foreground",
                      )}
                      // Card colour on candidate colour: white on the dark
                      // light-theme palette, near-black on the pale dark-theme one.
                      style={r.leader_id ? { background: colorOf(r.leader_id), color: "var(--color-card)" } : undefined}
                    >
                      <div className="font-mono text-sm font-semibold tabular-nums">{r.leader_id ? formatPct(share) : "—"}</div>
                      <div className="text-[10px] leading-tight opacity-90">
                        {formatPct(pct(r.stations_reported, r.stations_total))} reporting
                      </div>
                    </div>
                    {drillable && <ChevronRight className="size-4 shrink-0 text-muted-foreground" />}
                  </Row>
                );
              })}
              {data && regions.length === 0 && <p className="py-6 text-center text-sm text-muted-foreground">No stations here.</p>}
            </div>
            {listed.length > LIST_PREVIEW && (
              <button
                type="button"
                onClick={() => setExpanded((v) => !v)}
                className="flex items-center justify-center gap-1 rounded-full bg-muted py-2 text-sm font-medium hover:bg-muted/70"
              >
                {expanded ? "Show less" : `Show all ${listed.length}`}
                {expanded ? <ChevronUp className="size-4" /> : <ChevronDown className="size-4" />}
              </button>
            )}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
