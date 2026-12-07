import { useEffect, useState, useCallback } from "react";
import { api, API_URL, getToken } from "./api";
import { getSocket } from "./socket";
import type {
  County,
  Constituency,
  Ward,
  PollingStation,
  PositionWithData,
  TallySummary,
  Timeseries,
  TimeseriesGranularity,
  VotesByStation,
  VotesByGroup,
  GroupingLevel,
  FormSubmission,
  AgentWithAssignment,
  DiscrepancyReport,
  ResultsMap,
  CoverageResponse,
  CampaignManagerScore,
  MapLevel,
} from "@/types";

// Lazy, cascading geography fetches — at national scale (47 counties, 290
// constituencies, ~1,450 wards, ~24.6k polling stations) fetching the whole
// tree up front isn't viable, so each level loads only once its parent is picked.

export function useCounties() {
  const [counties, setCounties] = useState<County[]>([]);
  useEffect(() => {
    api.get<County[]>("/api/geography/counties").then((res) => setCounties(res.data));
  }, []);
  return counties;
}

export function useConstituencies(countyId: string | null) {
  const [constituencies, setConstituencies] = useState<Constituency[]>([]);
  useEffect(() => {
    if (!countyId) {
      setConstituencies([]);
      return;
    }
    api.get<Constituency[]>("/api/geography/constituencies", { params: { county_id: countyId } }).then((res) => setConstituencies(res.data));
  }, [countyId]);
  return constituencies;
}

export function useWards(constituencyId: string | null) {
  const [wards, setWards] = useState<Ward[]>([]);
  useEffect(() => {
    if (!constituencyId) {
      setWards([]);
      return;
    }
    api.get<Ward[]>("/api/geography/wards", { params: { constituency_id: constituencyId } }).then((res) => setWards(res.data));
  }, [constituencyId]);
  return wards;
}

export function useStations(wardId: string | null) {
  const [stations, setStations] = useState<PollingStation[]>([]);
  useEffect(() => {
    if (!wardId) {
      setStations([]);
      return;
    }
    api.get<PollingStation[]>("/api/geography/stations", { params: { ward_id: wardId } }).then((res) => setStations(res.data));
  }, [wardId]);
  return stations;
}

/** Refetches whenever the backend emits `tally_updated`, plus a light poll as a fallback. */
function useLiveResource<T>(path: string | null, initial: T, pollMs = 20000) {
  const [data, setData] = useState<T>(initial);
  // Which path `data` was fetched for — lets a drill-down tell fresh data
  // for the level it just opened apart from the previous level's leftovers.
  const [loadedPath, setLoadedPath] = useState<string | null>(null);

  const refresh = useCallback(() => {
    if (!path) return;
    api
      .get<T>(path)
      .then((res) => {
        setData(res.data);
        setLoadedPath(path);
      })
      .catch(() => {});
  }, [path]);

  useEffect(() => {
    if (!path) return;
    refresh();
    const socket = getSocket();
    socket.on("tally_updated", refresh);
    const interval = setInterval(refresh, pollMs);
    return () => {
      socket.off("tally_updated", refresh);
      clearInterval(interval);
    };
  }, [refresh, pollMs, path]);

  return { data, refresh, loadedPath };
}

/** Positions with at least one real submission so far, plus every position's
 * pickable scope list — drives the dashboard's position/scope selector. */
export function usePositionsWithData() {
  return useLiveResource<PositionWithData[]>("/api/tally/positions", []);
}

function tallyPath(base: string, positionId: string | null, scopeId: string | null | undefined, scopeRequired: boolean) {
  if (!positionId || (scopeRequired && !scopeId)) return null;
  return `${base}?position_id=${positionId}${scopeId ? `&scope_id=${scopeId}` : ""}`;
}

export function useTallySummary(positionId: string | null, scopeId: string | null | undefined, scopeRequired: boolean) {
  return useLiveResource<TallySummary>(
    tallyPath("/api/tally/summary", positionId, scopeId, scopeRequired),
    { candidates: [], stations_reported: 0, stations_total: 0 },
  );
}

export function useTallyTimeseries(
  positionId: string | null,
  scopeId: string | null | undefined,
  scopeRequired: boolean,
  granularity: TimeseriesGranularity | "auto" = "auto",
) {
  const base = tallyPath("/api/tally/timeseries", positionId, scopeId, scopeRequired);
  const path = base && granularity !== "auto" ? `${base}&granularity=${granularity}` : base;
  return useLiveResource<Timeseries>(path, { candidates: [], series: [], granularity: "hour" });
}

export function useVotesByStation(positionId: string | null, scopeId: string | null | undefined, scopeRequired: boolean) {
  return useLiveResource<VotesByStation>(
    tallyPath("/api/tally/by_station", positionId, scopeId, scopeRequired),
    { candidates: [], stations: [] },
  );
}

export function useVotesByGroup(
  positionId: string | null,
  scopeId: string | null | undefined,
  scopeRequired: boolean,
  level: GroupingLevel,
) {
  const base = tallyPath("/api/tally/by_group", positionId, scopeId, scopeRequired);
  const path = base ? `${base}&level=${level}` : null;
  return useLiveResource<VotesByGroup>(path, { candidates: [], level, groups: [] });
}

