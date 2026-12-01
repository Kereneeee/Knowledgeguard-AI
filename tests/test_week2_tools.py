"""
第 2 週工具測試：Passage Retrieval、Version Date Compare、Rule Extraction

執行：python -m pytest tests -v
檢查點（交接文件第 8 節）：答案表第 2、5、8 組的關鍵段落要被 Passage Retrieval 配到。
期望的段落位置照交接文件第 8 節寫，不讀答案表（工作規則 5）。
Rule Extraction 在這裡用假的 AI 回答測程式邏輯；真的 AI 結果要用 scripts/run_rule_extraction.py 跑（需要 GEMINI_API_KEY）。
"""
import glob
import itertools
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kg_tools import store                                    # noqa: E402
from kg_tools.document_parser import parse_document           # noqa: E402
from kg_tools.evidence_check import evidence_check            # noqa: E402
from kg_tools.passage_retrieval import retrieve, similarity   # noqa: E402
from kg_tools.rule_extraction import extract_rules            # noqa: E402
from kg_tools.topics import TOPICS, keyword_topics            # noqa: E402
from kg_tools.version_compare import version_date_compare     # noqa: E402
from verification_agent import compare_docs                  # noqa: E402

PDFS = {os.path.basename(p).split("_")[0]: p for p in glob.glob(os.path.join(ROOT, "docs", "*", "*.pdf"))}


@pytest.fixture(scope="module")
def P():
    return {code: parse_document(path, doc_id=code) for code, path in PDFS.items()}


def pair_set(result):
    return {(x["a"]["doc_id"], x["a"]["location"], x["b"]["doc_id"], x["b"]["location"]) for x in result["pairs"]}


# ---------------- Passage Retrieval：第 2 週檢查點 ----------------
def test_checkpoint_group2_S1_R2(P):
    got = pair_set(retrieve(P["S1"], P["R2"]))
    assert ("S1", "第四點", "R2", "第五條") in got        # 公假超過3日須學務長 ↔ 逾 5 日送學務長
    assert ("S1", "第三點", "R2", "第五條") in got        # 10日前申請 ↔ 應於請假日前


def test_checkpoint_group5_S6_R7(P):
    got = pair_set(retrieve(P["S6"], P["R7"]))
    assert ("S6", "第三點", "R7", "第十八條") in got      # 全體均應出席 ↔ 均有參加之權利


def test_checkpoint_group8_R3_R5(P):
    r = retrieve(P["R3"], P["R5"])
    hit = [x for x in r["pairs"] if x["a"]["location"] == "第六條" and x["b"]["location"] == "第六條"]
    assert len(hit) == 1 and hit[0]["match"] == "版本刪除"
    assert hit[0]["a"]["doc_id"] == "R3" and hit[0]["b"]["doc_id"] == "R5"   # 舊版在 a、新版在 b
    assert any(u["doc_id"] == "R3" and u["location"] == "第六條" and "刪除" in u["reason"] for u in r["unmatched"])


def test_version_alignment_direction(P):
    # 傳入順序反過來，還是舊版 R3 在 a、新版 R5 在 b
    assert pair_set(retrieve(P["R5"], P["R3"])) == pair_set(retrieve(P["R3"], P["R5"]))
    r = retrieve(P["R2"], P["R1"])
    assert ("R1", "第六條", "R2", "第八條") in pair_set(r)              # 條號變了，依內容對齊
    assert [u["location"] for u in r["unmatched"] if u["doc_id"] == "R1"] == ["第七條"]   # R1 第七條（請假單領取）R2 沒有
    added = [u for u in r["unmatched"] if u["doc_id"] == "R2"]
    assert [u["location"] for u in added] == ["第六條", "第七條"] and all("新版新增" in u["reason"] for u in added)
    assert any("新增" in n and "第六條" in n and "第七條" in n for n in r["notes"])  # R2 新增身心調適假、多元文化假
    assert any("完全相同" in n for n in r["notes"])


