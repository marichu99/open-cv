"""Field agent self-service readiness: election-day check-ins and the
pre-election practice upload. Neither touches the tally; both exist so a
campaign manager can see who's ready (and who's gone quiet) while there's
still time to send someone else."""

import os
import tempfile

from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity
from PIL import Image

from app.extensions import db
from app.models import Agent, AgentCheckIn
from app.models.field_ops import CHECK_IN_KINDS
from app.services.image_quality import looks_blank
from app.utils.errors import ApiError
from app.utils.rbac import role_required

bp = Blueprint("field", __name__, url_prefix="/api/field")

#: Shortest side a form photo needs for its smallest printed digits to
#: survive — anything below this is a thumbnail, not a usable capture.
MIN_PRACTICE_SIDE_PX = 600


def _me() -> Agent:
    agent = db.session.get(Agent, get_jwt_identity())
    if not agent:
        raise ApiError("Not found", status_code=404)
    return agent


def _coord(value, low, high, name):
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ApiError(f"{name} must be a number")
    if not low <= v <= high:
        raise ApiError(f"{name} out of range")
    return v


@bp.get("/check-ins")
@role_required("agent")
def my_check_ins():
    rows = AgentCheckIn.query.filter_by(agent_id=get_jwt_identity()).order_by(AgentCheckIn.created_at).all()
    return jsonify([r.to_dict() for r in rows])


@bp.post("/check-ins")
@role_required("agent")
def check_in():
    """`{"kind": "arrived"|"polls_opened"|"counting_started", "latitude"?,
    "longitude"?, "accuracy_m"?}`. Location is optional and recorded as
    reported. Requires an assigned station: "arrived" means arrived *there*."""
    agent = _me()
    data = request.get_json(force=True, silent=True) or {}
    kind = data.get("kind")
    if kind not in CHECK_IN_KINDS or kind == "practice_upload":
        raise ApiError("kind must be one of arrived, polls_opened, counting_started")
    if not agent.assigned_station_id:
        raise ApiError("No polling station assigned yet — contact your campaign manager", status_code=403)
    row = AgentCheckIn(
        agent_id=agent.id,
        kind=kind,
        station_id=agent.assigned_station_id,
        latitude=_coord(data.get("latitude"), -90, 90, "latitude"),
        longitude=_coord(data.get("longitude"), -180, 180, "longitude"),
        accuracy_m=_coord(data.get("accuracy_m"), 0, 1_000_000, "accuracy_m"),
    )
    db.session.add(row)
    db.session.commit()
    return jsonify(row.to_dict()), 201


@bp.post("/practice-upload")
@role_required("agent")
def practice_upload():
    """A dry run of the real upload: same file field, same size limit, but
    only the local image checks run — no extraction call (nothing billed),
    nothing stored, nothing tallied. Records pass/fail as a check-in."""
    agent = _me()
    upload = request.files.get("image")
    if not upload:
        raise ApiError("image file is required")

    reason = None
    with tempfile.NamedTemporaryFile(suffix=os.path.splitext(upload.filename or "")[1] or ".jpg") as tmp:
        upload.save(tmp.name)
        try:
            with Image.open(tmp.name) as img:
                img.load()
                width, height = img.size
        except Exception:
            reason = "That file isn't an image the system can read — try taking the photo again with your camera app."
        else:
            if min(width, height) < MIN_PRACTICE_SIDE_PX:
                reason = f"The photo is too small ({width}×{height}) — the digits on a real form wouldn't be readable."
            elif looks_blank(tmp.name):
                reason = "The photo is almost blank — make sure the form fills the frame and the lens is clear."

    row = AgentCheckIn(
        agent_id=agent.id,
        kind="practice_upload",
        station_id=agent.assigned_station_id,
        passed=reason is None,
        note=reason,
    )
    db.session.add(row)
    db.session.commit()
    return jsonify(row.to_dict()), 201
