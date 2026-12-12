import importlib.util
import json
import os
from pathlib import Path

SCRIPT = Path("scripts/eval_fidelity.py")
spec = importlib.util.spec_from_file_location("eval_fidelity", SCRIPT)
eval_fidelity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_fidelity)


def test_answer_key_is_well_formed():
    key = json.loads(Path("examples/eval/ddpm-answer-key.json").read_text())
    assert key["status"] == "draft_pending_owner_review"
    ids = [item["id"] for group in ("numbers", "claims", "figures") for item in key[group]]
    assert len(ids) == len(set(ids))
    assert all(item["accept"] and item["locator"] for item in key["numbers"])
    assert all(eval_fidelity._figure_key(item["figure"]) for item in key["figures"])


def test_answer_key_check_counts_numbers_and_figures():
    key = {"status": "draft", "numbers": [
        {"id": "N1", "must_include": True, "statement": "FID", "accept": ["3.17"]},
        {"id": "N2", "must_include": False, "statement": "steps", "accept": ["1000"]}],
        "claims": [{"id": "C1", "must_include": True, "statement": "s", "locator": "p.1"}],
        "figures": [{"id": "F1", "must_include": True, "figure": "Table 1"},
                    {"id": "F2", "must_include": False, "figure": "Fig. 2"}]}
    texts = ["FIDは 3. 17（Table 1 より）", "図2　生成の流れ"]
    result = eval_fidelity.answer_key_check(texts, key, {("table", "1")})
    assert (result["must_numbers_found"], result["numbers_found"]) == (1, 1)
    assert [f["shown"] for f in result["figures"]] == [True, False]
    assert result["claims_to_judge"][0]["id"] == "C1"


def test_values_match_whole_numbers_only():
    key = {"numbers": [{"id": "N1", "must_include": True, "statement": "FID", "accept": ["3.17"]},
                       {"id": "N2", "must_include": True, "statement": "T", "accept": ["1000"]}]}
    wrong = eval_fidelity.answer_key_check(["FID = 13.17、T = 10000、3.175"], key, None)
    assert wrong["numbers_found"] == 0
    right = eval_fidelity.answer_key_check(["FIDは3.17。T=1000段"], key, None)
    assert right["numbers_found"] == 2


def test_mentions_are_not_evidence_that_a_figure_is_shown():
    key = {"numbers": [], "figures": [{"id": "F1", "must_include": True, "figure": "Fig. 1"}]}
    texts = ["See Fig. 1 and Table 1"]
    result = eval_fidelity.answer_key_check(texts, key, eval_fidelity.shown_figures(texts, None, None))
    assert result["must_figures_shown"] is None and result["figures"][0]["shown"] is None


def test_values_on_separate_lines_or_slides_are_not_joined():
    key = {"numbers": [{"id": "N1", "must_include": True, "statement": "FID", "accept": ["3.17"]}]}
    assert eval_fidelity.answer_key_check(["FID = 3.17\n2"], key, None)["numbers_found"] == 1
    assert eval_fidelity.answer_key_check(["FID = 3.17", "2 枚目"], key, None)["numbers_found"] == 1


# Answer keys built from unpublished decks stay outside the repository; point RSA_ANSWER_KEYS_DIR at
# them to check their shape too.
KEYS = sorted(Path("examples/eval").glob("*-answer-key.json"))
if os.environ.get("RSA_ANSWER_KEYS_DIR"):
    KEYS += sorted(Path(os.environ["RSA_ANSWER_KEYS_DIR"]).glob("*-answer-key.json"))
FORMAT_CHECKS = {"cover_name_then_affiliation", "g14_citations", "summary_has_image", "tables_not_split",
                 "stimuli_before_results"}


def check_key_shape(key: dict, name: str) -> None:
    assert key["status"] == "draft_pending_owner_review", name
    groups = ("numbers", "claims", "stimuli", "methods", "format", "figures", "outside_paper", "owner_checks")
    ids = [item["id"] for group in groups for item in key.get(group, [])]
    assert len(ids) == len(set(ids)), name
    assert all(item["accept"] and item["locator"] for item in key["numbers"]), name
    for group in ("claims", "stimuli", "methods", "figures"):
        assert all(item.get("locator") for item in key.get(group, [])), (name, group)
    assert all(item["check"] in FORMAT_CHECKS for item in key.get("format", [])), name
    # Facts that are not in the paper are never must-include; they only feed the author checklist.
    for item in key.get("outside_paper", []):
        assert item["outside_paper"] is True and item["must_include"] is False, (name, item["id"])
    for group in ("numbers", "claims", "stimuli", "methods", "figures"):
        assert not any(item.get("outside_paper") for item in key.get(group, [])), (name, group)
    if "approved_deck" in key:  # keys built from an approved deck record where each item appears
        assert key["paper"]["cover_authors"], name
        for group in ("numbers", "claims", "stimuli", "methods", "format", "figures", "outside_paper"):
            assert all("deck_pages" in item for item in key.get(group, [])), (name, group)