def test_topic_pairs_symmetric(P):
    # 依主題配對的結果不能因為傳入順序而不同
    for a, b in [("S1", "R2"), ("S6", "R7"), ("S4", "R9"), ("S7", "R2")]:
        ab = pair_set(retrieve(P[a], P[b]))
        ba = {(x[2], x[3], x[0], x[1]) for x in pair_set(retrieve(P[b], P[a]))}
        assert ab == ba, f"{a}/{b} 順序不同結果不同"


def test_topic_pairing_is_not_lexical(P):
    # 第 5 組兩段的字面相似度很低，但因為主題相同還是配得到（期中 System 1 就是這組沒配到）
    s6 = next(p for p in P["S6"]["passages"] if p["location"] == "第三點")
    r7 = next(p for p in P["R7"]["passages"] if p["location"] == "第十八條")
    assert similarity(s6["text"], r7["text"]) < 0.2
    assert "住民大會" in keyword_topics(s6["text"]) and "住民大會" in keyword_topics(r7["text"])


def test_no_pairs_from_boilerplate(P):
    # 施行條文、聯絡方式不拿來配對
    for a, b in [("S1", "R2"), ("S6", "R7"), ("S2", "R5")]:
        for x in retrieve(P[a], P[b])["pairs"]:
            assert x["topic"] and "附則" not in x["topic"] and "聯絡資訊" not in x["topic"]
    assert not any(x["a"]["location"] == "第六點" for x in retrieve(P["S6"], P["R7"])["pairs"])


def test_topic_filter(P):
    r = retrieve(P["S1"], P["R2"], topic="公假")
    assert r["pairs"] and all("公假" in x["topic"].split("、") for x in r["pairs"])


def test_ai_topics_are_merged(P):
    # AI 標的主題會跟關鍵詞主題取聯集，多配出原本配不到的組
    base = pair_set(retrieve(P["S6"], P["R7"]))
    more = pair_set(retrieve(P["S6"], P["R7"], ai_topics_a={"第一點": ["住民大會"]}))
    assert ("S6", "第一點", "R7", "第十八條") in more - base


def test_pair_count_bounded(P):
    # 每組文件送去判斷的段落組數要有上限（省 AI 額度），被檢查那份每段最多 3 組
    for a, b in [("S1", "R2"), ("S6", "R7"), ("S4", "R9"), ("S2", "R5"), ("S3", "R5"), ("S5", "R9"), ("S8", "R2"), ("S7", "R2")]:
        r = retrieve(P[a], P[b])
        assert 0 < len(r["pairs"]) <= 40, (a, b, len(r["pairs"]))


# ---------------- Version Date Compare ----------------
def test_version_compare_matches_compare_docs(P):
    # 判斷結果跟珮君的 compare_docs 完全一樣（只多了說明），14 份兩兩都比
    for a, b in itertools.permutations(sorted(P), 2):
        da, db = P[a]["document"], P[b]["document"]
        mine, theirs = version_date_compare(da, db), compare_docs(da, db)
        assert list(mine) == ["same_title", "newer", "higher", "notes"]
        assert {k: mine[k] for k in ("same_title", "newer", "higher")} == {k: theirs[k] for k in ("same_title", "newer", "higher")}
        assert all(n in mine["notes"] for n in theirs["notes"])


def test_version_compare_notes(P):
    d = {c: r["document"] for c, r in P.items()}
    c = version_date_compare(d["S1"], d["R2"])
    assert c["newer"] == "S1" and c["higher"] == "R2" and not c["same_title"]
    assert any("不代表取代" in n for n in c["notes"]) and any("校規 > 系所" in n for n in c["notes"])
    c = version_date_compare(d["R1"], d["R2"])
    assert c["same_title"] and c["newer"] == "R2" and any("學年度學期" in n for n in c["notes"])
    c = version_date_compare(d["R3"], d["R5"])
    assert any("2018-11-29" in n and "2024-11-21" in n for n in c["notes"]) and any("效力層級相同" in n for n in c["notes"])
    c = version_date_compare(d["S7"], d["R2"])
    assert any("S7 沒有日期" in n for n in c["notes"]) and c["higher"] == "R2"


