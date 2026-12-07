import logging
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify

from app.config import Config, validate_production_config
from app.extensions import db, migrate, jwt, cors, socketio
from app.utils.errors import register_error_handlers


def create_app(config_object: type = Config) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_object)

    # Before anything is wired up: refuse to serve production traffic with
    # placeholder secrets, DEBUG on, or the mock extractor. See config.py.
    validate_production_config(app)

    # INFO-level logs reach `docker compose logs backend` / gunicorn's stdout
    # (and therefore Cloud Logging) even when DEBUG is off. That is exactly why
    # services/otp.py no longer logs OTP codes at this level — anything emitted
    # here should be assumed readable by every holder of roles/logging.viewer.
    logging.basicConfig(level=logging.INFO)

    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)
    cors.init_app(app, resources={r"/api/*": {"origins": app.config["CORS_ORIGINS"]}})
    socketio.init_app(app, message_queue=app.config["REDIS_URL"])

    from app import models  # noqa: F401  (registers models with SQLAlchemy)
    from app.api import BLUEPRINTS

    for bp in BLUEPRINTS:
        app.register_blueprint(bp)

    register_error_handlers(app)
    _register_session_checks()

    import seed
    import import_geography

    seed.register_cli(app)
    import_geography.register_cli(app)

    @app.get("/api/health")
    def health():
        return jsonify(status="ok", service="tally333-backend")

    return app


#: How stale Agent.last_seen_at may get before a request refreshes it — one
#: write per active user every few minutes, not one per request.
LAST_SEEN_RESOLUTION = timedelta(minutes=5)


def _register_session_checks():
    """Runs on every request carrying a JWT: rejects a token whose `tv`
    claim no longer matches the account's token_version (so suspending a
    campaign manager, or "sign out everywhere", takes effect immediately
    instead of after JWT_ACCESS_TOKEN_EXPIRES), and keeps last_seen_at
    current. Tokens minted before `tv` existed carry none and count as 0,
    which is every account's starting version — nobody is signed out by
    the deploy itself."""
    from app.models import Agent

    @jwt.token_in_blocklist_loader
    def token_revoked(_header, payload):
        agent = db.session.get(Agent, payload.get("sub"))
        if agent is None or payload.get("tv", 0) != agent.token_version:
            return True
        now = datetime.now(timezone.utc)
        if agent.last_seen_at is None or now - agent.last_seen_at > LAST_SEEN_RESOLUTION:
            agent.last_seen_at = now
            db.session.commit()
        return False

    @jwt.revoked_token_loader
    def revoked(_header, _payload):
        return jsonify(error="Your session was ended — please sign in again"), 401
