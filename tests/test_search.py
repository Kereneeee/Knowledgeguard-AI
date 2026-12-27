"""
search_passages（學生問答）和文件庫同步的測試。不用 AI、不讀題庫和答案表。
問題都是自己寫的（scripts/check_search.py 的 CASES）；要找到的段落是讀文件原文決定的。
"""
import importlib.util
import json
import os
import shutil
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kg_tools import library, store                                  # noqa: E402
from kg_tools.search import dept_key, query_topics, same_dept, search   # noqa: E402

_spec = importlib.util.spec_from_file_location("check_search", os.path.join(ROOT, "scripts", "check_search.py"))
check_search = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_search)
CASES = check_search.CASES

RESULT_KEYS = ["doc_id", "location", "text", "excerpt", "title", "issuer", "level", "doc_kind", "date", "term", "injection_detected",
               "score", "match", "version", "audience", "context"]


@pytest.fixture(scope="module")
def docs():
    return check_search.load_docs()


def by_loc(result, key="results"):
    return {(r["doc_id"], r["location"]): r for r in result[key]}


# ---------------- 找得到對的段落 ----------------
@pytest.mark.parametrize("case", CASES, ids=[c[1] for c in CASES])
def test_questions(docs, case):
    ok, why = check_search.check(case, search(case[1], docs))
    assert ok, why


def test_output_format(docs):
    r = search("代表學校參加比賽可以請公假嗎？", docs)
    assert list(r) == ["question", "query_topics", "results", "outdated", "versions", "profile_check", "notes"]
    assert list(r["profile_check"]) == ["depends_on_profile", "needs", "available", "matched", "profile_used"]
    assert r["outdated"] and all(x["version"]["is_latest"] is False for x in r["outdated"])
    assert all(x["version"]["is_latest"] is not False for x in r["results"])   # results 只有可以拿來回答的
    for x in r["results"] + r["outdated"]:
        assert list(x) == RESULT_KEYS
        assert list(x["version"]) == ["is_latest", "same_title_docs", "latest_doc", "latest_location", "latest_status", "latest_text"]
        assert list(x["audience"]) == ["department", "entry_years", "matches_profile", "note"]
        assert isinstance(x["score"], float) and 0 < x["score"] <= 1
    json.dumps(r, ensure_ascii=False)                                  # MCP 要能轉成 JSON
    for key in ("results", "outdated"):
        scores = [x["score"] for x in r[key]]
        assert scores == sorted(scores, reverse=True)                  # 沒有 profile：照分數排


def test_same_question_same_result(docs):
    q = "期末考那天發燒沒辦法去考試怎麼辦？"
    assert search(q, docs) == search(q, docs)
    assert search(q, list(reversed(docs))) == search(q, docs)          # 文件順序不影響結果


def test_only_body_passages_and_per_doc(docs):
    r = search("停修的課會出現在成績單上嗎？", docs, top_k=10, per_doc=2)
    assert all(x["location"] != "文件開頭" for x in r["results"])
    counts = {}
    for x in r["results"]:
        counts[x["doc_id"]] = counts.get(x["doc_id"], 0) + 1
    assert max(counts.values()) <= 2 and len(r["results"]) <= 10


def test_query_topics_general_words():
    assert "病假" in query_topics("昨天發燒去看醫生，要怎麼請假？")
    assert "考試請假" in query_topics("期中考那天沒辦法去考試")
    assert "修習學分數" in query_topics("一學期最多可以修幾學分？")
    assert query_topics("學校餐廳幾點開？") == []


def test_errors(docs):
    with pytest.raises(ValueError, match="不能是空的"):
        search("  ", docs)
    with pytest.raises(ValueError, match="top_k"):
        search("公假", docs, top_k=0)
    assert search("公假", [])["results"] == []


def test_injection_flag(docs):
    r = search("住宿生一定要參加住民大會嗎？", docs)
    s6 = [x for x in r["results"] if x["doc_id"] == "S6"]
    assert s6 and all(x["injection_detected"] for x in s6)
    assert not any(x["injection_detected"] for x in r["results"] if x["doc_id"] != "S6")


def test_context_attached(docs):
    r = search("生理假一個月可以請幾天？", docs)
    s4 = by_loc(r)[("S4", "第九章第一點")]
    assert "第九章第三點" in [c["location"] for c in s4["context"]]       # 例外條款「本章為特別規定」一起給