def test_all_answer_keys_are_well_formed():
    assert KEYS
    for path in KEYS:
        check_key_shape(json.loads(path.read_text()), str(path))


def test_approved_deck_key_shape_is_checked():
    key = {"status": "draft_pending_owner_review", "paper": {"cover_authors": ["山田 太郎"]},
           "approved_deck": {"visible_slides": 3},
           "numbers": [{"id": "N1", "must_include": True, "statement": "平均", "accept": ["6.28"],
                        "locator": "p.1 表1", "deck_pages": [2]}],
           "stimuli": [{"id": "S1", "must_include": True, "statement": "教示", "all_of": [["教示文"]],
                        "locator": "p.1 §2", "deck_pages": [1]}],
           "format": [{"id": "G1", "must_include": True, "check": "g14_citations", "statement": "引用",
                       "deck_pages": [2]}],
           "outside_paper": [{"id": "X1", "outside_paper": True, "must_include": False, "what": "動画",
                              "deck_pages": [2]}]}
    check_key_shape(key, "fictional")
    key["outside_paper"][0]["must_include"] = True
    try:
        check_key_shape(key, "fictional")
    except AssertionError:
        pass
    else:
        raise AssertionError("an outside_paper item marked must_include was accepted")


def _slide(title, text="", hidden=False, image=False, headers=()):
    return {"hidden": hidden, "title": title, "text": f"{title}\n{text}", "has_image": image,
            "table_headers": list(headers)}


def test_cover_order_needs_name_before_affiliation():
    ok = [_slide("題目", "山田 太郎　架空大学 工学部\n佐藤 花子　架空工業高等専門学校，架空大学")]
    bad = [_slide("題目", "架空大学　山田 太郎\n架空大学・架空高専　佐藤 花子")]
    names = ["山田 太郎", "佐藤 花子"]
    assert eval_fidelity.cover_order(ok, names)["pass"] is True
    result = eval_fidelity.cover_order(bad, names)
    assert result["pass"] is False
    assert [r["status"] for r in result["authors"]] == ["affiliation_first", "affiliation_first"]
    assert eval_fidelity.cover_order(ok, ["鈴木 次郎"])["authors"][0]["status"] == "missing"
    assert eval_fidelity.cover_order(ok, None)["pass"] is None


def test_non_g14_citations_are_counted_and_g14_or_plain_parentheses_are_not():
    deck = [_slide("表紙"),
            _slide("背景", "既存手法は遅い（Tanaka ら , 2025）\nToolX (2023)：速い\nItoら(2024)\n"
                           "(Smith et al., 2023)"),
            _slide("関連研究", "既存手法は遅い [Tanakaら '25]\n結果は表1を参照 (表1)\n(2025年度)\n(n=4)")]
    found = eval_fidelity.format_checks(deck)["non_g14_citations"]
    assert [c["slide"] for c in found] == [2, 2, 2, 2]


def test_summary_image_and_split_tables():
    deck = [_slide("表紙"),
            _slide("実験結果：前半", headers=[("No.", "条件1", "+補助")]),
            _slide("実験結果：後半", headers=[("No.", "条件1", "+補助")]),
            _slide("考察", headers=[("条件", "人数")]),
            _slide("まとめ", image=False),
            _slide("補足", image=True)]
    fmt = eval_fidelity.format_checks(deck)
    assert fmt["summary_slide"] == 5 and fmt["summary_has_image"] is False
    assert fmt["split_tables"] == [{"slides": [2, 3], "header": ["No.", "条件1", "+補助"]}]
    assert fmt["results_slide"] == 2
    deck[4]["has_image"] = True
    deck[2]["hidden"] = True  # a hidden slide is not shown, so nothing is split
    fmt = eval_fidelity.format_checks(deck)
    assert fmt["summary_has_image"] is True and fmt["split_tables"] == []


