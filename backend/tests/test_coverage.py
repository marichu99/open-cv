"""Campaign visibility: per-position agent coverage, the station coverage
drill-down, the campaign manager scorecard, immediate session revocation,
aspirant reassignment + assignment history, check-ins and notifications."""

import io
import uuid
from datetime import datetime, timezone

import pytest
from flask_jwt_extended import create_access_token
from PIL import Image

from app.extensions import db
from app.models import (
    Agent,
    Candidate,
    ElectivePosition,
    FormSubmission,
    Notification,
    PollingStation,
    VoteRecord,
    Ward,
)


def _token(app, agent_id):
    with app.app_context():
        agent = db.session.get(Agent, agent_id)
        return create_access_token(
            identity=str(agent.id),
            additional_claims={"role": agent.effective_role, "full_name": agent.full_name, "tv": agent.token_version},
        )


def _h(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def campaign(app, geo):
    """Aspirant running for Governor of Nyamira; one activated campaign
    manager under them; one field agent posted to the fixture station
    tracking Governor + Senator. A second, unstaffed station sits in a
    second ward of the same constituency."""
    with app.app_context():
        now = datetime.now(timezone.utc)
        governor = geo["positions"]["governor"]
        candidate = Candidate(position_id=governor, county_id=geo["county_id"], full_name="ASPIRANT ONE", normalized_name="ASPIRANT ONE")
        rival = Candidate(position_id=governor, county_id=geo["county_id"], full_name="RIVAL TWO", normalized_name="RIVAL TWO")
        db.session.add_all([candidate, rival])
        db.session.flush()

        aspirant = Agent(full_name="Aspirant One", phone_number="+254700100001", role="aspirant", candidate_id=candidate.id, activated_at=now)
        db.session.add(aspirant)
        db.session.flush()
        cm = Agent(full_name="Manager A", phone_number="+254700100002", role="campaign_manager", aspirant_id=aspirant.id, activated_at=now)
        cm2 = Agent(full_name="Manager B", phone_number="+254700100003", role="campaign_manager", aspirant_id=aspirant.id, activated_at=now)
        db.session.add_all([cm, cm2])
        db.session.flush()

        agent = Agent(full_name="Field Agent", phone_number="+254700100004", role="agent", assigned_by=cm.id, assigned_station_id=geo["station_id"])
        agent.positions = [db.session.get(ElectivePosition, governor), db.session.get(ElectivePosition, geo["positions"]["senator"])]
        db.session.add(agent)

        ward2 = Ward(constituency_id=geo["constituency_id"], name="Second Ward")
        db.session.add(ward2)
        db.session.flush()
        station2 = PollingStation(ward_id=ward2.id, name="Unstaffed Primary")
        db.session.add(station2)
        db.session.commit()
        return {
            **geo,
            "aspirant": str(aspirant.id),
            "cm": str(cm.id),
            "cm2": str(cm2.id),
            "agent": str(agent.id),
            "candidate": str(candidate.id),
            "rival": str(rival.id),
            "station2": str(station2.id),
            "ward2": str(ward2.id),
        }


def _counted_submission(app, c, position_name="governor", form="37A", votes=None, status="auto_approved", warnings=None):
    with app.app_context():
        s = FormSubmission(
            station_id=c["station_id"],
            agent_id=c["agent"],
            position_id=c["positions"][position_name],
            form_type=form,
            image_path="x.jpg",
            image_sha256=uuid.uuid4().hex,
            status=status,
            stream_number=1,
            finalized_at=datetime.now(timezone.utc),
            warnings=warnings or [],
        )
        db.session.add(s)
        db.session.flush()
        for cid, n in (votes or {}).items():
            db.session.add(VoteRecord(submission_id=s.id, candidate_id=cid, votes_detected=n, field_confidence=99))
        db.session.commit()
        return str(s.id)


# --- 1. per-position coverage ----------------------------------------------


def test_agent_coverage_is_per_position_not_latest_upload(client, app, campaign):
    _counted_submission(app, campaign, "governor", "37A")
    res = client.get("/api/agents?with_coverage=true", headers=_h(_token(app, campaign["aspirant"])))
    assert res.status_code == 200
    [row] = res.get_json()
    statuses = {r["position_name"]: r["status"] for r in row["coverage"]}
    assert statuses == {"governor": "counted", "senator": "missing"}
    # One of two races in: no longer reported as fully counted.
    assert row["has_tallied_submission"] is False
    assert (row["forms_counted"], row["forms_expected"]) == (1, 2)


def test_agent_coverage_counts_streams(client, app, campaign):
    with app.app_context():
        db.session.get(PollingStation, campaign["station_id"]).stream_count = 2
        db.session.commit()
    _counted_submission(app, campaign, "governor", "37A")
    [row] = client.get("/api/agents?with_coverage=true", headers=_h(_token(app, campaign["cm"]))).get_json()
    governor = next(r for r in row["coverage"] if r["position_name"] == "governor")
    assert governor["status"] == "partial"
    assert (governor["streams_counted"], governor["streams_expected"]) == (1, 2)


# --- 2. coverage drill-down -------------------------------------------------


def test_coverage_regions_rolls_up_station_states(client, app, campaign):
    _counted_submission(app, campaign, "governor", "37A")
    token = _token(app, campaign["aspirant"])

    top = client.get("/api/coverage/regions", headers=_h(token)).get_json()
    assert top["level"] == "constituency"  # a county race opens on its constituencies
    assert top["summary"]["stations_total"] == 2
    assert top["summary"]["states"]["counted"] == 1
    assert top["summary"]["states"]["unstaffed"] == 1
    assert any(a["kind"] == "unstaffed" for a in top["alerts"])

    wards = client.get(
        f"/api/coverage/regions?level=ward&parent_id={campaign['constituency_id']}", headers=_h(token)
    ).get_json()
    assert {w["name"]: w["coverage_pct"] for w in wards["regions"]} == {"Nyansiongo": 100.0, "Second Ward": 0.0}
    assert [c["name"] for c in wards["parent"]] == ["West Mugirango"]

    stations = client.get(
        f"/api/coverage/regions?level=station&parent_id={campaign['ward_id']}", headers=_h(token)
    ).get_json()
    [station] = stations["regions"]
    assert station["state"] == "counted"
    assert [a["full_name"] for a in station["agents"]] == ["Field Agent"]


def test_coverage_hides_colleague_agent_names_from_other_campaign_manager(client, app, campaign):
    stations = client.get(
        f"/api/coverage/regions?level=station&parent_id={campaign['ward_id']}",
        headers=_h(_token(app, campaign["cm2"])),
    ).get_json()
    [station] = stations["regions"]
    # Staffed by the campaign (so not "unstaffed")...
    assert station["state"] == "awaiting"
    # ...but Manager B can't see Manager A's agent by name.
    assert station["agents"] == [] and station["other_agents"] == 1


def test_field_agent_cannot_read_coverage(client, app, campaign):
    res = client.get("/api/coverage/regions", headers=_h(_token(app, campaign["agent"])))
    assert res.status_code == 403


# --- 3. scorecard -----------------------------------------------------------


def test_campaign_manager_scorecard(client, app, campaign):
    _counted_submission(app, campaign, "governor", "37A", warnings=["arithmetic off"])
    rows = client.get("/api/coverage/campaign-managers", headers=_h(_token(app, campaign["aspirant"]))).get_json()
    a = next(r for r in rows if r["full_name"] == "Manager A")
    assert (a["agents_total"], a["agents_assigned"], a["forms_counted"], a["forms_expected"]) == (1, 1, 1, 2)
    assert a["submissions_flagged"] == 1 and a["flag_rate"] == 100.0
    b = next(r for r in rows if r["full_name"] == "Manager B")
    assert b["agents_total"] == 0


# --- 4. session revocation --------------------------------------------------


def test_suspending_campaign_manager_revokes_existing_token_immediately(client, app, campaign):
    cm_token = _token(app, campaign["cm"])
    assert client.get("/api/agents", headers=_h(cm_token)).status_code == 200

    res = client.patch(
        f"/api/agents/{campaign['cm']}/activation", json={"activated": False}, headers=_h(_token(app, campaign["aspirant"]))
    )
    assert res.status_code == 200
    assert client.get("/api/agents", headers=_h(cm_token)).status_code == 401


def test_revoke_sessions_signs_agent_out(client, app, campaign):
    agent_token = _token(app, campaign["agent"])
    assert client.get("/api/auth/me", headers=_h(agent_token)).status_code == 200
    res = client.post(f"/api/agents/{campaign['agent']}/revoke-sessions", headers=_h(_token(app, campaign["cm"])))
    assert res.status_code == 200
    assert client.get("/api/auth/me", headers=_h(agent_token)).status_code == 401


def test_other_campaign_manager_cannot_revoke(client, app, campaign):
    res = client.post(f"/api/agents/{campaign['agent']}/revoke-sessions", headers=_h(_token(app, campaign["cm2"])))
    assert res.status_code == 404


def test_tokens_minted_before_token_versions_still_work(client, app, campaign):
    with app.app_context():
        legacy = create_access_token(identity=campaign["agent"], additional_claims={"role": "agent"})
    assert client.get("/api/auth/me", headers=_h(legacy)).status_code == 200


def test_requests_record_last_seen(client, app, campaign):
    client.get("/api/auth/me", headers=_h(_token(app, campaign["agent"])))
    with app.app_context():
        assert db.session.get(Agent, campaign["agent"]).last_seen_at is not None


# --- 6. aspirant reassignment + history -------------------------------------


def test_aspirant_moves_agent_to_another_campaign_manager_and_it_is_logged(client, app, campaign):
    token = _token(app, campaign["aspirant"])
    res = client.patch(
        f"/api/agents/{campaign['agent']}/assignment",
        json={"campaign_manager_id": campaign["cm2"], "assigned_station_id": None},
        headers=_h(token),
    )
    assert res.status_code == 200, res.get_json()
    assert res.get_json()["assigned_by"] == campaign["cm2"]

    log = client.get(f"/api/agents/{campaign['agent']}/assignment-log", headers=_h(token)).get_json()
    assert len(log) == 1
    assert log[0]["old_campaign_manager_name"] == "Manager A"
    assert log[0]["new_campaign_manager_name"] == "Manager B"
    assert log[0]["old_station_name"] == "Nyansiongo Pri Stream 1"
    assert log[0]["new_station_name"] is None
    assert log[0]["actor_name"] == "Aspirant One"


def test_campaign_manager_cannot_transfer_agents(client, app, campaign):
    res = client.patch(
        f"/api/agents/{campaign['agent']}/assignment",
        json={"campaign_manager_id": campaign["cm2"]},
        headers=_h(_token(app, campaign["cm"])),
    )
    assert res.status_code == 403


def test_unchanged_assignment_writes_no_log(client, app, campaign):
    token = _token(app, campaign["cm"])
    client.patch(f"/api/agents/{campaign['agent']}/assignment", json={"assigned_station_id": campaign["station_id"]}, headers=_h(token))
    assert client.get(f"/api/agents/{campaign['agent']}/assignment-log", headers=_h(token)).get_json() == []


# --- 4. check-ins and practice uploads --------------------------------------


def test_check_in_and_practice_upload(client, app, campaign):
    token = _token(app, campaign["agent"])
    res = client.post("/api/field/check-ins", json={"kind": "arrived", "latitude": -0.56, "longitude": 34.93}, headers=_h(token))
    assert res.status_code == 201
    assert client.post("/api/field/check-ins", json={"kind": "nonsense"}, headers=_h(token)).status_code == 400

    img = Image.new("RGB", (900, 1200), "white")
    for x in range(0, 900, 30):
        for y in range(0, 1200, 4):
            img.putpixel((x, y), (0, 0, 0))
    good = io.BytesIO()
    img.save(good, "JPEG")
    good.seek(0)
    ok = client.post("/api/field/practice-upload", data={"image": (good, "form.jpg")}, headers=_h(token), content_type="multipart/form-data")
    assert ok.status_code == 201 and ok.get_json()["passed"] is True

    tiny = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(tiny, "JPEG")
    tiny.seek(0)
    bad = client.post("/api/field/practice-upload", data={"image": (tiny, "t.jpg")}, headers=_h(token), content_type="multipart/form-data")
    assert bad.get_json()["passed"] is False and "too small" in bad.get_json()["note"]

    rows = client.get("/api/agents?with_coverage=true", headers=_h(_token(app, campaign["cm"]))).get_json()
    assert rows[0]["last_check_in"]["kind"] == "practice_upload"

    cms = client.get("/api/coverage/campaign-managers", headers=_h(_token(app, campaign["aspirant"]))).get_json()
    a = next(r for r in cms if r["full_name"] == "Manager A")
    assert a["agents_checked_in"] == 1 and a["agents_practiced"] == 1


# --- 5. notifications --------------------------------------------------------


def test_flagged_submission_notifies_campaign_manager_and_aspirant(app, campaign):
    from app.services import notifications

    sid = _counted_submission(app, campaign, warnings=["Extracted candidate votes don't add up"])
    with app.app_context():
        notifications.submission_flagged(db.session.get(FormSubmission, sid))
        recipients = {str(n.recipient_id) for n in Notification.query.all()}
    assert recipients == {campaign["cm"], campaign["aspirant"]}


def test_notifications_list_and_mark_read(client, app, campaign):
    from app.services import notifications

    sid = _counted_submission(app, campaign, warnings=["low confidence"])
    with app.app_context():
        notifications.submission_flagged(db.session.get(FormSubmission, sid))
    token = _token(app, campaign["cm"])
    body = client.get("/api/notifications", headers=_h(token)).get_json()
    assert body["unread"] == 1 and body["items"][0]["kind"] == "submission_flagged"
    client.post("/api/notifications/read", json={}, headers=_h(token))
    assert client.get("/api/notifications", headers=_h(token)).get_json()["unread"] == 0
    # Never someone else's.
    assert client.get("/api/notifications", headers=_h(_token(app, campaign["cm2"]))).get_json()["items"] == []


# --- public results map ----------------------------------------------------------


def test_results_map_includes_silent_regions_and_leader(client, app, campaign):
    _counted_submission(app, campaign, votes={campaign["candidate"]: 120, campaign["rival"]: 80})
    res = client.get(
        f"/api/tally/map?position_id={campaign['positions']['governor']}&scope_id={campaign['county_id']}&level=ward&parent_id={campaign['constituency_id']}"
    )
    assert res.status_code == 200, res.get_json()
    body = res.get_json()
    by_name = {r["name"]: r for r in body["regions"]}
    assert by_name["Nyansiongo"]["leader_id"] == campaign["candidate"]
    assert by_name["Nyansiongo"]["stations_reported"] == 1
    assert by_name["Second Ward"]["stations_reported"] == 0 and by_name["Second Ward"]["leader_id"] is None
    assert [p["name"] for p in body["parent"]] == ["West Mugirango"]

    top = client.get(f"/api/tally/map?position_id={campaign['positions']['governor']}&scope_id={campaign['county_id']}").get_json()
    assert top["level"] == "constituency"
    assert top["regions"][0]["total_votes"] == 200
