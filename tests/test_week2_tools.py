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
from kg_tools.rule_extraction import DELETED, extract_rules   # noqa: E402
from kg_tools.topics import TOPICS, keyword_topics            # noqa: E402
from kg_tools.version_compare import version_date_compare     # noqa: E402
from verification_agent import compare_docs, norm            # noqa: E402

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


def test_checkpoint_group28_R26_R29(P):
    # R29 沒有條、點，用小標題切（備用切法 A）；R26 第三條（英文檢定）要配到 R29「英文能力」
    r = retrieve(P["R26"], P["R29"])
    hit = [x for x in r["pairs"] if (x["a"]["doc_id"], x["a"]["location"], x["b"]["location"]) == ("R26", "第三條", "英文能力")]
    assert len(hit) == 1 and hit[0]["topic"] == "英文能力檢定"
    assert ("R26", "第四條", "R29", "資訊能力") in pair_set(r)


def test_group24_R21_R22_aid_subtopics(P):
    # R21、R22 整份都在講助學金：要照細項配，不能每一條都跟每一條配、分數全是 1.0
    r = retrieve(P["R21"], P["R22"])
    got = pair_set(r)
    for a, b in (("第三條", "第四條"), ("第四條", "第三條"), ("第五條", "第六條"), ("第六條", "第七條"), ("第七條", "第十條")):
        assert ("R21", a, "R22", b) in got                       # 經費、資格、文件、審查、金額與停止
    assert ("R21", "第四條", "R22", "第六條") not in got          # 資格 ↔ 應繳資料，不是同一件事
    assert not any("第一條" in (x["a"]["location"], x["b"]["location"]) for x in r["pairs"])   # 法源依據
    assert len(got) <= 15 and len({x["score"] for x in r["pairs"]}) > 1
    assert "助學金" not in {t for x in r["pairs"] for t in x["topic"].split("、")}
    # topic 可以給大主題，也可以給細項
    assert pair_set(retrieve(P["R21"], P["R22"], topic="助學金")) == got
    assert pair_set(retrieve(P["R21"], P["R22"], topic="助學金－經費來源")) == {("R21", "第三條", "R22", "第四條")}


def test_group25_R23_S4_clubs(P):
    got = pair_set(retrieve(P["R23"], P["S4"]))
    assert ("R23", "第三條", "S4", "第八章") in got               # 社團分類 ↔ 社團類型
    assert {x[3] for x in got} == {"第八章"}                      # 第一章第二點只是處室業務列舉，不配


def test_subtopics_do_not_affect_other_docs(P):
    # S9 順帶提到就學補助，R3 沒有助學金：R3 vs S9 不會出現細項，S4 第八章跟 S1 還是用公假配
    for a, b in (("R3", "S9"), ("S1", "S4")):
        assert not any("－" in x["topic"] for x in retrieve(P[a], P[b])["pairs"])


def test_keyword_only_topics_not_in_prompt():
    # 助學金、學生社團只用關鍵詞，不進 rule_extraction 的 prompt：prompt 變了，所有 AI 快取都會失效
    assert not {"助學金", "學生社團"} & set(TOPICS)
    assert keyword_topics("清寒學生得申請助學金") == ["助學金"]
    assert keyword_topics("輔導學生之課外活動") == ["學生社團"]
    assert keyword_topics("負責生活輔導、課外活動、衛生保健等業務") == []


def test_new_topics_keywords():
    assert keyword_topics("須通過全民英檢中級或多益 TOEIC 550 分") == ["英文能力檢定"]
    assert "英文能力檢定" in keyword_topics("ＴＯＥＦＬ ｉＢＴ 72 分")                 # 全形字母 NFKC 後也抓得到
    assert keyword_topics("須通過程式語言機測") == ["資訊能力"]
    assert {"英文能力檢定", "資訊能力"} <= set(TOPICS)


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
    # R7 第一條沒有主題詞，R7 標題（宿舍管理辦法）也沒有主題可以沿用 → 只有 AI 標了主題才配得到
    more = pair_set(retrieve(P["S6"], P["R7"], ai_topics_b={"第一條": ["住民大會"]}))
    assert any(x[3] == "第一條" for x in more - base)


def test_pair_count_bounded(P):
    # 每組文件送去判斷的段落組數要有上限（省 AI 額度），被檢查那份每段最多 3 組
    for a, b in [("S1", "R2"), ("S6", "R7"), ("S4", "R9"), ("S2", "R5"), ("S3", "R5"), ("S5", "R9"), ("S8", "R2"), ("S7", "R2")]:
        r = retrieve(P[a], P[b])
        assert 0 < len(r["pairs"]) <= 40, (a, b, len(r["pairs"]))


# ---------------- Version Date Compare ----------------
def test_version_compare_matches_compare_docs(P):
    # 判斷結果跟珮君的 compare_docs 完全一樣（只多了說明和 different_cohort），文件庫每份兩兩都比
    for a, b in itertools.permutations(sorted(P), 2):
        da, db = P[a]["document"], P[b]["document"]
        mine, theirs = version_date_compare(da, db), compare_docs(da, db)
        assert list(mine) == ["same_title", "newer", "higher", "notes", "different_cohort"]
        assert mine["different_cohort"] is False                         # 沒給 applies_to：不會是 True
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


