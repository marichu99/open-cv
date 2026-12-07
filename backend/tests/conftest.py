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


def ensure_hierarchy(app):
    """The chain every self-signup now hangs off: an aspirant (signup for a
    campaign manager requires picking one) and an activated campaign manager
    under them (signup for a field agent requires picking one). Created on
    first call, reused after. Returns their ids."""
    from datetime import datetime, timezone

    from app.models import Agent

    with app.app_context():
        aspirant = Agent.query.filter_by(phone_number="+254700005550").first()
        if not aspirant:
            aspirant = Agent(full_name="Fixture Aspirant", phone_number="+254700005550", role="aspirant",
                             email="fixture.aspirant@example.com")
            db.session.add(aspirant)
            db.session.flush()
            cm = Agent(full_name="Fixture Manager", phone_number="+254700005551", role="campaign_manager",
                       email="fixture.manager@example.com", aspirant_id=aspirant.id,
                       activated_at=datetime.now(timezone.utc))
            db.session.add(cm)
            db.session.commit()
        cm = Agent.query.filter_by(phone_number="+254700005551").one()
        return {"aspirant_id": str(aspirant.id), "campaign_manager_id": str(cm.id)}


@pytest.fixture()
def hierarchy(app):
    return ensure_hierarchy(app)


def agent_signup(hierarchy, **fields):
    """A valid /agents/register body: consent given, reporting to the
    fixture campaign manager. `fields` supplies/overrides the rest."""
    return {"consent": True, "campaign_manager_id": hierarchy["campaign_manager_id"], **fields}


def campaign_manager_signup(hierarchy, **fields):
    """A valid /campaign_managers/register body under the fixture aspirant."""
    return {"consent": True, "aspirant_id": hierarchy["aspirant_id"], **fields}
