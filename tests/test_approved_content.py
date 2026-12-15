"""Stage-one content checks use synthetic topics, never evaluation answer keys."""

import io
import json
from copy import deepcopy
from pathlib import Path

import pytest
from PIL import Image
from pptx import Presentation
from pydantic import ValidationError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from research_slide_agent.engine import generate, template_info, verify
from research_slide_agent.models import SlideSpec
from research_slide_agent.prototypes import authoring_feedback
from research_slide_agent.round_trips import compact_feedback, merge_slides
from research_slide_agent.rules import authoring_context
from research_slide_agent.store import StateError
from research_slide_agent.worker import process_one

TEMPLATE = Path("templates/lab-template.pptx")
NEW_CODES = {"THESIS_THREAD_REVIEW", "UNEXPECTED_RESULT_DROPPED", "METHOD_EXAMPLE_MISSING", "STIMULUS_MISSING",
             "COVER_NAME_ORDER", "AFFILIATION_ABBREVIATED", "CITATION_FORMAT", "SELF_CITATION_REVIEW",
             "SUMMARY_KEY_VISUAL_MISSING", "PLAN_RESULT_REVIEW", "TABLE_SOURCE_REVIEW"}


def quality():
    return json.loads(Path("examples/research-quality.slidespec.json").read_text())


def page(raw, section):
    return next(s for s in raw["slides"] if s["section"] == section)


def feedback(raw, sources=None):
    result = authoring_feedback(TEMPLATE, SlideSpec.model_validate(raw), sources=sources)
    for warning in result["warnings"]:
        if warning["code"] in NEW_CODES:
            assert {"code", "slide_id", "slot", "evidence", "fix_example", "deterministic"} <= warning.keys()
            assert isinstance(warning["evidence"], str) and isinstance(warning["deterministic"], bool)
    return result


def found(raw, code, sources=None):
    return [w for w in feedback(raw, sources)["warnings"] if w["code"] == code]


def put(raw, section, text):
    slide = page(raw, section)
    slot = next(iter(slide["content_map"].values()))[0]
    slide["replacements"][slot] = [{"text": text}]
    return slide, slot