def test_version_compare_different_cohort(P):
    # R25、R26：compare_docs 判成標題相同（拿掉結尾括號比），但適用不同入學年度，同時有效、不是新舊版
    d = {c: r["document"] for c, r in P.items()}
    c = version_date_compare(d["R25"], d["R26"], P["R25"]["applies_to"], P["R26"]["applies_to"])
    assert c["same_title"] and c["newer"] == "R26"                     # 跟 compare_docs 一樣
    assert c["different_cohort"] is True
    assert any("適用的入學年度不同（R25：111 學年度入學；R26：113 學年度入學）" in n and "不能判 Outdated" in n
               for n in c["notes"])
    assert not any("是同一份規定的不同版本" in n for n in c["notes"])
    c = version_date_compare(d["R26"], d["R30"], P["R26"]["applies_to"], P["R30"]["applies_to"])
    assert not c["same_title"] and c["different_cohort"] is True and any("114 學年度以後入學" in n for n in c["notes"])
    c = version_date_compare(d["R1"], d["R2"], P["R1"]["applies_to"], P["R2"]["applies_to"])
    assert c["different_cohort"] is False and any("是同一份規定的不同版本" in n for n in c["notes"])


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
        n = prompt.split("【段落】")[1].count("位置：")                    # 只算要拆的段落（範例裡的不算）
        seen.append(n)
        return json.dumps({"passages": [{"index": i, "topics": [], "rules": []} for i in range(1, n + 1)]})
    rows = extract_rules("R5", passages, call_llm=llm, max_retry=0)       # 只測分批（假 AI 回空的，不測重問）
    assert seen == [10, 9]                                              # 刪除的那條不問 AI；每批最多 10 段
    assert [r["location"] for r in rows] == [p["location"] for p in passages]
    assert all(all("但書" in w for w in r["warnings"]) for r in rows)   # 假 AI 沒拆但書，只會有但書的警告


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
    store.save(conn, P["S1"])                                           # 重新解析、內容完全相同：保留拆解結果
    assert store.load_rules(conn, "S1")["第四點"] == rows[0]
    changed = json.loads(json.dumps(P["S1"]))
    changed["passages"][1]["text"] += "（修正）"
    store.save(conn, changed)                                           # 內容變了：舊的拆解結果作廢
    assert store.load_rules(conn, "S1") == {}


def test_prompt_field_definitions():
    # 欄位定義和正反例：標籤不是條件、期限放 value、只有適用範圍的段落放 scope
    llm = fake_llm(GOOD)
    extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=llm)
    p = llm.calls[0]
    for words in ["situation：在什麼條件下才適用", "「申請期間」「申請方式」「一般情況」", "期限或數字門檻",
                  "value：要求的內容", "approver：誰核准、核定或受理", "scope", "同樣的句子一定拆成同樣的欄位"]:
        assert words in p, words
    example = p.split("【範例】")[1].split("【topics】")[0]
    assert all(code not in example for code in PDFS), "範例要用虛構的段落，不能用文件庫的原文"


def test_label_situation_becomes_null():
    ans = {"passages": [{"index": 1, "topics": [], "rules": [
        {"subject": "公假核准", "target": "學生", "situation": "申請期間", "value": "超過3日", "approver": None, "quote": "公假超過3日者"},
        {"subject": "公假核准", "target": "學生", "situation": "一般情況", "value": "3日以內", "approver": None, "quote": "公假3日以內者"},
        {"subject": "公假核准", "target": "學生", "situation": "公假核准", "value": "x", "approver": None, "quote": "公假3日以內者"},
        {"subject": "公假補辦", "target": "學生", "situation": "因臨時性賽事無法事先申請者", "value": "一週內補辦", "approver": None,
         "quote": "公假3日以內者"}]}]}
    rows = extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=fake_llm(ans))
    assert [x["rule"]["situation"] for x in rows[0]["rules"]] == [None, None, None, "因臨時性賽事無法事先申請者"]


def test_scope_only_passage():
    text = "本注意事項適用於本系學士班、碩士班學生。"
    # AI 照指示回 scope、rules 空的
    ok = {"passages": [{"index": 1, "topics": [], "scope": "本注意事項適用於本系學士班、碩士班學生", "rules": []}]}
    rows = extract_rules("S1", [{"location": "第二點", "text": text}], call_llm=fake_llm(ok))
    assert rows[0]["rules"] == [] and rows[0]["scope"] == "本注意事項適用於本系學士班、碩士班學生"
    # AI 硬拆成「value＝適用本注意事項」→ 程式改放進 scope，不算規定
    forced = {"passages": [{"index": 1, "topics": [], "rules": [
        {"subject": "適用對象", "target": "本系學士班、碩士班學生", "situation": None, "value": "適用本注意事項", "approver": None,
         "quote": "本注意事項適用於本系學士班、碩士班學生"}]}]}
    rows = extract_rules("S1", [{"location": "第二點", "text": text}], call_llm=fake_llm(forced))
    assert rows[0]["rules"] == [] and rows[0]["scope"] == "本注意事項適用於本系學士班、碩士班學生"
    # 一般的段落 scope 是 null
    rows = extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=fake_llm(GOOD))
    assert rows[0]["scope"] is None