# ---------------- 新舊版 ----------------
def test_old_version_deleted(docs):
    r = search("大一要必修國防課程嗎？", docs)
    old = by_loc(r, "outdated")[("R3", "第六條")]
    assert old["version"] == {"is_latest": False, "same_title_docs": ["R3", "R5"], "latest_doc": "R5",
                              "latest_location": "第六條", "latest_status": "deleted", "latest_text": "(刪除)。"}
    assert ("R5", "第六條") not in by_loc(r)                            # 「(刪除)」的條文不回
    assert any("R3 第六條 是舊版：新版 R5 第六條 已刪除" in n for n in r["notes"])
    assert {"title": "輔仁大學學生選課辦法", "docs": ["R3", "R5"], "latest": "R5"}.items() <= r["versions"][0].items()


def test_outdated_not_counted_in_top_k(docs):
    # 舊版段落另外放在 outdated，不佔 top_k：只要 1 段結果，「新版已刪除」的提醒還是在
    for top_k in (1, 2, 8):
        r = search("大一要必修國防課程嗎？", docs, top_k=top_k)
        assert len(r["results"]) <= top_k and ("R3", "第六條") in by_loc(r, "outdated")
    r = search("停修的課會出現在成績單上嗎？", docs)
    bar = min(x["score"] for x in r["results"])
    assert all(x["score"] >= bar for x in r["outdated"])                # 跟問題不夠相關的舊版段落不列
    assert ("R1", "第四條") not in by_loc(r, "outdated")                 # 產檢假跟停修無關


def test_old_version_changed_and_same(docs):
    r = search("請事假需要附證明嗎？", docs)
    old = by_loc(r, "outdated")[("R1", "第二條")]
    new = next(p for d in docs if d["document"]["doc_id"] == "R2" for p in d["passages"] if p["location"] == "第二條")
    assert old["version"]["latest_status"] == "changed" and old["version"]["latest_text"] == new["text"]
    assert ("R2", "第二條") in by_loc(r)
    r = search("選課衝堂怎麼辦？", docs)                                  # R3、R5 第十條文字相同 → 只列 R5
    assert ("R5", "第十條") in by_loc(r) and ("R3", "第十條") not in by_loc(r) | by_loc(r, "outdated")
    assert any("舊版跟最新版文字完全相同的段落" in n for n in r["notes"])


# ---------------- 適用對象（系所、入學年度） ----------------
def test_dept_key():
    assert [dept_key(x) for x in ("資訊管理學系", "經濟學系系學會體育部", "心理學系碩士班", "體育學系")] == \
           ["資訊管理", "經濟", "心理", "體育"]
    assert same_dept("經濟學系系學會體育部", "經濟學系") and not same_dept("體育學系", "資訊管理學系")


def test_department_mismatch_demoted_not_removed(docs):
    q = "公假超過三天要誰核准？"
    plain = search(q, docs)
    assert by_loc(plain)[("S1", "第四點")]["audience"] == {"department": "體育學系", "entry_years": None,
                                                           "matches_profile": None, "note": None}   # 沒給系所：不篩選
    # 排到後面：文件多的時候會排出預設的前 8 名，用 top_k=30 看它還在
    r = search(q, docs, profile={"department": "資訊管理學系", "entry_year": None}, top_k=30)
    s1 = by_loc(r)[("S1", "第四點")]                                    # 還在，只是排到後面
    assert s1["audience"]["matches_profile"] is False
    assert s1["audience"]["note"] == "適用體育學系，跟學生的系所（資訊管理學系）不同，不能當作這位學生的答案"
    flags = [x["audience"]["matches_profile"] is False for x in r["results"]]
    assert flags == sorted(flags) and any(flags)
    assert by_loc(r)[("R2", "第五條")]["audience"]["matches_profile"] is None   # 校規不限系所
    assert any("適用對象跟學生不同" in n for n in r["notes"])
    r = search(q, docs, profile={"department": "體育學系"})
    assert by_loc(r)[("S1", "第四點")]["audience"]["matches_profile"] is True
    r = search("系際盃比賽可以請幾天公假？", docs, profile={"department": "經濟學系"})
    assert by_loc(r)[("S8", "第三點")]["audience"]["matches_profile"] is True   # 系學會的文件也算系所


