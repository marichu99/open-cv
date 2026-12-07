import type { MapLevel, StationState } from "@/types";

/** The level a race's map opens at — one below its own scope. */
export const TOP_LEVEL: Record<string, MapLevel> = { national: "county", county: "constituency", constituency: "ward", ward: "station" };
export const CHILD: Partial<Record<MapLevel, MapLevel>> = { county: "constituency", constituency: "ward", ward: "station" };
export const PLURAL: Record<MapLevel, string> = { county: "Counties", constituency: "Constituencies", ward: "Wards", station: "Polling stations" };

export const STATE_META: Record<StationState, { label: string; color: string; variant: "success" | "warning" | "destructive" | "neutral" }> = {
  counted: { label: "Counted", color: "var(--color-primary)", variant: "success" },
  partial: { label: "Some streams in", color: "color-mix(in srgb, var(--color-primary) 50%, var(--color-card))", variant: "success" },
  in_progress: { label: "Uploaded, not counted yet", color: "var(--color-secondary)", variant: "neutral" },
  problem: { label: "Upload refused — retake", color: "var(--color-destructive)", variant: "destructive" },
  awaiting: { label: "Agent posted, nothing yet", color: "var(--color-warning)", variant: "warning" },
  unstaffed: { label: "No agent", color: "var(--color-muted-foreground)", variant: "destructive" },
};
export const STATE_ORDER: StationState[] = ["counted", "partial", "in_progress", "problem", "awaiting", "unstaffed"];