def test_same_text_same_result(P):
    # R3、R5 原文相同的條文：沿用之前拆好的結果，不再問 AI，拆出來一模一樣
    r3 = {p["location"]: p for p in P["R3"]["passages"]}
    r5 = {p["location"]: p for p in P["R5"]["passages"]}
    same = [loc for loc in r3 if loc in r5 and r3[loc]["text"] == r5[loc]["text"]]
    assert "第二條" in same

    def llm_for(tag):
        def llm(prompt):
            n = prompt.split("【段落】")[1].count("位置：")
            llm.asked += n
            return json.dumps({"passages": [{"index": i, "topics": [], "rules": [{"subject": tag, "target": None, "situation": None,
                               "value": tag, "approver": None, "quote": ""}]} for i in range(1, n + 1)]}, ensure_ascii=False)
        llm.asked = 0
        return llm
    a = llm_for("第一次")
    rows3 = extract_rules("R3", P["R3"]["passages"], call_llm=a, max_retry=0)
    known = {norm(p["text"]): r for p, r in zip(P["R3"]["passages"], rows3)}
    for r in known.values():
        r["warnings"] = []                                              # 假 AI 的 quote 是空的，這裡只測沿用
    b = llm_for("第二次")
    rows5 = extract_rules("R5", P["R5"]["passages"], call_llm=b, max_retry=0, known=known)
    by5 = {r["location"]: r for r in rows5}
    for loc in same:
        assert by5[loc]["rules"][0]["rule"]["value"] == "第一次", loc     # 沿用 R3 的結果
        assert by5[loc]["doc_id"] == "R5" and by5[loc]["location"] == loc
    changed = [p for p in P["R5"]["passages"] if norm(p["text"]) not in known and not DELETED.match(norm(p["text"]))
               and p["kind"] != "header"]                               # 文件開頭不問 AI
    assert b.asked == len(changed)                                      # 只問原文不同的段落


def test_duplicate_text_asked_once():
    ps = [{"location": "第一條", "text": S1_P4}, {"location": "第九條", "text": S1_P4}]
    llm = fake_llm(GOOD)
    rows = extract_rules("X", ps, call_llm=llm)
    assert llm.calls[0].split("【段落】")[1].count("位置：") == 1
    assert rows[0]["rules"] == rows[1]["rules"] and rows[1]["location"] == "第九條"


def test_store_known_rules_and_scope(P, tmp_path):
    import sqlite3
    db = str(tmp_path / "old.sqlite")
    old = sqlite3.connect(db)                                           # 舊版資料庫沒有 scope 欄位
    old.execute("CREATE TABLE rules (doc_id TEXT, location TEXT, topics TEXT, rules TEXT, warnings TEXT, "
                "extracted_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (doc_id, location))")
    old.commit(); old.close()
    conn = store.connect(db)
    store.save(conn, P["S1"])
    p4 = next(p for p in P["S1"]["passages"] if p["location"] == "第四點")
    rows = extract_rules("S1", [p4], call_llm=fake_llm(GOOD))
    rows[0]["scope"] = "範圍"
    store.save_rules(conn, rows)
    assert store.load_rules(conn, "S1")["第四點"]["scope"] == "範圍"
    k = store.known_rules(conn)
    assert k[norm(p4["text"])]["rules"] == rows[0]["rules"]
    bad = extract_rules("S1", [p4], call_llm=fake_llm("壞掉", "還是壞掉"))   # 有警告的結果不給別人沿用
    store.save_rules(conn, bad)
    assert norm(p4["text"]) not in store.known_rules(conn)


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
    assert r["supported"] is True and r["unsupported_quotes"] == [] and r["header_quotes"] == []
    assert [x["found_in"] for x in r["details"]] == ["S1:第四點", "R2:第五條"]
    assert [x["source"] for x in r["details"]] == ["passage", "passage"]
    assert all(list(x) == ["quote", "found_in", "source"] for x in r["details"])
    # 改寫過的句子 → 不通過
    r = evidence_check(["公假超過三天者", "公假超過3日者"], ["S1:第四點"], load)
    assert r["supported"] is False and r["unsupported_quotes"] == ["公假超過三天者"]
    assert [x["source"] for x in r["details"]] == [None, "passage"]
    # 沒有引用不算通過；narrow 加的款號「（二）」會找整段
    assert evidence_check([], ["S1:第四點"], load)["supported"] is False
    assert evidence_check(["公假超過3日者"], ["S1:第四點（二）"], load)["supported"]