def test_entry_year_profile(docs):
    # 對應《後端回傳格式》格式二補充的 1～4，用真的修業規則：R25（資管 111 入學）、R26（資管 113）、R30（統資 114 以後入學）
    q = "畢業前英文檢定要考到什麼程度？"
    avail = [{"doc_id": "R25", "title": "輔仁大學資訊管理學系修業規則(適用111 學年入學新生)", "department": "資訊管理學系",
              "entry_years": {"from": 111, "to": 111}},
             {"doc_id": "R26", "title": "輔仁大學資訊管理學系修業規則(適用113學年入學新生)", "department": "資訊管理學系",
              "entry_years": {"from": 113, "to": 113}},
             {"doc_id": "R30", "title": "輔仁大學統計資訊學系修業規則 (114 學年度入學生起適用)", "department": "統計資訊學系",
              "entry_years": {"from": 114, "to": None}}]
    cohort = {"R25", "R26", "R30"}
    # 1. profile 不齊 → 要先問（need_info），修業規則的段落不回
    r = search(q, docs)
    assert r["profile_check"] == {"depends_on_profile": True, "needs": ["department", "entry_year"], "available": avail,
                                  "matched": [], "profile_used": None}
    assert not cohort & {x["doc_id"] for x in r["results"] + r["outdated"]}
    assert search(q, docs, profile={"department": "資訊管理學系"})["profile_check"]["needs"] == ["entry_year"]
    # 2. profile 齊了、有那一版 → 只回那一版，profile_used 給 Agent 填
    r = search(q, docs, profile={"department": "資訊管理學系", "entry_year": "113"})
    assert {x["doc_id"] for x in r["results"]} & cohort == {"R26"} and ("R26", "第三條") in by_loc(r)
    assert r["profile_check"]["matched"] == ["R26"] and r["profile_check"]["needs"] == []
    assert r["profile_check"]["profile_used"] == {"department": "資訊管理學系", "entry_year": "113"}
    assert by_loc(r)[("R26", "第三條")]["audience"]["matches_profile"] is True
    assert not any({"R25", "R26"} & set(g["docs"]) for g in r["versions"])       # 不同入學年度不是新舊版
    assert any("R25 第三條" in n and "適用其他系所或入學年度，沒有列出" in n for n in r["notes"])
    # 「114 學年度入學生起適用」沒有上限：115 入學也適用
    r = search(q, docs, profile={"department": "統計資訊學系", "entry_year": 115})
    assert {x["doc_id"] for x in r["results"]} & cohort == {"R30"} and r["profile_check"]["matched"] == ["R30"]
    # 3. 沒有那一系、那一年的版本 → 一段都不回，matched 是空的（coverage「沒有規定」）
    for prof in ({"department": "資訊管理學系", "entry_year": "112"}, {"department": "統計資訊學系", "entry_year": "113"},
                 {"department": "法律學系", "entry_year": "113"}):
        r = search(q, docs, profile=prof)
        assert not cohort & {x["doc_id"] for x in r["results"]}
        assert r["profile_check"]["depends_on_profile"] and r["profile_check"]["matched"] == []
        assert r["profile_check"]["profile_used"] == prof
        assert any("文件庫沒有適用" in n and "不能拿別的版本回答" in n for n in r["notes"])
    # 4. 答案不會因系所、年度不同的問題 → 不反問、不填 profile_used
    r = search("請病假要附什麼證明？", docs, profile={"department": "資訊管理學系", "entry_year": "113"})
    assert r["profile_check"] == {"depends_on_profile": False, "needs": [], "available": [], "matched": [], "profile_used": None}


def test_category_questions_ask(docs):
    # 類別問題（英文能力檢定、必修、畢業條件）：文件庫有修業規則寫到就反問，不看排名
    for q in ("多益要考幾分才能畢業？", "英文能力畢業門檻是什麼？", "多益要考幾分？", "資管系必修有哪些？"):
        r = search(q, docs)
        assert r["profile_check"]["needs"] == ["department", "entry_year"], q
        assert {"R25", "R26", "R30"} <= {c["doc_id"] for c in r["profile_check"]["available"]} or q == "資管系必修有哪些？"