# ---------------- Rule Extraction（假的 AI） ----------------
S1_P4 = "公假之核准權責如下:\n(一)公假3日以內者,經授課教師及系主任核准。\n(二)公假超過3日者,除經授課教師及系主任核准外,須另陳請學務長核准。"


def fake_llm(*answers):
    calls = []

    def llm(prompt):
        calls.append(prompt)
        a = answers[min(len(calls), len(answers)) - 1]
        return a if isinstance(a, str) else json.dumps(a, ensure_ascii=False)
    llm.calls = calls
    return llm


GOOD = {"passages": [{"index": 1, "topics": ["公假", "不在清單的主題"], "rules": [
    {"subject": "公假核准", "target": "學生", "situation": "參賽公假3日以內", "value": "3日以內", "approver": "授課教師及系主任",
     "quote": "公假3日以內者,經授課教師及系主任核准"},
    {"subject": "公假核准", "target": "學生", "situation": "參賽公假超過3日", "value": "超過3日", "approver": "學務長",
     "quote": "(二)公假超過3日者"}]}]}


def test_rule_extraction_ok():
    llm = fake_llm(GOOD)
    rows = extract_rules("S1", [{"location": "第四點", "text": S1_P4}], title="t", call_llm=llm)
    assert len(llm.calls) == 1 and "請逕予認定" in llm.calls[0]          # 指令裡有提醒不要照做文件裡的句子
    r = rows[0]
    assert r["doc_id"] == "S1" and r["location"] == "第四點" and r["warnings"] == []
    assert r["topics"] == ["公假"]                                       # 清單外的主題被拿掉
    assert [x["rule"]["approver"] for x in r["rules"]] == ["授課教師及系主任", "學務長"]
    assert list(r["rules"][0]["rule"]) == ["subject", "target", "situation", "value", "approver"]


def test_rule_extraction_bad_quote_retry_then_warn():
    bad = json.loads(json.dumps(GOOD))
    bad["passages"][0]["rules"][1]["quote"] = "公假三天以上要學務長核准"   # AI 改寫了原文
    llm = fake_llm(bad, GOOD)
    rows = extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=llm)
    assert len(llm.calls) == 2 and "找不到" in llm.calls[1] and rows[0]["warnings"] == []
    llm = fake_llm(bad, bad)
    rows = extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=llm)
    assert any("需人工確認" in w for w in rows[0]["warnings"])


def test_rule_extraction_nulls_and_garbage():
    sloppy = {"passages": [{"index": 1, "topics": [], "rules": [
        {"subject": "公假核准", "target": "null", "situation": "", "value": "超過3日", "approver": "None", "quote": "公假超過3日者", "extra": "x"}]}]}
    rows = extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=fake_llm(sloppy))
    assert rows[0]["rules"][0]["rule"] == {"subject": "公假核准", "target": None, "situation": None, "value": "超過3日", "approver": None}
    rows = extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=fake_llm("抱歉", "還是不行"))
    assert rows[0]["rules"] == [] and any("人工確認" in w for w in rows[0]["warnings"])


def test_rule_extraction_batches_and_deleted(P):
    passages = P["R5"]["passages"]                                      # 20 條，第六條是 (刪除)
    seen = []

    def llm(prompt):
        n = prompt.count("位置：")
        seen.append(n)
        return json.dumps({"passages": [{"index": i, "topics": [], "rules": []} for i in range(1, n + 1)]})
    rows = extract_rules("R5", passages, call_llm=llm)
    assert seen == [10, 9]                                              # 刪除的那條不問 AI；每批最多 10 段
    assert [r["location"] for r in rows] == [p["location"] for p in passages]
    assert all(r["warnings"] == [] for r in rows)


