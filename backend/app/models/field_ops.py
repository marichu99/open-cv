"""Field-operations records that sit beside the core tally: agents checking
in on election day, the history of who moved which agent where, and the
in-app notifications that tell an aspirant/campaign manager something needs
their attention. None of these ever feed the vote tally."""

from sqlalchemy.dialects.postgresql import UUID

from app.extensions import db
from app.models.base import uuid_pk, utcnow

#: The election-day milestones an agent reports, in the order they happen.
#: `practice_upload` is the dry run before election day: a photo that only
#: goes through the image-quality pre-filter (no extraction call, nothing
#: tallied) — it proves the agent's phone, camera, connection and sign-in
#: all work while there's still time to fix whichever doesn't.
CHECK_IN_KINDS = ("practice_upload", "arrived", "polls_opened", "counting_started")


class AgentCheckIn(db.Model):
    __tablename__ = "agent_check_in"

    id = uuid_pk()
    agent_id = db.Column(UUID(as_uuid=True), db.ForeignKey("agent.id"), nullable=False, index=True)
    kind = db.Column(db.Text, nullable=False)
    #: The station the agent was assigned to at the time — an agent can be
    #: reassigned later, and "arrived" means arrived at *that* station.
    station_id = db.Column(UUID(as_uuid=True), db.ForeignKey("polling_station.id"))
    #: Optional, from the browser's geolocation API — recorded as reported,
    #: not verified (stations carry no coordinates to check it against yet).
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    accuracy_m = db.Column(db.Float)
    #: practice_upload only: whether the photo passed the image-quality
    #: pre-filter, and why not if it didn't.
    passed = db.Column(db.Boolean)
    note = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": str(self.id),
            "agent_id": str(self.agent_id),
            "kind": self.kind,
            "station_id": str(self.station_id) if self.station_id else None,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "accuracy_m": self.accuracy_m,
            "passed": self.passed,
            "note": self.note,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class AssignmentLog(db.Model):
    """One row per change to an agent's station, positions or campaign
    manager. Agent.assigned_by only ever holds the latest value, so without
    this "who moved this agent off Kisii Primary at 4pm?" has no answer."""

    __tablename__ = "assignment_log"

    id = uuid_pk()
    agent_id = db.Column(UUID(as_uuid=True), db.ForeignKey("agent.id"), nullable=False, index=True)
    actor_id = db.Column(UUID(as_uuid=True), db.ForeignKey("agent.id"))
    old_station_id = db.Column(UUID(as_uuid=True), db.ForeignKey("polling_station.id"))
    new_station_id = db.Column(UUID(as_uuid=True), db.ForeignKey("polling_station.id"))
    old_position_ids = db.Column(db.JSON, default=list)
    new_position_ids = db.Column(db.JSON, default=list)
    old_campaign_manager_id = db.Column(UUID(as_uuid=True), db.ForeignKey("agent.id"))
    new_campaign_manager_id = db.Column(UUID(as_uuid=True), db.ForeignKey("agent.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    actor = db.relationship("Agent", foreign_keys=[actor_id])
    old_station = db.relationship("PollingStation", foreign_keys=[old_station_id])
    new_station = db.relationship("PollingStation", foreign_keys=[new_station_id])
    old_campaign_manager = db.relationship("Agent", foreign_keys=[old_campaign_manager_id])
    new_campaign_manager = db.relationship("Agent", foreign_keys=[new_campaign_manager_id])

    def to_dict(self):
        return {
            "id": str(self.id),
            "agent_id": str(self.agent_id),
            "actor_id": str(self.actor_id) if self.actor_id else None,
            "actor_name": self.actor.full_name if self.actor else None,
            "old_station_name": self.old_station.name if self.old_station else None,
            "new_station_name": self.new_station.name if self.new_station else None,
            "old_position_ids": self.old_position_ids or [],
            "new_position_ids": self.new_position_ids or [],
            "old_campaign_manager_name": self.old_campaign_manager.full_name if self.old_campaign_manager else None,
            "new_campaign_manager_name": self.new_campaign_manager.full_name if self.new_campaign_manager else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


#: What a notification is about — the frontend picks an icon/tone per kind.
NOTIFICATION_KINDS = (
    "submission_flagged",     # finalized with warnings (arithmetic, confidence, model-flagged)
    "submission_rejected",    # extraction refused it: wrong station or wrong race on the form
    "submission_duplicate",   # a coordinator marked it a duplicate
    "campaign_manager_pending",  # someone registered as a CM under this aspirant
)


class Notification(db.Model):
    __tablename__ = "notification"

    id = uuid_pk()
    recipient_id = db.Column(UUID(as_uuid=True), db.ForeignKey("agent.id"), nullable=False, index=True)
    kind = db.Column(db.Text, nullable=False)
    title = db.Column(db.Text, nullable=False)
    body = db.Column(db.Text)
    #: The submission/agent this is about, for the frontend to link to.
    submission_id = db.Column(UUID(as_uuid=True), db.ForeignKey("form_submission.id"))
    subject_agent_id = db.Column(UUID(as_uuid=True), db.ForeignKey("agent.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    read_at = db.Column(db.DateTime(timezone=True))

    def to_dict(self):
        return {
            "id": str(self.id),
            "kind": self.kind,
            "title": self.title,
            "body": self.body,
            "submission_id": str(self.submission_id) if self.submission_id else None,
            "subject_agent_id": str(self.subject_agent_id) if self.subject_agent_id else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "read": self.read_at is not None,
        }