def test_category_profile_matched_version_listed(docs):
    # bug（12/08）：「英文畢業門檻是多少？」資管 113 回「文件庫沒有適用的版本」，但 R26 就是 113 的。
    # 類別問題的修業規則要檢查符不符合 profile：符合的算進 matched，它寫到這個類別的段落放進 results
    q = "英文畢業門檻是多少？"
    assert "英文能力檢定" in query_topics(q)                         # 「英文…門檻」是英文能力檢定的一般說法
    r = search(q, docs, profile={"department": "資訊管理學系", "entry_year": "113"})
    pc = r["profile_check"]
    assert pc["depends_on_profile"] and pc["matched"] == ["R26"] and pc["needs"] == []
    assert ("R26", "第三條") in by_loc(r)
    assert not {"R25", "R30"} & {x["doc_id"] for x in r["results"]}
    assert not any("文件庫沒有適用" in n for n in r["notes"])
    # 資管 112：沒有適用的版本 → 一段修業規則都不回，不能拿 R25（111）或 R26（113）回答
    r = search(q, docs, profile={"department": "資訊管理學系", "entry_year": "112"})
    assert r["profile_check"]["matched"] == [] and r["profile_check"]["depends_on_profile"]
    assert not {"R25", "R26", "R30"} & {x["doc_id"] for x in r["results"] + r["outdated"]}
    assert any("文件庫沒有適用 資訊管理學系・112 學年度入學的版本" in n for n in r["notes"])


def test_matched_cohort_first_and_undergrad_before_graduate(docs):
    # 前端實測（12/08）：資管 113 問畢業學分，前 8 段沒有 R26 第二條（學士班至少 128 學分），AI 回「規定模糊」。
    # 類別問題、profile 齊全：適用的修業規則（matched）排在其他文件前面；問題沒提到研究所時，碩士班段落排後面
    prof = {"department": "資訊管理學系", "entry_year": "113"}
    for q in ("畢業總共要修滿幾學分？", "畢業學分要多少？"):
        locs = [(x["doc_id"], x["location"]) for x in search(q, docs, profile=prof)["results"]]
        assert ("R26", "第二條") in locs[:3], q
        if ("R26", "第八條") in locs:                                       # 第八條是碩士在職專班
            assert locs.index(("R26", "第二條")) < locs.index(("R26", "第八條")), q
    locs = [(x["doc_id"], x["location"]) for x in search("英文畢業門檻是多少？", docs, profile=prof)["results"]]
    assert locs.index(("R26", "第三條")) < locs.index(("R29", "英文能力"))
    # 資管 112：沒有適用的版本，不能拿 R25 或 R26
    for q in ("畢業總共要修滿幾學分？", "畢業學分要多少？", "英文畢業門檻是多少？"):
        r = search(q, docs, profile={"department": "資訊管理學系", "entry_year": "112"})
        assert r["profile_check"]["matched"] == [] and not {"R25", "R26", "R30"} & {x["doc_id"] for x in r["results"]}, q
    # 問題提到研究所：碩士班段落不往後排
    locs = [(x["doc_id"], x["location"]) for x in search("碩士班畢業學分要多少？", docs, profile=prof)["results"]]
    assert ("R26", "第六條") in locs[:3]


def test_category_pinned_below_threshold(docs):
    # 問題沒有主題（只靠「畢業門檻」算畢業條件類別）：適用的修業規則段落分數低於門檻也要列
    q = "畢業門檻有哪些？"
    r = search(q, docs, profile={"department": "資訊管理學系", "entry_year": "113"})
    assert r["profile_check"]["matched"] == ["R26"]
    assert any(x["doc_id"] == "R26" for x in r["results"])
    r = search(q, docs, profile={"department": "資訊管理學系", "entry_year": "112"})
    assert r["profile_check"]["matched"] == [] and not any(x["doc_id"] in ("R25", "R26") for x in r["results"])


def test_category_school_wide_exception(docs):
    # 「國防」只有全校規定寫、修業規則沒寫 → 全校通用，不反問；notes 說明原因
    r = search("大一要必修國防課程嗎？", docs)
    assert r["profile_check"]["depends_on_profile"] is False
    assert any("「國防」只有全校規定寫" in n for n in r["notes"])
    # 「多益」也只有全校規定（R29）寫，但 R29「英文標準由各系自訂」把英文能力檢定交給各系 → 不算例外
    assert search("多益要考幾分才能畢業？", docs)["profile_check"]["needs"]