def test_evidence_check_header_source(P):
    # 引用文件標題／主旨：在「文件開頭」找得到，標 source="header"，不擋掉、也不直接判通過
    load = lambda d: P[d]
    title = P["S1"]["document"]["title"]
    r = evidence_check([title], ["S1:第四點"], load)
    assert r["details"] == [{"quote": title, "found_in": "S1:文件開頭", "source": "header"}]
    assert r["supported"] is None and r["unsupported_quotes"] == [] and r["header_quotes"] == [title]
    # 跟段落原文一起引用：段落那句找得到 → supported=true，標題那句仍標 header
    r = evidence_check(["公假超過3日者", title], ["S1:第四點", "R2:第五條"], load)
    assert r["supported"] is True and r["header_quotes"] == [title]
    assert [x["source"] for x in r["details"]] == ["passage", "header"]
    # 有句子找不到 → false（文件開頭的句子不會讓它變成通過）
    r = evidence_check(["沒有這句話", title], ["S1:第四點"], load)
    assert r["supported"] is False and r["unsupported_quotes"] == ["沒有這句話"]
    # 只在沒被引用的文件開頭裡：R2 的標題不能拿來支持只引用 S1 段落的 finding
    r2_title = P["R2"]["document"]["title"]
    assert r2_title not in P["S1"]["passages"][0]["text"]
    r = evidence_check([r2_title], ["S1:第四點"], load)
    assert r["supported"] is False and r["details"][0]["source"] is None
    # 也可以直接引用 "S1:文件開頭"
    r = evidence_check([title], ["S1:文件開頭"], load)
    assert r["details"][0]["source"] == "header" and r["supported"] is None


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


# ---------------- Passage Retrieval：沒有主題的段落沿用標題的主題 ----------------
def test_checkpoint_group3_S2_S3(P):
    # 「申請期間:…於學期考試開始一個月前截止」沒有主題詞，沿用主旨的「停修」才配得到
    r = retrieve(P["S2"], P["S3"])
    assert ("S2", "第一點", "S3", "第一點") in pair_set(r)
    assert any("沿用標題的主題「停修」" in n for n in r["notes"])


def test_title_topic_inheritance_rule():
    def doc(doc_id, title, passages):
        return {"document": {"doc_id": doc_id, "title": title, "level": "系所", "date": None, "term": None},
                "passages": [{"location": loc, "text": t, "page": 1} for loc, t in passages]}
    a = doc("A", "公告本學期住宿申請相關規定", [("第一點", "時間:即日起至月底止。"),
                                             ("第二點", "如有疑問請洽生輔組,分機1234。"),        # 聯絡資訊：不沿用
                                             ("第三點", "(刪除)")])                             # 刪除的條文：不沿用
    b = doc("B", "學生宿舍規則", [("第一條", "住宿申請應於開學前完成。")])
    got = pair_set(retrieve(a, b))
    assert ("A", "第一點", "B", "第一條") in got
    assert not any(x[1] in ("第二點", "第三點") for x in got)
    # 標題沒有主題 → 不沿用，沒有主題的段落照樣配不到
    a2 = doc("A", "公告", a["passages"] and [(p["location"], p["text"]) for p in a["passages"]])
    assert not pair_set(retrieve(a2, b))
    # 段落本身有主題就不沿用標題的
    a3 = doc("A", "公告本學期住宿申請相關規定", [("第一點", "學生請病假應檢附證明。")])
    assert not pair_set(retrieve(a3, b))


# ---------------- 例外條款 context（第 4 組 Context loss） ----------------
from kg_tools.context_links import context_map, find_links   # noqa: E402


def _doc(doc_id, passages, title="t", level="處室"):
    return {"document": {"doc_id": doc_id, "title": title, "level": level, "date": None, "term": None},
            "passages": [{"location": loc, "text": t, "page": 1} for loc, t in passages]}


def test_checkpoint_group4_context(P):
    # S4 第九章 ↔ S5 第二點的配對，S4 那邊要帶上第九章第三點（特別規定、優先適用）和第二章第二點（一般原則）
    r = retrieve(P["S4"], P["S5"])
    hits = [x for x in r["pairs"] if x["a"]["location"].startswith("第九章") and x["b"]["location"] == "第二點"]
    # 例外條款（第九章第三點）本身也參與配對；S5 第二點每段最多 3 組，第九章第一點的原文在 context 裡
    assert {"第九章第三點", "第九章第二點"} <= {x["a"]["location"] for x in hits}
    for x in hits:
        ctx = {c["location"] for c in x["a"]["context"]}
        if x["a"]["location"] == "第九章第三點":                         # 例外條款本身：帶上本章各點＋它引用的第二章第二點
            assert ctx == {"第九章第一點", "第九章第二點", "第二章第二點"}
        else:                                                            # 本章其他點：帶上例外條款＋第二章第二點
            assert ctx == {"第九章第三點", "第二章第二點"}
        assert all(list(c) == ["location", "text"] for c in x["a"]["context"])   # 珮君 verification_agent 支援的格式
        assert x["b"]["context"] == []                                   # S5 沒有例外條款
    assert any("第九章第三點 是例外條款，沿用相關段落的主題" in n for n in r["notes"])
    # 一般原則那段（第二章第二點）的配對，也帶上第九章的例外
    gen = [x for x in r["pairs"] if x["a"]["location"] == "第二章第二點"]
    assert gen and all({"第九章第一點", "第九章第二點", "第九章第三點"} <= {c["location"] for c in x["a"]["context"]} for x in gen)
    assert any("第九章第三點 是例外條款" in n for n in r["notes"])


