import { useMemo, useState } from "react";
import { AlertTriangle, ChevronRight, Phone } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DrilldownMap, KeySwatch, MapBreadcrumbs, type RegionFill } from "@/components/maps/DrilldownMap";
import { CHILD, PLURAL, STATE_META, STATE_ORDER } from "@/lib/map-levels";
import { useCoverage } from "@/lib/hooks";
import { ancestorsFrom, BOUNDARY_ATTRIBUTION, useRegionFeatures } from "@/lib/geo";
import { cn, formatNumber, formatPct, positionLabel, timeAgo } from "@/lib/utils";
import type { Breadcrumb, CoverageRegion, MapLevel, StationState } from "@/types";

type Mode = "coverage" | "staffing" | "checkins";

const MODES: { value: Mode; label: string; describe: string }[] = [
  { value: "coverage", label: "Forms in", describe: "share of expected forms (every stream of every station) counted" },
  { value: "staffing", label: "Staffing", describe: "share of stations with at least one of your agents assigned" },
  { value: "checkins", label: "Check-ins", describe: "share of assigned agents who have checked in at their station" },
];

/** Five-step sequential scale, primary at full strength = 100%. */
const BINS = [
  { min: 100, label: "100%", mix: 100 },
  { min: 75, label: "75–99%", mix: 72 },
  { min: 50, label: "50–74%", mix: 50 },
  { min: 25, label: "25–49%", mix: 30 },
  { min: 0, label: "0–24%", mix: 14 },
];
function binColor(mix: number) {
  return `color-mix(in srgb, var(--color-primary) ${mix}%, var(--color-card))`;
}
function colorFor(value: number) {
  const bin = BINS.find((b) => value >= b.min) ?? BINS[BINS.length - 1];
  return binColor(bin.mix);
}

function pct(n: number, of: number) {
  return of > 0 ? (n / of) * 100 : 0;
}

function metric(r: CoverageRegion, mode: Mode): number | null {
  if (r.stations_total === 0) return null;
  if (mode === "coverage") return r.coverage_pct;
  if (mode === "staffing") return pct(r.stations_total - r.states.unstaffed, r.stations_total);
  return r.agents_assigned ? pct(r.agents_checked_in, r.agents_assigned) : null;
}

/** Thin stacked bar of a region's station states. */
function StateBar({ states, total }: { states: Record<StationState, number>; total: number }) {
  return (
    <div className="flex h-1.5 w-full overflow-hidden rounded-full bg-muted">
      {STATE_ORDER.map((s) =>
        states[s] ? (
          <div
            key={s}
            title={`${STATE_META[s].label}: ${states[s]}`}
            style={{ width: `${pct(states[s], total)}%`, background: STATE_META[s].color, opacity: s === "unstaffed" ? 0.35 : 1 }}
          />
        ) : null,
      )}
    </div>
  );
}

/** The campaign's field-coverage drill-down: where results are in, where
 * they're on their way, and — most importantly — where nobody is posted.
 * Scoped server-side to the caller's own race and campaign. */