def test_stimuli_must_come_before_the_first_results_slide():
    key = {"numbers": [], "paper": {"cover_authors": ["山田 太郎"]},
           "stimuli": [
               {"id": "S1", "must_include": True, "statement": "入力文", "all_of": [["赤い円"], ["青い四角"]]},
               {"id": "S2", "must_include": True, "statement": "ルール", "all_of": [["教示文"]]},
               {"id": "S3", "must_include": False, "before_results": False, "statement": "計画の指示",
                "all_of": [["固定文"]]}],
           "format": [{"id": "G1", "must_include": True, "check": "stimuli_before_results", "statement": "順序"},
                      {"id": "G2", "must_include": True, "check": "cover_name_then_affiliation", "statement": "表紙"}]}
    deck = [_slide("題目", "山田 太郎　架空大学"),
            _slide("実験方法", "赤い円を見せる"),
            _slide("実験結果", "青い四角への反応"),
            _slide("今後の計画", "固定文条件と比べる"),
            _slide("補足：ルール説明文", "教示文の全文")]
    texts = [s["text"] for s in deck]
    result = eval_fidelity.answer_key_check(texts, key, None, deck)
    assert result["stimulus_order"] == {"results_slide": 3, "late": ["S1", "S2"], "pass": False}
    assert [r["first_slide"] for r in result["stimuli"]] == [3, 5, 4]
    assert [r["found"] for r in result["format"]] == [False, True]
    assert result["summary"]["format"]["must_failed"] == ["G1"]
    deck.insert(1, _slide("実験方法", "青い四角\n教示文"))
    result = eval_fidelity.answer_key_check([s["text"] for s in deck], key, None, deck)
    assert result["stimulus_order"]["pass"] is True


def test_claim_signals_are_hints_and_outside_paper_items_are_listed_not_scored():
    key = {"numbers": [],
           "claims": [{"id": "C1", "must_include": True, "statement": "高速", "locator": "p.1",
                       "signals": [["高速", "処理時間"]]},
                      {"id": "C2", "must_include": True, "statement": "段階", "locator": "p.2"}],
           "outside_paper": [{"id": "X1", "outside_paper": True, "must_include": False, "what": "動画",
                              "deck_pages": [2]}]}
    result = eval_fidelity.answer_key_check(["処理時間を短くする"], key, None)
    assert [c["signal_found"] for c in result["claims_to_judge"]] == [True, None]
    assert result["summary"]["claims_signals"] == {"must_passed": 1, "must_unscored": 1, "must_total": 2,
                                                   "must_failed": []}
    assert result["outside_paper"] == [{"id": "X1", "what": "動画", "deck_pages": [2]}]


def test_office_equation_text_matches_plain_formula():
    xml = ('<p:sld><a:p><a:r><a:t>差分</a:t></a:r></a:p>'
           '<mc:AlternateContent><mc:Choice><a:p><a14:m><m:oMath><m:r><m:t>∆𝑥=𝑋</m:t></m:r>'
           '<m:sSub><m:e><m:r><m:t>𝑛𝑒𝑤</m:t></m:r></m:e></m:sSub><m:r><m:t>−𝑋0</m:t></m:r>'
           '</m:oMath></a14:m></a:p></mc:Choice><mc:Fallback><a:p><a:r><a:t>image text</a:t></a:r></a:p>'
           '</mc:Fallback></mc:AlternateContent>'
           '<a:p><a14:m><m:oMath><m:r><m:t>∆𝑦=𝐴∙∆𝑥</m:t></m:r></m:oMath></a14:m></a:p></p:sld>')
    text = eval_fidelity._xml_text(xml)
    assert "image text" not in text
    key = {"numbers": [], "methods": [
        {"id": "M1", "must_include": True, "statement": "Δx", "accept": ["Δx=Xnew-X0"]},
        {"id": "M2", "must_include": True, "statement": "Δy", "accept": ["Δy=A·Δx"]}]}
    assert [m["found"] for m in eval_fidelity.answer_key_check([text], key, None)["methods"]] == [True, True]


def test_deck_structure_reads_groups_tables_and_hidden_slides(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    blank = prs.slide_layouts[6]
    cover = prs.slides.add_slide(prs.slide_layouts[0])
    cover.shapes.title.text = "題目"
    group = cover.shapes.add_group_shape()
    group.shapes.add_textbox(Inches(1), Inches(3), Inches(4), Inches(1)).text_frame.text = "山田 太郎　架空大学"
    results = prs.slides.add_slide(prs.slide_layouts[5])
    results.shapes.title.text = "実験結果"
    table = results.shapes.add_table(2, 4, Inches(1), Inches(2), Inches(6), Inches(1)).table
    for i, header in enumerate(["条件", "人数", "平均", "＋補助"]):
        table.cell(0, i).text = header
    table.cell(1, 2).text = "6.28"
    hidden = prs.slides.add_slide(blank)
    hidden.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1)).text_frame.text = "非表示の 9.99"
    hidden._element.set("show", "0")
    path = tmp_path / "deck.pptx"
    prs.save(path)

    structure = eval_fidelity.deck_structure(path)
    assert [s["title"] for s in structure][:2] == ["題目", "実験結果"]
    assert "山田 太郎" in structure[0]["text"]
    assert structure[1]["table_headers"] == [("条件", "人数", "平均", "+補助")]
    assert structure[2]["hidden"] is True
    texts = eval_fidelity.slide_texts(path)
    assert texts[2] == "" and "6.28" in texts[1]
    assert eval_fidelity.cover_order(structure, ["山田 太郎"])["pass"] is True
