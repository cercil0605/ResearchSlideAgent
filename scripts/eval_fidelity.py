"""Score one generated deck against its source paper: numbers, figures, and evidence links.

Usage:
  python scripts/eval_fidelity.py --pptx deck.pptx --pdf paper.pdf [--db state.sqlite3 --project ID]
      [--answer-key examples/eval/ddpm-answer-key.json] [--json]

Read-only. No network, no model. It does not judge whether a claim is right; it lists what
a human (or a later LLM judge) must check, and counts what can be counted mechanically:

- numbers: every number on the slides (2+ significant characters) is looked up in the paper text.
  "missing" means the exact token was not found; it may be a unit conversion, a sum, or an error.
- figures (needs --db): image count, distinct images, reuse, captions without a figure number,
  crop area, editable diagrams drawn by the LLM (and how many are a bare chain of <=3 boxes),
  and slides whose citation names a Fig. but show none.
- evidence (needs --db): slides with a page locator in source_references / citations.
- answer key (--answer-key): which expected numbers appear on the slides, coverage of must-include
  numbers and figures/tables, and the claims left for a person or LLM judge to check. Keys may also
  list stimuli, methods (worked examples, equations), format items and outside_paper materials;
  stimuli/methods with `accept`/`all_of` strings are matched in the slide text, claims with `signals`
  get a hint (a person still judges them), outside_paper items are listed for the author-request
  checklist and never scored.
- format (always): cover lines in "name, then affiliation" order (needs `cover_authors` in the key),
  citations not in the G14 form ` [Author 'YY]` such as "(Tanaka ら, 2025)" or "(2023)", whether
  the summary slide has an image, tables split over consecutive slides under the same header, and
  (with a key) whether every stimulus is shown before the first results slide.

Hidden slides (show="0") are skipped but keep their slide numbers.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sqlite3
import unicodedata
from pathlib import Path

# Digit boundaries only: Japanese text sits directly against numbers ("ブーム-26.029度").
NUMBER = re.compile(r"(?<![\d.])[-−–]?\d+(?:[.,]\d+)*(?![\d])")
FIG_NO = re.compile(r"(図\s*\d|Fig(?:ure)?\.?\s*\d|表\s*\d|Table\s*\d)", re.I)
LOCATOR_PAGE = re.compile(r"(p{1,2}\.\s*\d|ページ|\d+\s*頁)")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("−", "-").replace("–", "-")
    # Office equations: INCREMENT and bullet operators read as Delta and a middle dot.
    text = text.replace("∆", "Δ").replace("∙", "·").replace("⋅", "·")
    # PDF extraction and slide text both insert stray spaces inside numbers ("0. 986").
    text = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", text)
    return text


def numbers(text: str) -> list[str]:
    out = []
    for m in NUMBER.finditer(normalize(text)):
        token = m.group(0).lstrip("-").replace(",", "")
        digits = token.replace(".", "")
        if len(digits) < 2:
            continue  # single digits: list markers, counts, step numbers
        out.append(token)
    return out


def paper_numbers(pdf: Path) -> set[str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf.read_bytes()))
    text = "\n".join((p.extract_text() or "") for p in reader.pages)
    found = set(numbers(text))
    # Accept trailing-zero and leading-zero variants (0.950 / .95 / 95%).
    for n in list(found):
        if "." in n:
            found.add(n.rstrip("0").rstrip("."))
            if n.startswith("0."):
                found.add(n[1:])
    return found


FALLBACK = re.compile(r"<mc:Fallback>.*?</mc:Fallback>", re.S)
PARAGRAPH = re.compile(r"<a:p>.*?</a:p>|<a:p/>|<a14:m>.*?</a14:m>", re.S)
RUN_TEXT = re.compile(r"<(?:a|m):t(?: [^>]*)?>([^<]*)</(?:a|m):t>")
TABLE = re.compile(r"<a:tbl>.*?</a:tbl>", re.S)
ROW = re.compile(r"<a:tr\b.*?</a:tr>", re.S)
CELL = re.compile(r"<a:tc\b.*?</a:tc>", re.S)


def _xml_text(xml: str) -> str:
    """Paragraph text of a slide part, including grouped shapes, table cells and Office equations.

    python-pptx's text frames skip groups and equations (mc:AlternateContent), so read the XML.
    The mc:Fallback copy of an equation is dropped so it is not counted twice.
    """
    from html import unescape

    lines = ["".join(RUN_TEXT.findall(p)) for p in PARAGRAPH.findall(FALLBACK.sub("", xml))]
    return unescape("\n".join(line for line in lines if line.strip()))


def deck_structure(pptx: Path) -> list[dict]:
    """One entry per slide: hidden flag, title, text, whether it shows an image, table header rows."""
    from html import unescape

    from pptx import Presentation
    from pptx.enum.shapes import PP_PLACEHOLDER

    slides = []
    for slide in Presentation(str(pptx)).slides:
        xml = FALLBACK.sub("", slide.part.blob.decode("utf-8"))
        title = ""
        candidates = []
        for shape in slide.shapes:
            if not shape.has_text_frame or not shape.text_frame.text.strip():
                continue
            text = shape.text_frame.text.strip()
            if shape.is_placeholder and shape.placeholder_format.type in (PP_PLACEHOLDER.TITLE,
                                                                          PP_PLACEHOLDER.CENTER_TITLE):
                title = text
                break
            if not re.fullmatch(r"\d+", text):
                candidates.append((shape.top or 0, text))
        if not title and candidates:
            title = min(candidates)[1]
        headers = []
        for table in TABLE.findall(xml):
            first = ROW.search(table)
            if first:
                headers.append(tuple(normalize(unescape("".join(RUN_TEXT.findall(c)))).strip()
                                     for c in CELL.findall(first.group(0))))
        slides.append({
            "hidden": slide._element.get("show") == "0",
            "title": title,
            "text": _xml_text(xml),
            "has_image": bool(re.search(r"<p:pic>|<c:chart\b", xml)),
            "table_headers": headers,
        })
    return slides


def slide_texts(pptx: Path) -> list[str]:
    """Visible text per slide; a hidden slide keeps its number but contributes no text."""
    return ["" if s["hidden"] else s["text"] for s in deck_structure(pptx)]


def number_check(texts: list[str], known: set[str]) -> dict:
    rows, total, missing = [], 0, 0
    for page, text in enumerate(texts, 1):
        # Drop the slide-number box and citation years like '17 / 2017.
        body = re.sub(r"['’]\s*\d{2}\]", "]", text)
        body = re.sub(rf"(?m)^\s*{page}\s*$", "", body)  # the slide-number box
        for n in numbers(body):
            if page == 1 or re.fullmatch(r"(19|20)\d\d", n):
                continue
            total += 1
            ok = n in known or n.rstrip("0").rstrip(".") in known
            if not ok:
                missing += 1
                at = normalize(body).find(n)
                rows.append({"slide": page, "number": n,
                             "context": normalize(body)[max(0, at - 30):at + 30].replace("\n", " ")})
    return {"numbers_on_slides": total, "not_found_in_paper": missing,
            "found_rate": round(1 - missing / total, 3) if total else None, "missing": rows}


def spec_checks(db: Path, project: str) -> dict:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    body, = con.execute("select body from specs where project=? order by version desc limit 1",
                        (project,)).fetchone()
    files = {r[0]: json.loads(r[1]) if r[1] else None
             for r in con.execute("select id, origin from files where project=?", (project,))}
    spec = json.loads(body)
    images, uses, no_fig_no, areas, diagrams, fig_cited_not_shown, located = [], {}, [], [], [], [], 0
    slides = spec["slides"]
    for s in slides:
        order = s["slide_order"]
        refs = s.get("image_references") or []
        cites = s.get("citations") or []
        locs = [c.get("source", {}).get("locator", "") for c in cites]
        locs += [r.get("locator", "") for r in s.get("source_references") or []]
        if any(LOCATOR_PAGE.search(x or "") for x in locs):
            located += 1
        if s.get("diagram_spec"):
            d = s["diagram_spec"]
            nodes, edges = d.get("nodes") or [], d.get("edges") or []
            # A straight chain of three or fewer boxes carries little beyond the body text.
            trivial = len(nodes) <= 3 and len(edges) <= len(nodes) - 1 and not any(e.get("label") for e in edges)
            diagrams.append({"slide": order, "nodes": len(nodes), "trivial_chain": trivial})
        if not refs and any(re.search(r"Fig", x or "") for x in locs) and not s.get("table_spec"):
            fig_cited_not_shown.append(order)
        for r in refs:
            images.append(r["source_id"])
            uses.setdefault(r["source_id"], []).append(order)
            caption = r.get("caption", "")
            near = " ".join(locs)
            if not FIG_NO.search(caption):
                no_fig_no.append({"slide": order, "caption": caption,
                                  "locator_has_fig": bool(FIG_NO.search(near))})
            region = (files.get(r["source_id"]) or {}).get("region")
            if region:
                areas.append(round((region["right"] - region["left"]) * (region["bottom"] - region["top"]), 3))
    return {
        "slides": len(slides),
        "image_slots": len(images),
        "distinct_images": len(uses),
        "reused_images": {k[:8]: v for k, v in uses.items() if len(v) > 1},
        "captions_without_figure_number": no_fig_no,
        "crop_area_fraction_of_page": sorted(areas),
        "llm_drawn_diagrams": len(diagrams),
        "trivial_chain_diagrams": [d["slide"] for d in diagrams if d["trivial_chain"]],
        "slides_citing_fig_without_image": fig_cited_not_shown,
        "slides_with_page_locator": located,
    }


def _figure_key(text):
    match = re.search(r"(Fig(?:ure)?s?\.?|Table|図|表)\s*([A-Z]?\d+)", text, re.I)
    if not match:
        return None
    return ("table" if match.group(1).lower().startswith("table") or match.group(1) == "表" else "figure",
            match.group(2))


def shown_figures(texts: list[str], db: Path | None, project: str | None) -> set | None:
    """Figures/tables the deck shows, from image captions and table/image citations in the saved spec.

    Without the spec there is no structural evidence (a slide may only mention "Fig. 2"), so None.
    """
    found = set()
    if db and project:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        body, = con.execute("select body from specs where project=? order by version desc limit 1",
                            (project,)).fetchone()
        for slide in json.loads(body)["slides"]:
            if not (slide.get("image_references") or slide.get("table_spec")):
                continue
            notes = [r.get("caption", "") for r in slide.get("image_references") or []]
            notes += [c["source"].get("locator", "") for c in slide.get("citations") or []
                      if c.get("target_id") in {"table", *[r["id"] for r in slide.get("image_references") or []]}]
            for note in notes:
                for match in re.finditer(r"(Fig(?:ure)?s?\.?|Table|図|表)\s*[A-Z]?\d+", note, re.I):
                    found.add(_figure_key(match.group(0)))
        return found
    return None


def _contains_value(deck: str, value: str) -> bool:
    """value appears as a whole number: '3.17' does not match inside '13.17', '1000' not inside '10000'."""
    value = re.sub(r"\s+", "", normalize(value))
    head = r"(?<![\d.])" if value[:1].isdigit() else ""
    tail = r"(?!\d|\.\d)" if value[-1:].isdigit() else ""
    return re.search(head + re.escape(value) + tail, deck) is not None


def _flatten(text: str) -> str:
    # Drop spaces inside a line ("17 秒", "3. 17") but keep line, text-box and slide breaks, so that
    # separate values ("3.17" and a page number "2" below it) are never joined into "3.172".
    return "\n".join(re.sub(r"[ \t　]+", "", line) for line in normalize(text).splitlines())


def _groups(item: dict) -> list[list[str]] | None:
    """Strings an item needs on the slides: every group must match, any string within a group."""
    if item.get("all_of"):
        return item["all_of"]
    if item.get("accept"):
        return [item["accept"]]
    if item.get("signals"):
        return item["signals"]
    return None


def _matches(text: str, groups: list[list[str]]) -> bool:
    return all(any(_contains_value(text, a) for a in group) for group in groups)


def _first_page(pages: list[str], groups: list[list[str]]) -> int | None:
    """Slide number by which every group has appeared (each group's first slide, the latest of them)."""
    firsts = []
    for group in groups:
        hit = next((i for i, page in enumerate(pages, 1) if _matches(page, [group])), None)
        if hit is None:
            return None
        firsts.append(hit)
    return max(firsts)


RESULTS_TITLE = re.compile(r"結果|Results?\b", re.I)
NOT_RESULTS_TITLE = re.compile(r"概要|まとめ|Summary|Overview|Abstract|Conclusion", re.I)
SUMMARY_TITLE = re.compile(r"まとめ|Summary|Conclusions?\b|結論", re.I)
AFFILIATION = re.compile(r"大学|高専|高等専門学校|研究所|研究科|研究院|学部|University|Institute|College", re.I)
# Not the G14 form ` [Tanakaら '25]`: "(Tanaka ら, 2025)", "(Smith et al., 2023)", "(2023)", "Itoら(2024)".
NON_G14_CITATION = re.compile(
    r"\([^()\n]{0,40}?(?:ら|et al\.?|他)\s*[,、]?\s*(?:19|20)\d\d[a-z]?\s*\)"
    r"|\(\s*(?:19|20)\d\d[a-z]?\s*\)")


def _visible(structure: list[dict]) -> list[tuple[int, dict]]:
    return [(i, s) for i, s in enumerate(structure, 1) if not s["hidden"]]


def results_page(structure: list[dict]) -> int | None:
    """First visible slide whose title names results (not the overview or summary)."""
    return next((i for i, s in _visible(structure)
                 if RESULTS_TITLE.search(s["title"]) and not NOT_RESULTS_TITLE.search(s["title"])), None)


def cover_order(structure: list[dict], authors: list[str] | None) -> dict:
    """Each author line on the cover reads "name, then affiliation" (professor rule G04)."""
    if not authors:
        return {"pass": None, "reason": "no cover_authors in the answer key", "authors": []}
    lines = [re.sub(r"[ \t　]+", "", line) for line in normalize(structure[0]["text"]).splitlines()]
    rows = []
    for name in authors:
        key = re.sub(r"\s+", "", normalize(name))
        line = next((line for line in lines if key in line), None)
        if line is None:
            rows.append({"author": name, "status": "missing"})
            continue
        affiliation = AFFILIATION.search(line)
        first = affiliation is not None and affiliation.start() < line.index(key)
        rows.append({"author": name, "status": "affiliation_first" if first else "ok", "line": line})
    return {"pass": all(r["status"] == "ok" for r in rows), "authors": rows}


def format_checks(structure: list[dict], cover_authors: list[str] | None = None) -> dict:
    visible = _visible(structure)
    citations = []
    for i, s in visible:
        for m in NON_G14_CITATION.finditer(normalize(s["text"])):
            citations.append({"slide": i, "text": m.group(0)})
    summary = next((i for i, s in reversed(visible) if SUMMARY_TITLE.search(s["title"])), None)
    splits = []
    for (i, a), (j, b) in zip(visible, visible[1:]):
        shared = set(h for h in a["table_headers"] if any(h)) & set(b["table_headers"])
        for header in shared:
            splits.append({"slides": [i, j], "header": list(header)})
    return {
        "cover_name_then_affiliation": cover_order(structure, cover_authors),
        "non_g14_citations": citations,
        "summary_slide": summary,
        "summary_has_image": None if summary is None else structure[summary - 1]["has_image"],
        "split_tables": splits,
        "results_slide": results_page(structure),
    }


def _format_pass(check: str, fmt: dict | None, stimulus_order: dict | None):
    if fmt is None:
        return None
    if check == "cover_name_then_affiliation":
        return fmt["cover_name_then_affiliation"]["pass"]
    if check == "g14_citations":
        return not fmt["non_g14_citations"]
    if check == "summary_has_image":
        return fmt["summary_has_image"]
    if check == "tables_not_split":
        return not fmt["split_tables"]
    if check == "stimuli_before_results":
        return None if stimulus_order is None else stimulus_order["pass"]
    raise ValueError(f"unknown format check: {check}")


def answer_key_check(texts: list[str], key: dict, figures: set | None,
                     structure: list[dict] | None = None) -> dict:
    deck = _flatten("\n\n".join(texts))
    pages = [_flatten(t) for t in texts]
    rows = []
    for item in key["numbers"]:
        hit = any(_contains_value(deck, a) for a in item["accept"])
        rows.append({"id": item["id"], "must_include": item["must_include"], "found": hit,
                     "statement": item["statement"]})
    must = [r for r in rows if r["must_include"]]
    figure_rows = [{"id": f["id"], "figure": f["figure"], "must_include": f["must_include"],
                    "shown": None if figures is None else _figure_key(f["figure"]) in figures}
                   for f in key.get("figures", [])]
    must_figures = [f for f in figure_rows if f["must_include"]]

    def matched(group: str) -> list[dict]:
        out = []
        for item in key.get(group, []):
            groups = _groups(item)
            out.append({"id": item["id"], "must_include": item["must_include"], "statement": item["statement"],
                        "before_results": item.get("before_results", True),
                        "found": None if groups is None else _matches(deck, groups),
                        "first_slide": None if groups is None else _first_page(pages, groups)})
        return out

    stimuli, methods = matched("stimuli"), matched("methods")
    stimulus_order = None
    if structure is not None and stimuli:
        results = results_page(structure)
        # A stimulus of a later (planned) study may come after the results; the key marks it before_results: false.
        late = [s["id"] for s in stimuli if s["before_results"] and results is not None
                and s["first_slide"] is not None and s["first_slide"] >= results]
        stimulus_order = {"results_slide": results, "late": late, "pass": not late}
    fmt = None if structure is None else format_checks(structure, key.get("paper", {}).get("cover_authors"))
    format_rows = [{"id": f["id"], "must_include": f["must_include"], "check": f["check"],
                    "statement": f["statement"], "found": _format_pass(f["check"], fmt, stimulus_order)}
                   for f in key.get("format", [])]
    claims = [{"id": c["id"], "must_include": c["must_include"], "statement": c["statement"],
               "locator": c["locator"],
               "signal_found": None if not c.get("signals") else _matches(deck, c["signals"])}
              for c in key.get("claims", [])]

    def tally(items, field):
        must_items = [r for r in items if r["must_include"]]
        return {"must_passed": sum(r[field] is True for r in must_items),
                "must_unscored": sum(r[field] is None for r in must_items),
                "must_total": len(must_items),
                "must_failed": [r["id"] for r in must_items if r[field] is False]}

    return {
        "status": key.get("status"),
        "numbers_found": sum(r["found"] for r in rows), "numbers_total": len(rows),
        "must_numbers_found": sum(r["found"] for r in must), "must_numbers_total": len(must),
        "must_figures_shown": None if figures is None else sum(f["shown"] for f in must_figures),
        "must_figures_total": len(must_figures),
        "missing_numbers": [r for r in rows if not r["found"]],
        "figures": figure_rows,
        "claims_to_judge": claims,
        "stimuli": stimuli,
        "methods": methods,
        "format": format_rows,
        "stimulus_order": stimulus_order,
        "summary": {
            "numbers": tally(rows, "found"),
            "claims_signals": tally(claims, "signal_found"),
            "stimuli": tally(stimuli, "found"),
            "methods": tally(methods, "found"),
            "format": tally(format_rows, "found"),
            "figures": tally(figure_rows, "shown"),
        },
        "outside_paper": [{"id": x["id"], "what": x["what"], "deck_pages": x.get("deck_pages", [])}
                          for x in key.get("outside_paper", [])],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pptx", type=Path, required=True)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--project")
    parser.add_argument("--answer-key", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    structure = deck_structure(args.pptx)
    texts = ["" if s["hidden"] else s["text"] for s in structure]
    key = json.loads(args.answer_key.read_text()) if args.answer_key else None
    result = {"numbers": number_check(texts, paper_numbers(args.pdf)),
              "format": format_checks(structure, (key or {}).get("paper", {}).get("cover_authors"))}
    if args.db and args.project:
        result["spec"] = spec_checks(args.db, args.project)
    if key:
        result["answer_key"] = answer_key_check(texts, key, shown_figures(texts, args.db, args.project), structure)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    n = result["numbers"]
    print(f"numbers on slides: {n['numbers_on_slides']}  not found in paper: {n['not_found_in_paper']}"
          f"  found rate: {n['found_rate']}")
    for row in n["missing"]:
        print(f"  slide {row['slide']:>2}  {row['number']:<10} …{row['context']}…")
    f = result["format"]
    print(f"format: cover name→affiliation {f['cover_name_then_affiliation']['pass']}, "
          f"non-G14 citations {len(f['non_g14_citations'])}, summary slide {f['summary_slide']} "
          f"image {f['summary_has_image']}, split tables {len(f['split_tables'])}, results slide {f['results_slide']}")
    for row in f["cover_name_then_affiliation"]["authors"]:
        if row["status"] != "ok":
            print(f"  cover {row['status']}: {row['author']}")
    for row in f["non_g14_citations"]:
        print(f"  slide {row['slide']:>2}  citation not in G14 form: {row['text']}")
    for row in f["split_tables"]:
        print(f"  table split over slides {row['slides']}: {' | '.join(row['header'])}")
    if "spec" in result:
        for k, v in result["spec"].items():
            print(f"{k}: {json.dumps(v, ensure_ascii=False)}")
    if "answer_key" in result:
        a = result["answer_key"]
        print(f"answer key ({a['status']}): numbers {a['numbers_found']}/{a['numbers_total']}, "
              f"must-include numbers {a['must_numbers_found']}/{a['must_numbers_total']}, "
              f"must-include figures/tables {a['must_figures_shown']}/{a['must_figures_total']}")
        for row in a["missing_numbers"]:
            print(f"  missing {row['id']}{' (must)' if row['must_include'] else ''}: {row['statement']}")
        if a["must_figures_shown"] is None:
            print("  figures/tables: unavailable without --db and --project (mentions are not evidence)")
        for row in a["figures"]:
            if row["shown"] is False:
                print(f"  not shown {row['id']} {row['figure']}{' (must)' if row['must_include'] else ''}")
        for group, label in (("stimuli", "stimuli"), ("methods", "methods"), ("format", "format"),
                             ("claims_signals", "claim signals (hints; judge by hand)")):
            t = a["summary"][group]
            if t["must_total"]:
                print(f"  must {label}: {t['must_passed']}/{t['must_total']}"
                      + (f" ({t['must_unscored']} by hand)" if t["must_unscored"] else "")
                      + (f"  failed: {', '.join(t['must_failed'])}" if t["must_failed"] else ""))
        if a["stimulus_order"] and a["stimulus_order"]["late"]:
            print(f"  stimuli first shown on or after the results slide {a['stimulus_order']['results_slide']}: "
                  f"{', '.join(a['stimulus_order']['late'])}")
        print(f"  claims to judge by hand: {len(a['claims_to_judge'])}")
        if a["outside_paper"]:
            print(f"  outside-paper materials to ask the author for: {len(a['outside_paper'])}")


if __name__ == "__main__":
    main()
