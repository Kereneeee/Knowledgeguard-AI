"""
save_result／get_result／list_results 的測試（kg_tools/results.py）。不用 AI。
用到的格式一是 mock_data/ 和 results_system2/ 裡實際的檔案（只讀，不改）；資料庫用暫存檔，不會動到 data/。
"""
import copy
import glob
import json
import os
import sqlite3

import pytest

from kg_tools import results, store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASE_FILES = sorted(glob.glob(os.path.join(ROOT, "mock_data", "case_*.json"))
                    + glob.glob(os.path.join(ROOT, "results_system2", "case_*.json")))


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def conn(tmp_path):
    c = store.connect(str(tmp_path / "t.sqlite"))
    yield c
    c.close()


@pytest.fixture
def case():
    return load(os.path.join(ROOT, "mock_data", "case_02.json"))


def web_upload(case, ids=("D1", "D2")):
    """把題組的格式一改成網頁上傳的樣子：case_id 是 null，文件代號是 D 號"""
    return {**case, "case_id": None, "documents": [{**d, "doc_id": i} for d, i in zip(case["documents"], ids)]}


def test_real_files_pass_and_round_trip_unchanged(conn):
    assert CASE_FILES
    for path in CASE_FILES:
        data = load(path)
        before = copy.deepcopy(data)
        assert results.validate(data) == [], path
        saved = results.save(conn, data, "run_pipeline")
        assert data == before                                  # 存檔不會改到傳進來的內容
        got = results.get(conn, result_id=saved["result_id"])
        assert got["result"] == data                           # 讀回來一模一樣（包含 key 的順序）
        assert list(got["result"]) == list(data)
        assert json.dumps(got["result"], ensure_ascii=False) == json.dumps(data, ensure_ascii=False)


def test_run_key(conn, case):
    assert results.save(conn, case)["run_key"] == f"case:{case['case_id']}"
    assert results.save(conn, web_upload(case))["run_key"] == "docs:D1|D2"
    assert results.save(conn, web_upload(case, ("D7", "D3")))["run_key"] == "docs:D7|D3"   # 照 documents 的順序
    empty = {**case, "case_id": None, "documents": [], "status": "error", "error": "解析失敗", "final_verdict": None}
    with pytest.raises(ValueError, match="分不出是哪一組文件"):
        results.save(conn, empty)


def test_history_kept_and_latest_by_default(conn, case):
    a = results.save(conn, case, "run_pipeline")
    b = results.save(conn, case, "run_pipeline")
    assert b["result_id"] > a["result_id"] and b["previous_id"] == a["result_id"]
    got = results.get(conn, case_id=case["case_id"])
    assert got["result_id"] == b["result_id"] and got["is_latest"] is True
    old = results.get(conn, result_id=a["result_id"])
    assert old["is_latest"] is False and old["result"] == case
    assert [x["result_id"] for x in results.list_all(conn, case_id=case["case_id"])["results"]] == [b["result_id"], a["result_id"]]
    assert conn.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 2


def test_final_changed(conn, case):
    assert results.save(conn, case)["final_changed"] is None           # 第一次存
    same = copy.deepcopy(case)
    same["final_verdict"]["summary"] = "說明換句話講"                   # 只改說明文字 → 整組結果沒變
    same["findings"] = same["findings"][:1]
    assert results.save(conn, same)["final_changed"] is False
    other = copy.deepcopy(case)
    other["final_verdict"]["result"] = "Ambiguous" if case["final_verdict"]["result"] != "Ambiguous" else "Consistent"
    assert results.save(conn, other)["final_changed"] is True
    who = copy.deepcopy(other)
    who["final_verdict"]["authoritative"] = "ZZ"                         # 哪份文件為準換了 → 也算變了
    assert results.save(conn, who)["final_changed"] is True
    err = {**who, "status": "error", "error": "Gemini 逾時", "final_verdict": None}
    assert results.save(conn, err)["final_changed"] is True             # ok → error
    # 不同組互不影響
    assert results.save(conn, web_upload(case))["final_changed"] is None


