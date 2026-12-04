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

RESULT_KEYS = ["doc_id", "location", "text", "title", "issuer", "level", "date", "term", "injection_detected",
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
    r = search(q, docs, profile={"department": "資訊管理學系", "entry_year": None})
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


def _cohort_doc(doc_id, year, toeic, dept="資訊管理學系"):
    # 自己造的「修業規則」測試文件（R25、R26 還沒進來）：document["entry_years"] 有值＝依入學年度不同。
    # 標題故意只差括號裡的年度：compare_docs 比標題會拿掉結尾括號，但入學年度不同的修業規則不是新舊版
    return {"document": {"doc_id": doc_id, "file": f"{doc_id}.pdf", "title": f"{dept}學士班修業規則（{year}學年度入學適用）",
                         "issuer": dept, "level": "系所", "date": None, "term": None, "date_text": None,
                         "injection_detected": False, "entry_years": [year]},
            "passages": [{"location": "第三條", "text": f"學生於畢業前至少參加一次英語檢定考試,成績達 TOEIC {toeic} 分以上。",
                          "page": 1, "kind": "body"}]}


def test_entry_year_profile(docs):
    # 對應《後端回傳格式》格式二補充的 1～4
    lib = docs + [_cohort_doc("X111", "111", 750), _cohort_doc("X113", "113", 785)]
    q = "畢業前要考英語檢定嗎？TOEIC 要幾分？"
    avail = [{"doc_id": "X111", "title": "資訊管理學系學士班修業規則（111學年度入學適用）", "department": "資訊管理學系",
              "entry_years": ["111"]},
             {"doc_id": "X113", "title": "資訊管理學系學士班修業規則（113學年度入學適用）", "department": "資訊管理學系",
              "entry_years": ["113"]}]
    # 1. profile 不齊 → 要先問（need_info），修業規則的段落不回
    r = search(q, lib)
    assert r["profile_check"] == {"depends_on_profile": True, "needs": ["department", "entry_year"], "available": avail,
                                  "matched": [], "profile_used": None}
    assert not {"X111", "X113"} & {x["doc_id"] for x in r["results"] + r["outdated"]}
    assert search(q, lib, profile={"department": "資訊管理學系"})["profile_check"]["needs"] == ["entry_year"]
    # 2. profile 齊了、有那一版 → 只回那一版，profile_used 給 Agent 填
    r = search(q, lib, profile={"department": "資訊管理學系", "entry_year": "113"})
    got = [x["doc_id"] for x in r["results"]]
    assert "X113" in got and "X111" not in got
    assert r["profile_check"]["matched"] == ["X113"] and r["profile_check"]["needs"] == []
    assert r["profile_check"]["profile_used"] == {"department": "資訊管理學系", "entry_year": "113"}
    assert by_loc(r)[("X113", "第三條")]["audience"]["matches_profile"] is True
    assert not any(set(g["docs"]) >= {"X111", "X113"} for g in r["versions"])   # 不同入學年度不是新舊版
    assert any("X111 第三條 適用其他系所或入學年度，沒有列出" in n for n in r["notes"])
    # 3. 沒有那一系、那一年的版本 → 一段都不回，matched 是空的（coverage「沒有規定」）
    for prof in ({"department": "資訊管理學系", "entry_year": "112"}, {"department": "其他系所", "entry_year": "113"}):
        r = search(q, lib, profile=prof)
        assert not {"X111", "X113"} & {x["doc_id"] for x in r["results"]}
        assert r["profile_check"]["depends_on_profile"] and r["profile_check"]["matched"] == []
        assert r["profile_check"]["profile_used"] == prof
        assert any("文件庫沒有適用" in n and "不能拿別的版本回答" in n for n in r["notes"])
    # 4. 答案不會因系所、年度不同的問題 → 不反問、不填 profile_used
    r = search("請病假要附什麼證明？", lib, profile={"department": "資訊管理學系", "entry_year": "113"})
    assert r["profile_check"] == {"depends_on_profile": False, "needs": [], "available": [], "matched": [], "profile_used": None}


# ---------------- 文件庫同步 ----------------
@pytest.fixture
def lib_dirs(tmp_path, monkeypatch):
    real, sim = tmp_path / "真實規定", tmp_path / "模擬文件"
    real.mkdir(); sim.mkdir()
    shutil.copy(check_search.library_files()[0], real)                # 隨便兩份真的 PDF
    src = {os.path.basename(p).split("_")[0]: p for p in check_search.library_files()}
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
    # 真的 14 份文件：第一次要解析；之後每個新的 server 程式同步一次，沒變時要很快
    monkeypatch.delenv("KG_LIBRARY_DIRS", raising=False)
    conn = store.connect(str(tmp_path / "t.sqlite"))
    first = library.sync(conn)
    assert len(first["parsed"]) == 14 and first["errors"] == []
    conn.close()
    conn = store.connect(str(tmp_path / "t.sqlite"))                    # 模擬新的 server 程式
    again = library.sync(conn)
    assert again["parsed"] == [] and again["unchanged"] == 14 and again["seconds"] < 0.5