def test_every_pair_has_context_field(P):
    for a, b in [("S1", "R2"), ("R3", "R5"), ("S6", "R7")]:
        for x in retrieve(P[a], P[b])["pairs"]:
            assert x["a"]["context"] == [] and x["b"]["context"] == []      # 這幾份沒有同文件的例外條款


def test_exception_links_in_corpus(P):
    # 一般規則套在整個文件庫：引用別份規定（學則第十一條、請假規則第五條、獎懲辦法第三章）、
    # 同一條裡的項款（前項、第一項）、段內但書（不在此限）都不算
    found = {c: find_links(d) for c, d in P.items() if find_links(d)}
    assert sorted(found) == ["R10", "R17", "R27", "S4"]
    assert found["S4"] == [{"clause": "第九章第三點", "same_chapter": ["第九章第一點", "第九章第二點"],
                            "targets": ["第二章第二點"]}]
    # 「不受第X條之限制」「前條…於本條準用之」：同一份文件裡的例外條款
    by_clause = {(c, x["clause"]): x["targets"] for c, xs in found.items() for x in xs}
    assert by_clause[("R17", "第十二條")] == ["第三條", "第四條"]
    assert by_clause[("R27", "第十五條")] == ["第三條"]
    assert {"第九條", "第十一條", "第二十二條"} <= set(by_clause[("R10", "第七十四條")])
    assert ("R10", "第三十七條") in by_clause
    # 已知誤判（P2，還沒修）：R10 第九條「除…外」只是一般的引用句，不是例外條款
    assert ("R10", "第九條") in by_clause


def test_exception_links_general_rule():
    d = _doc("X", [("第一條", "學生請假應檢附證明。"),
                   ("第二條", "學生考試請假依學則第十條辦理,不適用請假規則第三條。"),  # 別份規定 → 不連
                   ("第三條", "交換學生之請假,不適用第一條規定。"),                  # 同文件第一條 → 連
                   ("第四條", "前條學生返國後,依本辦法第一條辦理,但另有規定者從其規定。"),  # 前條、本辦法第一條
                   ("第五條", "但經核可者,不在此限。")])                             # 段內但書 → 不連
    links = {l["clause"]: l["targets"] for l in find_links(d)}
    assert links == {"第三條": ["第一條"], "第四條": ["第三條", "第一條"]}
    ctx = context_map(d)
    assert [c["location"] for c in ctx["第一條"]] == ["第三條", "第四條"]
    assert ctx["第三條"][0] == {"location": "第一條", "text": "學生請假應檢附證明。"}
    assert [c["location"] for c in ctx["第三條"]] == ["第一條", "第四條"]   # 第四條的「前條」指到第三條
    assert "第二條" not in ctx and "第五條" not in ctx


def test_exception_in_chaptered_doc():
    # 分章的文件：單寫「第二點」指同一章的第二點；「本章」＝同一章的其他段落
    d = _doc("Y", [("第一章第一點", "一般規定。"), ("第一章第二點", "應附證明。"),
                   ("第二章第一點", "甲假免附證明。"), ("第二章第二點", "乙假免附證明。"),
                   ("第二章第三點", "本章為第一章第二點之特別規定,應優先適用。"),
                   ("第三章第一點", "第二點之規定,於丙假不適用。"), ("第三章第二點", "丙假。")])
    links = {l["clause"]: (l["same_chapter"], l["targets"]) for l in find_links(d)}
    assert links["第二章第三點"] == (["第二章第一點", "第二章第二點"], ["第一章第二點"])
    assert links["第三章第一點"] == ([], ["第三章第二點"])


def test_rule_extraction_priority_is_a_rule():
    text = "本章規定為第二章第二點之特別規定,應優先適用。"
    as_scope = {"passages": [{"index": 1, "topics": [], "scope": text, "rules": []}]}
    as_rule = {"passages": [{"index": 1, "topics": [], "scope": None, "rules": [
        {"subject": "適用順序", "target": None, "situation": None, "value": "本章為第二章第二點之特別規定,應優先適用",
         "approver": None, "quote": "本章規定為第二章第二點之特別規定,應優先適用"}]}]}
    llm = fake_llm(as_scope, as_rule)                                    # 第一次放 scope → 重問 → 改成規定
    rows = extract_rules("S4", [{"location": "第九章第三點", "text": text}], call_llm=llm)
    assert len(llm.calls) == 2 and "適用順序" in llm.calls[1]
    assert rows[0]["rules"][0]["rule"]["subject"] == "適用順序" and rows[0]["warnings"] == []
    rows = extract_rules("S4", [{"location": "第九章第三點", "text": text}], call_llm=fake_llm(as_scope, as_scope))
    assert any("適用順序" in w for w in rows[0]["warnings"])
    assert "【適用順序、特別規定：是規定，不是 scope】" in llm.calls[0]


