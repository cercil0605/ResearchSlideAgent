"""Durable authoring decisions reported by the client, not a second LLM or proof of user consent."""

from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import Field, model_validator

from .models import Model, SourceRef

Mode = Literal["autonomous", "collaborative"]
Phase = Literal["intake", "outline", "draft", "final"]
Status = Literal["pending", "answered", "defaulted", "deferred", "omitted", "declined", "resolved"]


class ReviewQuestion(Model):
    question_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    category: Literal["paper", "author_decision", "material", "capability"]
    topic: str = Field(min_length=1, max_length=100)
    scope: str = Field(default="全体", min_length=1, max_length=150)
    phase: Phase = "outline"
    slide_ids: list[str] = Field(default_factory=list, max_length=40)
    finding: str = Field(min_length=1, max_length=300)
    evidence: str = Field(min_length=1, max_length=400)
    source_references: list[SourceRef] = Field(default_factory=list, max_length=8)
    prompt: str = Field(default="", max_length=400)
    options: list[str] = Field(default_factory=list, max_length=3)
    default: str | None = Field(default=None, max_length=200)
    changes: str = Field(default="", max_length=300)
    unanswered_action: Literal["use_default", "defer", "omit", "pause"] = "defer"
    author_request_id: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def check_question(self):
        if len(set(self.slide_ids)) != len(self.slide_ids):
            raise ValueError("Review slide_ids must be distinct")
        if self.prompt:
            if self.category not in {"author_decision", "material"}:
                raise ValueError("Resolve paper/capability findings with sources/tools instead of asking the user")
            if len(self.options) < 2 or len(set(self.options)) != len(self.options) or not self.changes:
                raise ValueError("Questions need distinct options and changes explaining how the answer affects content")
            if self.phase != "intake" and not self.source_references:
                raise ValueError("Questions after intake need paper section/page source_references")
        if self.default is not None and self.default not in self.options:
            raise ValueError("Question default must be one of its options")
        if self.unanswered_action == "use_default" and self.default is None:
            raise ValueError("use_default needs a declared, evidence-based default")
        if not self.prompt and self.unanswered_action == "use_default":
            raise ValueError("Resolve source/tool findings from evidence; never default an unknown fact")
        if any(not option.strip() or len(option) > 200 for option in self.options):
            raise ValueError("Question options must contain 1..200 characters")
        return self


class ReviewDecision(Model):
    question_id: str
    status: Literal["answered", "defaulted", "deferred", "omitted", "declined", "resolved"]
    answer: str | None = Field(default=None, max_length=1500)
    received_source_ids: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def check_answer(self):
        if self.status in {"answered", "resolved"} and not self.answer:
            raise ValueError("answered/resolved requires the reported answer or source/tool resolution")
        return self


class OutlinePage(Model):
    slide_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    section: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=180)
    claim: str = Field(min_length=1, max_length=500)
    visual: str = Field(min_length=1, max_length=300,
                        description="What the figure/table explains, its source number, or why no visual is needed.")
    source_references: list[SourceRef] = Field(default_factory=list, max_length=8)
    question_ids: list[str] = Field(default_factory=list, max_length=20)


class ReviewRecord(ReviewQuestion):
    status: Status = "pending"
    answer: str | None = None
    answer_origin: str | None = None
    recorded_via: Literal["llm_tool_call"] = "llm_tool_call"
    asked_round: int | None = None
    target_digest: str | None = None
    received_source_ids: list[str] = Field(default_factory=list)


class AuthoringReview(Model):
    version: int = 0
    mode: Mode = "autonomous"
    mode_reason: str = Field(default="", max_length=500)
    phase: Phase = "intake"
    brief: str = Field(default="", max_length=2000)
    items: list[ReviewRecord] = Field(default_factory=list, max_length=40)
    outline: list[OutlinePage] = Field(default_factory=list, max_length=40)
    outline_presented: bool = False
    question_batches: list[list[str]] = Field(default_factory=list)

    def digest(self):
        return _digest(self.model_dump(mode="json"))


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def target_digest(item, spec):
    if not spec:
        return None
    if item.slide_ids:
        slides = {s["slide_id"]: {k: v for k, v in s.items() if k != "slide_order"} for s in spec["slides"]}
        return _digest({sid: slides.get(sid) for sid in sorted(item.slide_ids)})
    return _digest(spec["presentation_metadata"])


def stale(item, spec):
    return item.status in {"answered", "defaulted", "resolved"} and item.target_digest is not None \
        and item.target_digest != target_digest(item, spec)


