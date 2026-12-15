import asyncio
import io
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from lxml import etree
from mcp import Client
from PIL import Image
from pydantic import ValidationError

from research_slide_agent.auth import Auth
from research_slide_agent.config import Settings
from research_slide_agent.engine import generate, verify
from research_slide_agent.models import Citation, SlideSpec, Table
from research_slide_agent.prototypes import authoring_feedback, query
from research_slide_agent.round_trips import merge_slides
from research_slide_agent.rules import authoring_context
from research_slide_agent.sample import sample_spec
from research_slide_agent.server import make_mcp
from research_slide_agent.store import StateError, Store
from research_slide_agent.worker import process_one

TEMPLATE = Path("templates/lab-template.pptx")


def rich_table(marked=3):
    raw = json.loads(Path("examples/research-format.slidespec.json").read_text())
    slide = next(s for s in raw["slides"] if s.get("table_spec"))
    slide.update(slide_order=1, content_map={},
                 table_spec={"columns": ["条件", "測定値", "差分", "件数"], "rows": [
                     ["条件甲", {"runs": [{"text": "12.3", "emphasis": True}]}, "-0.2", "8"],
                     ["条件乙", "11.4", "0.4", "8"],
                     ["条件丙", "10.2", "1.6", "8"],
                     ["条件丁", "10.7", "1.1", "8"],
                     ["条件戊", "10.9", "0.9", "8"]]},
                 replacements={"表の結果要点": [{"runs": [
                     {"text": f"注目語{i}", "emphasis": True} for i in range(marked - 1)]}]
                               if marked > 1 else [{"text": "比較の要点"}]})
    raw.update(purpose_mode="general", slides=[slide])
    return SlideSpec.model_validate(raw)


@pytest.mark.parametrize("marked", [1, 3, 4])
def test_theme_emphasis_uses_only_accent1_and_reports_overuse(tmp_path, marked):
    spec = rich_table(marked)
    warnings = [w for w in authoring_feedback(TEMPLATE, spec)["warnings"] if w["code"] == "EMPHASIS_OVERUSE"]
    assert bool(warnings) is (marked > 3)
    for warning in warnings:
        assert {"code", "slide_id", "slot", "evidence", "fix_example", "deterministic"} <= warning.keys()
        assert warning["deterministic"] is True
    output = tmp_path / "rich.pptx"
    report = generate(TEMPLATE, spec, output)
    assert verify(TEMPLATE, output, spec, report)["status"] == "passed"
    with ZipFile(output) as archive:
        root = etree.fromstring(archive.read("ppt/slides/slide1.xml"))
        accents = query(root, ".//a:r[a:rPr/a:solidFill/a:schemeClr[@val='accent1']]")
        assert len(accents) == marked
        assert not query(root, ".//a:r/a:rPr/a:solidFill/a:schemeClr[starts-with(@val,'accent') and @val!='accent1']")
        assert "12.3" in ["".join(query(run, "./a:t/text()")) for run in accents]
    evidence = authoring_feedback(TEMPLATE, spec)["pages"][0]["content_evidence"]
    assert evidence == {}
    spec.slides[0].content_map = {"result": ["table"]}
    assert authoring_feedback(TEMPLATE, spec)["pages"][0]["content_evidence"]["result"]["table"][1][1] == "12.3"


def test_emphasis_overuse_does_not_block_save(store):
    spec = rich_table(4)
    pid = store.create("alice")["id"]
    spec.presentation_id = pid
    result = store.save_spec("alice", pid, spec, 0)
    assert any(w["code"] == "EMPHASIS_OVERUSE" for w in result["authoring_feedback"]["warnings"])
    assert store.project("alice", pid)["version"] == 1


@pytest.mark.parametrize("cell", [{"text": "A", "runs": [{"text": "B"}]},
                                  {"runs": [{"text": "長" * 181}]}, {"text": "A", "color": "red"}])
def test_rich_table_cells_keep_text_limits_and_reject_custom_style(cell):
    with pytest.raises(ValidationError):
        Table.model_validate({"columns": ["値"], "rows": [[cell]]})


