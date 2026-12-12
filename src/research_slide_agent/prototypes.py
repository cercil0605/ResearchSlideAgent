"""Clone canonical slide XML. Formatting is selected from examples, never from client XML.

The OPC writer keeps shared parts byte-identical, including logos, masters and themes.
No dependency on the historical 42-slide extraction recipe.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import posixpath
import re
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree as E
from pptx import Presentation

from .models import (
    ADVISORY_CONTENT_ROLES,
    RESEARCH_CONTENT_ROLES,
    PrototypeParagraph,
    TableCell,
    cell_text,
    required_content_roles,
)
from .rules import authoring_context

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
}
ENGINE = "prototype-clone-v1"
STYLE_VERSION = "skeleton-2026-10-18.1"
PROTOTYPE_IDS = (
    "cover", "overview", "background", "related", "objective", "method", "experiment",
    "results_figure", "results_table", "discussion", "summary",
)
COMPOSITIONS = {
    "text_visual": "method: explanatory text on the left, small evidence on the right, full-width points below",
    "table_visual": "method: native table on the left, one image or diagram on the right, points below",
    "two_images": "method: two original images side by side, with captions and explanatory text",
}
# Single-spaced line pitch (em), measured on PDFs of generated decks (2026-11-18, docs/verified.md).
# Body text boxes: PowerPoint 1.09, LibreOffice preview 1.125; 1.1 is the long-standing estimate.
# 16pt table cells: PowerPoint 1.165 (a three-line row is 63.1pt with 7.2pt insets); the
# LibreOffice preview draws cells at about 1.45, so wrapped tables look taller there than in PowerPoint.
TEXT_LINE_PITCH = 1.1
TABLE_LINE_PITCH = 1.17
# Table rows grow and push the content below, so cells also count about a quarter em between
# Japanese and Latin letters or digits (PowerPoint wrapped "end記憶網" a character early).
LATIN_CJK_GAP = 0.25
# Japanese line-breaking rules: these never start (or end) a line, so they move with a neighbour.
_NO_LINE_START = set("、。，．：；？！）」』】〕〉》ーぁぃぅぇぉっゃゅょァィゥェォッャュョ,.:;?!)]}")
_NO_LINE_END = set("（「『【〔〈《([{")
OVERFLOW_GUIDANCE = ("preserve required facts; first review wording, prototype and composition "
                     "(method/text_visual or two_images for figure-led explanations); "
                     "split at a meaningful boundary only if the explanation still cannot fit readably")


# Inches (left, top, width, height) of method body objects per composition; "frame"/"label" are the figure's.
_SIDE_BY_SIDE = {
    "frame": (4.85, 1.4, 2.25, 2.45),
    "label": (4.85, 2.2, 2.25, 0.54),
    "図題": (4.85, 4.02, 2.25, 0.36),
    "小見出し：特徴": (0.4, 4.45, 6.7, 0.31),
    "手法の特徴": (0.4, 4.85, 6.7, 0.55),
    "手法の説明": (0.4, 1.4, 4.2, 2.65),
}
COMPOSITION_BOXES = {
    "text_visual": _SIDE_BY_SIDE,
    "table_visual": _SIDE_BY_SIDE,
    "two_images": {"frame": (0.4, 1.4, 4.4, 2.7), "図題": (0.4, 4.2, 4.4, 0.65)},
}
# table_visual places the table at this left/top/width (inches), in place of 手法の説明.
COMPOSITION_TABLE = (0.4, 1.4, 4.2)


def xml(data):
    return E.fromstring(data)


def dump(root):
    return E.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def query(root, path):
    return root.xpath(path, namespaces=NS)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def profile_for(template):
    path = template.with_suffix(".profile.json")
    if not path.exists():
        return None
    profile = json.loads(path.read_text())
    if profile.get("engine") != ENGINE:
        return None
    if profile["template_sha256"] != sha(template.read_bytes()):
        raise ValueError("TEMPLATE_HASH_MISMATCH: prepare the canonical template profile again")
    return profile


def _check_content_targets(entry, item):
    from .engine import LayoutError

    content_slots = {slot["name"] for slot in entry["slots"] if slot["kind"] == "content"}
    content_slots -= {"図題", entry.get("figure", {}).get("label")}
    if any(target != "table" and target not in content_slots
           for targets in item.content_map.values() for target in targets):
        raise LayoutError("Content roles must reference explanatory body slots, not titles, headings or captions")


def _fit_problems(archive, entry, item, slide, images):
    """Run the generation fit check on one page; images=None skips pages that place original images."""
    from .engine import LayoutError

    if images is None and item.image_references:
        return None
    try:
        build_slide(archive, entry, item, slide, images or {})
    except LayoutError as exc:
        return exc.problems or [{"code": str(exc).split(":", 1)[0], "message": str(exc).split(";", 1)[0]}]
    except ValueError as exc:  # e.g. an unknown prototype paragraph; generation would reject it too.
        return [{"code": "INVALID_PAGE", "message": str(exc)[:300]}]
    return []


def trivial_diagram(diagram):
    """A chain or list of at most three plain boxes says nothing the body text does not."""
    return (len(diagram.nodes) <= 3 and not any(edge.label for edge in diagram.edges)
            and not any(node.kind == "decision" for node in diagram.nodes))


def authoring_feedback(template, spec, images=None, *, sources=None):
    """Expose inherited headings and actual visual capacity; do not claim semantic review.
    With images (source_id -> path), every page is also laid out as generation would, so
    fit_problems lists every overflow before a job is queued."""
    profile = profile_for(template)
    if not profile:
        raise ValueError("Canonical schemas require the canonical template profile")
    entries = {entry["prototype_id"]: entry for entry in profile["prototypes"]}
    presentation = Presentation(template)
    pages, warnings = [], []
    ordered = sorted(spec.slides, key=lambda s: s.slide_order)
    archive = ZipFile(io.BytesIO(template.read_bytes()))  # In memory: no handle left open on errors.
    for item in ordered:
        entry = entries.get(item.prototype_id)
        if entry is None:
            raise ValueError("Unknown prototype_id")
        _check_content_targets(entry, item)
        visual = bool(item.diagram_spec or item.table_spec or item.image_references)
        page = {"slide_id": item.slide_id, "page": item.slide_order, "title": item.title, "section": item.section,
                "part": item.part, "prototype_id": item.prototype_id, "has_visual": visual,
                "composition": item.composition, "paper_section": item.paper_section,
                "content_evidence": {
                    role: {slot: (item.table_spec.text_rows if slot == "table" else
                                  [p.text or "".join(r.text for r in p.runs) for p in item.replacements[slot]])
                           for slot in slots}
                    for role, slots in item.content_map.items()
                },
                "inherited_headings": [
                    {"slot": s["name"], "text": " ".join(p["example"] for p in s["paragraphs"])}
                    for s in entry["slots"] if s["kind"] == "heading" and s["name"] not in item.replacements
                ]}
        if spec.purpose_mode == "research":
            expected = (required_content_roles(spec.presentation_metadata.stage).get(item.section, set())
                        | (RESEARCH_CONTENT_ROLES.get(item.section, set()) & ADVISORY_CONTENT_ROLES))
            page["missing_page_roles"] = sorted(expected - item.content_map.keys())
            targets = {}
            for role, slots in item.content_map.items():
                for slot in slots:
                    targets.setdefault(slot, []).append(role)
            page["shared_content_targets"] = {
                slot: roles for slot, roles in targets.items() if len(roles) > 1
            }
            if page["shared_content_targets"]:
                warnings.append({"slide_id": item.slide_id, "code": "SHARED_CONTENT_TARGET_REVIEW",
                                 "guidance": "Several roles share body content. Check the displayed text for each role; "
                                             "mapping the same text to input/process/output does not establish completeness."})
            if item.section in {"method", "example"} and item.prototype_id == "results_figure":
                warnings.append({"slide_id": item.slide_id, "code": "METHOD_FIGURE_LAYOUT_REVIEW",
                                 "guidance": "Check that the page explains the mechanism, not only the figure legend. "
                                             "Consider method/text_visual or two_images before splitting the explanation."})
        if "figure" in entry:
            frame = next(s for s in presentation.slides[entry["source_page"] - 1].shapes
                         if s.name == entry["figure"]["frame"])
            page["visual_frame_inches"] = ([2.25, 2.45] if item.composition in {"text_visual", "table_visual"}
                                            else [4.4, 2.7] if item.composition == "two_images"
                                            else [round(frame.width / 914400, 2), round(frame.height / 914400, 2)])
        if "figure" in entry and not (item.diagram_spec or item.image_references):
            warnings.append({"slide_id": item.slide_id, "code": "EMPTY_FIGURE_FRAME",
                             "guidance": "This prototype keeps an empty sample frame without a figure. Use a text "
                                         "prototype (background, objective, experiment, discussion) instead, "
                                         "or add a figure that carries information the text does not."})
        if item.diagram_spec and trivial_diagram(item.diagram_spec):
            warnings.append({"slide_id": item.slide_id, "code": "TRIVIAL_DIAGRAM",
                             "guidance": "Three or fewer boxes without branches or labels repeat the text. Remove "
                                         "the diagram, use the paper's figure, or show the real structure "
                                         "(inputs, branches, feedback, labelled flows)."})
        if (item.diagram_spec or item.image_references) and "figure" not in entry:
            warnings.append({"slide_id": item.slide_id, "code": "VISUAL_LAYOUT_UNSUPPORTED",
                             "guidance": "Select method, results_figure or overview while keeping section unchanged."})
        if item.table_spec and "table" not in entry and item.composition != "table_visual":
            warnings.append({"slide_id": item.slide_id, "code": "VISUAL_LAYOUT_UNSUPPORTED",
                             "guidance": "Select results_table for a native table while keeping section unchanged."})
        fit = _fit_problems(archive, entry, item, presentation.slides[entry["source_page"] - 1], images)
        if fit is not None:
            page["fit_problems"] = fit
        if fit:
            warnings.append({"slide_id": item.slide_id, "code": "LAYOUT_WILL_FAIL",
                             "guidance": "Generation would fail on this page. Revise every item in fit_problems "
                                         "(wording, composition, text/figure balance) before enqueue_generation."})
        pages.append(page)
    if spec.purpose_mode == "research":
        for previous, item in zip(ordered, ordered[1:]):
            if (previous.table_spec and item.table_spec
                    and previous.part == item.part and previous.section == item.section
                    and previous.paper_section == item.paper_section
                    and previous.table_spec.columns == item.table_spec.columns
                    and min(len(previous.table_spec.rows), len(item.table_spec.rows)) == 1):
                warnings.append({"slide_id": item.slide_id, "code": "ADJACENT_TABLE_MERGE_REVIEW",
                                 "guidance": f"Compare with {previous.slide_id}: a matching adjacent table has only one row. "
                                             "Review a combined table and wording that preserves the facts before splitting. "
                                             "This warning does not establish that the combined table fits."})
    from .content_feedback import content_warnings

    warnings.extend(content_warnings(spec, entries, sources or {}))
    return {"pages": pages, "warnings": warnings, "content_review": "not_performed",
            "visual_review": "not_performed"}


def _slot_font_size(slot, fallback):
    import re

    sizes = [int(m) / 100 for p in slot["paragraphs"] for r in p["runs"]
             for m in re.findall(r'\bsz="(\d+)"', r["style_xml"] or "")]
    return max(sizes) if sizes else fallback


def _capacity(width, height, size, margins, paragraph=None, pitch=TEXT_LINE_PITCH):
    """Room for one paragraph; each further paragraph also costs paragraph_gap_pt."""
    left, right, top, bottom = margins
    indent = int(query(paragraph, "./a:pPr/@marL")[0]) if paragraph is not None and query(
        paragraph, "./a:pPr/@marL") else 0
    gap = (_space(paragraph, "spcBef", size) + _space(paragraph, "spcAft", size)) if paragraph is not None else 0
    usable = (width - left - right - indent) / 12700
    return {"box_inches": [round(width / 914400, 2), round(height / 914400, 2)], "font_pt": size,
            "full_width_chars_per_line": max(0, int(usable // size)),
            "lines": max(0, int(((height - top - bottom) / 12700 + 0.5) // (size * pitch))),
            "paragraph_gap_pt": round(gap, 1)}


def capacity_catalog(template):
    """Approximate room per slot, per composition, and table row limits. The save-time fit check
    (authoring_feedback.pages[].fit_problems) applies the same estimate to the actual text."""
    profile = profile_for(template)
    presentation = Presentation(template)
    catalog = {}
    for entry in profile["prototypes"]:
        slide = presentation.slides[entry["source_page"] - 1]
        shapes = {s.name: s for s in slide.shapes}
        compositions = ["canonical", *COMPOSITION_BOXES] if entry["prototype_id"] == "method" else ["canonical"]
        result = {}
        for composition in compositions:
            boxes = COMPOSITION_BOXES.get(composition, {})
            slots = {}
            for slot in entry["slots"]:
                if slot["kind"] == "title" or slot["name"] == entry.get("figure", {}).get("label"):
                    continue
                if composition == "table_visual" and slot["name"] == "手法の説明":
                    continue  # The table takes this area.
                tf = shapes[slot["name"]].text_frame
                margins = (tf.margin_left, tf.margin_right, tf.margin_top, tf.margin_bottom)
                left, top, width, height = slot["box"]
                if slot["name"] in boxes:
                    width, height = (round(v * 914400) for v in boxes[slot["name"]][2:])
                paragraphs = shapes[slot["name"]]._element.xpath("./p:txBody/a:p")
                slots[slot["name"]] = _capacity(width, height, _slot_font_size(slot, 16), margins,
                                                xml(E.tostring(paragraphs[0])) if paragraphs else None)
            table = entry.get("table") if composition == "canonical" else None
            if table or composition == "table_visual":
                source = next(e for e in profile["prototypes"] if e["prototype_id"] == "results_table")
                shape = shapes.get(source["table"]["name"]) or next(
                    s for s in presentation.slides[source["source_page"] - 1].shapes if s.has_table)
                header, body = source["table"]["row_heights"][:2]
                top = round(COMPOSITION_TABLE[1] * 914400) if composition == "table_visual" else shape.top
                width = round(COMPOSITION_TABLE[2] * 914400) if composition == "table_visual" else shape.width
                weights = source["table"]["column_widths"]
                slots["table"] = {
                    "max_columns": 5,
                    "max_body_rows": max_table_rows(header, body, table_height(composition, top)),
                    "max_body_rows_by_columns": {
                        str(n): max_table_rows(header, body, table_height(composition, top), n) for n in range(1, 6)
                    },
                    "row_lines_at_template_height": max(1, int((body / 12700 - 7.2) // (16 * TABLE_LINE_PITCH))),
                    "full_width_chars_per_line_by_columns": {
                        str(n): [max(0, int(((width * w / sum(ws)) - 182880) / 12700 // 16))
                                 for w in ws]
                        for n, ws in {1: [1], 2: [9, 16], 3: weights, 4: [1] * 4, 5: [1] * 5}.items()},
                    "note": "4/5-column widths depend on cell text; listed widths assume equal content. "
                            "Wrapped lines increase row height and lower max_body_rows_by_columns.",
                }
            result[composition] = slots
        catalog[entry["prototype_id"]] = result
    return catalog


def prepare(source, output):
    """Copy the revised skeleton unchanged and inventory its actual slide-level styles."""
    if source.resolve() == output.resolve():
        raise ValueError("Source and template destination must differ")
    prs = Presentation(source)
    if len(prs.slides) != len(PROTOTYPE_IDS):
        raise ValueError("Expected the revised 11-page skeleton; this is not the 42-page sample")
    prototypes = []
    for index, (role, slide) in enumerate(zip(PROTOTYPE_IDS, prs.slides), 1):
        title = "発表題目" if role == "cover" else "タイトル 1"
        names = {s.name for s in slide.shapes}
        if title not in names:
            raise ValueError(f"Missing canonical title on page {index}")
        slots, fixed = [], []
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text and "スライド番号" not in shape.name:
                slots.append({
                    "name": shape.name,
                    "shape_id": shape.shape_id,
                    "kind": "title" if shape.name == title else
                            "heading" if shape.name.startswith("小見出し") else "content",
                    "box": [shape.left, shape.top, shape.width, shape.height],
                    "paragraphs": [
                        {"index": i, "level": p.level, "example": p.text,
                         "runs": [{"index": j, "example": r.text,
                                   "style_xml": E.tostring(r._r.rPr).decode() if r._r.rPr is not None else None}
                                  for j, r in enumerate(p.runs)]}
                        for i, p in enumerate(shape.text_frame.paragraphs)
                    ],
                })
            else:
                fixed.append(shape.name)
        entry = {"prototype_id": role, "source_page": index, "part": str(slide.part.partname).lstrip("/"),
                 "title_slot": title, "slots": slots, "fixed_elements": fixed}
        tables = [s for s in slide.shapes if s.has_table]
        if tables:
            table = tables[0].table
            entry["table"] = {"name": tables[0].name, "columns": len(table.columns),
                              "column_widths": [c.width for c in table.columns],
                              "row_heights": [r.height for r in table.rows],
                              "max_body_rows": len(table.rows) - 1}
        if "図の差し替え枠" in names:
            entry["figure"] = {"frame": "図の差し替え枠", "label": "図の記入欄"}
        prototypes.append(entry)
    profile = {"engine": ENGINE, "style_version": STYLE_VERSION,
               "source_name": source.name, "source_sha256": sha(source.read_bytes()),
               "template_sha256": sha(source.read_bytes()), "prototypes": prototypes}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(source.read_bytes())
    output.with_suffix(".profile.json").write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n")
    # A preview of the previous template must never survive a template update.
    output.with_suffix(".preview.pdf").unlink(missing_ok=True)
    output.with_suffix(".preview.json").unlink(missing_ok=True)
    return profile


def _shape(root, name):
    result = query(root, "./p:cSld/p:spTree/*[*/p:cNvPr[@name=" + _literal(name) + "]]")
    if len(result) != 1:
        raise ValueError(f"Canonical shape missing or ambiguous: {name}")
    return result[0]


def _literal(value):
    # Names originate in the local catalog, but never interpolate client text in XPath.
    if "'" in value:
        raise ValueError("Unsupported apostrophe in canonical slot name")
    return "'" + value + "'"


def _run_style(paragraph, index):
    runs = query(paragraph, "./a:r")
    if index >= len(runs):
        raise ValueError("Unknown prototype run style")
    return runs[index]


def _style_signature(run):
    root = deepcopy(run)
    for el in root.iter():
        for key in ("dirty", "err", "smtClean"):
            el.attrib.pop(key, None)
    return E.tostring(root, method="c14n")


def replace_text(container, paragraphs):
    """Clone paragraph properties and selected runs. Newlines are soft breaks, not bullets."""
    originals = query(container, "./a:p")
    generated = []
    for value in paragraphs:
        if value.prototype_paragraph >= len(originals):
            raise ValueError("Unknown prototype paragraph; select a style returned by get_template_info")
        original = originals[value.prototype_paragraph]
        p = deepcopy(original)
        for el in list(p):
            if el.tag not in {f"{{{NS['a']}}}pPr", f"{{{NS['a']}}}endParaRPr"}:
                p.remove(el)
        selections = [(r.text, r.style_run, r.emphasis) for r in value.runs]
        if not selections:
            styles = {_style_signature(r) for r in query(original, "./a:r/a:rPr")}
            if len(styles) > 1:
                raise ValueError("MIXED_RUN_STYLES: provide runs with template style_run indices")
            selections = [(value.text, 0, False)]
        leading_marker = "".join(text for text, _, _ in selections).lstrip().startswith(
            ("・", "•", "●", "▪", "- ", "* "))
        # Model strips run whitespace; a separate '- ' run arrives as '-'. Keep numeric negatives.
        split_marker = len(selections) > 1 and selections[0][0] in {"-", "*"} and not (
            "".join(text for text, _, _ in selections[1:]).lstrip()[:1].isdigit())
        if query(original, "./a:pPr/a:buChar | ./a:pPr/a:buAutoNum") and (leading_marker or split_marker):
            raise ValueError("DUPLICATE_BULLET: supply item text without a leading bullet; the template adds it")
        for text, style, emphasis in selections:
            prototype = deepcopy(_run_style(original, style))
            if emphasis:
                rpr = prototype.find(f"{{{NS['a']}}}rPr")
                if rpr is None:
                    rpr = E.Element(f"{{{NS['a']}}}rPr")
                    prototype.insert(0, rpr)
                for fill in query(rpr, "./a:noFill | ./a:solidFill | ./a:gradFill | ./a:blipFill | ./a:pattFill | ./a:grpFill"):
                    rpr.remove(fill)
                fill = E.Element(f"{{{NS['a']}}}solidFill")
                E.SubElement(fill, f"{{{NS['a']}}}schemeClr", val="accent1")
                rpr.insert(1 if query(rpr, "./a:ln") else 0, fill)
            for i, line in enumerate(text.split("\n")):
                if i:
                    br = E.Element(f"{{{NS['a']}}}br")
                    rpr = prototype.find(f"{{{NS['a']}}}rPr")
                    if rpr is not None:
                        br.append(deepcopy(rpr))
                    p.insert(len(p) - bool(query(p, "./a:endParaRPr")), br)
                run = deepcopy(prototype)
                run.find(f"{{{NS['a']}}}t").text = line
                p.insert(len(p) - bool(query(p, "./a:endParaRPr")), run)
        generated.append(p)
    for old in originals:
        container.remove(old)
    # An empty slot still has a valid empty paragraph, retaining the original pPr.
    if not generated:
        p = deepcopy(originals[0])
        for el in list(p):
            if el.tag != f"{{{NS['a']}}}pPr":
                p.remove(el)
        generated = [p]
    container.extend(generated)


def _size(paragraph, fallback):
    values = query(paragraph, "./a:r/a:rPr/@sz | ./a:pPr/a:defRPr/@sz")
    return max(map(int, values)) / 100 if values else fallback


def _space(paragraph, tag, size, default=0):
    values = query(paragraph, f"./a:pPr/a:{tag}/*")
    if not values:
        return default
    el = values[0]
    return int(el.get("val")) / (100000 if el.tag.endswith("spcPct") else 100) * (
        size if el.tag.endswith("spcPct") else 1)


def _tokens(line):
    """Unbreakable pieces: one wide glyph, or one Latin word/number, glued by line-breaking rules."""
    import unicodedata

    tokens, word = [], ""

    def push(token, glue):
        if tokens and (glue or tokens[-1][-1] in _NO_LINE_END):
            tokens[-1] += token
        else:
            tokens.append(token)

    for ch in line:
        if unicodedata.east_asian_width(ch) in "WF" or ch.isspace():
            if word:
                push(word, word[0] in _NO_LINE_START)
                word = ""
            push(ch, ch in _NO_LINE_START)
        else:
            word += ch
            if ch == "-":  # Renderers may break after a hyphen ("End-to-" / "end").
                push(word, word[0] in _NO_LINE_START)
                word = ""
    if word:
        push(word, word[0] in _NO_LINE_START)
    return tokens


def _wide(ch):
    import unicodedata

    return unicodedata.east_asian_width(ch) in "WF"


def _gap(left, right):
    """Extra space PowerPoint puts between a Japanese character and an adjacent Latin letter/digit."""
    return 1 if left.isalnum() and right.isalnum() and _wide(left) != _wide(right) else 0


def wrapped_lines(line, size, usable, gap=0.0):
    """Greedy line count for one soft-break line, as a renderer wraps it (not total width / line width).
    gap is extra em between Japanese and Latin letters or digits; 0 for text boxes."""
    from .engine import units

    usable = max(usable, 1)
    count, used, previous = 1, 0.0, ""
    for token in _tokens(line):
        width = (units(token) + gap * sum(_gap(a, b) for a, b in zip(token, token[1:]))) * size
        if token.isspace():
            used += width if used else 0
            previous = token[-1]
            continue
        joined = width + (gap * _gap(previous, token[0]) * size if used and previous else 0)
        if used and used + joined > usable:
            count, used = count + 1, 0.0
        else:
            width = joined
        if width > usable:  # A word longer than the line breaks between its characters.
            for ch in token:
                char = units(ch) * size
                if used and used + char > usable:
                    count, used = count + 1, 0.0
                used += char
        else:
            used += width
        previous = token[-1]
    return count


class _Failures:
    """Collect LayoutErrors so one response lists every slot, cell, node and label to revise."""

    def __init__(self):
        self.errors = []

    def attempt(self, check, *args, **kwargs):
        from .engine import LayoutError

        try:
            return check(*args, **kwargs)
        except LayoutError as exc:
            self.errors.append(exc)
            return None

    def add(self, exc):
        self.errors.append(exc)

    def raise_if_any(self):
        from .engine import LayoutError

        if not self.errors:
            return
        heads = [str(exc).split(";", 1)[0] for exc in self.errors]
        tails = [str(exc).split(";", 1)[1].strip() for exc in self.errors if ";" in str(exc)]
        raise LayoutError(" / ".join(heads) + ("; " + tails[0] if tails else ""),
                          [p for exc in self.errors
                           for p in (exc.problems or [{"code": str(exc).split(":", 1)[0]}])])


def check_text_fit(container, width, height, fallback=16, margins=(0, 0, 0, 0), name="text",
                   pitch=TEXT_LINE_PITCH, gap=0.0):
    """Conservative estimate, with actual pPr spacing and continuation-line indentation."""
    from .engine import LayoutError

    body = query(container, "./a:bodyPr")[0]
    left, right, top, bottom = [int(body.get(k, str(v))) for k, v in
                               zip(("lIns", "rIns", "tIns", "bIns"), margins)]
    available = (height - top - bottom) / 12700
    required, lines_needed, largest, spacing = 0.0, 0, 0.0, 0.0
    for p in query(container, "./a:p"):
        if not query(p, "./a:r/a:t"):
            continue
        size = _size(p, fallback)
        indent = query(p, "./a:pPr/@marL")
        usable = (width - left - right - (int(indent[0]) if indent else 0)) / 12700
        # Preserve soft breaks and account for mixed runs at the largest selected size.
        lines = [""]
        for el in p:
            if el.tag == f"{{{NS['a']}}}br":
                lines.append("")
            elif el.tag == f"{{{NS['a']}}}r":
                lines[-1] += "".join(query(el, "./a:t/text()"))
        count = sum(wrapped_lines(line, size, usable, gap) for line in lines)
        lines_needed += count
        line_height = _space(p, "lnSpc", size, size * pitch)
        largest = max(largest, line_height)
        required += count * line_height
        between = _space(p, "spcBef", size) + _space(p, "spcAft", size)
        required += between
        spacing += between
    # A final paragraph's after-space does not need a following line.
    ps = query(container, "./a:p")
    if ps:
        last = _space(ps[-1], "spcAft", _size(ps[-1], fallback))
        required -= last
        spacing -= last
    if required > available + 0.5:
        # Lines that fit with the same paragraphs; fewer paragraphs also free their spacing.
        fits = max(0, int((available + 0.5 - spacing) // largest)) if largest else 0
        paragraphs = len([p for p in ps if query(p, "./a:r/a:t")])
        problem = {"code": "TEXT_OVERFLOW", "target": name, "lines_needed": lines_needed,
                   "lines_available": fits, "paragraphs": paragraphs,
                   "box_inches": [round(width / 914400, 2), round(height / 914400, 2)]}
        raise LayoutError(f"TEXT_OVERFLOW: {name} (about {lines_needed} lines in {paragraphs} paragraph(s) needed, "
                          f"{fits} fit); " + OVERFLOW_GUIDANCE, [problem])
    return math.ceil(required * 12700) + top + bottom


def table_row_heights(header, body, columns):
    if columns > 3:
        # Wide tables use one text line plus the existing cell insets, without shrinking type.
        return max(header, math.ceil((15 * TABLE_LINE_PITCH + 7.2) * 12700)), math.ceil(
            (16 * TABLE_LINE_PITCH + 7.2) * 12700)
    return header, body


def max_table_rows(header, body, max_height, columns=3):
    """Body rows that fit when every row keeps the template's minimum height."""
    header, body = table_row_heights(header, body, columns)
    return max(0, (max_height - header) // body)


def table_column_widths(data, frame_width, original):
    from .engine import units

    count = len(data.columns)
    if count <= 3:
        weights = original if count == len(original) else [9, 16] if count == 2 else [1]
        widths = [int(frame_width * weight / sum(weights)) for weight in weights]
    else:
        weights = [max(1, max(units(line) for row in data.text_rows
                              for line in row[c].split("\n"))) for c in range(count)]
        minimum = min(frame_width // count, round((2 * 16 + 14.4) * 12700))
        remaining = frame_width - minimum * count
        widths = [minimum + int(remaining * weight / sum(weights)) for weight in weights]
    widths[-1] += frame_width - sum(widths)
    return widths


def clone_table(shape, data, *, max_height):
    from .engine import LayoutError

    tbl = query(shape, ".//a:tbl")[0]
    original = query(tbl, "./a:tr")
    widths = list(map(int, query(tbl, "./a:tblGrid/a:gridCol/@w")))
    if len(data.columns) > 5:
        raise LayoutError("TABLE_COLUMNS: compositions support at most five readable columns")
    frame_width = int(query(shape, "./p:xfrm/a:ext/@cx")[0])
    widths = table_column_widths(data, frame_width, widths)
    grid = query(tbl, "./a:tblGrid")[0]
    for col in list(grid):
        grid.remove(col)
    for width in widths:
        E.SubElement(grid, f"{{{NS['a']}}}gridCol", w=str(width))
    header, body = table_row_heights(int(original[0].get("h")), int(original[1].get("h")), len(data.columns))
    max_rows = max_table_rows(header, body, max_height)
    if len(data.rows) > max_rows:
        raise LayoutError(
            f"TABLE_OVERFLOW: {len(data.rows)} body rows, at most {max_rows} fit at the template row height; "
            "select a larger composition or split at a meaningful boundary",
            [{"code": "TABLE_OVERFLOW", "target": "table", "rows": len(data.rows), "max_body_rows": max_rows}])
    rows, failures = [], _Failures()
    for index, values in enumerate([data.columns, *data.rows]):
        # Keep the header, each body row, and the final row with its black bottom rule.
        source = original[0] if index == 0 else original[-1] if index == len(data.rows) else original[min(index, len(original) - 2)]
        row = deepcopy(source)
        if len(data.columns) > 3:
            row.set("h", str(header if index == 0 else body))
        cells = query(row, "./a:tc")
        while len(cells) < len(widths):
            cell = deepcopy(cells[-1])
            row.insert(row.index(cells[-1]) + 1, cell)
            cells.append(cell)
        for cell in cells[len(widths):]:
            row.remove(cell)
        for c, (cell, value) in enumerate(zip(query(row, "./a:tc"), values)):
            text = cell_text(value)
            tx = query(cell, "./a:txBody")[0]
            paragraph = PrototypeParagraph(text=value.text, runs=value.runs) if isinstance(value, TableCell) and text else (
                PrototypeParagraph(text=text) if text else None)
            replace_text(tx, [paragraph] if paragraph else [])
            numeric = re.fullmatch(r"[+−-]?\d[\d,]*(?:\.\d+)?(?:[eE][+−-]?\d+)?[%％]?", text)
            for properties in query(tx, "./a:p/a:pPr"):
                properties.set("algn", "r" if numeric else "l")
            needed = failures.attempt(check_text_fit, tx, widths[c], max_height,
                                      margins=(91440, 91440, 45720, 45720), name=f"table row {index} column {c}",
                                      pitch=TABLE_LINE_PITCH, gap=LATIN_CJK_GAP)
            row.set("h", str(max(int(row.get("h")), needed or 0)))
        rows.append(row)
    failures.raise_if_any()
    total = sum(int(row.get("h")) for row in rows)
    if total > max_height:
        tall = [i for i, row in enumerate(rows[1:], 1) if int(row.get("h")) > body]
        raise LayoutError(
            f"TABLE_OVERFLOW: wrapped cells need {total / 914400:.2f} in, {max_height / 914400:.2f} in available "
            f"(rows taller than one line: {tall}); shorten cells in those rows, use fewer columns' text, "
            "or split at a meaningful boundary",
            [{"code": "TABLE_OVERFLOW", "target": "table", "height_needed_inches": round(total / 914400, 2),
              "height_available_inches": round(max_height / 914400, 2), "wrapped_rows": tall}])
    for row in original:
        tbl.remove(row)
    tbl.extend(rows)
    query(shape, "./p:xfrm/a:ext")[0].set("cy", str(sum(int(r.get("h")) for r in rows)))


def _figure(root, item, entry, media):
    """Use canonical frame/label primitives for editable diagrams or insert original images."""
    from .engine import LayoutError

    frame = _shape(root, entry["figure"]["frame"])
    label = _shape(root, entry["figure"]["label"])
    off, size = query(frame, "./p:spPr/a:xfrm/a:off")[0], query(frame, "./p:spPr/a:xfrm/a:ext")[0]
    x, y, w, h = (int(element.get(key)) for element, key in [(off, "x"), (off, "y"), (size, "cx"), (size, "cy")])
    tree = frame.getparent()
    # Dashed sample frames are authoring guides, not part of the completed evidence.
    tree.remove(frame)
    label.getparent().remove(label)
    if item.image_references:
        from PIL import Image

        count = len(item.image_references)
        gap = 146304 if count == 2 else 0
        cell_width = (w - gap) // count
        result = []
        for index, ref in enumerate(item.image_references):
            if ref.source_id not in media:
                raise LayoutError("Image requires a registered original PNG/JPEG source")
            data = media[ref.source_id].read_bytes()
            with Image.open(media[ref.source_id]) as image:
                ratio = min(cell_width / image.width, h / image.height)
                iw, ih = int(image.width * ratio), int(image.height * ratio)
                ext = "png" if image.format == "PNG" else "jpeg"
            name = f"rsa-{sha(data)}.{ext}"
            rid = "rsaImage" if index == 0 else f"rsaImage{index + 1}"
            pic = xml(f'''<p:pic xmlns:p="{NS['p']}" xmlns:a="{NS['a']}" xmlns:r="{NS['r']}">
              <p:nvPicPr><p:cNvPr id="{900 + index}" name="{'rsa:image' if index == 0 else f'rsa:image:{index}'}"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>
              <p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>
              <p:spPr><a:xfrm><a:off x="{x+index*(cell_width+gap)+(cell_width-iw)//2}" y="{y+(h-ih)//2}"/>
              <a:ext cx="{iw}" cy="{ih}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>''')
            tree.append(pic)
            result.append((rid, name, data))
        return result
    diagram = item.diagram_spec
    if any(n.emphasis for n in diagram.nodes):
        raise LayoutError("Canonical diagrams do not support custom emphasis")
    from pptx.util import Inches

    from .engine import Box, graph_positions

    # Keep all geometry server-owned; reserve room for short connector labels.
    gap = Inches(0.7) if any(e.label for e in diagram.edges) else Inches(0.32)
    layout = diagram.model_copy(update={"kind": "flowchart" if diagram.edges else "timeline"})
    positions = graph_positions(layout, Box(x + 120000, y + 120000, w - 240000, h - 240000), gap=gap)
    horizontal = diagram.direction == "horizontal"
    for edge in diagram.edges:
        a, b = positions[edge.source], positions[edge.target]
        if (a.x + a.w >= b.x if horizontal else a.y + a.h >= b.y):
            raise LayoutError("DIAGRAM_DIRECTION: use a forward graph; explain feedback loops separately")
    shape_ids = {node.id: 1000 + i * 2 for i, node in enumerate(diagram.nodes)}
    connectors, placed, failures = [], [], _Failures()
    labelled = [edge.target for edge in diagram.edges if edge.label]
    merging = {target for target in labelled if labelled.count(target) > 1}
    for index, edge in enumerate(diagram.edges):
        a, b = positions[edge.source], positions[edge.target]
        x1, y1 = (a.x + a.w, a.y + a.h // 2) if horizontal else (a.x + a.w // 2, a.y + a.h)
        x2, y2 = (b.x, b.y + b.h // 2) if horizontal else (b.x + b.w // 2, b.y)
        # A connector through an unrelated node changes the apparent meaning of the graph.
        if any(c.id not in {edge.source, edge.target} and (
            a.x < positions[c.id].x < b.x if horizontal else a.y < positions[c.id].y < b.y
        ) for c in diagram.nodes):
            raise LayoutError("DIAGRAM_SKIPPED_STAGE: split shortcuts into a separate explanation")
        connector = xml(f'''<p:cxnSp xmlns:p="{NS['p']}" xmlns:a="{NS['a']}">
          <p:nvCxnSpPr><p:cNvPr id="{2000 + index}" name="rsa:edge:{index}"/>
          <p:cNvCxnSpPr><a:stCxn id="{shape_ids[edge.source]}" idx="{3 if horizontal else 2}"/>
          <a:endCxn id="{shape_ids[edge.target]}" idx="{1 if horizontal else 0}"/></p:cNvCxnSpPr><p:nvPr/></p:nvCxnSpPr>
          <p:spPr><a:xfrm flipH="{int(x2 < x1)}" flipV="{int(y2 < y1)}">
          <a:off x="{min(x1, x2)}" y="{min(y1, y2)}"/><a:ext cx="{abs(x2-x1)}" cy="{abs(y2-y1)}"/></a:xfrm>
          <a:prstGeom prst="bentConnector3"><a:avLst/></a:prstGeom>
          <a:ln w="19050"><a:solidFill><a:schemeClr val="accent1"/></a:solidFill>
          <a:tailEnd type="triangle"/></a:ln></p:spPr></p:cxnSp>''')
        connectors.append(connector)
        if edge.label:
            caption = deepcopy(label)
            query(caption, "./p:nvSpPr/p:cNvPr")[0].set("id", str(3000 + index))
            query(caption, "./p:nvSpPr/p:cNvPr")[0].set("name", "rsa:edge-label:" + str(index))
            lw, lh = (x2 - x1, 240000) if horizontal else (700000, 240000)
            # Near the target end by default (branches stay apart). Labelled edges merging into one
            # node share that end, so they start at the source end, where their segments are separate.
            candidates = ([(x1, y2 - lh - 24000), (x1, y1 - lh - 24000)] if horizontal else
                          [(x2 + 24000, y1 + (y2-y1)//2 + 24000), (x1 + 24000, y1 + (y2-y1)//2 + 24000)])
            if edge.target in merging:
                candidates.reverse()
            for lx, ly in candidates:
                width = min(lw, x + w - lx)
                if not any(lx < px + pw and px < lx + width and ly < py + ph and py < ly + lh
                           for px, py, pw, ph in placed):
                    break
            else:
                failures.add(LayoutError(f"DIAGRAM_LABEL_OVERLAP: edge {index} label collides with another label; "
                                         "put the condition in a node or split the diagram",
                                         [{"code": "DIAGRAM_LABEL_OVERLAP", "target": f"edge {index}"}]))
                continue
            lw = width
            placed.append((lx, ly, lw, lh))
            _diagram_transform(caption, lx, ly, lw, lh)
            tx = query(caption, "./p:txBody")[0]
            replace_text(tx, [PrototypeParagraph(text=edge.label)])
            _diagram_text(tx, 1200)
            failures.attempt(check_text_fit, tx, lw, lh, fallback=12, name="edge " + str(index))
            if lx < x or ly < y or lx + lw > x + w or ly + lh > y + h:
                failures.add(LayoutError(f"DIAGRAM_LABEL_OVERFLOW: edge {index}; shorten labels or put conditions "
                                         "in nodes", [{"code": "DIAGRAM_LABEL_OVERFLOW", "target": f"edge {index}"}]))
            connectors.append(caption)
    tree.extend(connectors)
    for i, node in enumerate(diagram.nodes):
        b = positions[node.id]
        box = deepcopy(frame)
        caption = deepcopy(label)
        for el, sid, name in [(box, 1000 + i * 2, "rsa:node:" + node.id),
                              (caption, 1001 + i * 2, "rsa:node-label:" + node.id)]:
            nv = query(el, "./p:nvSpPr/p:cNvPr")[0]
            nv.set("id", str(sid))
            nv.set("name", name)
            _diagram_transform(el, b.x, b.y, b.w, b.h)
        geometry = query(box, "./p:spPr/a:prstGeom")[0]
        geometry.set("prst", {"process": "rect", "decision": "diamond", "terminator": "roundRect"}[node.kind])
        line = query(box, "./p:spPr/a:ln")[0]
        for el in list(line):
            line.remove(el)
        E.SubElement(E.SubElement(line, f"{{{NS['a']}}}solidFill"), f"{{{NS['a']}}}schemeClr", val="accent1")
        if node.kind == "decision":
            _diagram_transform(caption, b.x + b.w // 5, b.y + b.h // 5, b.w * 3 // 5, b.h * 3 // 5)
        tx = query(caption, "./p:txBody")[0]
        replace_text(tx, [PrototypeParagraph(text=node.text)])
        _diagram_text(tx, 1500)
        size = query(caption, "./p:spPr/a:xfrm/a:ext")[0]
        failures.attempt(check_text_fit, tx, int(size.get("cx")), int(size.get("cy")), fallback=15, name=node.id)
        tree.extend([box, caption])
    failures.raise_if_any()
    return []


def _diagram_transform(shape, x, y, w, h):
    transform = query(shape, "./p:spPr/a:xfrm")[0]
    off, size = query(transform, "./a:off")[0], query(transform, "./a:ext")[0]
    off.set("x", str(x))
    off.set("y", str(y))
    size.set("cx", str(w))
    size.set("cy", str(h))


def _diagram_text(tx, size):
    query(tx, "./a:bodyPr")[0].set("anchor", "ctr")
    for rpr in query(tx, "./a:p/a:r/a:rPr | ./a:p/a:pPr/a:defRPr"):
        rpr.set("sz", str(size))
        rpr.set("b", "1")
        for fill in query(rpr, "./a:solidFill"):
            rpr.remove(fill)
        fill = E.Element(f"{{{NS['a']}}}solidFill")
        E.SubElement(fill, f"{{{NS['a']}}}schemeClr", val="tx1")
        # DrawingML puts fill after the optional line and before effects/fonts.
        rpr.insert(1 if query(rpr, "./a:ln") else 0, fill)


def _apply_composition(archive, root, entry, item):
    """Move only body objects to a small catalog of server-owned arrangements."""
    from .engine import LayoutError

    if item.composition == "canonical":
        return entry
    entry = deepcopy(entry)
    boxes = {entry["figure"][key] if key in {"frame", "label"} else key: box
             for key, box in COMPOSITION_BOXES[item.composition].items()}
    for name, box in boxes.items():
        _diagram_transform(_shape(root, name), *(round(value * 914400) for value in box))
    if item.composition == "table_visual":
        if item.replacements.get("手法の説明"):
            raise LayoutError("table_visual reserves 手法の説明 for the table; use 手法の特徴 for explanatory points")
        table_root = xml(archive.read(f"ppt/slides/slide{PROTOTYPE_IDS.index('results_table') + 1}.xml"))
        table = deepcopy(query(table_root, "./p:cSld/p:spTree/p:graphicFrame[.//a:tbl]")[0])
        query(table, "./p:nvGraphicFramePr/p:cNvPr")[0].set("id", "4000")
        query(table, "./p:nvGraphicFramePr/p:cNvPr")[0].set("name", "rsa:composition-table")
        transform = query(table, "./p:xfrm")[0]
        left, top, width = COMPOSITION_TABLE
        query(transform, "./a:off")[0].attrib.update({"x": str(round(left * 914400)), "y": str(round(top * 914400))})
        query(transform, "./a:ext")[0].set("cx", str(round(width * 914400)))
        query(root, "./p:cSld/p:spTree")[0].append(table)
        entry["table"] = {"name": "rsa:composition-table"}
    return entry


def table_height(composition, top):
    """Height from the table's top to the line above the explanation below it."""
    return round((4.35 if composition == "table_visual" else 4.38) * 914400) - top


def build_slide(archive, entry, item, slide, media):
    from .engine import LayoutError

    root = xml(archive.read(entry["part"]))
    entry = _apply_composition(archive, root, entry, item)
    slots = {s["name"]: s for s in entry["slots"]}
    if set(item.replacements) - set(slots):
        raise LayoutError("Unknown replacement slot; use get_template_info prototypes")
    if entry["title_slot"] in item.replacements:
        raise LayoutError("Use title for the canonical title slot")
    _check_content_targets(entry, item)
    replacements = dict(item.replacements)
    if item.image_references:
        caption = "\n".join(ref.caption for ref in item.image_references)
        if "図題" not in replacements:
            replacements["図題"] = [PrototypeParagraph(text=caption)]
        elif any(ref.caption not in "".join(p.text or "".join(r.text for r in p.runs)
                                           for p in replacements["図題"]) for ref in item.image_references):
            raise LayoutError("Image caption must be included in the canonical figure caption slot")
    replacements[entry["title_slot"]] = [PrototypeParagraph(text=item.title)]
    # Fit failures are collected so one response names every slot, table and diagram to revise.
    failures = _Failures()
    attempt = failures.attempt
    for name, slot in slots.items():
        if (item.diagram_spec or item.image_references) and name == entry.get("figure", {}).get("label"):
            continue  # The native visual clones this label's original run styles below.
        if name in replacements or slot["kind"] == "content":
            shape = _shape(root, name)
            tx = query(shape, "./p:txBody")[0]
            replace_text(tx, replacements.get(name, []))
            original = next(s for s in slide.shapes if s.name == name)
            fallback = 26 if item.prototype_id == "cover" and slot["kind"] == "title" else 16
            if slot["kind"] == "title" and item.prototype_id != "cover":
                values = slide.slide_layout.slide_master._element.xpath(
                    "./p:txStyles/p:titleStyle/a:lvl1pPr/a:defRPr/@sz")
                fallback = int(values[0]) / 100 if values else 24
            tf = original.text_frame
            geometry = query(shape, "./p:spPr/a:xfrm/a:ext")
            width, height = ((int(geometry[0].get("cx")), int(geometry[0].get("cy"))) if geometry
                             else (original.width, original.height))
            attempt(check_text_fit, tx, width, height, fallback,
                    (tf.margin_left, tf.margin_right, tf.margin_top, tf.margin_bottom), name)
    if item.table_spec and "table" not in entry:
        raise LayoutError("Select results_table for a native canonical table")
    if "table" in entry:
        if not item.table_spec:
            raise LayoutError("results_table requires table_spec")
        shape = _shape(root, entry["table"]["name"])
        top = int(query(shape, "./p:xfrm/a:off/@y")[0])
        attempt(clone_table, shape, item.table_spec, max_height=table_height(item.composition, top))
    media_item = []
    if item.diagram_spec or item.image_references:
        if "figure" not in entry:
            raise LayoutError("Select a prototype with a figure frame")
        if entry["figure"]["label"] in item.replacements:
            raise LayoutError("Do not replace the sample label when supplying a figure")
        media_item = attempt(_figure, root, item, entry, media) or []
    failures.raise_if_any()
    for citation in item.citations:
        text = "".join(query(root, ".//a:t/text()"))
        if citation.label not in text:
            raise LayoutError("Place each approved citation label in a nearby replacement slot")
    for text in query(root, ".//a:fld[@type='slidenum']/a:t"):
        text.text = str(item.slide_order)
    return root, media_item


def provenance(template, spec):
    source = Path(__file__).parent
    files = sorted(source.glob("*.py"))
    source_hash = sha(b"".join(p.name.encode() + b"\0" + p.read_bytes() for p in files))
    commit = os.getenv("RSA_CODE_COMMIT", "unknown")
    dirty = None
    try:
        repo = source.parents[1]
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, stderr=subprocess.DEVNULL,
                                         timeout=5).decode().strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"],
                                            cwd=repo, timeout=5))
    except (OSError, subprocess.SubprocessError):
        pass
    return {"code_commit": commit, "working_tree_dirty": dirty, "generator_source_sha256": source_hash,
            "template_sha256": sha(template.read_bytes()), "style_version": STYLE_VERSION,
            "schema_version": spec.schema_version, "spec_version": spec.spec_version,
            "spec_digest": spec.digest(), "engine": ENGINE,
            "rules_digest": authoring_context()["rules_digest"]}


def _custom_properties(value):
    ns = "http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"
    vt = "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"
    root = E.Element(f"{{{ns}}}Properties", nsmap={None: ns, "vt": vt})
    prop = E.SubElement(root, f"{{{ns}}}property", fmtid="{D5CDD505-2E9C-101B-9397-08002B2CF9AE}",
                        pid="2", name="ResearchSlideAgentProvenance")
    E.SubElement(prop, f"{{{vt}}}lpwstr").text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return dump(root)


def layout_summary(problems):
    """One message naming every failing page; full guidance once, then each page's code and target."""
    first = problems[0][2]
    pages = "; ".join(f"page {page} slide_id={slide_id}: {message.split(';', 1)[0]}"
                      for page, slide_id, message, *_ in problems)
    guidance = first.split(";", 1)[1].strip() if ";" in first else ""
    return f"{pages}" + (f" | guidance: {guidance}" if guidance else "")


def generate_prototypes(template, spec, output, images=None):
    from .engine import LayoutError

    if template.resolve() == output.resolve():
        raise LayoutError("Original template must not be overwritten")
    profile = profile_for(template)
    if not profile:
        raise LayoutError("CANONICAL_TEMPLATE_REQUIRED: prepare the template profile")
    entries = {e["prototype_id"]: e for e in profile["prototypes"]}
    prs = Presentation(template)
    info = provenance(template, spec)
    manifest = {**info, "provenance": info, "slides": [], "visual_review": "not_performed",
                "missing_author_requests": spec.missing_author_requests()}
    with ZipFile(template) as src:
        parts = {n: src.read(n) for n in src.namelist()
                 if not n.startswith(("ppt/slides/", "ppt/notesSlides/"))}
        presentation = xml(parts["ppt/presentation.xml"])
        rels = xml(parts["ppt/_rels/presentation.xml.rels"])
        ids = query(presentation, "./p:sldIdLst")[0]
        for el in list(ids):
            ids.remove(el)
        for rel in list(rels):
            if rel.get("Type").endswith("/slide"):
                rels.remove(rel)
        types = xml(parts["[Content_Types].xml"])
        for el in list(types):
            if el.get("PartName", "").startswith(("/ppt/slides/", "/ppt/notesSlides/")):
                types.remove(el)
        problems = []
        for i, item in enumerate(sorted(spec.slides, key=lambda s: s.slide_order), 1):
            if item.prototype_id not in entries:
                raise LayoutError("Unknown prototype_id")
            entry = entries[item.prototype_id]
            try:
                root, media = build_slide(src, entry, item, prs.slides[entry["source_page"] - 1], images or {})
            except LayoutError as exc:
                # Keep checking the other slides so one generation reports every page to revise.
                problems.append((i, item.slide_id, str(exc), exc.problems))
                continue
            part = f"ppt/slides/slide{i}.xml"
            src_rels = posixpath.join(posixpath.dirname(entry["part"]), "_rels",
                                      posixpath.basename(entry["part"]) + ".rels")
            slide_rels = xml(src.read(src_rels))
            for rel in list(slide_rels):
                if rel.get("Type").endswith("/notesSlide"):
                    slide_rels.remove(rel)
            for image_rid, name, data in media:
                parts["ppt/media/" + name] = data
                E.SubElement(slide_rels, f"{{{NS['rel']}}}Relationship", Id=image_rid,
                             Type=NS["r"] + "/image", Target="../media/" + name)
                ext = name.rsplit(".", 1)[1]
                if not any(el.get("Extension") == ext for el in types):
                    E.SubElement(types, f"{{{NS['ct']}}}Default", Extension=ext, ContentType="image/" + ext)
            parts[part] = dump(root)
            parts[f"ppt/slides/_rels/slide{i}.xml.rels"] = dump(slide_rels)
            rid = f"rsaSlide{i}"
            E.SubElement(ids, f"{{{NS['p']}}}sldId", id=str(255 + i), attrib={f"{{{NS['r']}}}id": rid})
            E.SubElement(rels, f"{{{NS['rel']}}}Relationship", Id=rid, Type=NS["r"] + "/slide",
                         Target=f"slides/slide{i}.xml")
            E.SubElement(types, f"{{{NS['ct']}}}Override", PartName="/" + part,
                         ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml")
            manifest["slides"].append({"slide_id": item.slide_id, "prototype_id": item.prototype_id,
                                       "section": item.section, "presentation_part": item.part,
                                       "composition": item.composition, "paper_section": item.paper_section,
                                       "source_page": entry["source_page"], "part": "/" + part})
        if problems:
            raise LayoutError(layout_summary(problems), [
                {"page": page, "slide_id": slide_id, **detail}
                for page, slide_id, message, details in problems
                for detail in (details or [{"code": message.split(":", 1)[0]}])])
        parts["ppt/presentation.xml"] = dump(presentation)
        parts["ppt/_rels/presentation.xml.rels"] = dump(rels)
        parts["docProps/custom.xml"] = _custom_properties(info)
        if not any(el.get("PartName") == "/docProps/custom.xml" for el in types):
            E.SubElement(types, f"{{{NS['ct']}}}Override", PartName="/docProps/custom.xml",
                         ContentType="application/vnd.openxmlformats-officedocument.custom-properties+xml")
        package_rels = xml(parts["_rels/.rels"])
        if not any(el.get("Type").endswith("/custom-properties") for el in package_rels):
            E.SubElement(package_rels, f"{{{NS['rel']}}}Relationship", Id="rsaProvenance",
                         Type=NS["r"] + "/custom-properties", Target="docProps/custom.xml")
        parts["_rels/.rels"] = dump(package_rels)
        parts["[Content_Types].xml"] = dump(types)
        # App properties otherwise retain the skeleton's obsolete slide count/title inventory.
        app_ns = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
        app = E.Element(f"{{{app_ns}}}Properties", nsmap={None: app_ns})
        for key, value in {"Application": "Research Slide Agent", "Slides": str(len(spec.slides)), "Notes": "0"}.items():
            E.SubElement(app, f"{{{app_ns}}}{key}").text = value
        parts["docProps/app.xml"] = dump(app)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Only publish a verified complete file; overflow or verification failures leave no partial output.
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / "candidate.pptx"
        with ZipFile(staged, "w", ZIP_DEFLATED) as dst:
            for name, data in parts.items():
                dst.writestr(name, data)
        manifest["quality"] = verify_prototypes(template, staged, spec, manifest, images)
        staged.replace(output)
    output.with_suffix(".manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def verify_prototypes(template, output, spec, manifest, images=None):
    """Reconstruct allowed mutations from the canonical source, never trust output fingerprints."""
    from .engine import LayoutError

    profile = profile_for(template)
    entries = {e["prototype_id"]: e for e in profile["prototypes"]}
    prototypes, actual = Presentation(template), Presentation(output)
    issues = []
    if len(actual.slides) != len(spec.slides):
        issues.append("Slide count differs")
    with ZipFile(template) as src, ZipFile(output) as dst:
        for name in src.namelist():
            changed_parts = {"[Content_Types].xml", "_rels/.rels", "ppt/presentation.xml",
                             "ppt/_rels/presentation.xml.rels", "docProps/app.xml", "docProps/custom.xml"}
            if name not in changed_parts and not name.startswith(("ppt/slides/", "ppt/notesSlides/")):
                if name not in dst.namelist() or src.read(name) != dst.read(name):
                    issues.append("Fixed template part changed: " + name)
        for slide, item in zip(actual.slides, sorted(spec.slides, key=lambda s: s.slide_order)):
            entry = entries[item.prototype_id]
            expected, media = build_slide(src, entry, item, prototypes.slides[entry["source_page"] - 1], images or {})
            part = str(slide.part.partname).lstrip("/")
            found = xml(dst.read(part))
            if E.tostring(expected, method="c14n") != E.tostring(found, method="c14n"):
                issues.append(f"FORMAT_OR_CONTENT_MISMATCH: {item.slide_id} (paragraphs, runs, geometry, table and fixed elements)")
            expected_rels = xml(src.read(posixpath.join(posixpath.dirname(entry["part"]), "_rels",
                                                       posixpath.basename(entry["part"]) + ".rels")))
            for rel in list(expected_rels):
                if rel.get("Type").endswith("/notesSlide"):
                    expected_rels.remove(rel)
            for image_rid, name, data in media:
                E.SubElement(expected_rels, f"{{{NS['rel']}}}Relationship", Id=image_rid,
                             Type=NS["r"] + "/image", Target="../media/" + name)
                if "ppt/media/" + name not in dst.namelist() or dst.read("ppt/media/" + name) != data:
                    issues.append("Original image differs")
            rel_part = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
            if E.tostring(expected_rels, method="c14n") != E.tostring(xml(dst.read(rel_part)), method="c14n"):
                issues.append("Slide relationships differ: " + item.slide_id)
            expected_layout = next(r.get("Target") for r in expected_rels if r.get("Type").endswith("/slideLayout"))
            if posixpath.basename(expected_layout) != posixpath.basename(str(slide.slide_layout.part.partname)):
                issues.append("Wrong canonical layout")
        recorded = query(xml(dst.read("docProps/custom.xml")), "//*[local-name()='lpwstr']/text()")
        embedded = json.loads(recorded[0])
        for key, value in {"template_sha256": sha(template.read_bytes()), "spec_digest": spec.digest(),
                           "style_version": STYLE_VERSION, "schema_version": spec.schema_version,
                           "spec_version": spec.spec_version}.items():
            if embedded.get(key) != value or manifest.get(key) != value:
                issues.append("Provenance mismatch: " + key)
    if issues:
        raise LayoutError("; ".join(issues))
    return {"status": "passed", "format_conformance": "canonical_slide_xml_and_shared_parts",
            "text_fit": "conservative_estimate", "visual_review": "not_performed",
            "powerpoint_verified": False, "auto_repair_attempts": 0}