def settle_unanswered(state):
    for item in state.items:
        if item.status != "pending":
            continue
        if state.mode == "collaborative" and item.unanswered_action == "pause":
            continue
        if item.unanswered_action == "use_default":
            item.status, item.answer = "defaulted", item.default
            item.answer_origin = "default_policy"
        else:
            item.status = "omitted" if item.unanswered_action == "omit" else "deferred"
            item.answer = "未回答のため、その論点は断定せず省略または保留して草稿を作る"
            item.answer_origin = "unanswered_policy"


def question_limit(state):
    if not state.question_batches:
        return 3
    if state.mode == "collaborative":
        return 2
    asked = {qid for batch in state.question_batches for qid in batch}
    records = {i.question_id: i for i in state.items}
    if all(records[qid].category == "material" and records[qid].phase == "intake" for qid in asked):
        return max(0, 3 - sum(map(len, state.question_batches)))
    return 0


def update_review(state, spec, *, mode=None, mode_reason=None, phase=None, brief=None, questions=None, decisions=None,
                  outline=None, outline_presented=None, asked_question_ids=None, applied_question_ids=None,
                  unanswered=False):
    state = state.model_copy(deep=True)
    if mode is not None:
        if state.version and mode != state.mode and not mode_reason:
            raise ValueError("REVIEW_MODE_REASON_REQUIRED: record the user's mode-change instruction")
        state.mode = mode
        if mode_reason is not None:
            state.mode_reason = mode_reason
    if phase is not None:
        state.phase = phase
    if brief is not None:
        state.brief = brief
    records = {item.question_id: item for item in state.items}
    for question in questions or []:
        prior = records.get(question.question_id)
        if prior is None or ReviewQuestion.model_validate({k: getattr(prior, k) for k in ReviewQuestion.model_fields}) != question:
            records[question.question_id] = ReviewRecord(**question.model_dump())
    state.items = list(records.values())
    if len(state.items) > 40:
        raise ValueError("REVIEW_ITEM_LIMIT: at most 40 findings/questions")
    keys = [(i.topic.casefold(), i.scope.casefold(), tuple(sorted(i.slide_ids)), i.phase) for i in state.items]
    if len(set(keys)) != len(keys):
        raise ValueError("REVIEW_DUPLICATE_TOPIC: reuse question_id for the same topic and target")
    if outline is not None:
        if len({p.slide_id for p in outline}) != len(outline):
            raise ValueError("REVIEW_OUTLINE_DUPLICATE: distinct slide_ids required")
        if outline != state.outline:
            state.outline_presented = False
        state.outline = outline
    if outline_presented is not None:
        if outline_presented and not state.outline:
            raise ValueError("REVIEW_OUTLINE_REQUIRED: give page claims and visuals before reporting presentation")
        state.outline_presented = outline_presented
    for page in state.outline:
        if not set(page.question_ids) <= records.keys():
            raise ValueError("REVIEW_QUESTION_NOT_FOUND: outline refers to an unknown question_id")
    for decision in decisions or []:
        if decision.question_id not in records:
            raise ValueError("REVIEW_QUESTION_NOT_FOUND")
        item = records[decision.question_id]
        if (state.mode == "collaborative" and item.unanswered_action == "pause"
                and decision.status in {"deferred", "omitted", "declined"} and not decision.answer):
            raise ValueError("REVIEW_DEFER_REASON_REQUIRED: record the user's explicit draft/omit decision")
        if decision.status == "defaulted":
            if item.default is None or (state.mode == "collaborative" and item.unanswered_action == "pause"):
                raise ValueError("REVIEW_DEFAULT_NOT_ALLOWED: an answer-waiting question cannot be defaulted")
            item.answer, item.answer_origin = item.default, "default_policy"
        else:
            if decision.status == "answered" and not item.prompt:
                raise ValueError("REVIEW_NOT_A_QUESTION: resolve source/tool findings instead")
            item.answer = decision.answer
            item.answer_origin = "source_or_tool" if decision.status == "resolved" else "user_chat"
        item.status = decision.status
        item.received_source_ids = decision.received_source_ids
        item.target_digest = target_digest(item, spec)
    ids = list(dict.fromkeys(asked_question_ids or []))
    if len(ids) != len(asked_question_ids or []):
        raise ValueError("REVIEW_DUPLICATE_QUESTION_ID")
    new = []
    for question_id in ids:
        if question_id not in records or not records[question_id].prompt:
            raise ValueError("REVIEW_QUESTION_NOT_FOUND")
        item = records[question_id]
        if stale(item, spec):
            item.status, item.answer, item.answer_origin, item.asked_round, item.target_digest = "pending", None, None, None, None
        if item.status != "pending":
            raise ValueError("REVIEW_ALREADY_RESOLVED: do not ask answered questions again")
        if item.asked_round is None:
            new.append(question_id)
    if new:
        limit = question_limit(state)
        if len(new) > limit:
            raise ValueError("REVIEW_QUESTION_LIMIT: autonomous asks once up to 3; collaborative later batches up to 2")
        state.question_batches.append(new)
        for question_id in new:
            records[question_id].asked_round = len(state.question_batches)
    for question_id in applied_question_ids or []:
        if question_id not in records or records[question_id].status not in {"answered", "defaulted", "resolved"} or not spec:
            raise ValueError("REVIEW_APPLY_INVALID: save the specification and record the answer first")
        records[question_id].target_digest = target_digest(records[question_id], spec)
    if unanswered:
        settle_unanswered(state)
    state.version += 1
    return AuthoringReview.model_validate(state.model_dump())