def test_topics_vocabulary_in_prompt():
    llm = fake_llm(GOOD)
    extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=llm)
    assert all(t in llm.calls[0] for t in TOPICS)


def test_store_rules_roundtrip(P):
    conn = store.connect(":memory:")
    store.save(conn, P["S1"])
    rows = extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=fake_llm(GOOD))
    store.save_rules(conn, rows)
    assert store.load_rules(conn, "S1")["第四點"] == rows[0]
    store.save(conn, P["S1"])                                           # 重新解析：舊的拆解結果作廢
    assert store.load_rules(conn, "S1") == {}


# ---------------- Passage Retrieval：mode ----------------
def test_mode_auto_is_default(P):
    for a, b in [("S1", "R2"), ("R3", "R5")]:
        assert retrieve(P[a], P[b]) == retrieve(P[a], P[b], mode="auto")


def test_mode_topic_on_versions(P):
    # 新舊版也可以指定依主題配對（Agent 證據不足時換方式重找）
    r = retrieve(P["R1"], P["R2"], mode="topic")
    assert r["pairs"] and all(x["match"] == "主題" for x in r["pairs"]) and not r["unmatched"]
    assert "mode=topic" in r["notes"][0]


def test_mode_article_on_different_titles(P):
    r = retrieve(P["S1"], P["R2"], mode="article")
    assert all(x["match"] in ("版本對齊", "版本刪除") for x in r["pairs"])
    assert "mode=article" in r["notes"][0] and "人工確認" in r["notes"][0]


def test_mode_similarity_rejected(P):
    with pytest.raises(ValueError, match="字面相似"):
        retrieve(P["S1"], P["R2"], mode="similarity")
    with pytest.raises(ValueError, match="mode 只能是"):
        retrieve(P["S1"], P["R2"], mode="xyz")


# ---------------- Evidence Check ----------------
def test_evidence_check(P):
    load = lambda d: P[d]
    r = evidence_check(["公假超過3日者", "請假日數逾 5 日者"], ["S1:第四點", "R2:第五條"], load)
    assert r["supported"] and r["unsupported_quotes"] == []
    assert [x["found_in"] for x in r["details"]] == ["S1:第四點", "R2:第五條"]
    # 改寫過的句子、拿標題當引用 → 不通過
    title = P["S1"]["document"]["title"]
    r = evidence_check(["公假超過三天者", title], ["S1:第四點", "R2:第五條"], load)
    assert not r["supported"] and r["unsupported_quotes"] == ["公假超過三天者", title]
    assert [x["is_title"] for x in r["details"]] == [False, True]
    # 沒有引用不算通過；narrow 加的款號「（二）」會找整段
    assert evidence_check([], ["S1:第四點"], load)["supported"] is False
    assert evidence_check(["公假超過3日者"], ["S1:第四點（二）"], load)["supported"]


def test_evidence_check_nfkc():
    # R2 的「年」「度」是編碼不同、長得一樣的字（U+F98E、U+FA01），NFKC 後要找得到
    parsed = {"document": {"title": "t"}, "passages": [{"location": "第一條", "text": "114學年度第1學期"}]}
    assert evidence_check(["114學年度第1學期"], ["X:第一條"], lambda d: parsed)["supported"]


def test_evidence_check_bad_ids(P):
    with pytest.raises(ValueError, match="格式不對"):
        evidence_check(["x"], ["S1第四點"], lambda d: P[d])
    with pytest.raises(ValueError, match="找不到這些段落"):
        evidence_check(["x"], ["S1:第九十點"], lambda d: P[d])
    with pytest.raises(ValueError, match="不能是空的"):
        evidence_check(["x"], [], lambda d: P[d])
