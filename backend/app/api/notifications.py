"""In-app notifications (see services/notifications.py), plus the Socket.IO
handshake that puts a signed-in page in its private `user:<id>` room."""

from datetime import datetime, timezone

from flask import Blueprint, jsonify, request
from flask_jwt_extended import decode_token, get_jwt_identity, jwt_required
from flask_socketio import join_room

from app.extensions import db, socketio
from app.models import Agent, Notification
from app.services.notifications import room_for

bp = Blueprint("notifications", __name__, url_prefix="/api/notifications")


@bp.get("")
@jwt_required()
def list_notifications():
    rows = (
        Notification.query.filter_by(recipient_id=get_jwt_identity())
        .order_by(Notification.created_at.desc())
        .limit(100)
        .all()
    )
    unread = Notification.query.filter_by(recipient_id=get_jwt_identity(), read_at=None).count()
    return jsonify({"unread": unread, "items": [n.to_dict() for n in rows]})


@bp.post("/read")
@jwt_required()
def mark_read():
    """`{"ids": [...]}` marks those; no ids marks every unread one."""
    ids = (request.get_json(silent=True) or {}).get("ids")
    q = Notification.query.filter_by(recipient_id=get_jwt_identity(), read_at=None)
    if ids:
        q = q.filter(Notification.id.in_(ids))
    q.update({"read_at": datetime.now(timezone.utc)}, synchronize_session=False)
    db.session.commit()
    return jsonify({"ok": True})


@socketio.on("authenticate")
def authenticate(data):
    """The client sends its bearer token after connecting; a valid,
    unrevoked one joins the account's private room. Anything else is
    ignored — the socket stays connected for the public tally_updated
    broadcast, it just receives no private events."""
    token = (data or {}).get("token") if isinstance(data, dict) else None
    if not token:
        return {"ok": False}
    try:
        claims = decode_token(token)
    except Exception:
        return {"ok": False}
    agent = db.session.get(Agent, claims.get("sub"))
    if not agent or claims.get("tv", 0) != agent.token_version:
        return {"ok": False}
    join_room(room_for(agent.id))
    return {"ok": True}