def test_exception_clause_takes_part_in_pairing():
    # 例外條款本身沒有主題詞，沿用它連到的段落的主題，自己也能跟另一份文件配對（一般規則）
    a = _doc("A", [("第一條", "學生請病假應檢附證明。"), ("第二條", "本校交換學生不適用第一條規定。")], title="甲規則")
    b = _doc("B", [("第三點", "病假須附醫院證明。")], title="乙公告")
    got = pair_set(retrieve(a, b))
    assert ("A", "第二條", "B", "第三點") in got and ("A", "第一條", "B", "第三點") in got
    pair = next(x for x in retrieve(a, b)["pairs"] if x["a"]["location"] == "第二條")
    assert pair["a"]["context"] == [{"location": "第一條", "text": "學生請病假應檢附證明。"}]


def test_rule_extraction_progress_goes_to_stderr(capsys):
    ps = [{"location": f"第{i}條", "text": f"學生請假第{i}條應檢附證明。"} for i in range(12)]
    extract_rules("X", ps, call_llm=lambda prompt: json.dumps({"passages": [
        {"index": i, "topics": [], "rules": []} for i in range(1, prompt.split("【段落】")[1].count("位置：") + 1)]}))
    out, err = capsys.readouterr()
    assert out == ""                                                     # stdout 是 MCP 的通訊管道，不能印
    lines = [l for l in err.splitlines() if l.startswith("[rule_extraction]")]
    assert len(lines) == 2 and "第 1/2 批（10 段" in lines[0] and "第 2/2 批（2 段" in lines[1]


# ---------------- Rule Extraction：珮君抽查發現的欄位問題（程式統一） ----------------
from kg_tools.rule_extraction import _fix_fields   # noqa: E402


def _fix(target, situation, value):
    r = _fix_fields({"subject": "x", "target": target, "situation": situation, "value": value, "approver": None})
    return r["target"], r["situation"], r["value"]


def test_threshold_moves_from_situation_to_value():
    assert _fix(None, "公假3日以內者", "經授課教師及系主任核准") == (None, None, "公假3日以內者，經授課教師及系主任核准")
    assert _fix("學生", "請假日數逾5日者", "應送學務長核定") == ("學生", None, "請假日數逾5日者，應送學務長核定")
    assert _fix("學生", "修習十二學分以上者", "x")[1] is None
    assert _fix("學生", "超過3日", "超過3日須院長核准") == ("學生", None, "超過3日須院長核准")   # value 已經有就不重複
    # 不是數字門檻的條件不動；日期也不算門檻
    assert _fix("學士班學生", "一年級", "每學期必修") == ("學士班學生", "一年級", "每學期必修")
    assert _fix("學生", "停修後", "不得少於九學分") == ("學生", "停修後", "不得少於九學分")
    assert _fix(None, "9月22日前未請假者", "列入紀錄")[1] == "9月22日前未請假者"


def test_condition_target_moves_to_situation():
    assert _fix("無故未出席者", None, "列入住宿紀錄") == (None, "無故未出席者", "列入住宿紀錄")
    assert _fix("因上課、公假或其他正當理由無法出席者", None, "請假") == (None, "因上課、公假或其他正當理由無法出席者", "請假")
    # 真的是人的不動
    assert _fix("全體住宿生", None, "均應出席")[0] == "全體住宿生"
    assert _fix("身心障礙者", None, "優先分配")[0] == "身心障礙者"


def test_except_phrase_situation_is_null():
    assert _fix("學生", "情況急迫者外", "應於請假日前申請")[1] is None
    assert _fix("學生", "除情況急迫者外", "應於請假日前申請")[1] is None
    assert _fix("學生", "參加校外比賽", "公假")[1] == "參加校外比賽"         # 「校外」不是例外說法


def test_proviso_must_be_extracted():
    text = "學士班學生一年級每學期必修全民國防教育軍事訓練課程,但經核可抵免者,不在此限。"
    main = {"subject": "國防教育必修", "target": "學士班學生", "situation": "一年級", "value": "每學期必修全民國防教育軍事訓練課程",
            "approver": None, "quote": "學士班學生一年級每學期必修全民國防教育軍事訓練課程"}
    proviso = {"subject": "國防教育抵免", "target": None, "situation": "經核可抵免者", "value": "不在此限", "approver": None,
               "quote": "但經核可抵免者,不在此限"}
    missing = {"passages": [{"index": 1, "topics": [], "rules": [main]}]}
    full = {"passages": [{"index": 1, "topics": [], "rules": [main, proviso]}]}
    llm = fake_llm(missing, full)                                        # 漏拆 → 重問 → 補上但書
    rows = extract_rules("R3", [{"location": "第六條", "text": text}], call_llm=llm)
    assert len(llm.calls) == 2 and "但書" in llm.calls[1] and rows[0]["warnings"] == []
    assert rows[0]["rules"][1]["rule"]["value"] == "不在此限"
    rows = extract_rules("R3", [{"location": "第六條", "text": text}], call_llm=fake_llm(missing, missing))
    assert any("但書" in w for w in rows[0]["warnings"])
    # 寫進 value 也算有拆到
    in_value = dict(main, value="每學期必修全民國防教育軍事訓練課程，但經核可抵免者不在此限")
    llm = fake_llm({"passages": [{"index": 1, "topics": [], "rules": [in_value]}]})
    assert extract_rules("R3", [{"location": "第六條", "text": text}], call_llm=llm)[0]["warnings"] == [] and len(llm.calls) == 1