def pdf_bytes(text="Test instructions: choose one sample."):
    writer = PdfWriter()
    sheet = writer.add_blank_page(width=400, height=200)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    sheet[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 20 160 Td ({text}) Tj ET".encode())
    sheet[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.mark.parametrize("present", [False, True])
@pytest.mark.parametrize("use_terms", [False, True])
def test_thesis_checks_displayed_body_across_related_objective_summary(present, use_terms):
    raw = quality()
    raw["presentation_metadata"].update(thesis="測定の安定性", thesis_terms=["安定"] if use_terms else [])
    for section in ("related", "objective", "summary"):
        if present:
            put(raw, section, "安定した測定" if use_terms else "測定の安定性を確保")
        else:
            page(raw, section)["title"] = "測定の安定性"  # Titles do not satisfy a body check.
    warnings = found(raw, "THESIS_THREAD_REVIEW")
    assert len(warnings) == (0 if present else 3)
    assert not found(quality(), "THESIS_THREAD_REVIEW")


@pytest.mark.parametrize("outcome", [None, "match", "mismatch", "partial"])
@pytest.mark.parametrize("preserved", [False, True])
def test_unexpected_result_is_checked_in_both_overview_and_summary(outcome, preserved):
    raw = quality()
    result = page(raw, "results")
    result["outcome"] = outcome
    result["content_map"]["result"] = ["表の結果要点"]
    slot = result["content_map"]["result"][0]
    assert slot != "table"
    result["replacements"][slot] = [{"text": "条件乙では誤差が増大"}]
    if preserved:
        for section in ("overview", "summary"):
            target = page(raw, section)
            target["replacements"][target["content_map"]["result"][0]] = [{"text": "誤差が増大"}]
    warnings = found(raw, "UNEXPECTED_RESULT_DROPPED")
    assert len(warnings) == (2 if outcome in {"mismatch", "partial"} and not preserved else 0)


def test_patch_keeps_cross_page_warnings_and_their_evidence():
    raw = quality()
    slide = page(raw, "results")
    slide["outcome"] = "mismatch"
    slide["content_map"]["result"] = ["表の結果要点"]
    slide["replacements"][slide["content_map"]["result"][0]] = [{"text": "誤差が増大"}]
    spec, changed = merge_slides(raw, [slide], [], 1)
    compact = compact_feedback(authoring_feedback(TEMPLATE, spec), changed)
    unexpected = [w for w in compact["warnings"] if w["code"] == "UNEXPECTED_RESULT_DROPPED"]
    assert len(unexpected) == 2
    assert all(w["slide_id"] not in changed and "誤差が増大" in w["evidence"] for w in unexpected)


@pytest.mark.parametrize("mapped", [False, True])
def test_stimulus_missing_uses_registered_paper_text_without_blocking_save(store, mapped):
    project = store.create("alice")
    source = store.register("alice", project["id"], "study.pdf", pdf_bytes(), author="山田太郎", year=2025)
    raw = quality()
    raw.update(presentation_id=project["id"])
    raw["presentation_metadata"]["primary_source_id"] = source["source_id"]
    if mapped:
        item = page(raw, "experiment")
        item["content_map"]["stimulus"] = item["content_map"]["conditions"]
    result = store.save_spec("alice", project["id"], SlideSpec.model_validate(raw), 0)
    warnings = [w for w in result["authoring_feedback"]["warnings"] if w["code"] == "STIMULUS_MISSING"]
    assert bool(warnings) is not mapped
    assert store.project("alice", project["id"])["version"] == 1


def test_stimulus_without_source_evidence_is_not_guessed():
    assert not found(quality(), "STIMULUS_MISSING")


@pytest.mark.parametrize("mode", ["unlinked", "linked", "legacy", "general"])
def test_native_table_trace_warning_is_advisory_and_preserves_legacy_specs(store, mode):
    project = store.create("alice")
    source = store.register("alice", project["id"], "study.pdf", pdf_bytes(), author="Test", year=2025)
    raw = quality()
    raw["presentation_id"] = project["id"]
    if mode != "legacy":
        raw["presentation_metadata"]["primary_source_id"] = source["source_id"]
    if mode == "general":
        raw["purpose_mode"] = "general"
    if mode == "linked":
        ref = {"source_id": source["source_id"], "locator": "p.1 Table 2"}
        for table in (s for s in raw["slides"] if s.get("table_spec")):
            table["source_references"] = [ref]
            targets = ["table", "diagram"] if table.get("diagram_spec") else ["table"]
            table["citations"] = [{"target_id": target, "source": ref, "author": "Test", "year": 2025}
                                  for target in targets]
    saved = store.save_spec("alice", project["id"], SlideSpec.model_validate(raw), 0)
    warnings = [w for w in saved["authoring_feedback"]["warnings"] if w["code"] == "TABLE_SOURCE_REVIEW"]
    assert bool(warnings) is (mode == "unlinked")
    assert all({"code", "slide_id", "slot", "evidence", "fix_example", "deterministic"} <= w.keys() for w in warnings)
    assert all(not w["deterministic"] and w["slot"] == "table" and w["evidence"] for w in warnings)
    assert store.project("alice", project["id"])["version"] == 1


@pytest.mark.parametrize("error", [IndexError("empty page tree"), ValueError("invalid content stream")])
def test_advisory_pdf_parse_failure_does_not_block_save(store, monkeypatch, error):
    project = store.create("alice")
    source = store.register("alice", project["id"], "study.pdf", pdf_bytes())
    raw = quality()
    raw["presentation_id"] = project["id"]
    raw["presentation_metadata"]["primary_source_id"] = source["source_id"]

    def broken_inventory(data):
        raise error

    monkeypatch.setattr("research_slide_agent.content_feedback.inventory", broken_inventory)
    store.save_spec("alice", project["id"], SlideSpec.model_validate(raw), 0)
    assert store.project("alice", project["id"])["version"] == 1


def test_stimulus_after_results_is_rejected_but_legacy_and_multiple_cycles_work():
    raw = quality()
    experiment = page(raw, "experiment")
    experiment["content_map"]["stimulus"] = experiment["content_map"]["conditions"]
    SlideSpec.model_validate(raw)
    for section in ("experiment", "results", "discussion"):
        item = deepcopy(page(raw, section))
        item["slide_id"] += "-second"
        raw["slides"].insert(-1, item)
    for i, slide in enumerate(raw["slides"], 1):
        slide["slide_order"] = i
    SlideSpec.model_validate(raw)
    del experiment["content_map"]["stimulus"]
    with pytest.raises(ValidationError, match="stimulus must precede results"):
        SlideSpec.model_validate(raw)
    SlideSpec.model_validate(quality())


@pytest.mark.parametrize("separate_example", [False, True])
def test_method_example_is_advice_for_the_whole_method_section(separate_example):
    raw = quality()
    assert len(found(raw, "METHOD_EXAMPLE_MISSING")) == 1
    method = page(raw, "method")
    if separate_example:
        method = deepcopy(method)
        method.update(slide_id="worked-example", section="example")
        raw["slides"].insert(raw["slides"].index(page(raw, "experiment")), method)
        for i, slide in enumerate(raw["slides"], 1):
            slide["slide_order"] = i
    method["content_map"]["example"] = method["content_map"]["process"]
    assert not found(raw, "METHOD_EXAMPLE_MISSING")


@pytest.mark.parametrize("reverse", [False, True])
def test_cover_order_matches_registered_author_ignoring_spaces(reverse):
    raw = quality()
    page(raw, "cover")["replacements"]["著者"] = [{"text": "架空大学　山田 太郎" if reverse else "山田 太郎　架空大学"}]
    sources = {"paper": {"kind": "pdf", "author": "山田太郎"}}
    assert bool(found(raw, "COVER_NAME_ORDER", sources)) is reverse
    assert not found(raw, "COVER_NAME_ORDER")


@pytest.mark.parametrize("affiliation,abbreviated", [("架空高専", True), ("Example Univ.", True),
                                                    ("架空工業高等専門学校", False), ("架空大学工学部", False)])
def test_cover_abbreviation_is_a_review_candidate(affiliation, abbreviated):
    raw = quality()
    page(raw, "cover")["replacements"]["著者"] = [{"text": f"山田太郎　{affiliation}"}]
    warnings = found(raw, "AFFILIATION_ABBREVIATED")
    assert bool(warnings) is abbreviated
    assert all(not w["deterministic"] for w in warnings)


@pytest.mark.parametrize("text,bad", [("先行研究 (Smith ら , 2025)", True), ("研究 (2023)", True),
                                     ("山田ら(2025)", True), ("研究（Smith et al., 2025）", True),
                                     ("研究 (山田ら,2024)", True),
                                     ("結果 (表1)", False), ("条件 (n=20)", False),
                                     ("Smithら '25", False), ("先行研究 [Smithら '25]", False)])
def test_inline_citation_format_avoids_non_citation_parentheses(text, bad):
    raw = quality()
    put(raw, "background", text)
    assert bool(found(raw, "CITATION_FORMAT")) is bad


def own_image(store, *, crop=True):
    project = store.create("alice")
    source = store.register("alice", project["id"], "study.pdf", pdf_bytes(), author="山田", year=2025)
    data = io.BytesIO()
    Image.new("RGB", (100, 80), "gray").save(data, format="PNG")
    origin = {"operation": "pdf_crop_v1", "source_id": source["source_id"], "sha256": source["sha256"],
              "page": 1, "figure": "Fig. 1"} if crop else None
    image = store.register("alice", project["id"], "sample.png", data.getvalue(), _origin=origin)
    raw = quality()
    slide = page(raw, "overview")
    slide.update(slide_order=1, diagram_spec=None, image_references=[
        {"id": "sample", "source_id": image["source_id"], "caption": "Fig. 1"}])
    slide["replacements"]["図題"] = [{"text": "Fig. 1"}]
    slide["source_references"] = [{"source_id": source["source_id"], "locator": "p.1 Fig. 1"}]
    raw.update(presentation_id=project["id"], purpose_mode="general", slides=[slide])
    raw["presentation_metadata"].update(talk_type="own_research", primary_source_id=source["source_id"])
    return project["id"], raw, source, image


def test_own_paper_image_without_self_citation_saves_patches_and_generates(store, settings):
    pid, raw, _, _ = own_image(store)
    spec = SlideSpec.model_validate(raw)
    store.save_spec("alice", pid, spec, 0)
    patched, _ = merge_slides(store.project("alice", pid)["spec"], raw["slides"], [], 1)
    store.save_spec("alice", pid, patched, 1)
    job = store.enqueue("alice", pid)
    assert process_one(store, settings)
    done = store.job("alice", job["id"])
    assert done["state"] == "completed", done
    deck = Presentation(store.root / json.loads(done["output"])["pptx"])
    assert "Fig. 1" in "".join(s.text for s in deck.slides[0].shapes if s.has_text_frame)
    assert "'25" not in "".join(s.text for s in deck.slides[0].shapes if s.has_text_frame)


@pytest.mark.parametrize("failure", ["review", "no_primary", "photo", "other_paper", "missing_primary"])
def test_own_research_citation_exception_cannot_hide_other_sources(store, failure):
    pid, raw, _, _ = own_image(store, crop=failure != "photo")
    metadata = raw["presentation_metadata"]
    if failure == "review":
        metadata["talk_type"] = "paper_review"
    elif failure == "no_primary":
        metadata.pop("primary_source_id")
    elif failure == "other_paper":
        other = store.register("alice", pid, "other.pdf", pdf_bytes("Other study."))
        metadata["primary_source_id"] = other["source_id"]
        raw["slides"][0]["source_references"] = []
    elif failure == "missing_primary":
        metadata["primary_source_id"] = "not-uploaded"
        raw["slides"][0]["source_references"] = []
    with pytest.raises((ValidationError, StateError), match="citation|citations|Primary source"):
        store.save_spec("alice", pid, SlideSpec.model_validate(raw), 0)


@pytest.mark.parametrize("talk_type,expected", [("own_research", True), ("paper_review", False)])
@pytest.mark.parametrize("crop", [False, True])
def test_self_citation_review_is_limited_to_the_original_paper(store, talk_type, expected, crop):
    _, raw, source, image = own_image(store, crop=crop)
    sources = {source["source_id"]: source, image["source_id"]: image}
    slide = raw["slides"][0]
    raw["presentation_metadata"]["talk_type"] = talk_type
    slide["citations"] = [{"target_id": "sample", "source": slide["source_references"][0],
                           "author": "山田", "year": 2025}]
    slide["replacements"]["図題"] = [{"text": "Fig. 1 [山田 '25]"}]
    assert bool(found(raw, "SELF_CITATION_REVIEW", sources)) is (expected and crop)
    raw["presentation_metadata"]["primary_source_id"] = "another-paper"
    assert not found(raw, "SELF_CITATION_REVIEW", sources)
    assert source["source_id"] != "another-paper"


def test_own_research_with_external_image_still_needs_its_citation(store):
    pid, raw, _, image = own_image(store)
    data = store.file("alice", pid, image["source_id"])["path"].read_bytes()
    external = store.register("alice", pid, "other.png", data, author="Smith", year=2024)
    slide = raw["slides"][0]
    slide.update(prototype_id="method", composition="two_images", section="method", content_map={},
                 replacements={"手法の説明": [{"text": "原図の比較"}],
                               "図題": [{"text": "Fig. 1 / 比較図 [Smith '24]"}]})
    slide["image_references"].append({"id": "other", "source_id": external["source_id"], "caption": "比較図"})
    slide["citations"] = [{"target_id": "other", "source": {"source_id": external["source_id"], "locator": "比較図"},
                           "author": "Smith", "year": 2024}]
    store.save_spec("alice", pid, SlideSpec.model_validate(raw), 0)
    slide["citations"] = []
    raw["spec_version"] = 2
    with pytest.raises(StateError, match="Each image requires a citation"):
        store.save_spec("alice", pid, SlideSpec.model_validate(raw), 1)


def test_summary_uses_overview_without_modifying_template(tmp_path):
    raw = quality()
    assert found(raw, "SUMMARY_KEY_VISUAL_MISSING")
    summary, overview = page(raw, "summary"), deepcopy(page(raw, "overview"))
    overview.update(slide_id=summary["slide_id"], slide_order=summary["slide_order"], section="summary", title="まとめ")
    overview["replacements"]["小見出し：結果"] = [{"text": "結果と今後の課題"}]
    overview["content_map"]["future"] = overview["content_map"]["result"]
    raw["slides"][-1] = overview
    before = TEMPLATE.read_bytes()
    assert not found(raw, "SUMMARY_KEY_VISUAL_MISSING")
    output = tmp_path / "summary.pptx"
    spec = SlideSpec.model_validate(raw)
    report = generate(TEMPLATE, spec, output)
    assert verify(TEMPLATE, output, spec, report)["status"] == "passed"
    assert TEMPLATE.read_bytes() == before


def plan_spec():
    raw = quality()
    raw["presentation_metadata"]["stage"] = "plan"
    raw["slides"] = [s for s in raw["slides"] if s["section"] not in {"results", "discussion"}]
    for section in ("overview", "summary"):
        slide = page(raw, section)
        for slot in slide["content_map"].pop("result"):
            slide["replacements"][slot] = [{"text": "比較実験を計画"}]
    for section in ("validation", "plan"):
        slide = deepcopy(page(raw, "experiment"))
        slide.update(slide_id=section, section=section, title="動作確認" if section == "validation" else "今後の計画")
        raw["slides"].insert(-1, slide)
    for i, slide in enumerate(raw["slides"], 1):
        slide["slide_order"] = i
    return raw


def test_plan_saves_and_generates_without_fabricated_result_pages(store, settings):
    raw = plan_spec()
    project = store.create("alice")
    raw["presentation_id"] = project["id"]
    saved = store.save_spec("alice", project["id"], SlideSpec.model_validate(raw), 0)
    assert not any("result" in p["missing_page_roles"] for p in saved["authoring_feedback"]["pages"])
    job = store.enqueue("alice", project["id"])
    assert process_one(store, settings)
    assert store.job("alice", job["id"])["state"] == "completed"


@pytest.mark.parametrize("stage", [None, "completed", "preliminary"])
def test_completed_and_preliminary_keep_existing_result_requirements(stage):
    raw = plan_spec()
    if stage:
        raw["presentation_metadata"]["stage"] = stage
    else:
        raw["presentation_metadata"].pop("stage")
    with pytest.raises(ValidationError, match="all research sections"):
        SlideSpec.model_validate(raw)
    good = quality()
    if stage:
        good["presentation_metadata"]["stage"] = stage
    SlideSpec.model_validate(good)


def test_plan_result_numbers_are_advice_but_validation_values_are_allowed():
    raw = plan_spec()
    overview = page(raw, "overview")
    overview["content_map"]["result"] = ["結果の記入欄"]
    overview["replacements"]["結果の記入欄"] = [{"text": "正答率90%"}]
    validation = page(raw, "validation")
    validation["replacements"]["実験条件"] = [{"text": "3件で動作を確認"}]
    warnings = found(raw, "PLAN_RESULT_REVIEW")
    assert len(warnings) == 1 and warnings[0]["slide_id"] == overview["slide_id"]


def test_new_warning_shape_and_general_mode_scope():
    raw = quality()
    raw["presentation_metadata"]["thesis"] = "測定の安定性"
    warnings = [w for w in feedback(raw)["warnings"] if w["code"] in NEW_CODES]
    assert warnings
    for warning in warnings:
        assert {"code", "slide_id", "slot", "evidence", "fix_example", "deterministic"} <= warning.keys()
        assert isinstance(warning["deterministic"], bool)
        assert warning["fix_example"]
    raw["purpose_mode"] = "general"
    assert not (NEW_CODES & {w["code"] for w in feedback(raw)["warnings"]})


def test_catalog_distinguishes_advisory_roles_and_stage_requirements():
    info = template_info(TEMPLATE)
    assert info["advisory_content_roles"] == {"method": ["example"], "experiment": ["stimulus"]}
    assert "results" not in info["required_content_roles_by_stage"]["plan"]
    assert "result" not in info["required_content_roles_by_stage"]["plan"]["summary"]
    assert "result" in info["required_content_roles"]["summary"]
    assert "result" in info["required_content_roles_by_stage"]["plan"]["related"]


def test_rules_deliver_discussion_rubric_and_paper_only_examples():
    docs = {d["id"]: d["text"] for d in authoring_context()["documents"]}
    assert "理由の候補が2つ以上あるか" in docs["workflow"]
    assert "評価方法の限界があるか" in docs["workflow"]
    assert "論文にない主張を事実として書いていないか" in docs["workflow"]
    assert "論文にない例の値や式" in docs["workflow"]
    assert "著者確認" in docs["professor"]
    assert "結果より前" in docs["canonical"]


@pytest.mark.parametrize("path", sorted(Path("examples").glob("*.slidespec.json")), ids=lambda p: p.name)
def test_existing_examples_remain_valid(path):
    SlideSpec.model_validate_json(path.read_text())
