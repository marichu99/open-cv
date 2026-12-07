from datetime import datetime, timezone
import io

from tests.conftest import agent_signup, ensure_hierarchy, fake_image_bytes, fake_pdf_bytes


def _login_agent(
    client, app, phone="+254722000111", position_name="woman_representative", geo=None, station_id=None
):
    reg = client.post(
        "/api/auth/agents/register",
        json=agent_signup(ensure_hierarchy(client.application), full_name="J. Nyaboke", phone_number=phone),
    )
    otp = reg.get_json()["debug_otp"]
    verify = client.post("/api/auth/agents/verify", json={"phone_number": phone, "code": otp})
    token = verify.get_json()["access_token"]
    agent_id = verify.get_json()["agent"]["id"]

    position_id = None
    # A campaign manager assigns these in the real flow (see api/agents.py) —
    # set them directly here so submission tests don't need the full RBAC
    # dance. Station AND position, because create_draft now enforces both:
    # an agent may only submit for the station they were posted to.
    if geo:
        from app.extensions import db
        from app.models import Agent, ElectivePosition

        position_id = geo["positions"][position_name]
        with app.app_context():
            agent = db.session.get(Agent, agent_id)
            agent.positions = [db.session.get(ElectivePosition, position_id)]
            agent.assigned_station_id = station_id or geo["station_id"]
            db.session.commit()

    return token, position_id


def _auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_draft_then_finalize_auto_approves_when_confident(client, app, geo, monkeypatch):
    token, position_id = _login_agent(client, app, geo=geo)

    # Force a clean, high-confidence, arithmetically-consistent extraction.
    from app.services import cv_pipeline

    class CleanMock(cv_pipeline.MockExtractionService):
        def extract(self, image_path, position, declared_form_type):
            result = super().extract(image_path, position, declared_form_type)
            for v in result.votes:
                v.confidence = 0.97
            result.total_votes_confidence = 0.97
            result.rejected_ballots_confidence = 0.97
            result.warnings = []
            # Valid votes cast = sum of candidates alone — rejected ballots
            # are a separate printed count, not added on top (see
            # api/submissions.py's _arithmetic_ok).
            result.total_votes_cast = sum(v.votes for v in result.votes)
            return result

    from app.services import extraction as extraction_api

    monkeypatch.setattr(extraction_api, "get_extraction_service", lambda backend: CleanMock())

    resp = client.post(
        "/api/submissions/draft",
        data={
            "station_id": geo["station_id"],
            "position_id": position_id,
            "image": (fake_image_bytes(), "form.jpg"),
        },
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 202
    submission = resp.get_json()
    assert submission["status"] == "draft"
    assert submission["form_type"] == "39A"  # woman_representative's form series + station-level letter
    assert len(submission["vote_records"]) == 4  # MockExtractionService's fixed candidate names

    final = client.post(f"/api/submissions/{submission['id']}/finalize", headers=_auth_headers(token))
    assert final.status_code == 200
    assert final.get_json()["status"] == "auto_approved"


def test_submission_requires_assigned_position(client, app):
    token, _ = _login_agent(client, app)  # no geo -> no position assigned
    resp = client.post(
        "/api/submissions/draft",
        data={"station_id": "00000000-0000-0000-0000-000000000000", "image": (fake_image_bytes(), "form.jpg")},
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 403


def test_submission_rejects_position_not_assigned_to_agent(client, app, geo):
    token, _ = _login_agent(client, app, geo=geo, position_name="woman_representative")
    other_position_id = geo["positions"]["president"]
    resp = client.post(
        "/api/submissions/draft",
        data={
            "station_id": geo["station_id"],
            "position_id": other_position_id,
            "image": (fake_image_bytes(), "form.jpg"),
        },
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 403


def test_agent_with_multiple_positions_picks_one_per_upload(client, app, geo):
    from app.extensions import db
    from app.models import Agent, ElectivePosition

    token, _ = _login_agent(client, app, geo=geo, position_name="woman_representative")
    president_id = geo["positions"]["president"]

    # simulate the campaign manager assigning a second race to the same agent
    with app.app_context():
        agent = Agent.query.filter_by(phone_number="+254722000111").first()
        agent.positions = list(agent.positions) + [db.session.get(ElectivePosition, president_id)]
        db.session.commit()

    resp = client.post(
        "/api/submissions/draft",
        data={
            "station_id": geo["station_id"],
            "position_id": president_id,
            "image": (fake_image_bytes(), "form.jpg"),
        },
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 202
    assert resp.get_json()["form_type"] == "34A"  # president's series, not woman_representative's


def test_duplicate_exact_image_rejected_after_confirmation(client, app, geo):
    """Only a *confirmed* (finalized) submission protects an image from
    re-upload — see test_retaking_an_unconfirmed_draft_replaces_it_instead_of_blocking
    for why a still-draft one doesn't."""
    token, position_id = _login_agent(client, app, geo=geo)
    payload = {"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")}
    first = client.post(
        "/api/submissions/draft", data=payload, headers=_auth_headers(token), content_type="multipart/form-data"
    )
    assert first.status_code == 202
    final = client.post(f"/api/submissions/{first.get_json()['id']}/finalize", headers=_auth_headers(token))
    assert final.status_code == 200

    payload2 = {"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")}
    second = client.post(
        "/api/submissions/draft", data=payload2, headers=_auth_headers(token), content_type="multipart/form-data"
    )
    assert second.status_code == 409


def test_retaking_an_unconfirmed_draft_replaces_it_instead_of_blocking(client, app, geo):
    """A draft is only "uploaded" once /finalize is called (see api/submissions.py's
    create_draft) — hitting Retake in the UI, or re-uploading the exact same
    photo before ever confirming it, must not permanently occupy the
    (station_id, form_type, image_sha256) DB slot forever."""
    token, position_id = _login_agent(client, app, geo=geo)
    payload = {"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")}
    first = client.post(
        "/api/submissions/draft", data=payload, headers=_auth_headers(token), content_type="multipart/form-data"
    )
    assert first.status_code == 202
    first_id = first.get_json()["id"]

    payload2 = {"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")}
    second = client.post(
        "/api/submissions/draft", data=payload2, headers=_auth_headers(token), content_type="multipart/form-data"
    )
    assert second.status_code == 202
    assert second.get_json()["id"] != first_id

    assert client.get(f"/api/submissions/{first_id}", headers=_auth_headers(token)).status_code == 404