def test_author_requests_validate_targets_and_follow_reordered_pages():
    raw = sample_spec("example", 3).model_dump()
    ids = [s["slide_id"] for s in raw["slides"]]
    request = {"item": "装置の写真", "slide_ids": [ids[0]], "reason": "構造を示す"}
    raw["author_requests"] = [request, {**request, "status": "received"}]
    spec, _ = merge_slides(raw, [{**raw["slides"][0], "slide_order": 3}], [], 1)
    assert spec.missing_author_requests() == [{**request, "status": "missing", "pages": [3]}]
    patched, _ = merge_slides(spec.model_dump(), [], [], 2, author_requests=[])
    assert patched.author_requests == []
    for bad in (["unknown"], [ids[0], ids[0]]):
        raw["author_requests"] = [{**request, "slide_ids": bad}]
        with pytest.raises(ValidationError, match="distinct existing slide IDs"):
            SlideSpec.model_validate(raw)


@pytest.mark.asyncio
async def test_local_user_photo_and_missing_requests_reach_completed_job(settings, tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    local = Settings(local=True, data_dir=settings.data_dir, template=settings.template,
                     input_dirs=(inputs,), output_dir=tmp_path / "outputs")
    store = Store(local)
    mcp = make_mcp(store, local, Auth(local))
    photo = io.BytesIO()
    Image.new("RGB", (100, 80), "gray").save(photo, format="PNG")
    (inputs / "photo.png").write_bytes(photo.getvalue())
    async with Client(mcp) as session:
        pid = (await session.call_tool("create_project", {})).structured_content["id"]
        registered = await session.call_tool("register_local_file", {
            "presentation_id": pid, "path": str(inputs / "photo.png")})
        sid = registered.structured_content["source_id"]
        raw = json.loads(Path("examples/research-quality.slidespec.json").read_text())
        slide = next(s for s in raw["slides"] if s["section"] == "overview")
        slide.update(slide_order=1, diagram_spec=None,
                     image_references=[{"id": "photo", "source_id": sid, "caption": "装置の写真"}],
                     citations=[{"source": {"source_id": sid, "locator": "利用者の自作写真"},
                                 "target_id": "photo", "attribution": "筆者撮影"}])
        slide["replacements"]["図題"] = [{"text": "装置の写真 [筆者撮影]"}]
        request = {"item": "操作動画", "slide_ids": [slide["slide_id"]], "reason": "動作を示す"}
        raw.update(presentation_id=pid, purpose_mode="general", slides=[slide],
                   author_requests=[request, {**request, "item": "正式な所属", "status": "received"}])
        saved = await session.call_tool("save_slide_spec", {"presentation_id": pid, "spec": raw, "expected_version": 0})
        assert not saved.is_error, saved
        job = (await session.call_tool("enqueue_generation", {"presentation_id": pid, "wait": False})).structured_content
        assert await asyncio.to_thread(process_one, store, local)
        done = (await session.call_tool("get_job", {"job_id": job["id"]})).structured_content
        assert done["state"] == "completed", done
        assert done["output"]["missing_author_requests"] == [{**request, "status": "missing", "pages": [1]}]
        report = (await session.call_tool("get_generation_report", {"job_id": job["id"]})).structured_content
        assert report["missing_author_requests"] == done["output"]["missing_author_requests"]
        patched = await session.call_tool("patch_slides", {"presentation_id": pid, "expected_version": 1,
                                                           "author_requests": [{**request, "status": "received"}]})
        assert not patched.is_error, patched
        assert store.project("local-user", pid)["spec"]["author_requests"][0]["status"] == "received"


def test_self_attribution_cannot_disguise_pdf_crops(store):
    from test_approved_content import own_image

    pid, raw, _, image = own_image(store)
    slide = raw["slides"][0]
    slide["citations"] = [{"source": {"source_id": image["source_id"], "locator": "Fig. 1"},
                           "target_id": "sample", "attribution": "筆者作成"}]
    with pytest.raises(StateError, match="not a PDF crop"):
        store.save_spec("alice", pid, SlideSpec.model_validate(raw), 0)


@pytest.mark.parametrize("fields", [{}, {"author": "Smith"}, {"year": 2024},
                                   {"author": "Smith", "year": 2024, "attribution": "筆者撮影"}])
def test_regular_citations_still_require_verified_author_and_year(fields):
    with pytest.raises(ValidationError):
        Citation.model_validate({"source": {"source_id": "source", "locator": "p.1"}, "target_id": "image", **fields})


def test_questions_and_completion_rules_are_delivered_without_invented_facts():
    workflow = next(d["text"] for d in authoring_context()["documents"] if d["id"] == "workflow")
    assert "各問には選択肢・既定値・論文の根拠" in workflow
    assert "最大3問、一度に" in workflow and "返事がなければ示した既定値で生成まで進み" in workflow
    assert "ページ番号付き" in workflow and "author_requests" in workflow
    assert "論文の切り抜き図・他者の画像を自作と推測しない" in workflow
