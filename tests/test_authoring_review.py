import io
import json

import pytest
from conftest import saved_project
from pydantic import ValidationError
from pypdf import PdfWriter

from research_slide_agent.auth import Auth
from research_slide_agent.authoring import AuthoringReview, ReviewQuestion
from research_slide_agent.models import SlideSpec
from research_slide_agent.server import make_mcp
from research_slide_agent.store import StateError, Store
from research_slide_agent.worker import process_one


def question(question_id="focus", **changes):
    return {"question_id": question_id, "category": "author_decision", "topic": question_id, "phase": "intake",
            "finding": "発表で優先する説明が未指定", "evidence": "依頼文に重点の指定がない",
            "prompt": "仕組みと検証結果のどちらを中心に説明しますか",
            "options": ["仕組み", "検証結果"], "default": "仕組み", "unanswered_action": "use_default",
            "changes": "概要の主張と各節へ割り当てる説明量を変える", **changes}


def paper_source(store, project, owner="alice"):
    output = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=400, height=300)
    writer.write(output)
    return store.register(owner, project, "synthetic.pdf", output.getvalue())["source_id"]


def test_legacy_generation_keeps_its_digest_and_needs_no_review(store, settings):
    project, _ = saved_project(store, count=1)
    pid = project["id"]
    assert store.authoring_review("alice", pid)["version"] == 0
    job = store.enqueue("alice", pid)
    assert process_one(store, settings)
    assert "authoring_review" not in json.loads(store.job("alice", job["id"])["output"])
    assert store.enqueue("alice", pid)["id"] == job["id"]


def test_auto_questions_defaults_and_historical_job_snapshot(store, settings):
    project, _ = saved_project(store, count=1)
    pid = project["id"]
    state = store.update_authoring_review("alice", pid, 0, questions=[question()], asked_question_ids=["focus"])
    assert state["question_count"] == 1 and state["question_rounds"] == 1
    job = store.enqueue("alice", pid)
    assert process_one(store, settings)
    first = json.loads(store.job("alice", job["id"])["output"])["authoring_review"]
    decision = first["decisions"][0]
    assert decision["status"] == "defaulted" and decision["answer"] == "仕組み"
    assert decision["answer_origin"] == "default_policy"
    state = store.authoring_review("alice", pid)
    store.update_authoring_review("alice", pid, state["version"], decisions=[
        {"question_id": "focus", "status": "answered", "answer": "検証結果"}])
    second = store.enqueue("alice", pid)
    assert second["id"] != job["id"]
    assert json.loads(store.job("alice", job["id"])["output"])["authoring_review"] == first
    assert store.authoring_review("alice", pid, version=1)["items"][0]["status"] == "pending"


def test_collaborative_pause_blocks_before_queue_and_before_cached_result(store, settings):
    project, _ = saved_project(store, count=1)
    pid = project["id"]
    prior = store.enqueue("alice", pid)
    assert process_one(store, settings)
    state = store.update_authoring_review("alice", pid, 0, mode="collaborative",
                                         questions=[question(unanswered_action="pause")], asked_question_ids=["focus"])
    state = store.update_authoring_review("alice", pid, state["version"], unanswered=True)
    assert state["needs_input"] and state["items"][0]["status"] == "pending"
    with pytest.raises(ValueError, match="NEEDS_INPUT"):
        store.enqueue("alice", pid)
    with store.connect() as con:
        assert con.execute("SELECT count(*) FROM jobs WHERE project=?", (pid,)).fetchone()[0] == 1
    assert store.job("alice", prior["id"])["state"] == "completed"
    with pytest.raises(ValueError, match="DEFAULT_NOT_ALLOWED"):
        store.update_authoring_review("alice", pid, state["version"], decisions=[
            {"question_id": "focus", "status": "defaulted"}])
    with pytest.raises(ValueError, match="DEFER_REASON_REQUIRED"):
        store.update_authoring_review("alice", pid, state["version"], decisions=[
            {"question_id": "focus", "status": "deferred"}])
    with pytest.raises(ValueError, match="MODE_REASON_REQUIRED"):
        store.update_authoring_review("alice", pid, state["version"], mode="autonomous")
    store.update_authoring_review("alice", pid, state["version"], decisions=[
        {"question_id": "focus", "status": "deferred", "answer": "この論点は外して草稿へ進めてください"}])
    assert store.enqueue("alice", pid)["id"] != prior["id"]


@pytest.mark.parametrize("mode,extra_allowed", [("autonomous", False), ("collaborative", True)])
def test_question_batches_and_repeated_topics(store, mode, extra_allowed):
    pid = store.create("alice")["id"]
    questions = [question(f"q{i}") for i in range(6)]
    state = store.update_authoring_review("alice", pid, 0, mode=mode, questions=questions,
                                         asked_question_ids=["q0", "q1", "q2"])
    same = store.update_authoring_review("alice", pid, state["version"], asked_question_ids=["q0", "q1"])
    assert same["question_count"] == 3
    with pytest.raises(ValueError, match="QUESTION_LIMIT"):
        store.update_authoring_review("alice", pid, same["version"], asked_question_ids=["q3", "q4", "q5"])
    if extra_allowed:
        state = store.update_authoring_review("alice", pid, same["version"], asked_question_ids=["q3", "q4"])
        assert state["question_count"] == 5 and state["question_rounds"] == 2
    else:
        with pytest.raises(ValueError, match="QUESTION_LIMIT"):
            store.update_authoring_review("alice", pid, same["version"], asked_question_ids=["q3"])
    state = store.authoring_review("alice", pid)
    with pytest.raises(ValueError, match="DUPLICATE_TOPIC"):
        store.update_authoring_review("alice", pid, state["version"], questions=[question("another", topic="q0")])


