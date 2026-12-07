export type Role = "agent" | "campaign_manager" | "coordinator" | "admin" | "viewer" | "aspirant";

/** What a session may actually *do*. A privileged account that no admin has
 *  activated yet carries "pending", which matches no server-side
 *  role_required(...) — so every privileged call would 403. Always gate UI on
 *  this, never on `role`. */
export type EffectiveRole = Role | "pending";

export interface Agent {
  id: string;
  full_name: string;
  phone_number: string;
  email: string | null;
  phone_verified: boolean;
  /** The role the account *is* — for display. */
  role: Role;
  /** What it can currently *do*. Differs from `role` only while pending. */
  effective_role: EffectiveRole;
  awaiting_activation: boolean;
  activated_at: string | null;
  assigned_station_id: string | null;
  /** The campaign manager who last set assigned_station_id/position_ids —
   *  null if an admin made the assignment, or if never assigned. */
  assigned_by: string | null;
  position_ids: string[];
  /** Aspirant-only: the race they declared at signup, linked to their own
   *  Candidate roster entry. Null for every other role. */
  candidate: Candidate | null;
  /** Campaign-manager-only: the aspirant they registered under. Null for
   *  every other role. */
  aspirant_id: string | null;
  aspirant_name: string | null;
  /** Field-agent only, and only on responses that resolve it (GET /api/auth/me,
   *  GET /api/agents) — undefined elsewhere. See InheritedAssignment below. */
  inherited_assignment?: InheritedAssignment | null;
  last_seen_at?: string | null;
}

/** What a field agent's campaign-manager -> aspirant chain already implies
 *  about their race/geography, before a campaign manager has assigned
 *  anything explicitly — derived server-side (see backend
 *  services/candidates.py's inherited_assignment), never stored. `county`/
 *  `constituency`/`ward` are each null unless the aspirant's own position
 *  level implies that level (a national race implies no geography at all). */
export interface InheritedAssignment {
  aspirant_name: string;
  position: ElectivePosition | null;
  county: County | null;
  constituency: Constituency | null;
  ward: Ward | null;
}

export interface AgentWithAssignment extends Agent {
  assigned_station_name: string | null;
  ward_name: string | null;
  constituency_name: string | null;
  county_name: string | null;
  position_names: string[];
  /** Field-agent only — null for every other role. */
  inherited_assignment: InheritedAssignment | null;
  /** Field-agent only: who they report to. */
  campaign_manager_name?: string | null;
  stream_count?: number;
  last_seen_at?: string | null;
  /** Present only when fetched with ?with_coverage=true. */
  latest_submission_status?: SubmissionStatus | null;
  latest_submission_at?: string | null;
  /** Every assigned race, every stream of the station, counted. */
  has_tallied_submission?: boolean;
  coverage?: PositionCoverage[];
  forms_expected?: number;
  forms_counted?: number;
  last_check_in?: { kind: CheckInKind; created_at: string } | null;
}

/** One assigned race for one field agent — see backend
 *  coverage_service.agent_coverage. Stream counts are station-wide: a
 *  3-stream station needs 3 counted forms, whichever agents sent them. */
export interface PositionCoverage {
  position_id: string;
  position_name: string;
  streams_expected: number;
  streams_counted: number;
  status: "counted" | "partial" | "in_progress" | "problem" | "missing";
  my_latest_status: SubmissionStatus | null;
  my_latest_at: string | null;
}

export type CheckInKind = "practice_upload" | "arrived" | "polls_opened" | "counting_started";

export interface CheckIn {
  id: string;
  agent_id: string;
  kind: CheckInKind;
  station_id: string | null;
  latitude: number | null;
  longitude: number | null;
  accuracy_m: number | null;
  passed: boolean | null;
  note: string | null;
  created_at: string;
}

export type MapLevel = "county" | "constituency" | "ward" | "station";

export interface Breadcrumb {
  level: MapLevel;
  id: string;
  name: string;
}

export type StationState = "counted" | "partial" | "in_progress" | "problem" | "awaiting" | "unstaffed";

export interface CoverageRegion {
  id: string;
  name: string;
  stations_total: number;
  forms_expected: number;
  forms_counted: number;
  coverage_pct: number;
  registered_voters: number;
  voters_counted: number;
  agents_assigned: number;
  agents_checked_in: number;
  states: Record<StationState, number>;
  /** level === "station" only */
  state?: StationState;
  streams_counted?: number;
  overdue?: boolean;
  last_upload_at?: string | null;
  agents?: { id: string; full_name: string; phone_number: string; last_seen_at: string | null; checked_in: boolean }[];
  other_agents?: number;
}

export interface CoverageAlert {
  severity: "critical" | "warning";
  kind: "overdue" | "unstaffed" | "problem" | "not_checked_in";
  count: number;
  message: string;
}

export interface CoverageResponse {
  race: { position: ElectivePosition; scope: { id: string; name: string; level: PositionLevel } | null };
  level: MapLevel;
  top_level: MapLevel;
  parent: Breadcrumb[];
  summary: CoverageRegion;
  alerts: CoverageAlert[];
  regions: CoverageRegion[];
}

export interface ResultsRegion {
  id: string;
  name: string;
  stations_total: number;
  stations_reported: number;
  votes: Record<string, number>;
  total_votes: number;
  leader_id: string | null;
}

export interface ResultsMap {
  level: MapLevel;
  top_level: MapLevel;
  parent: Breadcrumb[];
  candidates: { candidate_id: string; full_name: string; party: string | null }[];
  regions: ResultsRegion[];
}