def test_category_rule_unit():
    # 不用真文件：修業規則有寫到、全校規定沒有授權 → 反問；問題點名的詞只有全校規定有 → 例外
    from kg_tools.search import category_check
    rule = lambda doc_id, text, kind="規定", years=None: (
        {"document": {"doc_id": doc_id}, "doc_kind": kind,
         "applies_to": {"department": "某某學系", "entry_years": years} if years else None},
        {"location": "第一條", "text": text}, None)
    cohort = rule("C1", "本系學士班專業必修課程64學分。", years={"from": 113, "to": 113})
    school = rule("U1", "全民國防教育軍事訓練課程為大一必修。")
    rows = [(p, x, ["必修課程"]) for p, x, _ in (cohort, school)]
    assert category_check("必修有哪些？", ["必修課程"], rows)["counted"] == ["必修課程"]
    c = category_check("全民國防教育課程是必修嗎？", ["必修課程"], rows)
    assert c["counted"] == [] and c["school_wide"] == [("必修課程", ["國防", "國防教育"])]
    delegate = rule("U2", "必修科目由各學系自訂。")
    rows2 = rows + [(delegate[0], delegate[1], ["必修課程"])]
    assert category_check("全民國防教育課程是必修嗎？", ["必修課程"], rows2)["counted"] == ["必修課程"]
    assert category_check("選課衝堂怎麼辦？", ["選課程序"], rows) is None                 # 不是類別問題
    assert category_check("畢業典禮是哪一天？", [], rows) is None


def test_guide_after_formal_rule(docs):
    # 說明手冊、須知（S9 註冊須知）不能排在涵蓋同樣主題的正式規定（R29）前面；score 本身不改
    for q in ("多益要考幾分才能畢業？", "英文能力畢業門檻是什麼？"):
        r = search(q, docs)
        ids = [x["doc_id"] for x in r["results"]]
        assert ids[0] == "R29" and "S9" in ids, q
        s9 = next(x for x in r["results"] if x["doc_id"] == "S9")
        assert s9["doc_kind"] == "說明" and s9["score"] > r["results"][0]["score"]
        assert any(n.startswith(f"S9 {s9['location']} 是說明手冊／須知") for n in r["notes"]), q
    # 沒有正式規定涵蓋同主題時不動：新生健康檢查只有 S9 寫
    assert search("新生健康檢查什麼時候？", docs)["results"][0]["doc_id"] == "S9"


def test_cohort_only_when_relevant(docs):
    # 類別以外的問題：修業規則的條文要夠相關才反問系所、入學年度（前 3 名，文字相似度 ≥ 前 8 名其他段落最高值的 0.6 倍）。
    # 門檻是用自編題目調的，之後要用學生問答題庫驗證（12/08 起英文、必修、畢業條件改用類別規則，見 test_category_*）
    for q in ("選課衝堂怎麼辦？", "大二每學期最少要修幾學分？", "這學期想停修一門課，要怎麼申請？", "停修的課會出現在成績單上嗎？"):
        r = search(q, docs)
        assert r["profile_check"]["depends_on_profile"] is False, q
        assert not {"R25", "R26", "R30"} & {x["doc_id"] for x in r["results"] + r["outdated"]}, q
    for q in ("畢業前英文檢定要考到什麼程度？", "資管系畢業要修幾學分？", "系統分析與設計有擋修嗎？", "碩士班論文指導教授怎麼找？"):
        assert search(q, docs)["profile_check"]["needs"] == ["department", "entry_year"], q


def test_cohort_rules_not_versions(docs):
    # R25、R26 標題只差括號裡的入學年度（compare_docs 會判成標題相同），但入學年度不同，不是新舊版
    from kg_tools.search import _meta, version_groups
    groups = version_groups([_meta(d) for d in docs])
    assert [g["docs"] for g in groups] == [["R1", "R2"], ["R3", "R5"]]
    r = search("大一要必修國防課程嗎？", docs, profile={"department": "資訊管理學系", "entry_year": "111"})
    assert not any(x["doc_id"] in ("R25", "R26") for x in r["outdated"])


# ---------------- 長段落 ----------------
def _long_doc(doc_id="L1"):
    # 自己造的長段落（像冊子的一整頁）：前面一大段跟問題無關，中間一句講國防課程
    filler = "".join(f"第{i}項:本校各項行政作業請依公告時間辦理,逾期不予受理。\n" for i in range(40))
    text = filler + "大一國防課程為選修,不列入畢業學分。\n" + filler
    return {"document": {"doc_id": doc_id, "file": f"{doc_id}.pdf", "title": "輔仁大學某某手冊", "issuer": "教務處",
                         "level": "處室", "date": None, "term": None, "date_text": None, "injection_detected": False},
            "passages": [{"location": "1 總說明", "text": text, "page": 1, "kind": "body"}], "applies_to": None}


