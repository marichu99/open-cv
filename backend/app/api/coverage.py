"""Campaign visibility: the station-coverage drill-down behind the coverage
map, and the campaign manager scorecard. See services/coverage_service.py
for what "coverage", "staffed" and "counted" mean."""

from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt, get_jwt_identity

from app.extensions import db
from app.models import Agent
from app.services import coverage_service
from app.utils.errors import ApiError
from app.utils.rbac import role_required

bp = Blueprint("coverage", __name__, url_prefix="/api/coverage")


def _caller() -> Agent:
    caller = db.session.get(Agent, get_jwt_identity())
    if not caller:
        raise ApiError("Not found", status_code=404)
    return caller


@bp.get("/regions")
@role_required("aspirant", "campaign_manager", "admin", "coordinator")
def regions():
    """`?level=county|constituency|ward|station&parent_id=` — every region at
    `level` under `parent_id` with station states rolled up; omit both for
    the race's top level. Aspirants and campaign managers always get their
    own race; admin/coordinator name one with `position_id` (+ `scope_id`)."""
    caller = _caller()
    race = coverage_service.race_for(caller, request.args.get("position_id"), request.args.get("scope_id"))
    return jsonify(coverage_service.regions(caller, race, request.args.get("level"), request.args.get("parent_id")))


@bp.get("/campaign-managers")
@role_required("aspirant", "admin")
def campaign_managers():
    """The scorecard: an aspirant sees their own campaign managers; an admin
    sees every one (or one aspirant's, with `?aspirant_id=`)."""
    aspirant_id = get_jwt_identity() if get_jwt().get("role") == "aspirant" else request.args.get("aspirant_id")
    return jsonify(coverage_service.campaign_manager_scorecard(aspirant_id))
