import { useId, useMemo, useRef, useState, type ReactNode } from "react";
import { geoMercator, geoPath } from "d3-geo";
import { Loader2, Minus, Plus, RotateCcw } from "lucide-react";
import type { RegionFeature } from "@/lib/geo";
import { cn } from "@/lib/utils";

const W = 640;
const H = 520;
const PAD = 10;
const MAX_ZOOM = 8;

export type RegionFill = { color: string; opacity?: number } | "nodata";

/** A choropleth of one drill-down level: every region filled by `fill`,
 * hover/focus shows `tooltip`, click/Enter calls `onSelect` (drill in).
 * Regions `fill` says have no data are drawn hatched, like the "no
 * election" states on a results map. Zoom with the +/− buttons, pan by
 * dragging once zoomed in. */
export function DrilldownMap({
  features,
  fill,
  tooltip,
  onSelect,
  canSelect = () => true,
  ariaLabel,
  showLabels,
}: {
  features: RegionFeature[] | null;
  fill: (name: string) => RegionFill;
  tooltip: (name: string) => ReactNode;
  onSelect?: (name: string) => void;
  canSelect?: (name: string) => boolean;
  ariaLabel: string;
  /** Defaults to on when there are few enough regions to stay legible. */
  showLabels?: boolean;
}) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const containerRef = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<{ name: string; x: number; y: number; width: number } | null>(null);
  // Zoom/pan belongs to one set of features: a new level is a new map, so
  // a view recorded for different features reads as unzoomed.
  const [viewState, setViewState] = useState({ k: 1, x: 0, y: 0, of: features });
  const view = viewState.of === features ? viewState : { k: 1, x: 0, y: 0, of: features };
  const setView = (next: { k: number; x: number; y: number } | ((v: { k: number; x: number; y: number }) => { k: number; x: number; y: number })) =>
    setViewState((prev) => {
      const current = prev.of === features ? prev : { k: 1, x: 0, y: 0, of: features };
      const value = typeof next === "function" ? next(current) : next;
      return { ...value, of: features };
    });
  const drag = useRef<{ x: number; y: number; vx: number; vy: number; moved: boolean } | null>(null);

  const shapes = useMemo(() => {
    if (!features || features.length === 0) return [];
    const projection = geoMercator().fitExtent(
      [
        [PAD, PAD],
        [W - PAD, H - PAD],
      ],
      { type: "FeatureCollection", features },
    );
    const path = geoPath(projection);
    return features.map((f) => {
      const [cx, cy] = path.centroid(f);
      const [[x0, y0], [x1, y1]] = path.bounds(f);
      return { name: f.properties.name, d: path(f) ?? "", cx, cy, w: x1 - x0, h: y1 - y0 };
    });
  }, [features]);

  const labels = showLabels ?? shapes.length <= 24;

  // Greedy label placement: biggest regions first, skip any label whose
  // (approximate) box would collide with one already placed or doesn't fit
  // inside its own region at the current zoom.
  const placedLabels = useMemo(() => {
    const fontPx = 11;
    const boxes: { x0: number; y0: number; x1: number; y1: number }[] = [];
    const out = new Set<string>();
    for (const s of [...shapes].sort((a, b) => b.w * b.h - a.w * a.h)) {
      const w = (s.name.length * fontPx * 0.58) / view.k;
      const h = (fontPx * 1.2) / view.k;
      if (s.w < w * 0.8 || s.h < h) continue;
      const box = { x0: s.cx - w / 2, y0: s.cy - h / 2, x1: s.cx + w / 2, y1: s.cy + h / 2 };
      if (boxes.some((b) => box.x0 < b.x1 && box.x1 > b.x0 && box.y0 < b.y1 && box.y1 > b.y0)) continue;
      boxes.push(box);
      out.add(s.name);
    }
    return out;
  }, [shapes, view.k]);

  function zoomBy(factor: number) {
    setView((v) => {
      const k = Math.min(MAX_ZOOM, Math.max(1, v.k * factor));
      // Zoom about the centre of the viewport.
      const cx = W / 2;
      const cy = H / 2;
      const x = k === 1 ? 0 : cx - ((cx - v.x) / v.k) * k;
      const y = k === 1 ? 0 : cy - ((cy - v.y) / v.k) * k;
      return { k, x, y };
    });
  }

  function pointerPos(e: { clientX: number; clientY: number }) {
    const rect = containerRef.current?.getBoundingClientRect();
    return rect ? { x: e.clientX - rect.left, y: e.clientY - rect.top, width: rect.width } : { x: 0, y: 0, width: W };
  }

  function svgScale() {
    const rect = containerRef.current?.getBoundingClientRect();
    return rect ? W / rect.width : 1;
  }

  const hoveredShape = hover ? shapes.find((s) => s.name === hover.name) : null;

  return (
    <div
      ref={containerRef}
      className={cn("relative w-full select-none", view.k > 1 && "cursor-grab active:cursor-grabbing")}
      onPointerDown={(e) => {
        if (view.k === 1) return;
        drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, moved: false };
      }}
      onPointerMove={(e) => {
        const d = drag.current;
        if (!d) return;
        const s = svgScale();
        const dx = (e.clientX - d.x) * s;
        const dy = (e.clientY - d.y) * s;
        if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
        setView((v) => ({ ...v, x: d.vx + dx, y: d.vy + dy }));
      }}
      onPointerUp={() => {
        // Let the click handler below see whether this was a drag.
        setTimeout(() => (drag.current = null), 0);
      }}
      onPointerLeave={() => {
        drag.current = null;
        setHover(null);
      }}
    >
      {features === null ? (
        <div className="flex aspect-[640/520] items-center justify-center text-muted-foreground">
          <Loader2 className="size-5 animate-spin" />
        </div>
      ) : shapes.length === 0 ? (
        <div className="flex aspect-[640/520] items-center justify-center rounded-md bg-muted/50 px-6 text-center text-sm text-muted-foreground">
          No map boundaries for this area — use the list alongside.
        </div>
      ) : (
        <svg viewBox={`0 0 ${W} ${H}`} role="group" aria-label={ariaLabel} className="block h-auto w-full touch-none">
          <defs>
            <pattern id={`hatch-${uid}`} patternUnits="userSpaceOnUse" width="7" height="7" patternTransform="rotate(45)">
              <rect width="7" height="7" fill="var(--color-muted)" />
              <line x1="0" y1="0" x2="0" y2="7" stroke="var(--color-muted-foreground)" strokeOpacity="0.35" strokeWidth="2.5" />
            </pattern>
          </defs>
          <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
            {shapes.map((s) => {
              const f = fill(s.name);
              const selectable = !!onSelect && canSelect(s.name);
              const isHover = hover?.name === s.name;
              return (
                <path
                  key={s.name}
                  d={s.d}
                  fill={f === "nodata" ? `url(#hatch-${uid})` : f.color}
                  fillOpacity={f === "nodata" ? 1 : (f.opacity ?? 1)}
                  stroke={isHover ? "var(--color-foreground)" : "var(--color-card)"}
                  strokeWidth={isHover ? 2 : 0.8}
                  vectorEffect="non-scaling-stroke"
                  className={cn("outline-none transition-[fill-opacity] duration-150", selectable && "cursor-pointer")}
                  tabIndex={0}
                  role={selectable ? "button" : "img"}
                  aria-label={s.name}
                  onPointerMove={(e) => setHover({ name: s.name, ...pointerPos(e) })}
                  onFocus={() => {
                    const rect = containerRef.current?.getBoundingClientRect();
                    const scale = rect ? rect.width / W : 1;
                    setHover({
                      name: s.name,
                      x: (s.cx * view.k + view.x) * scale,
                      y: (s.cy * view.k + view.y) * scale,
                      width: rect?.width ?? W,
                    });
                  }}
                  onBlur={() => setHover((h) => (h?.name === s.name ? null : h))}
                  onClick={() => {
                    if (drag.current?.moved) return;
                    if (selectable) {
                      setHover(null);
                      onSelect?.(s.name);
                    }
                  }}
                  onKeyDown={(e) => {
                    if ((e.key === "Enter" || e.key === " ") && selectable) {
                      e.preventDefault();
                      onSelect?.(s.name);
                    }
                  }}
                />
              );
            })}
            {/* Hovered region's outline drawn last so its stroke isn't
                hidden under a neighbour's. */}
            {hoveredShape && (
              <path d={hoveredShape.d} fill="none" stroke="var(--color-foreground)" strokeWidth={2} vectorEffect="non-scaling-stroke" pointerEvents="none" />
            )}
            {shapes.map((s) =>
              (labels && placedLabels.has(s.name)) || hover?.name === s.name ? (
                <text
                  key={`label-${s.name}`}
                  x={s.cx}
                  y={s.cy}
                  textAnchor="middle"
                  dominantBaseline="central"
                  pointerEvents="none"
                  fontSize={11 / view.k}
                  fontWeight={600}
                  fill="var(--color-foreground)"
                  stroke="var(--color-card)"
                  strokeWidth={3 / view.k}
                  paintOrder="stroke"
                  className="font-sans"
                >
                  {s.name}
                </text>
              ) : null,
            )}
          </g>
        </svg>
      )}

      {/* Only while the hovered region is on this map — drilling in swaps
          the features out from under a hover that never got a pointerleave. */}
      {hover && hoveredShape && (
        <div
          role="tooltip"
          className="pointer-events-none absolute z-20 w-64 rounded-md border border-border bg-card p-3 text-xs text-card-foreground shadow-lg"
          style={{
            left: Math.max(0, Math.min(hover.x + 14, hover.width - 264)),
            top: hover.y + 14,
          }}
        >
          {tooltip(hover.name)}
        </div>
      )}

      {shapes.length > 0 && (
        <div className="absolute bottom-2 left-2 flex flex-col overflow-hidden rounded-full border border-border bg-card shadow-sm">
          <button type="button" aria-label="Zoom in" className="p-2 hover:bg-muted disabled:opacity-40" disabled={view.k >= MAX_ZOOM} onClick={() => zoomBy(1.6)}>
            <Plus className="size-4" />
          </button>
          <button type="button" aria-label="Zoom out" className="border-t border-border p-2 hover:bg-muted disabled:opacity-40" disabled={view.k <= 1} onClick={() => zoomBy(1 / 1.6)}>
            <Minus className="size-4" />
          </button>
          {view.k > 1 && (
            <button type="button" aria-label="Reset zoom" className="border-t border-border p-2 hover:bg-muted" onClick={() => setView({ k: 1, x: 0, y: 0 })}>
              <RotateCcw className="size-4" />
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** Breadcrumb trail above a drill-down map: "All counties › Nyamira › West
 * Mugirango". Clicking a crumb goes back up to that level. */
export function MapBreadcrumbs({
  rootLabel,
  crumbs,
  onNavigate,
}: {
  rootLabel: string;
  crumbs: { id: string; name: string }[];
  onNavigate: (depth: number) => void;
}) {
  return (
    <nav aria-label="Map location" className="flex flex-wrap items-center gap-1 text-sm">
      <button
        type="button"
        className={cn("rounded px-1 hover:underline", crumbs.length === 0 ? "font-medium text-foreground" : "text-muted-foreground")}
        onClick={() => onNavigate(0)}
        disabled={crumbs.length === 0}
      >
        {rootLabel}
      </button>
      {crumbs.map((c, i) => (
        <span key={c.id} className="flex items-center gap-1">
          <span className="text-muted-foreground">›</span>
          <button
            type="button"
            className={cn("rounded px-1 hover:underline", i === crumbs.length - 1 ? "font-medium text-foreground" : "text-muted-foreground")}
            onClick={() => onNavigate(i + 1)}
            disabled={i === crumbs.length - 1}
          >
            {c.name}
          </button>
        </span>
      ))}
    </nav>
  );
}

/** One swatch + label in a map key. */
export function KeySwatch({ color, hatched, opacity, label }: { color?: string; hatched?: boolean; opacity?: number; label: string }) {
  return (
    <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
      <span
        className="inline-block size-3 rounded-sm border border-border"
        style={
          hatched
            ? { background: "repeating-linear-gradient(45deg, var(--color-muted) 0 2px, color-mix(in srgb, var(--color-muted-foreground) 40%, transparent) 2px 4px)" }
            : { background: color, opacity }
        }
      />
      {label}
    </span>
  );
}