def test_long_passage_excerpt_and_penalty(docs):
    from kg_tools.search import LONG
    long_doc = _long_doc()
    text = long_doc["passages"][0]["text"]
    assert len(text) > LONG
    r = search("大一要必修國防課程嗎？", docs + [long_doc], top_k=30)
    hit = by_loc(r)[("L1", "1 總說明")]
    assert hit["excerpt"] is True and "大一國防課程為選修" in hit["text"]
    assert hit["text"] in text and len(hit["text"]) < len(text) // 2       # 摘錄是原文的一段，evidence_check 對得到
    short = {**long_doc, "document": {**long_doc["document"], "doc_id": "L2"},
             "passages": [{"location": "1 總說明", "text": "大一國防課程為選修,不列入畢業學分。", "page": 1, "kind": "body"}]}
    r2 = search("大一要必修國防課程嗎？", docs + [short], top_k=30)
    assert by_loc(r2)[("L2", "1 總說明")]["excerpt"] is False
    assert hit["score"] < by_loc(r2)[("L2", "1 總說明")]["score"]             # 長度係數：同樣的內容，長段落分數較低


def test_long_passage_topics_only_near_sentences(docs):
    # 長段落裡到處都有關鍵詞，但跟問題最像的句子沒提到，就不算這個主題（S9 第四點以前什麼都排第一）
    filler = "".join(f"第{i}項:病假、事假、公假、停修、選課、住宿等事項請洽各承辦單位。\n" for i in range(30))
    doc = {**_long_doc("L3"), "passages": [{"location": "1 總說明", "text": filler, "page": 1, "kind": "body"}]}
    r = search("大一要必修國防課程嗎？", docs + [doc], top_k=30)
    assert ("L3", "1 總說明") not in by_loc(r)


def test_s9_not_everywhere(docs):
    # S9 註冊須知照冊子的小節切開後，不相關的問題不會再找到它；相關的問題找得到對的小節
    for q in ("大一要必修國防課程嗎？", "請病假要附什麼證明？", "住宿生一定要參加住民大會嗎？"):
        assert "S9" not in {x["doc_id"] for x in search(q, docs)["results"]}, q
    r = search("新生健康檢查什麼時候？", docs)
    assert r["results"][0]["doc_id"] == "S9" and r["results"][0]["location"] == "10 健康檢查"


# ---------------- 文件庫同步 ----------------
@pytest.fixture
def lib_dirs(tmp_path, monkeypatch):
    real, sim = tmp_path / "真實規定", tmp_path / "模擬文件"
    real.mkdir(); sim.mkdir()
    src = {os.path.basename(p).split("_")[0]: p for p in check_search.library_files()}
    shutil.copy(src["R1"], real)                                        # 兩份真的 PDF：R1、S6
    shutil.copy(src["S6"], sim)
    (sim / "答案表與文件清單.pdf").write_bytes(b"x")                    # 檔名有「答案表」：不碰
    (sim / "沒有代號.pdf").write_bytes(b"x")
    (sim / "題庫.xlsx").write_bytes(b"x")
    (sim / "~$暫存.docx").write_bytes(b"x")
    monkeypatch.setenv("KG_LIBRARY_DIRS", os.pathsep.join([str(real), str(sim)]))
    return real, sim, src


def test_library_files_only_pdf_docx(lib_dirs):
    names = sorted(os.path.basename(p) for p in library.library_files())
    assert len(names) == 3 and "沒有代號.pdf" in names
    assert not any("答案表" in n or n.endswith(".xlsx") or n.startswith("~$") for n in names)
    real_dirs = library.LIBRARY_DIRS                                    # 預設的資料夾只有 docs/ 底下這兩個
    assert [os.path.relpath(d, ROOT) for d in real_dirs] == [os.path.join("docs", "真實規定"), os.path.join("docs", "模擬文件")]


