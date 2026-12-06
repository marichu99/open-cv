import logging

import pytest
from PIL import Image, ImageDraw

from app.extensions import db
from app.models import Agent, FormSubmission
from app.services import pipeline_log
from app.services.pipeline_log import pipeline_run


def _summary(caplog, event):
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith(event + " ")]
    assert len(lines) == 1, lines
    return dict(part.split("=", 1) for part in lines[0].split(" ")[1:])


def test_run_logs_steps_fields_and_outcome(caplog):
    caplog.set_level(logging.INFO, logger="tally333.pipeline")
    with pipeline_run("demo_summary", submission="abc") as run:
        with run.step("download"):
            pass
        pipeline_log.current().add(sent_w=1568, note="two words")
        run.outcome = "draft"

    fields = _summary(caplog, "demo_summary")
    assert fields["submission"] == "abc"
    assert fields["outcome"] == "draft"
    assert "download_ms" in fields and "total_ms" in fields and "untracked_ms" in fields
    assert fields["sent_w"] == "1568"
    assert fields["note"] == "two_words"  # values stay one token for key=value parsing


def test_run_still_logs_when_the_step_raises(caplog):
    caplog.set_level(logging.INFO, logger="tally333.pipeline")
    with pytest.raises(RuntimeError):
        with pipeline_run("demo_summary") as run:
            with run.step("claude_api"):
                raise RuntimeError("boom")

    fields = _summary(caplog, "demo_summary")
    assert fields["outcome"] == "error"
    assert fields["error"] == "RuntimeError"
    assert "claude_api_ms" in fields


def test_current_outside_a_run_is_a_harmless_noop():
    run = pipeline_log.current()
    with run.step("anything"):
        run.add(x=1)
    run.emit("ok")  # must not raise or log


def test_process_extraction_logs_a_summary_line(app, geo, tmp_path, caplog):
    from app.services.extraction import process_extraction

    path = tmp_path / "form.png"
    img = Image.new("RGB", (800, 600), "white")
    ImageDraw.Draw(img).rectangle((50, 50, 750, 550), outline="black", width=4)
    img.save(path)

    agent = Agent(full_name="J. Nyaboke", phone_number="+254722000999", role="agent")
    db.session.add(agent)
    db.session.flush()
    submission = FormSubmission(
        station_id=geo["station_id"], agent_id=agent.id, position_id=geo["positions"]["president"],
        form_type="34A", image_path=str(path), image_sha256="x" * 64, status="processing",
    )
    db.session.add(submission)
    db.session.commit()

    caplog.set_level(logging.INFO, logger="tally333.pipeline")
    process_extraction(str(submission.id))

    fields = _summary(caplog, "extraction_summary")
    assert fields["submission"] == str(submission.id)
    assert fields["outcome"] == "draft"
    for step in ("load_submission", "download", "extract", "position_check", "location_check", "save_results", "notify"):
        assert f"{step}_ms" in fields, step
    assert int(fields["queue_wait_ms"]) >= 0
    assert fields["candidates"] == "4"  # mock backend's fixed candidate list


def test_process_extraction_logs_skips(app, caplog):
    from app.services.extraction import process_extraction

    caplog.set_level(logging.INFO, logger="tally333.pipeline")
    process_extraction("00000000-0000-0000-0000-000000000000")
    fields = _summary(caplog, "extraction_summary")
    assert fields["outcome"] == "skipped"
    assert fields["status"] == "missing"


def _agent_with_submission(geo, path="unused.png"):
    agent = Agent(full_name="J. Nyaboke", phone_number="+254722000888", role="agent")
    db.session.add(agent)
    db.session.flush()
    submission = FormSubmission(
        station_id=geo["station_id"], agent_id=agent.id, position_id=geo["positions"]["president"],
        form_type="34A", image_path=path, image_sha256="y" * 64, status="draft",
    )
    db.session.add(submission)
    db.session.commit()
    return agent, submission


