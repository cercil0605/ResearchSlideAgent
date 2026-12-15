"""Synthetic research claims survive layout fixes, moves and slide patches."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from research_slide_agent.content_feedback import OVERFLOW_GUIDANCE
from research_slide_agent.engine import LayoutError, generate
from research_slide_agent.models import SlideSpec
from research_slide_agent.prototypes import authoring_feedback
from research_slide_agent.round_trips import compact_feedback, merge_slides

TEMPLATE = Path("templates/lab-template.pptx")
SLOT = "背景の箇条書き"
CLAIM = "条件甲では誤差が減少した。"
EXCEPTION = "条件乙では差が認められなかった。"


def example(project="demo", section="results", texts=(CLAIM, EXCEPTION)):
    return SlideSpec.model_validate({
        "schema_version": "1.3", "purpose_mode": "general", "presentation_id": project, "spec_version": 1,
        "presentation_metadata": {"title": "架空の測定手法の比較", "audience": "研究者",
                                  "purpose": "測定条件の比較", "duration_minutes": 10, "language": "ja"},
        "slides": [{"slide_id": "finding", "slide_order": 1, "prototype_id": "background",
                    "section": section, "title": "架空の比較結果",
                    "replacements": {SLOT: [{"text": text} for text in texts]}}],
    })


def dropped(feedback):
    return [w for w in feedback["warnings"] if w["code"] == "CONTENT_DROPPED_ON_FIX"]


@pytest.mark.parametrize("section", ["results", "discussion", "summary"])
def test_resave_reports_removed_bullet_with_original_slide_and_text(store, section):
    project = store.create("alice")["id"]
    spec = example(project, section)
    assert not dropped(store.save_spec("alice", project, spec, 0)["authoring_feedback"])
    newer = example(project, section, (CLAIM,))
    newer.spec_version = 2
    feedback = store.save_spec("alice", project, newer, 1)["authoring_feedback"]
    warnings = dropped(feedback)
    assert len(warnings) == 1
    assert (warnings[0]["slide_id"], warnings[0]["slot"], warnings[0]["evidence"]) == ("finding", SLOT, EXCEPTION)
    assert warnings[0]["deterministic"] is True
    assert OVERFLOW_GUIDANCE in warnings[0]["fix_example"]
    assert store.project("alice", project)["version"] == 2  # advisory, still saves
    newer.spec_version = 3
    assert not dropped(store.save_spec("alice", project, newer, 2)["authoring_feedback"])


def test_missing_sentence_inside_retained_paragraph_is_reported():
    old = example(texts=(CLAIM + EXCEPTION,))
    newer = example(texts=(CLAIM,))
    feedback = authoring_feedback(TEMPLATE, newer, previous_spec=old.model_dump())
    assert [w["evidence"] for w in dropped(feedback)] == [EXCEPTION]


def test_patch_deletion_keeps_warning_even_when_original_slide_no_longer_exists(store):
    project = store.create("alice")["id"]
    old = example(project)
    store.save_spec("alice", project, old, 0)
    replacement = {**deepcopy(old.slides[0].model_dump()), "slide_id": "other", "replacements": {}}
    newer, changed = merge_slides(old.model_dump(), [replacement], ["finding"], 1)
    result = store.save_spec("alice", project, newer, 1)
    feedback = compact_feedback(result["authoring_feedback"], changed)
    assert {w["slide_id"] for w in dropped(feedback)} == {"finding"}
    assert {w["evidence"] for w in dropped(feedback)} == {CLAIM, EXCEPTION}


def test_move_split_merge_and_typographic_rewording_do_not_warn(store):
    project = store.create("alice")["id"]
    old = example(project, texts=("条件Ａでは 誤差が減少した。" + EXCEPTION,))
    store.save_spec("alice", project, old, 0)
    moved = deepcopy(old.slides[0].model_dump())
    moved.update(slide_id="moved", section="discussion", replacements={
        SLOT: [{"runs": [{"text": "条件Aでは誤差が"}, {"text": "減少した", "emphasis": True}]},
               {"text": EXCEPTION}],
    })
    newer, changed = merge_slides(old.model_dump(), [moved], ["finding"], 1)
    feedback = store.save_spec("alice", project, newer, 1)["authoring_feedback"]
    assert not dropped(compact_feedback(feedback, changed))


@pytest.mark.parametrize(("before", "after"), [
    ("差は認められなかった。", "差は認められた。"),
    ("変化は-3だった。", "変化は3だった。"),
    ("平均は1.2だった。", "平均は12だった。"),
    ("割合は50%だった。", "割合は50だった。"),
])
def test_small_but_material_changes_are_not_hidden_by_similarity(before, after):
    old, newer = example(texts=(before,)), example(texts=(after,))
    assert [w["evidence"] for w in dropped(authoring_feedback(
        TEMPLATE, newer, previous_spec=old.model_dump()))] == [before]


def test_body_moved_into_table_is_preserved_but_removed_table_cell_is_reported():
    old = example()
    newer = example(texts=())
    table = {"columns": ["条件", "観察"], "rows": [["甲", CLAIM], ["乙", EXCEPTION]]}
    raw = newer.model_dump()
    raw["slides"][0].update(prototype_id="results_table", table_spec=table)
    newer = SlideSpec.model_validate(raw)
    assert not dropped(authoring_feedback(TEMPLATE, newer, previous_spec=old.model_dump()))
    removed = newer.model_dump()
    removed["slides"][0]["table_spec"]["rows"][1][1] = CLAIM
    feedback = authoring_feedback(TEMPLATE, SlideSpec.model_validate(removed), previous_spec=newer.model_dump())
    assert [(w["slot"], w["evidence"]) for w in dropped(feedback)] == [("table", EXCEPTION)]


def test_titles_and_captions_cannot_replace_missing_body():
    old = example(texts=(CLAIM,))
    raw = example(texts=()).model_dump()
    raw["slides"][0].update(prototype_id="results_figure", title=CLAIM, replacements={
        "図題": [{"text": CLAIM}],
    })
    feedback = authoring_feedback(TEMPLATE, SlideSpec.model_validate(raw), previous_spec=old.model_dump())
    assert [w["evidence"] for w in dropped(feedback)] == [CLAIM]


def test_unprotected_section_and_older_schema_do_not_block_saving(store):
    project = store.create("alice")["id"]
    old = example(project, section="background")
    store.save_spec("alice", project, old, 0)
    legacy = old.model_dump()
    legacy["schema_version"] = "1.2"
    with store.connect() as con:
        con.execute("UPDATE projects SET spec=? WHERE id=?", (json.dumps(legacy), project))
    newer = example(project, section="background", texts=())
    newer.spec_version = 2
    assert not dropped(store.save_spec("alice", project, newer, 1)["authoring_feedback"])


@pytest.mark.parametrize("section", ["method", "experiment", "metric"])
def test_method_and_experiment_quantities_are_checked_without_blocking_save(store, section):
    project = store.create("alice")["id"]
    old = example(project, section=section, texts=("設定は12.5 MHzで、測定間隔は4 msとする。",))
    store.save_spec("alice", project, old, 0)
    newer = example(project, section=section, texts=("測定間隔は4 msとする。",))
    newer.spec_version = 2
    result = store.save_spec("alice", project, newer, 1)
    warnings = [w for w in result["authoring_feedback"]["warnings"] if w["code"] == "QUANTITY_DROPPED_ON_FIX"]
    assert len(warnings) == 1 and "12.5 MHz" in warnings[0]["evidence"]
    assert {"code", "slide_id", "slot", "evidence", "fix_example", "deterministic"} <= warnings[0].keys()
    assert store.project("alice", project)["version"] == 2


def test_quantity_moves_and_typography_do_not_warn_but_units_still_matter():
    old = example(section="method", texts=("設定は１２．５ MHzとする。",))
    newer = example(section="experiment", texts=("12.5MHzを使用する。",))
    feedback = authoring_feedback(TEMPLATE, newer, previous_spec=old.model_dump())
    assert not any(w["code"] == "QUANTITY_DROPPED_ON_FIX" for w in feedback["warnings"])
    changed = example(section="method", texts=("設定は12.5 kHzとする。",))
    feedback = authoring_feedback(TEMPLATE, changed, previous_spec=old.model_dump())
    assert any(w["code"] == "QUANTITY_DROPPED_ON_FIX" for w in feedback["warnings"])


@pytest.mark.parametrize("kind", ["text", "table_rows", "table_height"])
def test_overflow_feedback_and_generation_prescribe_claim_preserving_order(tmp_path, kind):
    raw = example(texts=("説明文" * 250,)).model_dump()
    if kind.startswith("table"):
        raw["slides"][0].update(prototype_id="results_table", replacements={}, table_spec={
            "columns": ["条件", "観察"],
            "rows": [["甲", "値"]] * 8 if kind == "table_rows" else [["甲", "説明文" * 50]] * 3,
        })
    spec = SlideSpec.model_validate(raw)
    feedback = authoring_feedback(TEMPLATE, spec, images={})
    layout = next(w for w in feedback["warnings"] if w["code"] == "LAYOUT_WILL_FAIL")
    assert layout["fix_example"] == OVERFLOW_GUIDANCE
    assert OVERFLOW_GUIDANCE in layout["guidance"]
    problems = feedback["pages"][0]["fit_problems"]
    assert problems and all(p["fix_example"] == OVERFLOW_GUIDANCE for p in problems)
    with pytest.raises(LayoutError) as error:
        generate(TEMPLATE, spec, tmp_path / "overflow.pptx")
    assert OVERFLOW_GUIDANCE in str(error.value)
    assert all(p["fix_example"] == OVERFLOW_GUIDANCE for p in error.value.problems)


def test_authoring_rules_allow_extra_stimulus_and_summary_pages():
    rules = Path("plugins/research-slide-agent/skills/research-slides/references/authoring-workflow.md").read_text()
    assert "必須の刺激・問い・指示のページと、まとめのキー画像" in rules
    assert "この目安に上乗せしてよい" in rules
    assert rules.index("1. スライドを分ける。") < rules.index("2. 図や表を") < rules.index("3. 意味を変えず")
    assert "CONTENT_DROPPED_ON_FIX" in rules