def test_access_question_uses_part_of_the_autonomous_budget(store):
    pid = store.create("alice")["id"]
    state = store.update_authoring_review("alice", pid, 0,
                                         questions=[question("access", category="material")],
                                         asked_question_ids=["access"])
    state = store.update_authoring_review("alice", pid, state["version"], questions=[question("q1"), question("q2")],
                                         asked_question_ids=["q1", "q2"])
    assert state["question_count"] == 3
    with pytest.raises(ValueError, match="QUESTION_LIMIT"):
        store.update_authoring_review("alice", pid, state["version"], questions=[question("q3")],
                                      asked_question_ids=["q3"])


def test_retry_does_not_relabel_an_old_job_as_using_new_answers(store):
    project, _ = saved_project(store, count=1)
    pid = project["id"]
    state = store.update_authoring_review("alice", pid, 0, questions=[question()])
    job = store.enqueue("alice", pid)
    claim = store.claim()
    store.finish(job["id"], claim["lease_token"], "failed", error="IO_FAILURE")
    state = store.authoring_review("alice", pid)
    store.update_authoring_review("alice", pid, state["version"], decisions=[
        {"question_id": "focus", "status": "answered", "answer": "検証結果"}])
    with pytest.raises(StateError, match="REVIEW_CHANGED_REENQUEUE"):
        store.retry("alice", job["id"])
    assert store.enqueue("alice", pid)["id"] != job["id"]


def test_changed_question_keeps_history_but_needs_a_new_answer(store):
    pid = store.create("alice")["id"]
    state = store.update_authoring_review("alice", pid, 0, mode="collaborative", questions=[question()])
    state = store.update_authoring_review("alice", pid, state["version"], decisions=[
        {"question_id": "focus", "status": "answered", "answer": "仕組み"}])
    answered_version = state["version"]
    changed = question(evidence="新しい発表条件が指定された", changes="説明の対象と図を変更する")
    state = store.update_authoring_review("alice", pid, state["version"], questions=[changed])
    assert state["items"][0]["status"] == "pending" and state["items"][0]["answer"] is None
    assert store.authoring_review("alice", pid, version=answered_version)["items"][0]["answer"] == "仕組み"


def test_material_delivery_requires_a_registered_file_and_ids_remain_optional(store):
    project, spec = saved_project(store, count=1)
    pid = project["id"]
    state = store.update_authoring_review("alice", pid, 0, questions=[question("file", category="material")])
    with pytest.raises(StateError, match="REVIEW_SOURCE_NOT_FOUND"):
        store.update_authoring_review("alice", pid, state["version"], decisions=[
            {"question_id": "file", "status": "answered", "answer": "添付しました", "received_source_ids": ["missing"]}])
    sid = paper_source(store, pid)
    state = store.update_authoring_review("alice", pid, state["version"], decisions=[
        {"question_id": "file", "status": "answered", "answer": "添付しました", "received_source_ids": [sid]}])
    assert state["items"][0]["received_source_ids"] == [sid]
    raw = spec.model_dump()
    request = {"item": "追加資料", "slide_ids": ["s1"], "reason": "構造を示す"}
    raw["author_requests"] = [request, request]
    SlideSpec.model_validate(raw)  # Legacy entries need no identifier.
    raw["author_requests"] = [{**request, "request_id": "same"}, {**request, "request_id": "same"}]
    with pytest.raises(ValidationError, match="request_ids must be distinct"):
        SlideSpec.model_validate(raw)


@pytest.mark.parametrize("changes", [{"category": "paper"}, {"category": "capability"}, {"changes": ""},
                                     {"options": ["仕組み"]}, {"default": "未指定"}, {"phase": "outline"}])
def test_only_content_changing_questions_with_options_and_evidence_are_accepted(changes):
    with pytest.raises(ValidationError):
        ReviewQuestion.model_validate(question(**changes))


