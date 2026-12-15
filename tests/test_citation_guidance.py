"""Citation failures retain validation and explain the complete repair, using synthetic sources."""

import pytest
from pydantic import ValidationError

from research_slide_agent.models import Citation, Slide, SlideSpec


@pytest.mark.parametrize("visual,target", [("table_spec", "table"), ("diagram_spec", "diagram")])
def test_visual_citation_error_identifies_target_and_required_metadata(visual, target):
    ref = {"source_id": "paper", "locator": "p.1"}
    slide = {"slide_id": "example", "slide_order": 1, "prototype_id": "results_table", "section": "results",
             "title": "実験結果", "source_references": [ref]}
    if target == "table":
        slide[visual] = {"columns": ["対象", "値"], "rows": [["試料", "1"]]}
    else:
        slide.update(prototype_id="method", section="method", title="提案手法")
        slide[visual] = {"kind": "flowchart", "nodes": [{"id": "step", "text": "合成処理"}]}
    with pytest.raises(ValidationError, match=f"target_id='{target}'") as error:
        Slide.model_validate(slide)
    assert "author/year" in str(error.value) and "own_research" in str(error.value)
    slide["citations"] = [{"target_id": target, "source": ref, "author": "Test", "year": 2025}]
    Slide.model_validate(slide)
    slide["citations"][0]["target_id"] = slide["slide_id"]
    with pytest.raises(ValidationError, match="never slide_id"):
        Slide.model_validate(slide)


def test_missing_citation_year_directs_to_pdf_metadata_not_self_attribution():
    with pytest.raises(ValidationError, match="set_source_metadata") as error:
        Citation.model_validate({"source": {"source_id": "paper", "locator": "p.1"}, "target_id": "table"})
    assert "never PDF content" in str(error.value)


def test_own_research_text_reference_still_needs_a_body_citation():
    ref = {"source_id": "paper", "locator": "p.1"}
    raw = {"presentation_id": "project", "purpose_mode": "general", "spec_version": 1,
           "presentation_metadata": {"title": "合成題材", "audience": "学生", "purpose": "説明", "duration_minutes": 5,
                                     "talk_type": "own_research", "primary_source_id": "paper"},
           "slides": [{"slide_id": "body", "slide_order": 1, "prototype_id": "background", "section": "background",
                       "title": "研究背景", "replacements": {"背景の箇条書き": [{"text": "合成資料の課題"}]},
                       "source_references": [ref]}]}
    with pytest.raises(ValidationError, match="Target a populated body slot"):
        SlideSpec.model_validate(raw)
    raw["slides"][0]["citations"] = [{"target_id": "背景の箇条書き", "source": ref, "author": "Test", "year": 2025}]
    SlideSpec.model_validate(raw)