def test_retaking_a_submission_that_failed_extraction_also_replaces_it(client, app, geo):
    """Real bug: a submission that failed extraction (blank photo, location
    mismatch, etc — status "extraction_failed") permanently occupied the
    (station_id, form_type, image_sha256) DB slot, so re-uploading the exact
    same photo afterward (e.g. after the underlying cause is fixed) was
    blocked with a misleading 409 "already uploaded" — even though nothing
    was ever actually, successfully uploaded for this station/form."""
    token, position_id = _login_agent(client, app, geo=geo)
    payload = {"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")}
    first = client.post(
        "/api/submissions/draft", data=payload, headers=_auth_headers(token), content_type="multipart/form-data"
    )
    first_id = first.get_json()["id"]

    from app.extensions import db
    from app.models import FormSubmission

    with app.app_context():
        submission = db.session.get(FormSubmission, first_id)
        submission.status = "extraction_failed"
        db.session.commit()

    payload2 = {"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")}
    second = client.post(
        "/api/submissions/draft", data=payload2, headers=_auth_headers(token), content_type="multipart/form-data"
    )
    assert second.status_code == 202
    assert second.get_json()["id"] != first_id
    assert client.get(f"/api/submissions/{first_id}", headers=_auth_headers(token)).status_code == 404


def test_retaking_a_submission_still_stuck_processing_also_replaces_it(client, app, geo):
    """The synchronous test environment resolves extraction inline, so it
    never naturally leaves a row sitting at "processing" — this simulates
    the one real-world case that can't otherwise be exercised here: a
    Cloud Task still in flight when the agent retakes the same photo."""
    token, position_id = _login_agent(client, app, geo=geo)
    payload = {"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")}
    first = client.post(
        "/api/submissions/draft", data=payload, headers=_auth_headers(token), content_type="multipart/form-data"
    )
    first_id = first.get_json()["id"]

    from app.extensions import db
    from app.models import FormSubmission

    with app.app_context():
        submission = db.session.get(FormSubmission, first_id)
        submission.status = "processing"
        db.session.commit()

    payload2 = {"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")}
    second = client.post(
        "/api/submissions/draft", data=payload2, headers=_auth_headers(token), content_type="multipart/form-data"
    )
    assert second.status_code == 202
    assert second.get_json()["id"] != first_id
    assert client.get(f"/api/submissions/{first_id}", headers=_auth_headers(token)).status_code == 404