def test_client_timing_is_logged_for_the_uploading_agent(client, app, geo, caplog):
    from flask_jwt_extended import create_access_token

    agent, submission = _agent_with_submission(geo)
    token = create_access_token(identity=str(agent.id), additional_claims={"role": "agent"})
    caplog.set_level(logging.INFO, logger="tally333.pipeline")

    res = client.post(
        f"/api/submissions/{submission.id}/client-timing",
        json={"click_to_response_ms": 9800, "click_to_result_ms": 9950.4, "file_kb": 340,
              "file_type": "application/pdf", "status": "draft <script>", "extra": "ignored"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    fields = _summary(caplog, "client_timing")
    assert fields == {"submission": str(submission.id), "click_to_response_ms": "9800",
                      "click_to_result_ms": "9950", "file_kb": "340",
                      "file_type": "application/pdf", "status": "draftscript"}


def test_client_timing_rejects_other_users(client, app, geo):
    from flask_jwt_extended import create_access_token

    _, submission = _agent_with_submission(geo)
    other = Agent(full_name="Someone Else", phone_number="+254722000777", role="agent")
    db.session.add(other)
    db.session.commit()
    token = create_access_token(identity=str(other.id), additional_claims={"role": "agent"})
    res = client.post(f"/api/submissions/{submission.id}/client-timing", json={},
                      headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 404


def test_upload_logs_click_to_server_and_receive_time(client, app, geo, caplog):
    import io
    import time

    from flask_jwt_extended import create_access_token
    from app.models import ElectivePosition

    agent = Agent(full_name="J. Nyaboke", phone_number="+254722000666", role="agent")
    agent.assigned_station_id = geo["station_id"]
    agent.positions.append(db.session.get(ElectivePosition, geo["positions"]["president"]))
    db.session.add(agent)
    db.session.commit()
    token = create_access_token(identity=str(agent.id), additional_claims={"role": "agent"})

    buf = io.BytesIO()
    img = Image.new("RGB", (800, 600), "white")
    ImageDraw.Draw(img).rectangle((50, 50, 750, 550), outline="black", width=4)
    img.save(buf, format="PNG")
    buf.seek(0)

    caplog.set_level(logging.INFO, logger="tally333.pipeline")
    res = client.post(
        "/api/submissions/draft",
        data={"station_id": geo["station_id"], "position_id": geo["positions"]["president"], "image": (buf, "form.png")},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {token}", "X-Client-Clicked-At": str(int(time.time() * 1000) - 1500)},
    )
    assert res.status_code == 202, res.get_json()
    fields = _summary(caplog, "upload_summary")
    assert 1500 <= int(fields["click_to_server_ms"]) < 10_000
    assert "receive_upload_ms" in fields and "enqueue_ms" in fields
    assert fields["outcome"] == "draft"
    assert fields["agent"] == str(agent.id)


def _big_pdf_upload():
    """Same page size as a real scanned form seen in production (rendered to
    3446x4875 px at the old fixed 150 DPI)."""
    import io

    import fitz
    from werkzeug.datastructures import FileStorage

    doc = fitz.open()
    page = doc.new_page(width=1654, height=2340)
    for i in range(40):
        page.draw_line((50, 50 + i * 55), (1600, 50 + i * 55))
        page.insert_text((60, 90 + i * 55), f"CANDIDATE {i}   {i * 37} votes", fontsize=28)
    data = doc.tobytes()
    doc.close()
    return FileStorage(stream=io.BytesIO(data), filename="form.pdf", content_type="application/pdf")


def test_pdf_renders_to_a_capped_jpeg():
    import io

    from app.services.pdf import MAX_STORED_DIMENSION, pdf_first_page_to_image

    out = pdf_first_page_to_image(_big_pdf_upload())
    data = out.read()
    assert data[:3] == b"\xff\xd8\xff" and out.filename == "form.jpg"
    img = Image.open(io.BytesIO(data))
    assert max(img.size) == MAX_STORED_DIMENSION
    assert len(data) < 1_000_000


def test_small_pdf_pages_are_not_upscaled():
    import io

    import fitz
    from werkzeug.datastructures import FileStorage

    from app.services.pdf import MAX_PDF_DPI, pdf_first_page_to_image

    doc = fitz.open()
    doc.new_page(width=300, height=400).insert_text((20, 40), "tiny")
    upload = FileStorage(stream=io.BytesIO(doc.tobytes()), filename="t.pdf", content_type="application/pdf")
    img = Image.open(pdf_first_page_to_image(upload).stream)
    expected = (300 * MAX_PDF_DPI / 72, 400 * MAX_PDF_DPI / 72)  # ~833x1111, not stretched to 2000
    assert all(abs(got - want) <= 1 for got, want in zip(img.size, expected))


def test_inline_extraction_reads_the_uploaded_file_without_downloading(app, geo, tmp_path, caplog):
    from app.services.extraction import process_extraction

    path = tmp_path / "form.png"
    img = Image.new("RGB", (800, 600), "white")
    ImageDraw.Draw(img).rectangle((50, 50, 750, 550), outline="black", width=4)
    img.save(path)
    agent = Agent(full_name="J. Nyaboke", phone_number="+254722000555", role="agent")
    db.session.add(agent)
    db.session.flush()
    submission = FormSubmission(
        station_id=geo["station_id"], agent_id=agent.id, position_id=geo["positions"]["president"],
        form_type="34A", image_path="deadbeef.png", image_sha256="z" * 64, status="processing",
    )
    db.session.add(submission)
    db.session.commit()

    caplog.set_level(logging.INFO, logger="tally333.pipeline")
    process_extraction(str(submission.id), local_path=str(path))

    fields = _summary(caplog, "extraction_summary")
    assert fields["outcome"] == "draft"
    assert fields["image_source"] == "local"
    assert "download_ms" not in fields
    assert path.exists()  # the caller owns it and cleans it up