def review_view(state, spec=None, *, detail=False):
    waiting = [i for i in state.items if i.prompt and (i.status == "pending" or stale(i, spec))]
    blockers = [i.question_id for i in state.items if state.mode == "collaborative"
                and i.unanswered_action == "pause" and (i.status == "pending" or stale(i, spec))]
    limit = question_limit(state)
    questions = [i.model_dump() for i in waiting if i.asked_round is None or stale(i, spec)][:limit]
    paper = [i.question_id for i in state.items if i.category == "paper" and i.status == "pending"]
    next_action = "read_source" if paper else "ask_batch" if questions else "await_answer" if blockers else "draft"
    if state.mode == "collaborative" and state.outline and not state.outline_presented:
        next_action = "present_outline_and_ask" if questions else "present_outline"
    records = [(i.model_dump() if detail else {k: getattr(i, k) for k in (
        "question_id", "category", "topic", "scope", "slide_ids", "status", "answer", "answer_origin",
        "recorded_via", "asked_round", "received_source_ids", "author_request_id"
    )}) | {"stale": stale(i, spec)} for i in state.items]
    return {"version": state.version, "mode": state.mode, "mode_reason": state.mode_reason,
            "phase": state.phase, "brief": state.brief,
            "items": records, "outline": [p.model_dump() for p in state.outline],
            "outline_presented": state.outline_presented, "questions_to_ask": questions,
            "awaiting_answers": [i.question_id for i in waiting if i.asked_round is not None],
            "needs_input": bool(blockers), "blocking_question_ids": blockers, "next_action": next_action,
            "question_count": sum(map(len, state.question_batches)), "question_rounds": len(state.question_batches),
            "guidance": "不足をpaper/author_decision/material/capabilityに分類し、原文とツールで解決する点は先に調べる。"
            "答えで内容が変わる点だけ、候補・根拠・変わる箇所を通常チャットでまとめて質問する。"
            "記録はLLMによる転記で本人の回答をサーバーが直接認証した証拠ではない。"
            "対話モードは骨組みの主張と図を示し、回答を本文へ反映してからapplied_question_idsで対象を結び直す。"}


def generation_review(state, spec):
    """Settle autonomous defaults, gate collaborative waits, and bind first-generation answers."""
    if state.mode == "autonomous":
        for item in state.items:
            if stale(item, spec):
                item.status, item.answer, item.answer_origin, item.target_digest = "pending", None, None, None
        settle_unanswered(state)
    blockers = review_view(state, spec)["blocking_question_ids"]
    if blockers:
        raise ValueError("NEEDS_INPUT: record the answer or explicit defer/omit decision for " + ", ".join(blockers))
    for item in state.items:
        if item.target_digest is None and item.status in {"answered", "defaulted", "resolved"}:
            item.target_digest = target_digest(item, spec)
    return state


def review_snapshot(state, spec):
    return {"version": state.version, "digest": state.digest(), "mode": state.mode,
            "spec_digest": _digest(spec), "question_count": sum(map(len, state.question_batches)),
            "question_rounds": len(state.question_batches), "outline_presented": state.outline_presented,
            "decisions": [{k: getattr(i, k) for k in ("question_id", "topic", "slide_ids", "status", "answer",
                                                      "answer_origin", "recorded_via", "asked_round")}
                          for i in state.items]}