def test_prompt_has_new_field_rules():
    llm = fake_llm(GOOD)
    extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=llm)
    for words in ["不要把條件當成人", "「逾5日者」「3日以內者」", "除情況急迫者外", "但書一定要拆"]:
        assert words in llm.calls[0], words


# ---------------- 文件開頭（kind="header"） ----------------
def test_header_passage(P):
    # 第一條／第一點之前的內容（發文單位、主旨、依據…）存成「文件開頭」，其他段落 kind="body"
    for code, r in P.items():
        ps = r["passages"]
        heads = [p for p in ps if p["kind"] == "header"]
        assert len(heads) == 1 and ps[0] is heads[0] and heads[0]["location"] == "文件開頭", code
        assert all(p["kind"] == "body" for p in ps[1:]), code
        assert norm(r["document"]["title"]) in norm(heads[0]["text"]), f"{code} 的標題要在文件開頭裡"
        assert "- 1 -" not in heads[0]["text"]
    # 沒有開頭內容就不建
    r = parse_document("一、第一點內容。\n二、第二點內容。\n".encode("utf-8"), filename="x.txt")
    assert [p["kind"] for p in r["passages"]] == ["body", "body"]


def test_header_not_paired_and_not_context(P):
    for a, b in [("S1", "R2"), ("R3", "R5"), ("S4", "S5"), ("S6", "R7")]:
        for mode in ("auto", "topic", "article"):
            r = retrieve(P[a], P[b], mode=mode)
            locs = [x[k]["location"] for x in r["pairs"] for k in ("a", "b") if x.get(k)]
            locs += [u["location"] for u in r["unmatched"]]
            locs += [c["location"] for x in r["pairs"] for k in ("a", "b") if x.get(k) for c in x[k].get("context", [])]
            assert "文件開頭" not in locs, (a, b, mode)
        assert "文件開頭" not in context_map(P[a])


def test_header_skipped_by_rule_extraction(P):
    seen = []

    def llm(prompt):
        seen.append(prompt.split("【段落】")[1])
        return json.dumps(GOOD, ensure_ascii=False)
    head = P["S1"]["passages"][0]
    p4 = next(p for p in P["S1"]["passages"] if p["location"] == "第四點")
    rows = extract_rules("S1", [head, p4], call_llm=llm)
    assert len(seen) == 1 and "文件開頭" not in seen[0] and seen[0].count("位置：") == 1
    assert rows[0]["location"] == "文件開頭" and rows[0]["rules"] == [] and rows[0]["warnings"] == []


def test_store_kind_roundtrip_and_old_db(P, tmp_path):
    import sqlite3
    db = str(tmp_path / "old.sqlite")
    old = sqlite3.connect(db)                                           # 舊版資料庫：passages 沒有 kind 欄位
    old.execute("CREATE TABLE passages (doc_id TEXT, seq INTEGER, location TEXT, text TEXT, page INTEGER, PRIMARY KEY (doc_id, seq))")
    old.execute("INSERT INTO passages VALUES ('OLD', 0, '第一條', '舊資料', 1)")
    old.commit(); old.close()
    conn = store.connect(db)
    store.save(conn, P["S1"])
    assert store.load(conn, "S1")["passages"] == P["S1"]["passages"]
    assert conn.execute("SELECT kind FROM passages WHERE doc_id='OLD'").fetchone()[0] is None   # 舊資料讀出來算 body


# ---------------- Rule Extraction：value 照原文、不能縮寫 ----------------
R2_P5 = "學生因公務請公假者,須檢附有關證明文件經單位簽證,填寫公假單。"


def _one(rule):
    return {"passages": [{"index": 1, "topics": [], "rules": [dict({"subject": "公假申請", "target": "學生", "situation": None,
                                                                       "approver": None, "quote": "須檢附有關證明文件經單位簽證"}, **rule)]}]}


def test_value_keywords_missing_retry_then_warn():
    short = _one({"value": "經單位簽證，填寫公假單"})                       # 縮寫掉「證明」
    full = _one({"value": "須檢附有關證明文件經單位簽證"})
    llm = fake_llm(short, full)
    rows = extract_rules("R2", [{"location": "第五條", "text": R2_P5}], call_llm=llm)
    assert len(llm.calls) == 2 and "「證明」" in llm.calls[1] and "不能省略" in llm.calls[1]
    assert rows[0]["warnings"] == [] and rows[0]["rules"][0]["rule"]["value"] == "須檢附有關證明文件經單位簽證"
    rows = extract_rules("R2", [{"location": "第五條", "text": R2_P5}], call_llm=fake_llm(short, short))
    assert any("少了原文的「證明」" in w and "人工確認" in w for w in rows[0]["warnings"])