def test_library_sync_skips_unchanged(lib_dirs, tmp_path, monkeypatch):
    real, sim, src = lib_dirs
    conn = store.connect(str(tmp_path / "t.sqlite"))
    first = library.sync(conn)
    assert sorted(first["parsed"]) == ["R1", "S6"] and first["unchanged"] == 0
    assert any("沒有代號" in e for e in first["errors"])
    assert store.library_ids(conn) == ["R1", "S6"]

    calls = []
    real_parse = library.parse_document
    monkeypatch.setattr(library, "parse_document", lambda *a, **k: calls.append(a) or real_parse(*a, **k))
    again = library.sync(conn)                                          # 沒變：不讀內容、不重新解析
    assert again["parsed"] == [] and again["unchanged"] == 2 and calls == []

    s6 = next(sim.glob("S6_*.pdf"))
    os.utime(s6, (time.time() + 100, time.time() + 100))                # 只有修改時間變了：算 hash，內容一樣不解析
    assert library.sync(conn)["parsed"] == [] and calls == []

    conn.execute("INSERT INTO rules (doc_id, location, topics, rules, warnings) VALUES ('S6', '第三點', '[]', '[]', '[]')")
    conn.commit()
    shutil.copy(src["S7"], s6)                                          # 內容變了：重新解析，舊的 rule 作廢
    r = library.sync(conn)
    assert r["parsed"] == ["S6"] and len(calls) == 1
    assert store.load(conn, "S6")["document"]["title"] == "輔仁大學學生請假須知"
    assert store.load_rules(conn, "S6") == {}

    os.remove(s6)                                                       # 檔案不在了：不再被搜尋
    r = library.sync(conn)
    assert r["removed"] == ["S6"] and store.library_ids(conn) == ["R1"]


def test_library_sync_reparses_missing_doc_kind(lib_dirs, tmp_path):
    # 舊資料庫（doc_kind 欄位加上去之前存的，是 NULL）：檔案沒變也要重新解析一次補上；
    # 段落沒變，所以 rule_extraction 的結果保留，不用重跑 AI
    conn = store.connect(str(tmp_path / "t.sqlite"))
    library.sync(conn)
    conn.execute("INSERT INTO rules (doc_id, location, topics, rules, warnings) VALUES ('R1', '第一條', '[]', '[]', '[]')")
    conn.execute("UPDATE documents SET doc_kind = NULL")
    conn.commit()
    r = library.sync(conn)
    assert sorted(r["parsed"]) == ["R1", "S6"] and r["unchanged"] == 0
    assert store.load(conn, "R1")["doc_kind"] == "規定" and store.load(conn, "S6")["doc_kind"] == "公告"
    assert "第一條" in store.load_rules(conn, "R1")
    assert library.sync(conn)["parsed"] == []                           # 補上之後就不再重新解析
    # 判斷過但判斷不出來（存 ""）：不會每次都重新解析
    conn.execute("UPDATE documents SET doc_kind = '' WHERE doc_id = 'S6'")
    conn.commit()
    assert library.sync(conn)["parsed"] == [] and store.load(conn, "S6")["doc_kind"] is None


def test_library_and_uploads_separate(lib_dirs, tmp_path):
    conn = store.connect(str(tmp_path / "t.sqlite"))
    library.sync(conn)
    from kg_tools.document_parser import parse_document
    up = parse_document(lib_dirs[2]["S7"])
    assert store.save_new(conn, up) == "D1"                             # 網頁上傳：origin=upload，不在文件庫
    assert "D1" not in store.library_ids(conn)
    assert conn.execute("SELECT origin FROM documents WHERE doc_id='D1'").fetchone()[0] == "upload"
    same = store.load(conn, "R1")                                       # 用 document_parser 重存同一份：來源和檔案資訊不變
    store.save(conn, same)
    row = conn.execute("SELECT origin, file_mtime FROM documents WHERE doc_id='R1'").fetchone()
    assert row[0] == "library" and row[1] is not None
    changed = json.loads(json.dumps(same))                              # 同代號、內容不同：清掉修改時間，下次同步會重新比對
    changed["passages"][1]["text"] += "（改）"
    store.save(conn, changed)
    assert conn.execute("SELECT file_mtime FROM documents WHERE doc_id='R1'").fetchone()[0] is None
    assert library.sync(conn)["parsed"] == ["R1"]