def test_draft_rejected_when_form_header_doesnt_match_selected_station(client, app, geo, monkeypatch):
    """The station picker and the form the agent actually photographed are
    two independent things the UI can't otherwise reconcile — this is the
    one server-side guard against uploading a real form to the wrong
    station in the dropdown."""
    token, position_id = _login_agent(client, app, geo=geo)

    from app.services import cv_pipeline
    from app.services import extraction as extraction_api

    class WrongStationMock(cv_pipeline.MockExtractionService):
        def extract(self, image_path, position, declared_form_type):
            result = super().extract(image_path, position, declared_form_type)
            result.detected_location = cv_pipeline.DetectedLocation(
                county="Nyamira", constituency="Borabu", ward="Kiabonyoru",
                polling_station="Some Other Primary School",
            )
            return result

    monkeypatch.setattr(extraction_api, "get_extraction_service", lambda backend: WrongStationMock())

    resp = client.post(
        "/api/submissions/draft",
        data={"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")},
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 202
    body = resp.get_json()
    assert body["status"] == "extraction_failed"
    warnings_text = " ".join(body["warnings"])
    assert "constituency" in warnings_text
    assert "ward" in warnings_text

    # Unlike a blank photo (rejected synchronously, no row ever created), a
    # location mismatch can only be detected after extraction runs — so the
    # row exists, just resolved to extraction_failed instead of draft.
    from app.models import FormSubmission

    with app.app_context():
        assert FormSubmission.query.count() == 1


def test_draft_succeeds_when_form_header_matches_selected_station(client, app, geo, monkeypatch):
    token, position_id = _login_agent(client, app, geo=geo)

    from app.services import cv_pipeline
    from app.services import extraction as extraction_api

    class MatchingStationMock(cv_pipeline.MockExtractionService):
        def extract(self, image_path, position, declared_form_type):
            result = super().extract(image_path, position, declared_form_type)
            result.detected_location = cv_pipeline.DetectedLocation(
                county="NYAMIRA", constituency="WEST MUGIRANGO", ward="NYANSIONGO",
                polling_station="Nyansiongo Pri Stream 1",
            )
            return result

    monkeypatch.setattr(extraction_api, "get_extraction_service", lambda backend: MatchingStationMock())

    resp = client.post(
        "/api/submissions/draft",
        data={"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")},
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 202


def test_draft_rejected_when_form_is_for_a_different_race_than_declared(client, app, geo, monkeypatch):
    """Real bug: an agent assigned to more than one position picks the wrong
    one from the upload dropdown — e.g. selects President but the photo is
    actually a Woman Representative form. Nothing about the station/location
    would catch that (the form's own header can match the right station
    just fine), so candidates would otherwise get silently filed under the
    wrong race with real vote totals attached to them."""
    token, position_id = _login_agent(client, app, geo=geo, position_name="woman_representative")

    from app.services import cv_pipeline
    from app.services import extraction as extraction_api

    class WrongRaceMock(cv_pipeline.MockExtractionService):
        def extract(self, image_path, position, declared_form_type):
            result = super().extract(image_path, position, declared_form_type)
            result.detected_position = "president"
            return result

    monkeypatch.setattr(extraction_api, "get_extraction_service", lambda backend: WrongRaceMock())

    resp = client.post(
        "/api/submissions/draft",
        data={"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")},
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 202
    body = resp.get_json()
    assert body["status"] == "extraction_failed"
    warnings_text = " ".join(body["warnings"])
    assert "President" in warnings_text
    assert "Woman Representative" in warnings_text

    # No candidates/vote records were created for the wrong race — the
    # mismatch is caught before get_or_create_candidate ever runs.
    from app.models import Candidate

    with app.app_context():
        assert Candidate.query.count() == 0


def test_draft_succeeds_when_detected_race_matches_declared(client, app, geo, monkeypatch):
    token, position_id = _login_agent(client, app, geo=geo, position_name="woman_representative")

    from app.services import cv_pipeline
    from app.services import extraction as extraction_api

    class MatchingRaceMock(cv_pipeline.MockExtractionService):
        def extract(self, image_path, position, declared_form_type):
            result = super().extract(image_path, position, declared_form_type)
            result.detected_position = "woman_representative"
            return result

    monkeypatch.setattr(extraction_api, "get_extraction_service", lambda backend: MatchingRaceMock())

    resp = client.post(
        "/api/submissions/draft",
        data={"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")},
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 202
    assert resp.get_json()["status"] == "draft"


