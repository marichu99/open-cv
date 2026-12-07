"""Field coverage for a campaign: where results are in, where they're on
their way, and where the campaign is blind.

Everything here is keyed on *stations* rather than agents. An agent-only
view can't show a station nobody was ever posted to, and for a parallel
tally an unstaffed station is the most important blind spot.

Terms:
- **race**: the aspirant's position plus the geography it's contested in
  (a Governor race is one county; President is the whole country).
- **expected forms**: one per (station, stream) in the race, for the
  race's position. A 3-stream station owes 3 forms.
- **counted**: a station-level (A-form) submission in TALLIED_STATUSES. Any
  agent's counts, the campaign's own or not, because that's what the
  tally actually contains.
- **staffed**: at least one of the campaign's field agents is assigned to
  the station *and* to the race's position. The campaign is every agent
  under any of the aspirant's campaign managers, not just the caller's own,
  so a campaign manager doesn't see a colleague's station as "unstaffed".
  Agent *names* are only returned for agents the caller may see.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from statistics import median

from flask import current_app
from sqlalchemy import func

from app.extensions import db
from app.models import (
    Agent,
    AgentCheckIn,
    Constituency,
    County,
    ElectivePosition,
    FormSubmission,
    PollingStation,
    Ward,
)
from app.models.agent import agent_position
from app.models.submission import TALLIED_STATUSES
from app.utils.errors import ApiError

#: Statuses that mean "uploaded, on its way, not counted yet".
IN_PROGRESS_STATUSES = ("processing", "draft", "pending_review")
#: Statuses that mean "this upload won't count": extraction refused it
#: (wrong station/race on the form), a reviewer rejected it, or it was
#: superseded as a duplicate.
PROBLEM_STATUSES = ("extraction_failed", "rejected", "duplicate")

#: Per-station state, best to worst. The order doubles as the map key.
STATION_STATES = ("counted", "partial", "in_progress", "problem", "awaiting", "unstaffed")

#: Child level of each level, for drilling down. A race's map starts one
#: level below its own scope: a county-level race starts at constituencies.
CHILD_LEVEL = {"national": "county", "county": "constituency", "constituency": "ward", "ward": "station"}

CHECKED_IN_KINDS = ("arrived", "polls_opened", "counting_started")


@dataclass
class Race:
    position: ElectivePosition
    #: The race's own scope id at its position.level (None for national).
    scope_id: str | None
    aspirant_id: str | None

    def to_dict(self):
        scope = None
        if self.scope_id:
            model = {"county": County, "constituency": Constituency, "ward": Ward}[self.position.level]
            row = db.session.get(model, self.scope_id)
            scope = {"id": str(row.id), "name": row.name, "level": self.position.level} if row else None
        return {"position": self.position.to_dict(), "scope": scope}


def _election_times():
    """POLLS_OPEN_AT / POLLS_CLOSE_AT from config (ISO-8601), or None. Both
    optional: without them, the time-based alerts (agents not checked in,
    stations overdue) stay quiet rather than guess."""
    def parse(key):
        raw = current_app.config.get(key)
        if not raw:
            return None
        ts = datetime.fromisoformat(raw)
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)

    return parse("POLLS_OPEN_AT"), parse("POLLS_CLOSE_AT")


# --------------------------------------------------------------------------
# Who's asking, and which race / agents that covers
# --------------------------------------------------------------------------


def race_for(caller: Agent, position_id: str | None = None, scope_id: str | None = None) -> Race:
    """An aspirant's race is their own candidacy; a campaign manager's is
    their aspirant's. Admin/coordinator have no race of their own, so they
    name one with position_id (+ scope_id for non-national positions)."""
    if caller.role in ("aspirant", "campaign_manager"):
        aspirant = caller if caller.role == "aspirant" else caller.aspirant
        candidate = aspirant.candidate if aspirant else None
        if not candidate:
            raise ApiError("No race is linked to this campaign yet", status_code=404)
        position = db.session.get(ElectivePosition, candidate.position_id)
        scope = {"county": candidate.county_id, "constituency": candidate.constituency_id, "ward": candidate.ward_id}.get(position.level)
        return Race(position, str(scope) if scope else None, str(aspirant.id))

    if not position_id:
        raise ApiError("position_id is required")
    position = db.session.get(ElectivePosition, position_id)
    if not position:
        raise ApiError("Unknown position", status_code=404)
    if position.level != "national" and not scope_id:
        raise ApiError(f"scope_id is required for a {position.level}-level position")
    return Race(position, scope_id if position.level != "national" else None, None)


def campaign_agent_ids(race: Race):
    """Subquery of every field agent in the race's campaign, or None for an
    admin view (no campaign: every agent counts)."""
    if not race.aspirant_id:
        return None
    cms = db.session.query(Agent.id).filter(Agent.role == "campaign_manager", Agent.aspirant_id == race.aspirant_id)
    return db.session.query(Agent.id).filter(Agent.role == "agent", Agent.assigned_by.in_(cms))


def visible_agent_filter(caller: Agent):
    """SQL filter for the agents whose names/details `caller` may see (same
    scoping as api/agents.py's list_agents)."""
    if caller.role == "campaign_manager":
        return Agent.assigned_by == caller.id
    if caller.role == "aspirant":
        cms = db.session.query(Agent.id).filter(Agent.role == "campaign_manager", Agent.aspirant_id == caller.id)
        return Agent.assigned_by.in_(cms)
    return True


# --------------------------------------------------------------------------
# Station facts
# --------------------------------------------------------------------------


def _stations_in(race: Race, level: str, parent_id: str | None):
    """Rows (station, ward_id, constituency_id, county_id) for every station
    in the race, narrowed to `parent_id` (an id at the level above `level`)."""
    q = (
        db.session.query(
            PollingStation.id,
            PollingStation.name,
            PollingStation.stream_count,
            PollingStation.registered_voters,
            Ward.id.label("ward_id"),
            Constituency.id.label("constituency_id"),
            Constituency.county_id.label("county_id"),
        )
        .join(Ward, Ward.id == PollingStation.ward_id)
        .join(Constituency, Constituency.id == Ward.constituency_id)
    )
    scope_col = {"county": Constituency.county_id, "constituency": Constituency.id, "ward": Ward.id}
    if race.scope_id:
        q = q.filter(scope_col[race.position.level] == race.scope_id)
    if parent_id:
        parent_level = {"constituency": "county", "ward": "constituency", "station": "ward"}.get(level)
        if not parent_level:
            raise ApiError(f"A {level}-level view has no parent")
        q = q.filter(scope_col[parent_level] == parent_id)
    return q.all()


def _station_facts(race: Race, station_ids: list):
    """Per-station submissions, staffing and check-ins for the race's
    position, in four batched queries regardless of how many stations."""
    form_type = f"{race.position.form_series}A"
    if not station_ids:
        return {}, {}, {}

    subs = defaultdict(list)
    for station_id, stream, status, agent_id, uploaded_at in (
        db.session.query(
            FormSubmission.station_id,
            FormSubmission.stream_number,
            FormSubmission.status,
            FormSubmission.agent_id,
            FormSubmission.uploaded_at,
        )
        .filter(FormSubmission.position_id == race.position.id)
        .filter(FormSubmission.form_type == form_type)
        .filter(FormSubmission.station_id.in_(station_ids))
    ):
        subs[station_id].append((stream, status, agent_id, uploaded_at))

    staff_q = (
        db.session.query(Agent.id, Agent.assigned_station_id)
        .join(agent_position, agent_position.c.agent_id == Agent.id)
        .filter(agent_position.c.position_id == race.position.id)
        .filter(Agent.role == "agent")
        .filter(Agent.assigned_station_id.in_(station_ids))
    )
    campaign = campaign_agent_ids(race)
    if campaign is not None:
        staff_q = staff_q.filter(Agent.id.in_(campaign))
    staff = defaultdict(list)
    for agent_id, station_id in staff_q:
        staff[station_id].append(agent_id)

    agent_ids = [a for ids in staff.values() for a in ids]
    checked_in = set()
    if agent_ids:
        checked_in = {
            row[0]
            for row in db.session.query(AgentCheckIn.agent_id)
            .filter(AgentCheckIn.agent_id.in_(agent_ids))
            .filter(AgentCheckIn.kind.in_(CHECKED_IN_KINDS))
            .distinct()
        }
    return subs, staff, checked_in


def _station_state(stream_count: int, subs: list, staffed: bool) -> tuple[str, int]:
    """(state, streams counted) for one station."""
    counted = {stream for stream, status, _, _ in subs if status in TALLIED_STATUSES}
    expected = max(stream_count or 1, 1)
    if len(counted) >= expected:
        return "counted", expected
    if counted:
        return "partial", len(counted)
    if any(status in IN_PROGRESS_STATUSES for _, status, _, _ in subs):
        return "in_progress", 0
    if any(status in PROBLEM_STATUSES for _, status, _, _ in subs):
        return "problem", 0
    return ("awaiting" if staffed else "unstaffed"), 0


# --------------------------------------------------------------------------
# Regions
# --------------------------------------------------------------------------


def _empty_bucket(region_id, name):
    return {
        "id": str(region_id),
        "name": name,
        "stations_total": 0,
        "forms_expected": 0,
        "forms_counted": 0,
        "registered_voters": 0,
        "voters_counted": 0,
        "agents_assigned": 0,
        "agents_checked_in": 0,
        "states": {s: 0 for s in STATION_STATES},
    }


def regions(caller: Agent, race: Race, level: str | None = None, parent_id: str | None = None) -> dict:
    """The drill-down: every region at `level` under `parent_id`, with its
    station states rolled up. `level` defaults to the race's top level.
    At level="station" each row is a single station with its agents."""
    top = CHILD_LEVEL[race.position.level]
    level = level or top
    levels = ["county", "constituency", "ward", "station"]
    if level not in levels or levels.index(level) < levels.index(top):
        raise ApiError(f"'{level}' isn't inside this race's {race.position.level}-level scope")
    if level == top and parent_id and race.position.level != "national":
        parent_id = None  # the race scope itself is the parent
    if level != top and not parent_id:
        raise ApiError(f"parent_id is required to view {level}s")

    rows = _stations_in(race, level, parent_id)
    station_ids = [r.id for r in rows]
    subs, staff, checked_in = _station_facts(race, station_ids)

    names = {}
    if level == "county":
        names = dict(db.session.query(County.id, County.name).filter(County.id.in_({r.county_id for r in rows})))
    elif level == "constituency":
        names = dict(db.session.query(Constituency.id, Constituency.name).filter(Constituency.id.in_({r.constituency_id for r in rows})))
    elif level == "ward":
        names = dict(db.session.query(Ward.id, Ward.name).filter(Ward.id.in_({r.ward_id for r in rows})))

    visible = {}
    if level == "station":
        agent_ids = [a for ids in staff.values() for a in ids]
        if agent_ids:
            visible = {
                a.id: a
                for a in Agent.query.filter(Agent.id.in_(agent_ids)).filter(visible_agent_filter(caller)).all()
            }

    _, polls_close = _election_times()
    grace = timedelta(hours=float(current_app.config.get("REPORTING_GRACE_HOURS", 3)))
    overdue_now = polls_close is not None and datetime.now(timezone.utc) > polls_close + grace

    buckets: dict = {}
    total = _empty_bucket("total", "total")
    for r in rows:
        key = {"county": r.county_id, "constituency": r.constituency_id, "ward": r.ward_id, "station": r.id}[level]
        if key not in buckets:
            buckets[key] = _empty_bucket(key, r.name if level == "station" else names.get(key, "?"))
        station_subs = subs.get(r.id, [])
        station_staff = staff.get(r.id, [])
        state, streams_counted = _station_state(r.stream_count, station_subs, bool(station_staff))
        expected = max(r.stream_count or 1, 1)
        for b in (buckets[key], total):
            b["stations_total"] += 1
            b["forms_expected"] += expected
            b["forms_counted"] += streams_counted
            b["registered_voters"] += r.registered_voters or 0
            if state == "counted":
                b["voters_counted"] += r.registered_voters or 0
            b["agents_assigned"] += len(station_staff)
            b["agents_checked_in"] += sum(1 for a in station_staff if a in checked_in)
            b["states"][state] += 1
        if level == "station":
            b = buckets[key]
            b["state"] = state
            b["streams_counted"] = streams_counted
            b["overdue"] = overdue_now and state not in ("counted",)
            b["last_upload_at"] = max((u for *_, u in station_subs if u), default=None)
            b["last_upload_at"] = b["last_upload_at"].isoformat() if b["last_upload_at"] else None
            b["agents"] = [
                {
                    "id": str(a.id),
                    "full_name": a.full_name,
                    "phone_number": a.phone_number,
                    "last_seen_at": a.last_seen_at.isoformat() if a.last_seen_at else None,
                    "checked_in": a.id in checked_in,
                }
                for a in (visible.get(aid) for aid in station_staff)
                if a is not None
            ]
            # Staffed by a colleague's agent the caller can't see by name.
            b["other_agents"] = len(station_staff) - len(b["agents"])

    out = sorted(buckets.values(), key=lambda b: b["name"])
    for b in out + [total]:
        b["coverage_pct"] = round(100 * b["forms_counted"] / b["forms_expected"], 1) if b["forms_expected"] else 0.0

    return {
        "race": race.to_dict(),
        "level": level,
        "top_level": top,
        "parent": _breadcrumbs(level, parent_id, race),
        "summary": total,
        "alerts": _alerts(total, overdue_now),
        "regions": out,
    }


def _breadcrumbs(level, parent_id, race):
    """[{level, id, name}] from the race's top level down to `parent_id`."""
    crumbs = []
    if not parent_id:
        return crumbs
    parent_level = {"constituency": "county", "ward": "constituency", "station": "ward"}[level]
    model = {"county": County, "constituency": Constituency, "ward": Ward}
    node = db.session.get(model[parent_level], parent_id)
    lvl = parent_level
    while node is not None:
        crumbs.insert(0, {"level": lvl, "id": str(node.id), "name": node.name})
        if lvl == race.position.level:
            break
        if lvl == "ward":
            node, lvl = db.session.get(Constituency, node.constituency_id), "constituency"
        elif lvl == "constituency":
            node, lvl = db.session.get(County, node.county_id), "county"
        else:
            break
    # The race's own scope isn't a drill step (its map *starts* inside it).
    return [c for c in crumbs if c["level"] != race.position.level]


def _alerts(total, overdue_now):
    """Plain-language problems worth acting on now, worst first."""
    alerts = []
    polls_open, _ = _election_times()
    s = total["states"]
    if overdue_now:
        late = total["stations_total"] - s["counted"]
        if late:
            alerts.append({"severity": "critical", "kind": "overdue", "count": late,
                           "message": f"{late} station{'s' if late != 1 else ''} still not counted, past the reporting deadline"})
    if s["unstaffed"]:
        alerts.append({"severity": "warning", "kind": "unstaffed", "count": s["unstaffed"],
                       "message": f"{s['unstaffed']} station{'s' if s['unstaffed'] != 1 else ''} with no agent assigned"})
    if s["problem"]:
        alerts.append({"severity": "warning", "kind": "problem", "count": s["problem"],
                       "message": f"{s['problem']} station{'s' if s['problem'] != 1 else ''} whose only upload was rejected — needs a retake"})
    if polls_open and datetime.now(timezone.utc) > polls_open:
        missing = total["agents_assigned"] - total["agents_checked_in"]
        if missing > 0:
            alerts.append({"severity": "warning", "kind": "not_checked_in", "count": missing,
                           "message": f"{missing} assigned agent{'s' if missing != 1 else ''} haven't checked in since polls opened"})
    return alerts


# --------------------------------------------------------------------------
# Per-agent coverage (one row per position the agent tracks)
# --------------------------------------------------------------------------


def agent_coverage(agents: list[Agent]) -> dict:
    """agent.id -> coverage for every position the agent is assigned, in
    three batched queries. Fixes the old single "latest submission" status:
    an agent covering President + MP + Woman Rep who has only sent the
    President form used to show as fully counted."""
    station_ids = {a.assigned_station_id for a in agents if a.assigned_station_id}
    agent_ids = [a.id for a in agents]
    out = {}
    if not agent_ids:
        return out

    counted = defaultdict(set)  # (station, position) -> {stream}
    if station_ids:
        for station_id, position_id, stream in (
            db.session.query(FormSubmission.station_id, FormSubmission.position_id, FormSubmission.stream_number)
            .filter(FormSubmission.station_id.in_(station_ids))
            .filter(FormSubmission.status.in_(TALLIED_STATUSES))
            .filter(FormSubmission.form_type.like("%A"))
        ):
            counted[(station_id, position_id)].add(stream)
    streams = dict(db.session.query(PollingStation.id, PollingStation.stream_count).filter(PollingStation.id.in_(station_ids))) if station_ids else {}

    latest = {}  # (agent, position) -> (status, uploaded_at), newest first
    overall_latest = {}
    for agent_id, position_id, status, uploaded_at in (
        db.session.query(FormSubmission.agent_id, FormSubmission.position_id, FormSubmission.status, FormSubmission.uploaded_at)
        .filter(FormSubmission.agent_id.in_(agent_ids))
        .order_by(FormSubmission.uploaded_at.desc())
    ):
        latest.setdefault((agent_id, position_id), (status, uploaded_at))
        overall_latest.setdefault(agent_id, (status, uploaded_at))

    last_check_in = {}
    for agent_id, kind, created_at in (
        db.session.query(AgentCheckIn.agent_id, AgentCheckIn.kind, AgentCheckIn.created_at)
        .filter(AgentCheckIn.agent_id.in_(agent_ids))
        .order_by(AgentCheckIn.created_at.desc())
    ):
        last_check_in.setdefault(agent_id, {"kind": kind, "created_at": created_at.isoformat()})

    for a in agents:
        rows = []
        for p in a.positions:
            expected = max(streams.get(a.assigned_station_id, 1) or 1, 1) if a.assigned_station_id else 1
            got = len(counted.get((a.assigned_station_id, p.id), ()))
            mine = latest.get((a.id, p.id))
            if got >= expected:
                status = "counted"
            elif got:
                status = "partial"
            elif mine and mine[0] in IN_PROGRESS_STATUSES:
                status = "in_progress"
            elif mine and mine[0] in PROBLEM_STATUSES:
                status = "problem"
            else:
                status = "missing"
            rows.append({
                "position_id": str(p.id),
                "position_name": p.name,
                "streams_expected": expected,
                "streams_counted": min(got, expected),
                "status": status,
                "my_latest_status": mine[0] if mine else None,
                "my_latest_at": mine[1].isoformat() if mine and mine[1] else None,
            })
        expected_total = sum(r["streams_expected"] for r in rows)
        counted_total = sum(r["streams_counted"] for r in rows)
        last = overall_latest.get(a.id)
        out[a.id] = {
            "coverage": rows,
            "forms_expected": expected_total,
            "forms_counted": counted_total,
            "latest_submission_status": last[0] if last else None,
            "latest_submission_at": last[1].isoformat() if last and last[1] else None,
            # Fully counted — every assigned race, every stream. Used to be
            # "latest upload of anything counted".
            "has_tallied_submission": expected_total > 0 and counted_total >= expected_total,
            "last_check_in": last_check_in.get(a.id),
        }
    return out


# --------------------------------------------------------------------------
# Campaign manager scorecard
# --------------------------------------------------------------------------


def campaign_manager_scorecard(aspirant_id: str | None) -> list[dict]:
    """One row per campaign manager (the aspirant's own, or every one for an
    admin): recruitment, readiness, delivery and quality of their agents."""
    q = Agent.query.filter(Agent.role == "campaign_manager")
    if aspirant_id:
        q = q.filter(Agent.aspirant_id == aspirant_id)
    cms = q.order_by(Agent.full_name).all()
    if not cms:
        return []
    cm_ids = [c.id for c in cms]

    agents = Agent.query.filter(Agent.role == "agent", Agent.assigned_by.in_(cm_ids)).all()
    by_cm = defaultdict(list)
    for a in agents:
        by_cm[a.assigned_by].append(a)
    coverage = agent_coverage(agents)

    agent_ids = [a.id for a in agents]
    check_ins = defaultdict(set)
    practiced = set()
    subs_by_agent = defaultdict(list)
    if agent_ids:
        for agent_id, kind, passed in db.session.query(AgentCheckIn.agent_id, AgentCheckIn.kind, AgentCheckIn.passed).filter(
            AgentCheckIn.agent_id.in_(agent_ids)
        ):
            check_ins[agent_id].add(kind)
            if kind == "practice_upload" and passed:
                practiced.add(agent_id)
        for agent_id, status, warnings, uploaded_at in db.session.query(
            FormSubmission.agent_id, FormSubmission.status, FormSubmission.warnings, FormSubmission.uploaded_at
        ).filter(FormSubmission.agent_id.in_(agent_ids)).filter(FormSubmission.status != "draft"):
            subs_by_agent[agent_id].append((status, warnings, uploaded_at))

    _, polls_close = _election_times()
    out = []
    for cm in cms:
        team = by_cm.get(cm.id, [])
        subs = [s for a in team for s in subs_by_agent.get(a.id, [])]
        flagged = sum(1 for status, warnings, _ in subs if status in PROBLEM_STATUSES or warnings)
        delays = [
            (uploaded - polls_close).total_seconds() / 60
            for status, _, uploaded in subs
            if polls_close and uploaded and status in TALLIED_STATUSES and uploaded >= polls_close
        ]
        assigned = [a for a in team if a.assigned_station_id and a.positions]
        out.append({
            "id": str(cm.id),
            "full_name": cm.full_name,
            "phone_number": cm.phone_number,
            "activated": cm.activated_at is not None,
            "last_seen_at": cm.last_seen_at.isoformat() if cm.last_seen_at else None,
            "agents_total": len(team),
            "agents_assigned": len(assigned),
            "agents_practiced": sum(1 for a in team if a.id in practiced),
            "agents_checked_in": sum(1 for a in team if check_ins[a.id] & set(CHECKED_IN_KINDS)),
            "stations_covered": len({a.assigned_station_id for a in assigned}),
            "forms_expected": sum(coverage[a.id]["forms_expected"] for a in team),
            "forms_counted": sum(coverage[a.id]["forms_counted"] for a in team),
            "submissions": len(subs),
            "submissions_flagged": flagged,
            "flag_rate": round(100 * flagged / len(subs), 1) if subs else None,
            "median_minutes_after_close": round(median(delays)) if delays else None,
        })
    return out
