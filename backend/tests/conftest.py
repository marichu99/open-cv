import io

import pytest

from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.models import County, Constituency, Ward, PollingStation, ElectivePosition

POSITIONS = [
    {"name": "president", "form_series": "34", "level": "national"},
    {"name": "member_of_parliament", "form_series": "35", "level": "constituency"},
    {"name": "mca", "form_series": "36", "level": "ward"},
    {"name": "governor", "form_series": "37", "level": "county"},
    {"name": "senator", "form_series": "38", "level": "county"},
    {"name": "woman_representative", "form_series": "39", "level": "county"},
]


@pytest.fixture()
def app():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def geo(app):
    with app.app_context():
        county = County(name="Nyamira")
        db.session.add(county)
        db.session.flush()
        constituency = Constituency(county_id=county.id, name="West Mugirango")
        db.session.add(constituency)
        db.session.flush()
        ward = Ward(constituency_id=constituency.id, name="Nyansiongo")
        db.session.add(ward)
        db.session.flush()
        station = PollingStation(ward_id=ward.id, iebc_code="WM101", name="Nyansiongo Pri Stream 1")
        db.session.add(station)
        db.session.flush()

        positions = {}
        for p in POSITIONS:
            pos = ElectivePosition(**p)
            db.session.add(pos)
            db.session.flush()
            positions[p["name"]] = str(pos.id)

        db.session.commit()
        return {
            "county_id": str(county.id),
            "constituency_id": str(constituency.id),
            "ward_id": str(ward.id),
            "station_id": str(station.id),
            "positions": positions,
        }


def fake_image_bytes():
    return io.BytesIO(b"fake-jpeg-bytes-for-testing")


def fake_pdf_bytes():
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    # A single line of text renders as a near-blank page — draw enough of a
    # table-like grid that this actually looks like a filled-in form (the
    # blank-photo pre-filter would otherwise reject it, correctly, since a
    # one-liner really is what it's checking for).
    for i in range(10):
        y = 72 + i * 20
        page.draw_line((72, y), (500, y))
        page.insert_text((80, y - 4), f"Row {i}: Test Form 34A candidate line")
    buf = doc.tobytes()
    doc.close()
    return io.BytesIO(buf)


# ─── Signup helpers ──────────────────────────────────────────────────────────
# Self-registration now requires privacy-policy consent on every route, and
# each role signs up *under* someone: an agent under a campaign manager, a
# campaign manager under an aspirant (see api/auth.py). These fill in those
# required fields so a test only spells out what it's actually about.


def _make_account(role, phone_number, email, full_name, **extra):
    from datetime import datetime, timezone

    from app.models import Agent

    account = Agent(full_name=full_name, phone_number=phone_number, role=role, email=email, **extra)
    account.activated_at = datetime.now(timezone.utc)
    db.session.add(account)
    db.session.commit()
    return account


ASPIRANT_FIXTURE_PHONE = "+254700005555"
CM_FIXTURE_PHONE = "+254700006666"


def fixture_aspirant_id() -> str:
    """Get-or-create, so helpers outside pytest fixtures can share one."""
    from app.models import Agent

    found = Agent.query.filter_by(phone_number=ASPIRANT_FIXTURE_PHONE).first()
    return str((found or _make_account(
        "aspirant", ASPIRANT_FIXTURE_PHONE, "aspirant.fixture@example.com", "Fixture Aspirant")).id)


def fixture_campaign_manager_id() -> str:
    from app.models import Agent

    found = Agent.query.filter_by(phone_number=CM_FIXTURE_PHONE).first()
    return str((found or _make_account(
        "campaign_manager", CM_FIXTURE_PHONE, "cm.fixture@example.com", "Fixture Manager",
        aspirant_id=fixture_aspirant_id())).id)


@pytest.fixture()
def aspirant_id(app):
    return fixture_aspirant_id()


@pytest.fixture()
def campaign_manager_id(app, aspirant_id):
    return fixture_campaign_manager_id()


@pytest.fixture()
def agent_signup(campaign_manager_id):
    """agent_signup(full_name=..., phone_number=...) -> a complete
    /api/auth/agents/register body, signed up under the fixture campaign manager."""
    return lambda **fields: {"consent": True, "campaign_manager_id": campaign_manager_id, **fields}


@pytest.fixture()
def cm_signup(aspirant_id):
    """Same, for /api/auth/campaign_managers/register under the fixture aspirant."""
    return lambda **fields: {"consent": True, "aspirant_id": aspirant_id, **fields}


def register_agent(client, campaign_manager_id, phone, full_name="J. Nyaboke", **fields):
    """Signs an agent up and verifies them; returns the verify response body."""
    reg = client.post("/api/auth/agents/register", json={
        "full_name": full_name, "phone_number": phone, "consent": True,
        "campaign_manager_id": campaign_manager_id, **fields,
    })
    assert reg.status_code == 201, reg.get_json()
    otp = reg.get_json()["debug_otp"]
    verify = client.post("/api/auth/agents/verify", json={"phone_number": phone, "code": otp})
    assert verify.status_code == 200, verify.get_json()
    return verify.get_json()