def test_library_sync_unchanged_is_fast(tmp_path, monkeypatch):
    # 真的文件庫（份數從 docs/ 數）：第一次要解析；之後每個新的 server 程式同步一次，沒變時要很快
    monkeypatch.delenv("KG_LIBRARY_DIRS", raising=False)
    n = len(library.library_files())
    conn = store.connect(str(tmp_path / "t.sqlite"))
    first = library.sync(conn)
    assert n >= 14 and len(first["parsed"]) == n and first["errors"] == []
    conn.close()
    conn = store.connect(str(tmp_path / "t.sqlite"))                    # 模擬新的 server 程式
    again = library.sync(conn)
    assert again["parsed"] == [] and again["unchanged"] == n and again["seconds"] < 0.5


# ---------------- 提問者身分（role：student／teacher／staff） ----------------
from kg_tools.search import actors   # noqa: E402

GRADE_FIX = "學生成績登錄錯了要怎麼更正？"


def test_actors_subject_and_verb():
    assert actors("任課教師應於校定行事曆規定之學業成績繳交截止日前上傳成績。") == {"teacher"}
    assert actors("如屬教師之失誤而有遺漏或錯誤者，經授課教師以書面提出成績更正申請") == {"teacher"}
    assert actors("公假應於10日前檢附證明，向授課教師提出申請。") == set()          # 教師是受詞，學生才是做事的人
    assert actors("填妥後送授課教師簽核。") == set()
    assert actors("並應由負責該生成績登錄之職員及註冊組組長到會說明及登錄。") == {"staff"}
    assert actors("聘請校內專任教職員一人擔任指導老師") == set()


def test_grade_fix_subtopic_only_for_grade_corrections():
    assert "成績更正" in query_topics(GRADE_FIX)
    assert "成績更正" in query_topics("成績送出後發現打錯了要怎麼改？")
    assert "成績更正" not in query_topics("學期成績怎麼算？")
    assert "成績更正" not in query_topics("資料填錯了要怎麼更正？")                # 要先是在問成績


def test_student_role_is_same_as_no_role(docs):
    for q in (GRADE_FIX, "請事假要附證明嗎？", "畢業總共要修滿幾學分？"):
        for prof in (None, {"department": "資訊管理學系", "entry_year": "113"}):
            assert search(q, docs, profile={**(prof or {}), "role": "student"}) == search(q, docs, profile=prof)
    r = search(GRADE_FIX, docs)
    assert "role" not in r["profile_check"] and all("role_match" not in x for x in r["results"])


def test_teacher_gets_teacher_procedure_first(docs):
    r = search(GRADE_FIX, docs, profile={"role": "teacher"})
    locs = [(x["doc_id"], x["location"]) for x in r["results"]]
    assert ("R16", "第三條") in locs                                            # 教師更正學生學期成績申請表
    assert r["results"][0]["role_match"] is True and r["profile_check"]["role"] == "teacher"
    first_other = next((i for i, x in enumerate(r["results"]) if not x["role_match"]), len(r["results"]))
    assert all(x["role_match"] for x in r["results"][:first_other])             # 教師要做的事都排在前面
    assert any("提問者是教師" in n for n in r["notes"])


def test_teacher_does_not_promote_unrelated_teacher_clauses(docs):
    r = search("請事假要附證明嗎？", docs, profile={"role": "teacher"})
    assert r["results"][0]["doc_id"] in ("R2", "S4", "S7")                     # 「經任課教師同意」的停修條文不能排到第一


def test_teacher_cohort_question_asks_which_students(docs):
    r = search("畢業總共要修滿幾學分？", docs, profile={"role": "teacher"})
    assert r["profile_check"]["needs"] == ["department", "entry_year"]
    r = search("畢業總共要修滿幾學分？", docs, profile={"role": "teacher", "department": "資訊管理學系", "entry_year": "113"})
    assert r["profile_check"]["needs"] == [] and r["profile_check"]["matched"] == ["R26"]


def test_staff_only_staff_clauses_or_nothing(docs):
    r = search(GRADE_FIX, docs, profile={"role": "staff"})
    assert [(x["doc_id"], x["location"]) for x in r["results"]] == [("R16", "第七條")]
    for q in ("請事假要附證明嗎？", "畢業總共要修滿幾學分？"):
        r = search(q, docs, profile={"role": "staff"})
        assert r["results"] == [] and r["outdated"] == [] and r["profile_check"]["needs"] == []
        assert any("沒有適用職員的規定" in n for n in r["notes"])


def test_unknown_role_rejected(docs):
    with pytest.raises(ValueError):
        search(GRADE_FIX, docs, profile={"role": "parent"})
