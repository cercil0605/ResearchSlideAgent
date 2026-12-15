"""Advisory checks of displayed content; these never establish semantic correctness."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from .models import TableCell
from .paper import inventory

_YEAR_CITATION = re.compile(
    r"(?:[A-Za-z一-龠ぁ-んァ-ヶ]+(?:\s*ら|\s+et\s+al\.?)\s*)?"
    r"[（(]\s*(?:[A-Za-z一-龠ぁ-んァ-ヶ][^()（）\n]{0,60}?(?:\s*[,，]\s*|\s+))?"
    r"(?:19|20|21)\d{2}\s*[)）]"
)
_STIMULUS = re.compile(r"問い|指示|質問項目|刺激|教示|プロンプト|\b(?:stimuli|stimulus|instructions?|questionnaire|prompts?)\b",
                       re.IGNORECASE)
_ABBREVIATION = re.compile(r"[^\s　、,;；]*高専|\b(?:Univ|Inst|Dept)\.", re.IGNORECASE)
CROSS_PAGE_WARNINGS = {"THESIS_THREAD_REVIEW", "UNEXPECTED_RESULT_DROPPED", "METHOD_EXAMPLE_MISSING",
                       "STIMULUS_MISSING", "CONTENT_DROPPED_ON_FIX", "QUANTITY_DROPPED_ON_FIX"}
_QUANTITY = re.compile(
    r"(?<![\d.])[-+]?\d+(?:\.\d+)?(?:e[-+]?\d+)?\s*"
    r"(?:%|[fpnumkgtcμ]?(?:hz|s|m|g|v|a|w|pa|mol|l)|db|rpm|bit|byte|px|人|件|回|個|台|点|枚|秒|分|時間|倍)"
    r"(?:/[a-zμ]+(?:\^?[-+]?\d+)?)?(?![a-z])")

OVERFLOW_GUIDANCE = (
    "1. スライドを分ける（結果・考察なら2枚に分ける）。"
    "2. 図や表を読める範囲で縮める・並べ替える。"
    "3. 意味を変えずに言い回しを短くする。"
    "結果の条件ごとの差、否定的・予想外の結果、限界、今後の課題、研究の軸の文を削ったり、"
    "「改善した」などに丸めたりしてはいけない。手法・実験の数値と単位も保持する。"
)


def _text(paragraphs):
    return "\n".join(p.text or "".join(run.text for run in p.runs) for p in paragraphs)


def _body(slide, entries):
    entry = entries[slide.prototype_id]
    excluded = {"図題", entry.get("figure", {}).get("label")}
    slots = {s["name"] for s in entry["slots"] if s["kind"] == "content"} - excluded
    body = {slot: _text(paragraphs) for slot, paragraphs in slide.replacements.items() if slot in slots}
    if slide.table_spec:
        body["table"] = "\n".join(" ".join(row) for row in slide.table_spec.text_rows)
    return body


def _warning(code, slide, slot, evidence, fix_example, *, deterministic=False):
    return {"code": code, "slide_id": slide.slide_id, "slot": slot, "evidence": evidence,
            "fix_example": fix_example, "deterministic": deterministic}


def _normalized_content(text):
    # Ignore typography, not words, numbers or polarity: similarity can hide lost qualifications.
    text = "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if not c.isspace())
    text = re.sub(r"(?<!\d)[.,]|[.,](?!\d)", "", text)
    return text.translate(str.maketrans("", "", "。、!?;:「」『』“”\"()[]【】・•"))


def dropped_content_warnings(previous, spec, entries):
    """Report absent sentences, not semantic loss; the previous saved JSON may use an older schema."""
    if not previous:
        return []
    current_text = "\n".join(text for slide in spec.slides for text in _body(slide, entries).values())
    current = _normalized_content(current_text)
    quantities = {_normalized_content(m.group()) for m in _QUANTITY.finditer(
        unicodedata.normalize("NFKC", current_text).casefold())}
    warnings = []
    for slide in sorted(previous["slides"], key=lambda s: s["slide_order"]):
        if slide["section"] == "cover":
            continue
        protected = slide["section"] in {"results", "discussion", "summary"}
        entry = entries.get(slide.get("prototype_id"), {})
        excluded = {"図題", entry.get("figure", {}).get("label")}
        slots = {s["name"] for s in entry.get("slots", []) if s["kind"] == "content"} - excluded
        texts = [(slot, p.get("text") or "".join(r["text"] for r in p.get("runs", [])))
                 for slot, paragraphs in slide.get("replacements", {}).items() if slot in slots
                 for p in paragraphs]
        table = slide.get("table_spec")
        if table:
            texts.extend(("table", cell if isinstance(cell, str) else
                          cell.get("text") or "".join(r["text"] for r in cell.get("runs", [])))
                         for row in [table["columns"], *table["rows"]] for cell in row)
        for slot, text in texts:
            for sentence in re.split(r"(?<=[。！？])|(?<=[.!?])\s+|\n", text):
                normalized = _normalized_content(sentence)
                if protected and normalized and normalized not in current:
                    warnings.append({"code": "CONTENT_DROPPED_ON_FIX", "slide_id": slide["slide_id"],
                                     "slot": slot, "evidence": sentence.strip(), "deterministic": True,
                                     "fix_example": "直前の版の文が本文・表に見つかりません。移動・言い換え先を確認し、"
                                                    "失われた主張は戻してください。" + OVERFLOW_GUIDANCE})
                elif not protected:
                    lost = {_normalized_content(m.group()) for m in _QUANTITY.finditer(
                        unicodedata.normalize("NFKC", sentence).casefold())} - quantities
                    if lost:
                        warnings.append({"code": "QUANTITY_DROPPED_ON_FIX", "slide_id": slide["slide_id"],
                                         "slot": slot, "evidence": sentence.strip(), "deterministic": True,
                                         "fix_example": "直前の版の数値・単位の表記が本文・表に見つかりません。"
                                         "移動先、単位を表見出しへ分けた場合や換算も確認し、落ちた条件は戻してください。"
                                         + OVERFLOW_GUIDANCE})
    return warnings


def _paper_texts(spec, sources):
    ids = {ref.source_id for slide in spec.slides for ref in slide.source_references}
    ids |= {c.source.source_id for slide in spec.slides for c in slide.citations}
    ids.add(spec.presentation_metadata.primary_source_id)
    for source_id in sorted(ids - {None}):
        source = sources.get(source_id, {})
        if source.get("kind") != "pdf":
            continue
        try:
            yield "\n".join(inventory(Path(source["path"]).read_bytes())[0])
        except Exception:
            # Reading is best effort for this advisory check, never a new save-time rejection.
            continue


def content_warnings(spec, entries, sources):
    warnings = []
    ordered = sorted(spec.slides, key=lambda s: s.slide_order)
    bodies = {s.slide_id: _body(s, entries) for s in ordered}
    metadata = spec.presentation_metadata
    main = [s for s in ordered if s.part == "main"]

    for slide in ordered:
        emphasis = [(slot, run.text) for slot, paragraphs in slide.replacements.items()
                    for paragraph in paragraphs for run in paragraph.runs if run.emphasis]
        if slide.table_spec:
            emphasis.extend((f"table[{r}][{c}]", run.text)
                            for r, row in enumerate([slide.table_spec.columns, *slide.table_spec.rows])
                            for c, cell in enumerate(row) if isinstance(cell, TableCell)
                            for run in cell.runs if run.emphasis)
        if len(emphasis) > 3:
            warnings.append(_warning("EMPHASIS_OVERUSE", slide, "emphasis", " / ".join(text for _, text in emphasis),
                                     "結論の語と表の注目値に絞り、emphasis=trueのランを1ページ3か所以内にする。",
                                     deterministic=True))
        for slot, text in bodies[slide.slide_id].items():
            for match in _YEAR_CITATION.finditer(text):
                year = re.search(r"\d{4}", match.group()).group()
                warnings.append(_warning("CITATION_FORMAT", slide, slot, match.group(),
                                         f"著者を確認し、半角空白を付けて [著者 '{year[-2:]}] とする。"))
        if slide.section == "cover":
            authors = {re.sub(r"\s+", "", author)
                       for source in sources.values() if source.get("kind") == "pdf"
                       for author in re.split(r"[、,;；\n]|\s+and\s+", source.get("author") or "") if author.strip()}
            for line in _text(slide.replacements.get("著者", [])).splitlines():
                compact = re.sub(r"\s+", "", line)
                if any(author in compact and compact.index(author) > 0
                       and re.search(r"大学|学部|研究|高専|University|Institute|College", compact[:compact.index(author)],
                                     re.IGNORECASE) for author in authors):
                    warnings.append(_warning("COVER_NAME_ORDER", slide, "著者", line,
                                             "登録した著者名を先に置き、「氏名　所属」の順にする。",
                                             deterministic=True))
                for match in _ABBREVIATION.finditer(line):
                    warnings.append(_warning("AFFILIATION_ABBREVIATED", slide, "著者", match.group(),
                                             "正式な所属を著者に確認する。未回答なら論文の表記を保つ。"))
        if metadata.talk_type == "own_research" and metadata.primary_source_id:
            for image in slide.image_references:
                origin = sources.get(image.source_id, {}).get("origin")
                origin = json.loads(origin) if isinstance(origin, str) else origin
                if not (origin and origin.get("operation") == "pdf_crop_v1"
                        and origin.get("source_id") == metadata.primary_source_id):
                    continue
                own_citations = [c for c in slide.citations if c.target_id == image.id
                                 and (c.source.source_id == metadata.primary_source_id
                                      or (c.source.source_id == image.source_id and origin
                                          and origin.get("source_id") == metadata.primary_source_id))]
                if own_citations:
                    warnings.append(_warning("SELF_CITATION_REVIEW", slide, "図題", own_citations[0].label,
                                             "元論文の図は図番号を残し、図題の自己引用と画像向けcitationを外す。"))

    if spec.purpose_mode != "research":
        return warnings

    terms = [term for term in metadata.thesis_terms if term.strip()] or ([metadata.thesis] if metadata.thesis else [])
    for section in ("related", "objective", "summary"):
        slides = [s for s in main if s.section == section]
        if terms and slides and not any(term in text for s in slides
                                       for text in bodies[s.slide_id].values() for term in terms):
            slide = slides[0]
            slot, text = next(iter(bodies[slide.slide_id].items()), ("content_map", ""))
            warnings.append(_warning("THESIS_THREAD_REVIEW", slide, slot, text,
                                     f"研究の軸「{metadata.thesis or terms[0]}」またはthesis_termsの語を本文へつなぐ。"))

    for result in (s for s in main if s.section == "results" and s.outcome in {"mismatch", "partial"}):
        text = "\n".join(bodies[result.slide_id].values())
        # No language model: word overlap is only a review candidate, not proof of preservation.
        terms = set(re.findall(r"[一-龠々]{2,}|[ァ-ヶー]{2,}|[A-Za-z][A-Za-z_-]+", text))
        terms -= {"結果", "比較", "実験", "条件", "方法", "本研究", "平均", "評価"}
        for section in ("overview", "summary"):
            targets = [s for s in main if s.section == section]
            if targets and not any(term in value for s in targets
                                   for value in bodies[s.slide_id].values() for term in terms):
                target = targets[0]
                slot = next(iter(target.content_map.get("result", [])), "content_map")
                warnings.append(_warning("UNEXPECTED_RESULT_DROPPED", target, slot, text,
                                         f"{result.slide_id} の想定と異なる結果を、対象・不一致の内容とともに残す。"))

    methods = [s for s in main if s.section in {"method", "example"}]
    if methods and not any("example" in s.content_map for s in methods):
        slide = methods[0]
        warnings.append(_warning("METHOD_EXAMPLE_MISSING", slide, "content_map.example", "",
                                 "論文にある入力→処理→出力の例か式を本文に示し、exampleに結び付ける。",
                                 deterministic=True))
    experiments = [s for s in main if s.section == "experiment"]
    if experiments and not any("stimulus" in s.content_map for s in experiments):
        evidence = next((match.group() for text in _paper_texts(spec, sources)
                         if (match := _STIMULUS.search(text))), None)
        if evidence:
            warnings.append(_warning("STIMULUS_MISSING", experiments[0], "content_map.stimulus", evidence,
                                     "論文の問い・刺激・指示を結果より前の実験方法へ載せ、stimulusに結び付ける。"))
    for slide in main:
        if metadata.primary_source_id and slide.table_spec and not any(c.target_id == "table" for c in slide.citations):
            warnings.append(_warning("TABLE_SOURCE_REVIEW", slide, "table", bodies[slide.slide_id]["table"].splitlines()[0],
                                     "論文から組み直した表なら、元表番号とページをsource_referencesと"
                                     "citations(target_id=table)へ残し、登録した著者年を使う。"
                                     "独自の比較表なら用いた資料の根拠を確認する。"))
        if slide.section == "summary" and not (slide.image_references or slide.diagram_spec):
            warnings.append(_warning("SUMMARY_KEY_VISUAL_MISSING", slide, "image_references", "",
                                     "overview見本でキー画像を再掲し、小見出しを目的・方法・結果と今後の課題に差し替える。",
                                     deterministic=True))
        if metadata.stage != "plan":
            continue
        if slide.section == "results":
            slots = bodies[slide.slide_id]
        elif slide.section in {"overview", "summary"}:
            slots = {slot: bodies[slide.slide_id][slot] for slot in slide.content_map.get("result", [])
                     if slot in bodies[slide.slide_id]}
        else:
            continue
        for slot, text in slots.items():
            if re.search(r"\d|[０-９]", text):
                warnings.append(_warning("PLAN_RESULT_REVIEW", slide, slot, text,
                                         "計画の目標値と実測結果を区別する。動作確認済みの値はvalidation節で範囲を示す。"))
    return warnings