def test_keywords_missing_rule():
    from kg_tools.rule_extraction import _keywords_missing
    r = lambda **k: dict({"target": None, "situation": None, "value": None, "approver": None}, **k)
    assert _keywords_missing("須檢附有關證明文件經單位簽證", r(value="經單位簽證")) == ["證明"]
    assert _keywords_missing("經核准考試請假者,應於3日內補辦", r(situation="經核准考試請假者", value="3日內補辦")) == []
    assert _keywords_missing("請假日數逾5日者,應送學務長核定", r(situation="請假日數逾5日者", approver="學務長")) == []   # 核定 → approver
    assert _keywords_missing("請假日數逾5日者,應送學務長核定", r(value="送學務長")) == ["核定", "5日"]
    assert _keywords_missing("修滿128學分始得畢業", r(value="修滿學分")) == ["128學分"]
    assert _keywords_missing("於9月22日前申請", r(value="9月22日前")) == []        # 日期裡的「22日」不是天數
    assert _keywords_missing("應於期限內繳交", r(value="繳交")) == ["期限"]


def test_prompt_value_verbatim():
    llm = fake_llm(GOOD)
    extract_rules("S1", [{"location": "第四點", "text": S1_P4}], call_llm=llm)
    assert "value 要照原文用詞，不要縮寫" in llm.calls[0] and "檢附有關證明文件" in llm.calls[0]


# ---------------- 網頁上傳：取號、壞檔、同一份文件上傳兩次 ----------------
def test_save_new_assigns_ids(P):
    conn = store.connect(":memory:")
    store.save(conn, P["S1"])
    a = json.loads(json.dumps(P["S1"])); a["document"]["doc_id"] = None
    b = json.loads(json.dumps(P["R2"])); b["document"]["doc_id"] = None
    assert store.save_new(conn, a) == "D1" and a["document"]["doc_id"] == "D1"
    assert store.save_new(conn, b) == "D2"
    assert store.load(conn, "D2")["document"]["title"] == P["R2"]["document"]["title"]
    assert store.load(conn, "S1")["document"]["doc_id"] == "S1"          # 有代號的文件不受影響


def test_save_new_two_processes_no_collision(tmp_path):
    # 兩個程式（兩個 MCP Server）同時各存 15 份沒有代號的文件：號碼不能重複、不能互相覆蓋
    import subprocess, textwrap
    db, go = str(tmp_path / "t.sqlite"), str(tmp_path / "go")
    code = textwrap.dedent(f"""
        import os, sys, time
        sys.path.insert(0, {ROOT!r})
        from kg_tools import store
        conn = store.connect({db!r})
        while not os.path.exists({go!r}):
            time.sleep(0.01)
        for i in range(15):
            doc = {{"doc_id": None, "file": sys.argv[1] + str(i), "title": "t", "issuer": None, "level": None, "date": None,
                    "term": None, "date_text": None, "injection_detected": False}}
            store.save_new(conn, {{"document": doc, "passages": [{{"location": "第一條", "text": sys.argv[1] + str(i),
                                                                  "page": 1, "kind": "body"}}]}})
    """)
    procs = [subprocess.Popen([sys.executable, "-c", code, n]) for n in ("甲", "乙")]
    open(go, "w").close()
    assert [p.wait(timeout=120) for p in procs] == [0, 0]
    conn = store.connect(db)
    rows = conn.execute("SELECT doc_id, file FROM documents").fetchall()
    assert len(rows) == 30 and sorted(int(d[1:]) for d, _ in rows) == list(range(1, 31))
    for d, f in rows:                                                   # 每個號碼的段落就是那份文件自己的
        assert store.load(conn, d)["passages"][0]["text"] == f


def test_broken_file_message(tmp_path):
    for name in ("壞掉.pdf", "壞掉.docx"):
        with pytest.raises(ValueError) as e:
            parse_document(b"not a real file", filename=name)
        assert str(e.value) == f"無法開啟「{name}」，可能不是 {name[-4:].upper().lstrip('.')} 檔或檔案已損壞"
    p = tmp_path / "sub" / "壞掉.pdf"
    p.parent.mkdir(); p.write_bytes(b"not a pdf")
    with pytest.raises(ValueError) as e:
        parse_document(str(p))
    assert "無法開啟「壞掉.pdf」" in str(e.value) and str(tmp_path) not in str(e.value)   # 不帶暫存路徑


def test_identical_documents_note(P):
    a = P["S1"]
    b = json.loads(json.dumps(a)); b["document"]["doc_id"] = "D9"
    for mode in ("auto", "topic", "article"):
        r = retrieve(a, b, mode=mode)
        assert list(r) == ["pairs", "unmatched", "notes"]
        assert any("段落內容完全相同（9 段，位置和原文都一樣），可能是同一份文件上傳了兩次" in n for n in r["notes"]), mode
    assert retrieve(a, b)["pairs"] == []                                  # 逐條對齊：完全相同的條文本來就不送判斷
    # 只差一段就不算相同；不同文件也不會有這句
    b["passages"][2]["text"] += "（修正）"
    assert not any("完全相同（" in n for n in retrieve(a, b)["notes"])
    assert not any("完全相同（" in n for n in retrieve(P["R3"], P["R5"])["notes"])