export function CoverageMapCard() {
  const [crumbs, setCrumbs] = useState<Breadcrumb[]>([]);
  const [mode, setMode] = useState<Mode>("coverage");
  const levelFromCrumbs: MapLevel | null = crumbs.length ? (CHILD[crumbs[crumbs.length - 1].level] ?? "station") : null;
  const parentId = crumbs.length ? crumbs[crumbs.length - 1].id : null;
  const data = useCoverage(levelFromCrumbs, parentId);
  const level = data?.level ?? levelFromCrumbs;

  const features = useRegionFeatures(level, ancestorsFrom(crumbs, data?.race.scope ?? null));
  const regions = useMemo(() => data?.regions ?? [], [data]);
  const byName = useMemo(() => new Map(regions.map((r) => [r.name, r])), [regions]);
  const atStations = level === "station";
  const wardName = atStations ? crumbs[crumbs.length - 1]?.name : null;

  const regionFor = (name: string) => (atStations && data && name === wardName ? { ...data.summary, name } : byName.get(name));

  function fill(name: string): RegionFill {
    const r = regionFor(name);
    const v = r ? metric(r, mode) : null;
    return v === null ? "nodata" : { color: colorFor(v) };
  }

  function drill(r: CoverageRegion) {
    if (!level || atStations) return;
    setCrumbs((c) => [...c, { level, id: r.id, name: r.name }]);
  }

  function tooltip(name: string) {
    const r = regionFor(name);
    if (!r) return <div className="font-medium">{name}</div>;
    return (
      <div className="flex flex-col gap-2">
        <div>
          <div className="font-medium text-foreground">{r.name}</div>
          <div className="text-muted-foreground">
            {formatNumber(r.forms_counted)} of {formatNumber(r.forms_expected)} forms counted ({formatPct(r.coverage_pct)})
          </div>
        </div>
        <StateBar states={r.states} total={r.stations_total} />
        <div className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5">
          {STATE_ORDER.filter((s) => r.states[s]).map((s) => (
            <span key={s} className="contents">
              <span className="flex items-center gap-1.5">
                <span className="size-2 rounded-full" style={{ background: STATE_META[s].color, opacity: s === "unstaffed" ? 0.5 : 1 }} />
                {STATE_META[s].label}
              </span>
              <span className="text-right font-mono tabular-nums">{r.states[s]}</span>
            </span>
          ))}
        </div>
        <div className="border-t border-border pt-1 text-muted-foreground">
          {r.agents_checked_in} of {r.agents_assigned} agents checked in
          {r.registered_voters > 0 && (
            <>
              <br />
              {formatPct(pct(r.voters_counted, r.registered_voters))} of {formatNumber(r.registered_voters)} registered voters counted
            </>
          )}
        </div>
        {!atStations && byName.has(name) && level && <div className="text-primary">Click to see {PLURAL[CHILD[level]!].toLowerCase()}</div>}
      </div>
    );
  }

  // Worst first: that's where attention is needed.
  const listed = [...regions].sort(
    (a, b) => (metric(a, mode) ?? 101) - (metric(b, mode) ?? 101) || b.states.unstaffed - a.states.unstaffed || a.name.localeCompare(b.name),
  );
  const s = data?.summary;
  const raceLabel = data
    ? `${positionLabel(data.race.position.name)}${data.race.scope ? ` · ${data.race.scope.name}` : ""}`
    : "";

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>Field coverage</CardTitle>
          <CardDescription>
            {raceLabel && <span className="font-medium text-foreground">{raceLabel} — </span>}
            {MODES.find((m) => m.value === mode)!.describe}. Click a region to drill in.
          </CardDescription>
        </div>
        <div className="flex gap-1 rounded-md border border-border bg-muted p-0.5">
          {MODES.map((m) => (
            <Button
              key={m.value}
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => setMode(m.value)}
              className={cn("h-6 px-2 text-xs", mode === m.value ? "bg-card shadow-sm" : "text-muted-foreground")}
            >
              {m.label}
            </Button>
          ))}
        </div>
      </CardHeader>
      <CardContent>
        <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          <div className="flex min-w-0 flex-col gap-3">
            <MapBreadcrumbs
              rootLabel={data?.race.scope?.name ?? (data ? `All ${PLURAL[data.top_level].toLowerCase()}` : "…")}
              crumbs={crumbs}
              onNavigate={(depth) => setCrumbs((c) => c.slice(0, depth))}
            />
            <DrilldownMap
              features={data ? features : null}
              fill={fill}
              tooltip={tooltip}
              ariaLabel="Field coverage map"
              canSelect={(name) => !atStations && byName.has(name)}
              onSelect={(name) => {
                const r = byName.get(name);
                if (r) drill(r);
              }}
            />
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
              {BINS.map((b) => (
                <KeySwatch key={b.label} color={binColor(b.mix)} label={b.label} />
              ))}
              <KeySwatch hatched label={mode === "checkins" ? "No agents assigned" : "No stations"} />
            </div>
            <p className="text-[11px] leading-tight text-muted-foreground/80">{BOUNDARY_ATTRIBUTION}</p>
          </div>

          <div className="flex min-w-0 flex-col gap-4 lg:border-l lg:border-border lg:pl-6">
            {s && (
              <div className="grid grid-cols-3 gap-3">
                <Stat label="Forms counted" value={formatPct(s.coverage_pct)} sub={`${formatNumber(s.forms_counted)} / ${formatNumber(s.forms_expected)}`} />
                <Stat
                  label="Unstaffed"
                  value={formatNumber(s.states.unstaffed)}
                  sub={`of ${formatNumber(s.stations_total)} stations`}
                  tone={s.states.unstaffed ? "bad" : undefined}
                />
                <Stat label="Checked in" value={`${s.agents_checked_in}/${s.agents_assigned}`} sub="agents" />
              </div>
            )}

            {data && data.alerts.length > 0 && (
              <ul className="flex flex-col gap-1.5">
                {data.alerts.map((a) => (
                  <li
                    key={a.kind}
                    className={cn(
                      "flex items-start gap-2 rounded-md px-2.5 py-1.5 text-xs",
                      a.severity === "critical" ? "bg-destructive/10 text-destructive" : "bg-warning/10 text-warning",
                    )}
                  >
                    <AlertTriangle className="mt-px size-3.5 shrink-0" />
                    {a.message}
                  </li>
                ))}
              </ul>
            )}

            <div>
              <h3 className="font-medium">{level ? PLURAL[level] : "…"}</h3>
              <p className="text-xs text-muted-foreground">Lowest {MODES.find((m) => m.value === mode)!.label.toLowerCase()} first</p>
            </div>

            <div className="flex max-h-[28rem] flex-col divide-y divide-border overflow-y-auto pr-1">
              {atStations
                ? listed.map((r) => <StationRow key={r.id} r={r} />)
                : listed.map((r) => {
                    const v = metric(r, mode);
                    return (
                      <button
                        key={r.id}
                        type="button"
                        onClick={() => drill(r)}
                        className="flex items-center gap-3 rounded-sm py-2.5 text-left hover:bg-muted/60 focus-visible:bg-muted/60 focus-visible:outline-none"
                      >
                        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                          <div className="flex items-baseline justify-between gap-2">
                            <span className="truncate text-sm font-medium">{r.name}</span>
                            <span className="shrink-0 font-mono text-sm tabular-nums">{v === null ? "—" : formatPct(v)}</span>
                          </div>
                          <StateBar states={r.states} total={r.stations_total} />
                          <span className="text-xs text-muted-foreground">
                            {r.stations_total} stations
                            {r.states.unstaffed ? ` · ${r.states.unstaffed} unstaffed` : ""}
                            {r.states.problem ? ` · ${r.states.problem} need a retake` : ""}
                          </span>
                        </div>
                        <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
                      </button>
                    );
                  })}
              {data && regions.length === 0 && <p className="py-6 text-center text-sm text-muted-foreground">No stations here.</p>}
            </div>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