/** The coordinator/admin review queue — refetches on `tally_updated`
 * (emitted both when a new submission is finalized and when another
 * reviewer resolves one), so a newly-flagged submission or someone else's
 * review action shows up without a manual reload. Backend-scoped per caller
 * role (see api/submissions.py's list_submissions) — a campaign manager only
 * ever gets back submissions from their own agents, an aspirant gets
 * everything, no client-side filtering needed either way. */
export function useSubmissionsFeed(params: Record<string, string>) {
  const query = new URLSearchParams(params).toString();
  const path = `/api/submissions${query ? `?${query}` : ""}`;
  return useLiveResource<FormSubmission[]>(path, []);
}

/** Every agent correction, superseded/reversed duplicate, and extraction-
 * time flag (arithmetic, confidence, legibility, wrong race/station),
 * grouped and narrated server-side — see GET /api/submissions/discrepancy-
 * report. `enabled` gates the fetch so opening the report is what triggers
 * it, not just having the page mounted (same reasoning as useSubmission
 * gating on submissionId being non-null). */
export function useDiscrepancyReport(enabled: boolean) {
  return useLiveResource<DiscrepancyReport | null>(
    enabled ? "/api/submissions/discrepancy-report" : null,
    null,
  );
}

/** A single submission's full detail (vote records + audit log), for the
 * read-only SubmissionAuditPanel — kept separate from ReviewDialog's own
 * inline fetch only because ReviewDialog also needs local editable
 * `corrections` state seeded from the same response. */
export function useSubmission(submissionId: string | null) {
  return useLiveResource<FormSubmission | null>(
    submissionId ? `/api/submissions/${submissionId}` : null,
    null,
  );
}

/** The submitted form photo, fetched as an authenticated blob (the image
 * endpoint requires a bearer token, so it can't be used directly as an
 * <img src>) — same pattern as ReviewDialog's inline fetch. `contentType`
 * comes along so a caller offering a download link can pick a real file
 * extension instead of guessing one. */
export function useSubmissionImage(submissionId: string | null) {
  const [imageSrc, setImageSrc] = useState<string | null>(null);
  const [contentType, setContentType] = useState<string | null>(null);

  useEffect(() => {
    if (!submissionId) {
      setImageSrc(null);
      setContentType(null);
      return;
    }
    let cancelled = false;
    fetch(`${API_URL}/api/submissions/${submissionId}/image`, {
      headers: { Authorization: `Bearer ${getToken()}` },
    })
      .then((r) => r.blob())
      .then((blob) => {
        if (cancelled) return;
        setImageSrc(URL.createObjectURL(blob));
        setContentType(blob.type || null);
      })
      .catch(() => {
        if (cancelled) return;
        setImageSrc(null);
        setContentType(null);
      });
    return () => {
      cancelled = true;
    };
  }, [submissionId]);

  return { imageSrc, contentType };
}

/** Field agents with their latest-submission status attached, so an
 * aspirant/campaign manager can see at a glance who's uploaded and who
 * hasn't (backend's ?with_coverage=true — see api/agents.py). */
export function useAgentsWithCoverage() {
  const [agents, setAgents] = useState<AgentWithAssignment[]>([]);

  const refresh = useCallback(() => {
    api
      .get<AgentWithAssignment[]>("/api/agents", { params: { with_coverage: "true" } })
      .then((res) => setAgents(res.data))
      .catch(() => {});
  }, []);

  useEffect(() => {
    refresh();
    const socket = getSocket();
    socket.on("tally_updated", refresh);
    return () => {
      socket.off("tally_updated", refresh);
    };
  }, [refresh]);

  return { agents, refresh };
}

function withParams(base: string, params: Record<string, string | null | undefined>) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v) q.set(k, v);
  const qs = q.toString();
  return qs ? `${base}?${qs}` : base;
}

/** One level of the public results map — every region at `level` under
 * `parentId`, reporting or not (GET /api/tally/map). `data` is null until
 * the response for exactly this level has arrived. */
export function useResultsMap(
  positionId: string | null,
  scopeId: string | null,
  scopeRequired: boolean,
  level: MapLevel | null,
  parentId: string | null,
) {
  const path =
    positionId && (!scopeRequired || scopeId)
      ? withParams("/api/tally/map", { position_id: positionId, scope_id: scopeId, level, parent_id: parentId })
      : null;
  const { data, loadedPath } = useLiveResource<ResultsMap | null>(path, null);
  return path && loadedPath === path ? data : null;
}

/** One level of the campaign coverage drill-down (GET /api/coverage/regions)
 * — the caller's own race for an aspirant/campaign manager. */
export function useCoverage(level: MapLevel | null, parentId: string | null, enabled = true) {
  const path = enabled ? withParams("/api/coverage/regions", { level, parent_id: parentId }) : null;
  const { data, loadedPath, refresh } = useLiveResource<CoverageResponse | null>(path, null);
  useEffect(() => {
    // Extraction finishing (or failing) changes a station's state too, not
    // just a counted submission.
    const socket = getSocket();
    socket.on("submission_processed", refresh);
    return () => {
      socket.off("submission_processed", refresh);
    };
  }, [refresh]);
  return path && loadedPath === path ? data : null;
}

export function useCampaignManagerScores(enabled = true) {
  return useLiveResource<CampaignManagerScore[]>(enabled ? "/api/coverage/campaign-managers" : null, []);
}