def test_error_result_can_be_saved(conn, case):
    err = {**case, "status": "error", "error": "Gemini 逾時", "final_verdict": None, "findings": []}
    saved = results.save(conn, err, "web")
    row = results.list_all(conn)["results"][0]
    assert row["result_id"] == saved["result_id"] and row["status"] == "error" and row["final_result"] is None
    assert row["source"] == "web" and row["doc_ids"] == [d["doc_id"] for d in case["documents"]]


@pytest.mark.parametrize("change, message", [
    (lambda d: d.pop("trace"), "最外層 少了 trace"),
    (lambda d: d.update(extra=1), "最外層多了格式一沒有的欄位：extra"),
    (lambda d: d.update(status="done"), "status 只能是 ok 或 error"),
    (lambda d: d.update(case_id="3"), "case_id 要是整數或 null"),
    (lambda d: d.update(error="x"), "status 是 ok 時，error 要是 null"),
    (lambda d: d.update(final_verdict=None), "status 是 ok 時要有 final_verdict"),
    (lambda d: d["final_verdict"].update(result="矛盾"), "final_verdict.result 只能是"),
    (lambda d: d["final_verdict"].update(authority_basis="新舊"), "final_verdict.authority_basis 只能是"),
    (lambda d: d["final_verdict"].pop("warnings"), "final_verdict 少了 warnings"),
    (lambda d: d["documents"][0].pop("level"), "documents[0] 少了 level"),
    (lambda d: d["documents"][0].update(level="學院"), "documents[0].level 只能是"),
    (lambda d: d["findings"][0].update(result="contradiction"), "findings[0].result 只能是"),
    (lambda d: d["findings"][0]["a"].pop("location"), "findings[0].a 少了 location"),
    (lambda d: d["findings"][0].pop("checks"), "findings[0] 少了 checks"),
    (lambda d: d["findings"][0].update(evidence_quotes="一句話"), "findings[0].evidence_quotes 要是 list"),
    (lambda d: d["trace"].append({"step": 9}), "少了 agent、tool、summary"),
    (lambda d: d.update(status="error", error=""), "status 是 error 時，error 要寫錯誤原因"),
])
def test_rejects_bad_format(conn, case, change, message):
    bad = copy.deepcopy(case)
    change(bad)
    with pytest.raises(ValueError, match="不是合格的格式一，沒有存檔") as e:
        results.save(conn, bad)
    assert message in str(e.value)
    assert conn.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 0     # 不合格就不存


def test_rejects_non_object_and_bad_source(conn, case):
    with pytest.raises(ValueError, match="要是格式一的物件"):
        results.save(conn, [case])                         # System 1 的 results/ 是 list，不是格式一
    with pytest.raises(ValueError, match="source 只能是"):
        results.save(conn, case, "cli")


def test_get_and_list_arguments(conn, case):
    with pytest.raises(ValueError, match="要剛好給一個"):
        results.get(conn)
    with pytest.raises(ValueError, match="要剛好給一個"):
        results.get(conn, result_id=1, case_id=2)
    with pytest.raises(ValueError, match="找不到 case:99"):
        results.get(conn, case_id=99)
    with pytest.raises(ValueError, match="找不到 docs:D1\\|D2"):
        results.get(conn, doc_ids=["D1", "D2"])
    with pytest.raises(ValueError, match="limit"):
        results.list_all(conn, limit=0)
    assert results.list_all(conn) == {"results": []}
    for _ in range(3):
        results.save(conn, case)
    assert len(results.list_all(conn, limit=2)["results"]) == 2


def test_old_database_gets_results_table(tmp_path):
    # 之前建的資料庫（還沒有 results 表）：store.connect() 會自動補上
    path = str(tmp_path / "old.sqlite")
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE documents (doc_id TEXT PRIMARY KEY, file TEXT)")
    raw.commit()
    raw.close()
    c = store.connect(path)
    try:
        assert results.list_all(c) == {"results": []}
    finally:
        c.close()