function Stat({ label, value, sub, tone }: { label: string; value: string; sub: string; tone?: "bad" }) {
  return (
    <div className="rounded-md border border-border p-2.5">
      <div className="text-[11px] uppercase tracking-wide text-muted-foreground">{label}</div>
      <div className={cn("font-mono text-lg font-semibold tabular-nums", tone === "bad" && "text-destructive")}>{value}</div>
      <div className="text-[11px] text-muted-foreground">{sub}</div>
    </div>
  );
}

function StationRow({ r }: { r: CoverageRegion }) {
  const state = r.state ?? "unstaffed";
  return (
    <div className="flex flex-col gap-1.5 py-2.5">
      <div className="flex items-start justify-between gap-2">
        <span className="text-sm font-medium">{r.name}</span>
        <div className="flex shrink-0 gap-1">
          {r.overdue && <Badge variant="destructive">Overdue</Badge>}
          <Badge variant={STATE_META[state].variant}>{STATE_META[state].label}</Badge>
        </div>
      </div>
      <div className="text-xs text-muted-foreground">
        {r.forms_expected > 1 ? `${r.streams_counted ?? 0} of ${r.forms_expected} streams counted` : null}
        {r.forms_expected > 1 && r.last_upload_at ? " · " : null}
        {r.last_upload_at ? `last upload ${timeAgo(r.last_upload_at)}` : null}
      </div>
      {(r.agents ?? []).map((a) => (
        <div key={a.id} className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs">
          <span className="font-medium">{a.full_name}</span>
          <a href={`tel:${a.phone_number}`} className="flex items-center gap-1 text-primary hover:underline">
            <Phone className="size-3" />
            {a.phone_number}
          </a>
          <span className="text-muted-foreground">seen {timeAgo(a.last_seen_at)}</span>
          {a.checked_in ? <Badge variant="success">Checked in</Badge> : <Badge variant="neutral">Not checked in</Badge>}
        </div>
      ))}
      {!!r.other_agents && (
        <div className="text-xs text-muted-foreground">
          {r.other_agents} agent{r.other_agents > 1 ? "s" : ""} from another campaign manager
        </div>
      )}
    </div>
  );
}
