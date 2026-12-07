"""Phase 2 of the upload pipeline — runs the CV extraction against an
already-persisted submission and fills in the result.

Called either synchronously inline (app/services/extraction_queue.py, when
no Cloud Tasks queue is configured) or from the internal endpoint Cloud
Tasks hits in production (app/api/internal.py). Both callers already have
an active Flask app context.
"""

import os
import tempfile
from datetime import datetime, timezone

from flask import current_app

from app.extensions import db, socketio
from app.services import notifications
from app.models import ElectivePosition, FormSubmission, VoteRecord
from app.services.candidates import get_or_create_candidate, geo_scope_for_position
from app.services.cv_pipeline import get_extraction_service
from app.services.location_check import location_mismatches
from app.services.pipeline_log import pipeline_run
from app.services.position_check import position_mismatch
from app.services.storage import GCSStorage


def process_extraction(submission_id: str, local_path: str | None = None) -> None:
    """`local_path`: a copy of the image already on disk (inline extraction
    straight after upload). The caller owns it; without one, the image is
    read from storage."""
    # One `extraction_summary` log line per run with per-step timings — see
    # services/pipeline_log.py. Grep it to see where the time goes.
    with pipeline_run("extraction_summary", submission=submission_id,
                      backend=current_app.config["CV_BACKEND"]) as run:
        with run.step("load_submission"):
            submission = db.session.get(FormSubmission, submission_id)
        if not submission or submission.status != "processing":
            # already handled, deleted, or a stale/duplicate task delivery
            run.outcome = "skipped"
            run.add(status=submission.status if submission else "missing")
            return
        run.add(form_type=submission.form_type, station=submission.station_id,
                queue_wait_ms=_ms_since(submission.uploaded_at))

        if local_path and os.path.exists(local_path):
            cleanup = False
            run.add(image_source="local")
        else:
            with run.step("download"):
                local_path, cleanup = _local_path_for(submission)
            run.add(image_source=current_app.config["STORAGE_BACKEND"])
        try:
            _run_extraction(submission, local_path, run)
        except Exception as exc:
            # Anything unexpected here (a bad image, a backend outage, a bug)
            # used to leave the submission stuck at "processing" forever — the
            # frontend polls a status that could never change again, with no
            # error surfaced anywhere. Fail loudly instead: roll back whatever
            # partial work _run_extraction left in the session, then mark the
            # submission failed so the agent can retake and resubmit.
            run.add(error=type(exc).__name__, error_msg=str(exc)[:200])
            current_app.logger.exception("Extraction failed for submission %s", submission_id)
            db.session.rollback()
            submission = db.session.get(FormSubmission, submission_id)
            submission.status = "extraction_failed"
            submission.warnings = ["Something went wrong while reading this form. Please retake the photo and try again."]
            db.session.commit()
        finally:
            if cleanup:
                try:
                    os.remove(local_path)
                except OSError:
                    pass

        with run.step("notify"):
            socketio.emit("submission_processed", {"submission_id": str(submission.id), "status": submission.status})
        run.outcome = submission.status


def _ms_since(ts) -> int | None:
    """Upload → extraction start. Large values mean the queue/worker is the bottleneck, not the model."""
    if ts is None:
        return None
    if ts.tzinfo is None:  # SQLite hands back naive datetimes
        ts = ts.replace(tzinfo=timezone.utc)
    return int((datetime.now(timezone.utc) - ts).total_seconds() * 1000)


def _run_extraction(submission: FormSubmission, local_path: str, run) -> None:
    position = db.session.get(ElectivePosition, submission.position_id)
    service = get_extraction_service(current_app.config["CV_BACKEND"])
    with run.step("extract"):  # includes prepare_image + claude_api, which are also logged on their own
        result = service.extract(local_path, position, submission.form_type)
    run.add(candidates=len(result.votes), model_warnings=len(result.warnings),
            confidence=round(result.overall_confidence, 2),
            arithmetic_ok=sum(v.votes for v in result.votes) == result.total_votes_cast)

    # Checked before location: a wrong-race form is a worse mismatch than a
    # wrong-station one, and there's no point cross-checking the header
    # against this station if the results table isn't even for the position
    # the agent selected — get_or_create_candidate below trusts position_id
    # completely, so an undetected mismatch here would silently file real
    # candidates from one race under a different one.
    with run.step("position_check"):
        mismatch = position_mismatch(result.detected_position, position)
    if mismatch:
        run.add(rejected_by="position_check", detected_position=result.detected_position, expected_position=position.name)
        submission.status = "extraction_failed"
        submission.warnings = [mismatch]
        db.session.commit()
        notifications.submission_rejected(submission)
        return

    with run.step("location_check"):
        mismatches = location_mismatches(result.detected_location, submission.station)
    if mismatches:
        run.add(rejected_by="location_check", location_mismatches=len(mismatches))
        submission.status = "extraction_failed"
        submission.warnings = [
            "This photo doesn't look like it's for the station you selected — "
            + "; ".join(mismatches)
            + ". Please retake it for the correct station."
        ]
        db.session.commit()
        notifications.submission_rejected(submission)
        return

    location = result.detected_location
    if location and location.stream_number is not None:
        submission.stream_number = location.stream_number
    if location and location.stream_count is not None and location.stream_count > (submission.station.stream_count or 1):
        submission.station.stream_count = location.stream_count

    submission.total_votes_cast = result.total_votes_cast
    submission.rejected_ballots = result.rejected_ballots
    submission.ocr_confidence_avg = round(result.overall_confidence * 100, 2)
    submission.warnings = result.warnings
    submission.status = "draft"

    with run.step("save_results"):
        geo_scope = geo_scope_for_position(position, submission.station)
        for field in result.votes:
            candidate = get_or_create_candidate(position, field.candidate_name, field.party, **geo_scope)
            db.session.add(
                VoteRecord(
                    submission_id=submission.id,
                    candidate_id=candidate.id,
                    votes_detected=field.votes,
                    field_confidence=round(field.confidence * 100, 2),
                )
            )
        db.session.commit()


def _local_path_for(submission: FormSubmission) -> tuple[str, bool]:
    """(local_path, should_cleanup). GCS-backed images are downloaded to a
    temp file for processing; local-backed ones are already at their
    permanent path — deleting that would delete the only copy."""
    if current_app.config["STORAGE_BACKEND"] == "gcs":
        data = GCSStorage(current_app.config["GCS_BUCKET_NAME"]).download_bytes(submission.image_path)
        ext = os.path.splitext(submission.image_path)[1] or ".jpg"
        fd, path = tempfile.mkstemp(suffix=ext)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return path, True
    return submission.image_path, False