export interface CampaignManagerScore {
  id: string;
  full_name: string;
  phone_number: string;
  activated: boolean;
  last_seen_at: string | null;
  agents_total: number;
  agents_assigned: number;
  agents_practiced: number;
  agents_checked_in: number;
  stations_covered: number;
  forms_expected: number;
  forms_counted: number;
  submissions: number;
  submissions_flagged: number;
  flag_rate: number | null;
  median_minutes_after_close: number | null;
}

export interface AppNotification {
  id: string;
  kind: "submission_flagged" | "submission_rejected" | "submission_duplicate" | "campaign_manager_pending";
  title: string;
  body: string | null;
  submission_id: string | null;
  subject_agent_id: string | null;
  created_at: string;
  read: boolean;
}

export interface AssignmentLogEntry {
  id: string;
  agent_id: string;
  actor_id: string | null;
  actor_name: string | null;
  old_station_name: string | null;
  new_station_name: string | null;
  old_position_names: string[];
  new_position_names: string[];
  old_campaign_manager_name: string | null;
  new_campaign_manager_name: string | null;
  created_at: string;
}

export interface County {
  id: string;
  name: string;
  registered_voters: number | null;
}

export interface Constituency {
  id: string;
  county_id: string;
  name: string;
  registered_voters: number | null;
}

export interface Ward {
  id: string;
  constituency_id: string;
  name: string;
}

export interface PollingStation {
  id: string;
  ward_id: string;
  iebc_code: string | null;
  name: string;
  registered_voters: number | null;
  stream_count: number;
}

export type PositionLevel = "national" | "county" | "constituency" | "ward";

export interface ElectivePosition {
  id: string;
  name: string;
  form_series: string;
  level: PositionLevel;
}

export type GroupingLevel = "county" | "constituency" | "ward" | "station";

export interface PositionWithData extends ElectivePosition {
  has_data: boolean;
  scopes: { id: string; name: string }[];
  grouping_levels: GroupingLevel[];
}

export interface Candidate {
  id: string;
  position_id: string;
  county_id: string | null;
  constituency_id: string | null;
  ward_id: string | null;
  full_name: string;
  party: string | null;
}

export type SubmissionStatus =
  | "processing"
  | "draft"
  | "auto_approved"
  | "pending_review"
  | "manually_approved"
  | "rejected"
  | "duplicate"
  | "extraction_failed";

export interface VoteRecord {
  id: string;
  candidate_id: string;
  candidate_name: string;
  votes_detected: number;
  votes_corrected: number | null;
  effective_votes: number;
  field_confidence: number;
  manually_overridden: boolean;
}

export interface VerificationLogEntry {
  id: string;
  reviewer_id: string | null;
  reviewer_name: string | null;
  action: string;
  notes: string | null;
  /** Set only on action="manual_correct" rows — which candidate's figure
   *  changed, and its effective value immediately before/after this row. */
  candidate_id: string | null;
  candidate_name: string | null;
  old_value: number | null;
  new_value: number | null;
  created_at: string;
}

export interface FormSubmission {
  id: string;
  station_id: string;
  station_name: string;
  agent_id: string;
  agent_name: string;
  position_id: string;
  form_type: string; // e.g. "39A" — position's form_series + level letter
  image_url: string;
  captured_at: string | null;
  uploaded_at: string;
  finalized_at: string | null;
  total_votes_cast: number | null;
  rejected_ballots: number | null;
  ocr_confidence_avg: number | null;
  status: SubmissionStatus;
  duplicate_of: string | null;
  warnings: string[];
  vote_records?: VoteRecord[];
  logs?: VerificationLogEntry[];
}

/** One concrete occurrence within a DiscrepancyGroup — see
 *  GET /api/submissions/discrepancy-report. `narration` is a ready-to-show
 *  plain-English sentence built server-side; the rest are just enough to
 *  jump to the source submission (SubmissionAuditPanel) from it. */
export interface DiscrepancyInstance {
  submission_id: string;
  station_name: string | null;
  form_type: string;
  agent_name: string | null;
  occurred_at: string | null;
  narration: string;
}

export type DiscrepancyType =
  | "agent_correction"
  | "extraction_failed"
  | "arithmetic_mismatch"
  | "low_confidence"
  | "illegible"
  | "duplicate_superseded"
  | "duplicate_reversed";

export interface DiscrepancyGroup {
  type: DiscrepancyType;
  label: string;
  count: number;
  instances: DiscrepancyInstance[];
}

export interface DiscrepancyReport {
  generated_at: string;
  total_submissions_in_scope: number;
  groups: DiscrepancyGroup[];
}

export interface TallyCandidate {
  candidate_id: string;
  full_name: string;
  party: string | null;
  votes: number;
}

export interface TallySummary {
  candidates: TallyCandidate[];
  stations_reported: number;
  stations_total: number;
}

export interface TimeseriesPoint {
  timestamp: string;
  cumulative: Record<string, number>;
}

export type TimeseriesGranularity = "second" | "minute" | "hour" | "day";

export interface Timeseries {
  candidates: { candidate_id: string; full_name: string }[];
  series: TimeseriesPoint[];
  granularity: TimeseriesGranularity;
}

export interface StationTally {
  submission_id: string;
  station_id: string;
  station_name: string;
  stream_number: number;
  stream_count: number;
  reported_at: string | null;
  uploaded_at: string | null;
  agent_name: string | null;
  votes: Record<string, number>;
  total_votes_cast: number | null;
  rejected_ballots: number | null;
}

export interface VotesByStation {
  candidates: { candidate_id: string; full_name: string }[];
  stations: StationTally[];
}

export interface GroupTally {
  group_id: string;
  group_name: string;
  votes: Record<string, number>;
}

export interface VotesByGroup {
  candidates: { candidate_id: string; full_name: string }[];
  level: GroupingLevel;
  groups: GroupTally[];
}