def test_pdf_upload_is_converted_to_image(client, app, geo):
    token, position_id = _login_agent(client, app, geo=geo)
    resp = client.post(
        "/api/submissions/draft",
        data={
            "station_id": geo["station_id"],
            "position_id": position_id,
            "image": (fake_pdf_bytes(), "form.pdf"),
        },
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 202
    submission = resp.get_json()
    assert submission["image_url"].endswith("/image")

    image = client.get(f"/api/submissions/{submission['id']}/image", headers=_auth_headers(token))
    assert image.status_code == 200
    assert image.data[:3] == b"\xff\xd8\xff"  # stored as JPEG, not the original PDF bytes


def test_public_image_available_once_a_submission_is_tallied(client, app, geo, monkeypatch):
    """The by-station dashboard is public and unauthenticated (tally.py has
    no @jwt_required anywhere), so the "download form" button next to it
    must work with no token — but only once a submission actually counts
    toward the public tally, matching exactly what votes_by_station()
    already shows."""
    from app.services import cv_pipeline, extraction as extraction_api

    class CleanMock(cv_pipeline.MockExtractionService):
        def extract(self, image_path, position, declared_form_type):
            result = super().extract(image_path, position, declared_form_type)
            for v in result.votes:
                v.confidence = 0.97
            result.total_votes_confidence = 0.97
            result.rejected_ballots_confidence = 0.97
            result.warnings = []
            # Valid votes cast = sum of candidates alone — rejected ballots
            # are a separate printed count, not added on top (see
            # api/submissions.py's _arithmetic_ok).
            result.total_votes_cast = sum(v.votes for v in result.votes)
            return result

    monkeypatch.setattr(extraction_api, "get_extraction_service", lambda backend: CleanMock())

    token, position_id = _login_agent(client, app, geo=geo)
    draft = client.post(
        "/api/submissions/draft",
        data={"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")},
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    submission_id = draft.get_json()["id"]

    # Not tallied yet (still a draft) — no auth header on any of these
    # requests, since the whole point is that this route needs none.
    still_draft = client.get(f"/api/submissions/{submission_id}/public-image")
    assert still_draft.status_code == 404

    final = client.post(f"/api/submissions/{submission_id}/finalize", headers=_auth_headers(token))
    assert final.get_json()["status"] == "auto_approved"

    public = client.get(f"/api/submissions/{submission_id}/public-image")
    assert public.status_code == 200
    assert public.data == b"fake-jpeg-bytes-for-testing"
    assert "attachment" in public.headers["Content-Disposition"]


def test_public_image_404s_for_a_nonexistent_submission(client, app):
    resp = client.get("/api/submissions/00000000-0000-0000-0000-000000000000/public-image")
    assert resp.status_code == 404


def test_invalid_pdf_upload_is_rejected(client, app, geo):
    token, position_id = _login_agent(client, app, geo=geo)
    resp = client.post(
        "/api/submissions/draft",
        data={
            "station_id": geo["station_id"],
            "position_id": position_id,
            "image": (io.BytesIO(b"not-a-real-pdf"), "form.pdf"),
        },
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400


def test_blank_photo_rejected_before_ever_calling_extraction(client, app, geo, monkeypatch):
    """A solid-color/near-blank photo can't contain a legible form no
    matter what — it should be rejected locally, without spending an
    extraction-service call finding that out."""
    token, position_id = _login_agent(client, app, geo=geo)

    from app.services import extraction as extraction_api

    calls = []
    monkeypatch.setattr(
        extraction_api, "get_extraction_service",
        lambda backend: calls.append(backend) or None,
    )

    from PIL import Image

    blank = io.BytesIO()
    Image.new("L", (300, 300), 255).save(blank, format="PNG")
    blank.seek(0)

    resp = client.post(
        "/api/submissions/draft",
        data={"station_id": geo["station_id"], "position_id": position_id, "image": (blank, "blank.png")},
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 422
    assert "blank" in resp.get_json()["error"].lower()
    assert calls == []  # extraction was never reached


def test_admin_can_no_longer_override_a_finalized_submission(client, app, geo):
    """The agent's confirmation is final (see api/review.py): an admin can
    only resolve duplicates, never rewrite figures or approve over the
    agent. Used to assert the opposite, before that veto was removed."""
    token, position_id = _login_agent(client, app, geo=geo)
    resp = client.post(
        "/api/submissions/draft",
        data={"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")},
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    submission = resp.get_json()
    submission_id = submission["id"]
    client.post(f"/api/submissions/{submission_id}/finalize", headers=_auth_headers(token))

    # Seed an admin account directly and sign in via OTP, same as everyone else.
    from app.extensions import db
    from app.models import Agent

    admin = Agent(full_name="Admin", phone_number="+254700009999", role="admin", email="admin.fixture@example.com", activated_at=datetime.now(timezone.utc))
    db.session.add(admin)
    db.session.commit()

    otp_req = client.post("/api/auth/agents/otp/request", json={"phone_number": "+254700009999"})
    otp = otp_req.get_json()["debug_otp"]
    login = client.post("/api/auth/agents/verify", json={"phone_number": "+254700009999", "code": otp})
    admin_token = login.get_json()["access_token"]

    candidate_id = submission["vote_records"][0]["candidate_id"]
    review = client.post(
        f"/api/submissions/{submission_id}/review",
        json={"action": "approve", "corrections": [{"candidate_id": candidate_id, "votes_corrected": 500}]},
        headers=_auth_headers(admin_token),
    )
    assert review.status_code == 400
    assert "can no longer correct vote figures" in review.get_json()["error"]

    after = client.get(f"/api/submissions/{submission_id}", headers=_auth_headers(admin_token)).get_json()
    assert after["status"] == "auto_approved"
    untouched = next(v for v in after["vote_records"] if v["candidate_id"] == candidate_id)
    assert untouched["votes_corrected"] is None and untouched["manually_overridden"] is False


def test_agent_can_correct_votes_before_finalize(client, app, geo, monkeypatch):
    """The agent's own extracted-preview edit path — corrections are applied
    the same way a coordinator's review corrections are, just before the
    submission ever leaves draft status."""
    token, position_id = _login_agent(client, app, geo=geo)

    from app.services import cv_pipeline
    from app.services import extraction as extraction_api

    class CleanMock(cv_pipeline.MockExtractionService):
        def extract(self, image_path, position, declared_form_type):
            result = super().extract(image_path, position, declared_form_type)
            for v in result.votes:
                v.confidence = 0.97
            result.warnings = []
            # Valid votes cast = sum of candidates alone — rejected ballots
            # are a separate printed count, not added on top (see
            # api/submissions.py's _arithmetic_ok).
            result.total_votes_cast = sum(v.votes for v in result.votes)
            return result

    monkeypatch.setattr(extraction_api, "get_extraction_service", lambda backend: CleanMock())
    resp = client.post(
        "/api/submissions/draft",
        data={"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")},
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    submission = resp.get_json()
    candidate_id = submission["vote_records"][0]["candidate_id"]
    original_votes = submission["vote_records"][0]["votes_detected"]
    corrected_votes = original_votes + 25

    final = client.post(
        f"/api/submissions/{submission['id']}/finalize",
        json={"corrections": [{"candidate_id": candidate_id, "votes_corrected": corrected_votes}]},
        headers=_auth_headers(token),
    )
    assert final.status_code == 200
    body = final.get_json()
    corrected = next(v for v in body["vote_records"] if v["candidate_id"] == candidate_id)
    assert corrected["effective_votes"] == corrected_votes
    assert corrected["manually_overridden"] is True


def test_second_submission_to_a_station_auto_supersedes_the_first_instead_of_double_counting(client, app, geo):
    """The agent has already seen and can correct the extracted figures
    before confirming, so their confirmation is authoritative — even over an
    earlier submission for the same station. finalize() should immediately
    supersede it (not park the new one in pending_review waiting on a
    coordinator), while making sure the station's votes are never counted
    twice."""
    token, position_id = _login_agent(client, app, geo=geo)

    def upload(image_suffix: bytes):
        data = {
            "station_id": geo["station_id"], "position_id": position_id,
            "image": (io.BytesIO(fake_image_bytes().read() + image_suffix), "form.jpg"),
        }
        resp = client.post(
            "/api/submissions/draft", data=data, headers=_auth_headers(token), content_type="multipart/form-data",
        )
        submission_id = resp.get_json()["id"]
        final = client.post(f"/api/submissions/{submission_id}/finalize", headers=_auth_headers(token))
        return final.get_json()

    first = upload(b"first")
    assert first["status"] == "auto_approved"

    # A second, genuinely different photo for the same station+form — e.g.
    # the agent retook the photo after the first one didn't look right.
    second = upload(b"second")
    assert second["status"] == "auto_approved"
    assert second["duplicate_of"] == first["id"]

    original = client.get(f"/api/submissions/{first['id']}", headers=_auth_headers(token)).get_json()
    assert original["status"] == "duplicate"
    assert original["duplicate_of"] == second["id"]


def test_different_streams_of_the_same_station_both_count_instead_of_superseding(client, app, geo, monkeypatch):
    """A polling station can be split into multiple independent streams
    (separate ballot box, presiding officer, Form 34A) — e.g. a real form
    header reading "... POLLING STATION 3 of 4". Those are genuinely
    additional votes, not corrections of each other, and must not collide
    on the same (station_id, form_type) the way a real retake should."""
    from app.services import cv_pipeline
    from app.services import extraction as extraction_api

    token, position_id = _login_agent(client, app, geo=geo)

    def upload_for_stream(stream_number, image_suffix):
        class StreamMock(cv_pipeline.MockExtractionService):
            def extract(self, image_path, position, declared_form_type):
                result = super().extract(image_path, position, declared_form_type)
                result.detected_location = cv_pipeline.DetectedLocation(stream_number=stream_number, stream_count=4)
                return result

        monkeypatch.setattr(extraction_api, "get_extraction_service", lambda backend: StreamMock())
        data = {
            "station_id": geo["station_id"], "position_id": position_id,
            "image": (io.BytesIO(fake_image_bytes().read() + image_suffix), "form.jpg"),
        }
        resp = client.post(
            "/api/submissions/draft", data=data, headers=_auth_headers(token), content_type="multipart/form-data",
        )
        submission_id = resp.get_json()["id"]
        final = client.post(f"/api/submissions/{submission_id}/finalize", headers=_auth_headers(token))
        return final.get_json()

    first = upload_for_stream(1, b"stream1")
    assert first["status"] == "auto_approved"
    assert first["stream_number"] == 1

    third = upload_for_stream(3, b"stream3")
    assert third["status"] == "auto_approved"
    assert third["stream_number"] == 3
    assert third["duplicate_of"] is None

    # Neither superseded the other.
    refetched_first = client.get(f"/api/submissions/{first['id']}", headers=_auth_headers(token)).get_json()
    assert refetched_first["status"] == "auto_approved"
    assert refetched_first["duplicate_of"] is None

    # Both count toward the tally — station.stream_count also got bumped
    # from the imported default (1) to what the form itself reported (4).
    from app.extensions import db
    from app.models import PollingStation

    with app.app_context():
        station = db.session.get(PollingStation, geo["station_id"])
        assert station.stream_count == 4

    # A genuine retake of stream 1 (same stream_number) still supersedes —
    # confirms the fix didn't loosen real duplicate detection.
    retake = upload_for_stream(1, b"stream1-retake")
    assert retake["status"] == "auto_approved"
    assert retake["duplicate_of"] == first["id"]


def test_coordinator_can_still_resolve_a_legacy_pending_review_duplicate(client, app, geo):
    """Rows already sitting in `pending_review` from before this behavior
    change (or created directly, e.g. a data fix) can still be resolved
    through the review endpoint — approving one supersedes whatever it was
    flagged as a duplicate of."""
    from app.extensions import db
    from app.models import Agent, ElectivePosition, FormSubmission

    token, position_id = _login_agent(client, app, geo=geo)
    resp = client.post(
        "/api/submissions/draft",
        data={"station_id": geo["station_id"], "position_id": position_id, "image": (fake_image_bytes(), "form.jpg")},
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    first = client.post(f"/api/submissions/{resp.get_json()['id']}/finalize", headers=_auth_headers(token)).get_json()
    assert first["status"] == "auto_approved"

    with app.app_context():
        agent_id = db.session.get(FormSubmission, first["id"]).agent_id
        legacy = FormSubmission(
            station_id=geo["station_id"], agent_id=agent_id, position_id=position_id, form_type="34A",
            image_path="x", image_sha256="legacy-dup", status="pending_review", duplicate_of=first["id"],
        )
        db.session.add(legacy)
        db.session.commit()
        legacy_id = str(legacy.id)

    admin = Agent(full_name="Admin", phone_number="+254700009997", role="admin", email="admin3.fixture@example.com", activated_at=datetime.now(timezone.utc))
    db.session.add(admin)
    db.session.commit()
    otp_req = client.post("/api/auth/agents/otp/request", json={"phone_number": "+254700009997"})
    otp = otp_req.get_json()["debug_otp"]
    login = client.post("/api/auth/agents/verify", json={"phone_number": "+254700009997", "code": otp})
    admin_token = login.get_json()["access_token"]

    review = client.post(
        f"/api/submissions/{legacy_id}/review", json={"action": "approve"}, headers=_auth_headers(admin_token),
    )
    assert review.status_code == 200
    assert review.get_json()["status"] == "manually_approved"

    original = client.get(f"/api/submissions/{first['id']}", headers=_auth_headers(admin_token)).get_json()
    assert original["status"] == "duplicate"
    assert original["duplicate_of"] == legacy_id


def test_flagged_submissions_still_count_toward_tally_but_show_in_discrepancies_grid(client, app, geo, monkeypatch):
    """Review no longer gates the tally: a submission counts (`auto_approved`)
    the moment the agent finalizes it, regardless of warnings or confidence.
    `?has_warnings=true` is the "Discrepancies" grid — a monitoring view, not
    an approval queue — and should surface anything the model itself flagged
    as ambiguous *or* that came in under the confidence threshold, while a
    clean, confident submission stays out of it."""
    from app.services import cv_pipeline
    from app.services import extraction as extraction_api

    class FlaggedMock(cv_pipeline.MockExtractionService):
        def extract(self, image_path, position, declared_form_type):
            result = super().extract(image_path, position, declared_form_type)
            for v in result.votes:
                v.confidence = 0.97
            # Valid votes cast = sum of candidates alone — rejected ballots
            # are a separate printed count, not added on top (see
            # api/submissions.py's _arithmetic_ok).
            result.total_votes_cast = sum(v.votes for v in result.votes)
            result.warnings = ["Row 2 of Polling Station Counts is ambiguous — reads as '600' or '000'"]
            return result

    class LowConfidenceMock(cv_pipeline.MockExtractionService):
        def extract(self, image_path, position, declared_form_type):
            result = super().extract(image_path, position, declared_form_type)
            for v in result.votes:
                v.confidence = 0.5
            result.total_votes_confidence = 0.5
            # Valid votes cast = sum of candidates alone — rejected ballots
            # are a separate printed count, not added on top (see
            # api/submissions.py's _arithmetic_ok).
            result.total_votes_cast = sum(v.votes for v in result.votes)
            result.warnings = []
            return result

    class CleanMock(cv_pipeline.MockExtractionService):
        def extract(self, image_path, position, declared_form_type):
            result = super().extract(image_path, position, declared_form_type)
            for v in result.votes:
                v.confidence = 0.97
            result.total_votes_confidence = 0.97
            result.rejected_ballots_confidence = 0.97
            # Valid votes cast = sum of candidates alone — rejected ballots
            # are a separate printed count, not added on top (see
            # api/submissions.py's _arithmetic_ok).
            result.total_votes_cast = sum(v.votes for v in result.votes)
            result.warnings = []
            return result

    # Distinct stations for each upload: since finalize() now auto-approves
    # immediately, a second submission for the *same* station+form would
    # correctly get held as a likely duplicate — that's a different behavior
    # this test isn't exercising.
    from app.extensions import db
    from app.models import PollingStation

    def _extra_station(iebc_code):
        with app.app_context():
            station = PollingStation(ward_id=geo["ward_id"], iebc_code=iebc_code, name=f"Station {iebc_code}")
            db.session.add(station)
            db.session.commit()
            return str(station.id)

    def upload_and_finalize(mock_service, phone, station_id):
        token, position_id = _login_agent(client, app, phone=phone, geo=geo, station_id=station_id)
        monkeypatch.setattr(extraction_api, "get_extraction_service", lambda backend: mock_service)
        image = io.BytesIO(fake_image_bytes().read() + phone.encode())
        resp = client.post(
            "/api/submissions/draft",
            data={"station_id": station_id, "position_id": position_id, "image": (image, "form.jpg")},
            headers=_auth_headers(token),
            content_type="multipart/form-data",
        )
        submission_id = resp.get_json()["id"]
        final = client.post(f"/api/submissions/{submission_id}/finalize", headers=_auth_headers(token))
        assert final.get_json()["status"] == "auto_approved"
        return submission_id

    flagged_id = upload_and_finalize(FlaggedMock(), "+254722000200", geo["station_id"])
    low_conf_id = upload_and_finalize(LowConfidenceMock(), "+254722000201", _extra_station("WM102"))
    clean_id = upload_and_finalize(CleanMock(), "+254722000202", _extra_station("WM103"))

    from app.extensions import db
    from app.models import Agent

    admin = Agent(full_name="Admin", phone_number="+254700009998", role="admin", email="admin2.fixture@example.com", activated_at=datetime.now(timezone.utc))
    db.session.add(admin)
    db.session.commit()
    otp_req = client.post("/api/auth/agents/otp/request", json={"phone_number": "+254700009998"})
    otp = otp_req.get_json()["debug_otp"]
    login = client.post("/api/auth/agents/verify", json={"phone_number": "+254700009998", "code": otp})
    admin_token = login.get_json()["access_token"]

    flagged_only = client.get(
        "/api/submissions", query_string={"has_warnings": "true"}, headers=_auth_headers(admin_token),
    )
    assert flagged_only.status_code == 200
    ids = [s["id"] for s in flagged_only.get_json()]
    assert flagged_id in ids
    assert low_conf_id in ids
    assert clean_id not in ids

    all_approved = client.get(
        "/api/submissions", query_string={"status": "auto_approved"}, headers=_auth_headers(admin_token),
    )
    all_ids = [s["id"] for s in all_approved.get_json()]
    assert flagged_id in all_ids
    assert low_conf_id in all_ids
    assert clean_id in all_ids


# --- Phase 0: an agent submits for their own station, with bounded figures.


def _second_station(app, geo, name="Riakerati Pri Stream 1", code="WM102"):
    from app.extensions import db
    from app.models import PollingStation

    with app.app_context():
        station = PollingStation(ward_id=geo["ward_id"], iebc_code=code, name=name)
        db.session.add(station)
        db.session.commit()
        return str(station.id)


def test_agent_cannot_submit_for_a_station_they_are_not_assigned_to(client, app, geo):
    """Before this, only position_id was checked against the agent's
    assignment — station_id was taken from the request as-is, so any
    authenticated agent could file an auto-approved result for any of the
    ~24,600 polling stations in the country."""
    token, position_id = _login_agent(client, app, geo=geo)
    other_station = _second_station(app, geo)

    resp = client.post(
        "/api/submissions/draft",
        data={
            "station_id": other_station,
            "position_id": position_id,
            "image": (fake_image_bytes(), "form.jpg"),
        },
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 403
    assert "assigned to" in resp.get_json()["error"]


def test_agent_with_no_assigned_station_cannot_submit(client, app, geo):
    """An agent without a station isn't 'allowed everywhere' — they aren't
    deployed yet. Mirrors the existing no-position branch."""
    from app.extensions import db
    from app.models import Agent

    token, position_id = _login_agent(client, app, geo=geo)
    with app.app_context():
        agent = Agent.query.filter_by(phone_number="+254722000111").first()
        agent.assigned_station_id = None
        db.session.commit()

    resp = client.post(
        "/api/submissions/draft",
        data={
            "station_id": geo["station_id"],
            "position_id": position_id,
            "image": (fake_image_bytes(), "form.jpg"),
        },
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 403
    assert "No polling station assigned" in resp.get_json()["error"]


def _draft_for_own_station(client, app, geo):
    token, position_id = _login_agent(client, app, geo=geo)
    resp = client.post(
        "/api/submissions/draft",
        data={
            "station_id": geo["station_id"],
            "position_id": position_id,
            "image": (fake_image_bytes(), "form.jpg"),
        },
        headers=_auth_headers(token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 202
    return token, resp.get_json()


def _finalize_with_correction(client, token, submission, votes):
    return client.post(
        f"/api/submissions/{submission['id']}/finalize",
        json={
            "corrections": [
                {"candidate_id": submission["vote_records"][0]["candidate_id"], "votes_corrected": votes}
            ]
        },
        headers=_auth_headers(token),
    )


def test_finalize_rejects_a_negative_vote_correction(client, app, geo):
    """A negative doesn't just fail validation — tally_service sums
    coalesce(votes_corrected, votes_detected), so it would SUBTRACT from a
    candidate's national total."""
    token, submission = _draft_for_own_station(client, app, geo)
    resp = _finalize_with_correction(client, token, submission, -50000)
    assert resp.status_code == 400
    assert "cannot be negative" in resp.get_json()["error"]


def test_finalize_rejects_an_absurdly_large_vote_correction(client, app, geo):
    """votes_corrected was an unbounded Integer written straight from request
    JSON — one agent could add 2,147,483,647 votes to the national tally."""
    token, submission = _draft_for_own_station(client, app, geo)
    resp = _finalize_with_correction(client, token, submission, 2147483647)
    assert resp.status_code == 400
    assert "exceeds the maximum" in resp.get_json()["error"]


def test_finalize_rejects_a_non_integer_vote_correction(client, app, geo):
    token, submission = _draft_for_own_station(client, app, geo)
    assert _finalize_with_correction(client, token, submission, "500").status_code == 400
    # bool is an int subclass in Python, so JSON `true` would otherwise be 1 vote
    assert _finalize_with_correction(client, token, submission, True).status_code == 400


def test_finalize_still_accepts_a_legitimate_correction(client, app, geo):
    """The gate must not break the actual use case: an agent fixing a misread
    digit on their own form before confirming it."""
    token, submission = _draft_for_own_station(client, app, geo)
    resp = _finalize_with_correction(client, token, submission, 431)
    assert resp.status_code == 200
    corrected = next(
        v for v in resp.get_json()["vote_records"]
        if v["candidate_id"] == submission["vote_records"][0]["candidate_id"]
    )
    assert corrected["votes_corrected"] == 431
    assert corrected["effective_votes"] == 431
    assert corrected["manually_overridden"] is True