def test_classification_sources_ownership_conflicts_and_restart(store, settings):
    pid = store.create("alice")["id"]
    sid = paper_source(store, pid)
    ref = {"source_id": sid, "locator": "p.1 §2"}
    questions = [question("choice", phase="outline", source_references=[ref])]
    for category in ("paper", "material", "capability"):
        questions.append(question(category, category=category, prompt="", options=[], default=None,
                                  unanswered_action="defer", source_references=[ref]))
    state = store.update_authoring_review("alice", pid, 0, questions=questions)
    assert {q["category"] for q in state["items"]} == {"paper", "author_decision", "material", "capability"}
    assert state["next_action"] == "read_source"
    with pytest.raises(StateError, match="REVIEW_VERSION_CONFLICT"):
        store.update_authoring_review("alice", pid, 0, brief="古い版からの書き込み")
    with pytest.raises(StateError, match="PROJECT_NOT_FOUND"):
        store.authoring_review("bob", pid)
    other = store.create("bob")["id"]
    foreign = paper_source(store, other, "bob")
    with pytest.raises(StateError, match="SOURCE_NOT_FOUND"):
        store.update_authoring_review("alice", pid, state["version"], questions=[
            question("foreign", phase="outline", source_references=[{"source_id": foreign, "locator": "p.1"}])])
    assert Store(settings).authoring_review("alice", pid) == state


def test_outline_and_only_related_page_changes_invalidate_an_answer(store, settings):
    project, spec = saved_project(store, count=2)
    pid = project["id"]
    outline = [{"slide_id": "s1", "section": "background", "title": "背景", "claim": "解決する課題を示す",
                "visual": "本文だけで示す", "question_ids": ["focus"]}]
    state = store.update_authoring_review("alice", pid, 0, mode="collaborative", outline=outline,
                                         questions=[question(slide_ids=["s1"], unanswered_action="pause")])
    assert state["next_action"] == "present_outline_and_ask"
    state = store.update_authoring_review("alice", pid, state["version"], outline_presented=True,
                                         asked_question_ids=["focus"])
    state = store.update_authoring_review("alice", pid, state["version"], decisions=[
        {"question_id": "focus", "status": "answered", "answer": "仕組み"}])
    assert state["outline_presented"]
    raw = spec.model_dump()
    raw["spec_version"] = 2
    raw["slides"][1]["title"] = "別ページの誤字修正"
    store.save_spec("alice", pid, SlideSpec.model_validate(raw), 1)
    assert not store.authoring_review("alice", pid)["needs_input"]
    raw["spec_version"] = 3
    raw["slides"][0]["title"] = "対象ページの主張を変更"
    store.save_spec("alice", pid, SlideSpec.model_validate(raw), 2)
    assert store.authoring_review("alice", pid)["needs_input"]
    with pytest.raises(ValueError, match="NEEDS_INPUT"):
        store.enqueue("alice", pid)
    state = store.authoring_review("alice", pid)
    store.update_authoring_review("alice", pid, state["version"], applied_question_ids=["focus"])
    job = store.enqueue("alice", pid)
    assert process_one(store, settings) and store.job("alice", job["id"])["state"] == "completed"


def test_material_answer_does_not_mark_a_missing_file_received(store):
    project, spec = saved_project(store, count=1)
    pid = project["id"]
    raw = spec.model_dump()
    raw["spec_version"] = 2
    raw["author_requests"] = [{"request_id": "photo", "item": "装置の写真", "slide_ids": ["s1"], "reason": "配置を示す"}]
    store.save_spec("alice", pid, SlideSpec.model_validate(raw), 1)
    state = store.update_authoring_review("alice", pid, 0, questions=[
        question("photo-question", category="material", author_request_id="photo")])
    state = store.update_authoring_review("alice", pid, state["version"], decisions=[
        {"question_id": "photo-question", "status": "answered", "answer": "写真は後で送ります"}])
    assert state["linked_material_requests"][0]["request_status"] == "missing"
    assert not state["linked_material_requests"][0]["received_source_ids"]
    assert store.project("alice", pid)["spec"]["author_requests"][0]["status"] == "missing"


@pytest.mark.asyncio
async def test_normal_mcp_tools_support_both_modes_and_report_review_snapshot(store, settings):
    settings.local = True
    mcp = make_mcp(store, settings, Auth(settings))

    async def call(name, **args):
        result = await mcp.call_tool(name, args)
        return json.loads(result.content[0].text)

    created = await call("create_project", authoring_mode="collaborative", brief="骨組みから相談")
    pid = created["id"]
    state = await call("update_authoring_review", presentation_id=pid, expected_version=1,
                       questions=[question()], asked_question_ids=["focus"])
    assert state["questions_to_ask"] == [] and state["awaiting_answers"] == ["focus"]
    state = await call("update_authoring_review", presentation_id=pid, expected_version=state["version"], decisions=[
        {"question_id": "focus", "status": "answered", "answer": "検証結果"}])
    from research_slide_agent.sample import sample_spec

    spec = sample_spec(pid, count=1)
    await call("save_slide_spec", presentation_id=pid, expected_version=0, spec=spec.model_dump())
    job = await call("enqueue_generation", presentation_id=pid, wait=False)
    assert process_one(store, settings)
    report = await call("get_generation_report", job_id=job["id"])
    assert report["authoring_review"]["decisions"][0]["answer_origin"] == "user_chat"
    assert (await call("get_authoring_review", presentation_id=pid))["mode"] == "collaborative"


def test_review_schema_and_optional_material_ids():
    from pathlib import Path

    assert json.loads(Path("schemas/authoring-review.json").read_text()) == AuthoringReview.model_json_schema()
    AuthoringReview.model_validate_json(Path("examples/authoring-review.json").read_text())
