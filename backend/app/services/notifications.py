"""In-app alerts for aspirants and campaign managers: stored, so nothing is
missed while the page is closed, and pushed over Socket.IO to the
recipient's private room (`user:<id>`, joined in api/notifications.py) so an
open page updates immediately.

Every helper here commits on its own and is called *after* the caller's own
commit: a failure to notify must never roll back a submission."""

import logging

from app.extensions import db, socketio
from app.models import Agent, FormSubmission, Notification

log = logging.getLogger(__name__)


def room_for(agent_id) -> str:
    return f"user:{agent_id}"


def notify(recipient_ids, kind: str, title: str, body: str | None = None, *, submission_id=None, subject_agent_id=None):
    recipients = [r for r in dict.fromkeys(recipient_ids) if r]
    if not recipients:
        return
    try:
        rows = [
            Notification(recipient_id=r, kind=kind, title=title, body=body,
                         submission_id=submission_id, subject_agent_id=subject_agent_id)
            for r in recipients
        ]
        db.session.add_all(rows)
        db.session.commit()
        for row in rows:
            socketio.emit("notification", row.to_dict(), to=room_for(row.recipient_id))
    except Exception:  # pragma: no cover - alerting is best-effort
        db.session.rollback()
        log.exception("failed to deliver %s notification", kind)


def campaign_chain(agent: Agent | None) -> list:
    """The agent's campaign manager and that manager's aspirant: the two
    people who need to hear about a problem with this agent's upload."""
    if not agent or not agent.assigned_by:
        return []
    cm = db.session.get(Agent, agent.assigned_by)
    if not cm:
        return []
    return [cm.id, cm.aspirant_id]


def _where(submission: FormSubmission) -> str:
    station = submission.station.name if submission.station else "their station"
    stream = f" (stream {submission.stream_number})" if (submission.station and submission.station.stream_count > 1) else ""
    return f"{station}{stream}, form {submission.form_type}"


def submission_flagged(submission: FormSubmission):
    if not submission.warnings:
        return
    agent = submission.agent
    notify(
        campaign_chain(agent),
        "submission_flagged",
        f"{agent.full_name}'s form was counted with warnings",
        f"{_where(submission)}: " + "; ".join(submission.warnings),
        submission_id=submission.id,
        subject_agent_id=agent.id,
    )


def submission_rejected(submission: FormSubmission):
    agent = submission.agent
    reason = (submission.warnings or ["The photo couldn't be read"])[0]
    notify(
        campaign_chain(agent),
        "submission_rejected",
        f"{agent.full_name}'s upload was refused — a retake is needed",
        f"{_where(submission)}: {reason}",
        submission_id=submission.id,
        subject_agent_id=agent.id,
    )


def submission_duplicate(submission: FormSubmission):
    agent = submission.agent
    notify(
        campaign_chain(agent),
        "submission_duplicate",
        f"{agent.full_name}'s form was marked a duplicate",
        f"{_where(submission)} — a coordinator found another submission for the same station and stream.",
        submission_id=submission.id,
        subject_agent_id=agent.id,
    )


def campaign_manager_pending(cm: Agent):
    notify(
        [cm.aspirant_id],
        "campaign_manager_pending",
        f"{cm.full_name} registered as your campaign manager",
        "Approve them from your overview page to let them manage agents.",
        subject_agent_id=cm.id,
    )
