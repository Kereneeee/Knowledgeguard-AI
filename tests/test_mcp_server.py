"""
MCP Server 端到端測試：真的用 stdio 啟動 `python -m kg_tools.server`，列出工具、依序呼叫。
資料庫用暫存資料夾（KG_DB_PATH），不會動到 data/。GEMINI_API_KEY 設成空的，確保測試不會真的呼叫 AI。
"""
import glob
import json
import os
import sys

import anyio
from mcp.client.client import Client, StdioServerParameters

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def doc(code):
    return glob.glob(os.path.join(ROOT, "docs", "*", f"{code}_*.pdf"))[0]


def run_client(db_path: str, calls):
    env = {**os.environ, "KG_DB_PATH": db_path, "PYTHONIOENCODING": "utf-8", "GEMINI_API_KEY": ""}
    params = StdioServerParameters(command=sys.executable, args=["-m", "kg_tools.server"], cwd=ROOT, env=env)

    async def main():
        async with Client(params) as client:
            tools = await client.list_tools()
            results = [await client.call_tool(name, args) for name, args in calls]
            return tools, results
    return anyio.run(main)


def payload(result):
    if getattr(result, "structured_content", None):
        return result.structured_content.get("result", result.structured_content)
    return json.loads(result.content[0].text)


def test_tools_over_stdio(tmp_path):
    calls = [
        ("document_parser", {"path": doc("S6"), "doc_id": "S6"}),
        ("document_parser", {"path": doc("S7")}),
        ("document_parser", {"path": os.path.join(ROOT, "docs", "答案表與文件清單.xlsx")}),
        ("document_parser", {"path": doc("R7"), "doc_id": "R7"}),
        ("document_parser", {"path": doc("R3"), "doc_id": "R3"}),
        ("document_parser", {"path": doc("R5"), "doc_id": "R5"}),
        ("passage_retrieval", {"doc_a": "S6", "doc_b": "R7"}),
        ("passage_retrieval", {"doc_a": "R5", "doc_b": "R3"}),
        ("version_date_compare", {"doc_a": "S6", "doc_b": "R7"}),
        ("passage_retrieval", {"doc_a": "S6", "doc_b": "沒有這份"}),
        ("rule_extraction", {"doc_id": "S6", "location": "第三點"}),
        ("document_parser", {"doc_id": "S6"}),                                # 只給 doc_id：取回已解析的
        ("document_parser", {"doc_id": "R2"}),                                # 沒解析過又沒給 path
        ("passage_retrieval", {"doc_a": "S6", "doc_b": "R7", "mode": "similarity"}),
        ("passage_retrieval", {"doc_a": "R3", "doc_b": "R5", "mode": "topic"}),
        ("evidence_check", {"quotes": ["全體住宿生均應出席", "沒有這句話"], "passage_ids": ["S6:第三點", "R7:第十八條"]}),
        ("evidence_check", {"quotes": ["x"], "passage_ids": ["S6:第九十點"]}),
    ]
    tools, r = run_client(str(tmp_path / "t.sqlite"), calls)
    assert {"document_parser", "rule_extraction", "passage_retrieval", "version_date_compare", "evidence_check",
            "search_passages", "save_result", "get_result", "list_results"} == {t.name for t in tools.tools}
    for x in r:                                   # 每個工具都只回一則訊息（詩媗的 ToolClient 會把所有訊息接起來當 JSON 解析）
        assert len(x.content) == 1

    a = payload(r[0])
    assert a["document"]["doc_id"] == "S6" and a["document"]["injection_detected"] is True
    assert a["document"]["date"] == "2026-09-08" and len(a["passages"]) == 7
    assert a["passages"][0]["location"] == "文件開頭" and a["passages"][0]["kind"] == "header"
    assert all(p["kind"] == "body" for p in a["passages"][1:])
    b = payload(r[1])
    assert b["document"]["doc_id"] == "D1"                  # 沒給代號：依序編 D1
    assert b["document"]["date"] is None and b["document"]["level"] == "處室"
    assert r[2].is_error and "答案表" in r[2].content[0].text   # 答案表不能讀，而且原因有傳回來

    pairs = payload(r[6])["pairs"]
    assert any(p["a"]["location"] == "第三點" and p["b"]["location"] == "第十八條" for p in pairs)
    v = payload(r[7])
    assert any(u["doc_id"] == "R3" and u["location"] == "第六條" for u in v["unmatched"])
    c = payload(r[8])
    assert (c["same_title"], c["newer"], c["higher"]) == (False, "S6", "R7")
    assert r[9].is_error and "document_parser" in r[9].content[0].text   # 沒解析過的文件：告訴 Agent 要先解析
    assert r[10].is_error and "API key" in r[10].content[0].text   # 沒有 API key：回錯誤原因，不會卡住或弄壞 stdio
    assert payload(r[11]) == a                                     # 只給 doc_id：跟第一次解析的結果一樣
    assert r[12].is_error and "path" in r[12].content[0].text
    assert r[13].is_error and "字面相似" in r[13].content[0].text
    t = payload(r[14])
    assert t["pairs"] and all(x["match"] == "主題" for x in t["pairs"])
    e = payload(r[15])
    assert e["supported"] is False and e["unsupported_quotes"] == ["沒有這句話"]
    assert e["details"][0] == {"quote": "全體住宿生均應出席", "found_in": "S6:第三點", "source": "passage"}
    assert e["details"][1]["source"] is None and e["header_quotes"] == []
    assert r[16].is_error and "找不到這些段落" in r[16].content[0].text


def test_rule_extraction_returns_one_object(tmp_path, monkeypatch):
    # rule_extraction 要回一個 dict（回 list 的話 MCP 會拆成好幾則訊息，詩媗的 ToolClient 會解析失敗）；用假的 AI，不呼叫 Gemini
    sys.path.insert(0, ROOT)
    from kg_tools import server
    monkeypatch.setenv("KG_DB_PATH", str(tmp_path / "t.sqlite"))
    fake = lambda doc_id, passages, title=None, known=None: [
        {"doc_id": doc_id, "location": p["location"], "topics": ["公假"], "scope": None,
         "rules": [{"rule": {"subject": "公假核准", "target": "學生", "situation": None, "value": "超過3日", "approver": "學務長"},
                    "quote": "公假超過3日者"}], "warnings": []} for p in passages]
    monkeypatch.setattr(server, "extract_rules", fake)
    out = server.rule_extraction("S1", location="第四點", text="(二)公假超過3日者,須另陳請學務長核准。")
    assert list(out) == ["doc_id", "passages"] and out["doc_id"] == "S1"
    assert out["passages"] == [{"location": "第四點", "topics": ["公假"], "scope": None, "rules": fake("S1", [{"location": "x"}])[0]["rules"],
                                "warnings": []}]


def test_search_passages_over_stdio(tmp_path):
    # 第一個 server 程式：第一次搜尋時把 docs/ 的 14 份參考文件同步進資料庫；網頁上傳的 D 號不在搜尋範圍
    db = str(tmp_path / "t.sqlite")
    q = {"question": "代表學校參加比賽可以請公假嗎？"}
    _, r = run_client(db, [
        ("document_parser", {"path": doc("S1")}),                            # 網頁上傳 → D1
        ("search_passages", q),
        ("search_passages", {**q, "profile": {"department": "資訊管理學系", "entry_year": None}, "top_k": 10}),
        ("search_passages", {"question": "  "}),
    ])
    assert all(len(x.content) == 1 for x in r)
    first = payload(r[1])
    assert first["results"] and first["results"][0]["doc_id"] == "R2" and first["results"][0]["location"] == "第五條"
    assert all(x["doc_id"] != "D1" for x in first["results"] + first["outdated"])
    assert ("R1", "第五條") in [(x["doc_id"], x["location"]) for x in first["outdated"]]   # 舊版另外列
    assert first["profile_check"]["needs"] == []
    assert any(n.startswith("文件庫同步：重新解析") for n in first["notes"])    # 第一次：14 份都解析
    assert "文件庫同步" not in " ".join(payload(r[2])["notes"])               # 同一個程式只同步一次
    s1 = [x for x in payload(r[2])["results"] if x["doc_id"] == "S1"]
    assert s1 and all(x["audience"]["matches_profile"] is False for x in s1)
    assert r[3].is_error and "不能是空的" in r[3].content[0].text
    # 第二個 server 程式（像 answer() 每題開一個）：檔案沒變，不會重新解析，結果一樣
    _, r2 = run_client(db, [("search_passages", q)])
    again = payload(r2[0])
    assert not any("文件庫同步" in n for n in again["notes"])
    assert again["results"] == first["results"]


def test_save_result_over_stdio(tmp_path):
    # 跑兩個 server 程式（像 run_pipeline 跑完開一次、網頁之後再開一次），存的結果要讀得回來、一字不改
    db = str(tmp_path / "t.sqlite")
    case = json.load(open(os.path.join(ROOT, "mock_data", "case_02.json"), encoding="utf-8"))
    web = {**case, "case_id": None, "documents": [{**d, "doc_id": f"D{i + 1}"} for i, d in enumerate(case["documents"])]}
    _, r = run_client(db, [
        ("save_result", {"result": case, "source": "run_pipeline"}),
        ("save_result", {"result": web, "source": "web"}),
        ("save_result", {"result": {**case, "status": "done"}}),
    ])
    assert all(len(x.content) == 1 for x in r)
    first, second = payload(r[0]), payload(r[1])
    assert first["run_key"] == f"case:{case['case_id']}" and first["final_changed"] is None
    assert second["run_key"] == "docs:D1|D2"
    assert r[2].is_error and "status 只能是 ok 或 error" in r[2].content[0].text
    _, r2 = run_client(db, [
        ("save_result", {"result": case, "source": "run_pipeline"}),
        ("get_result", {"case_id": case["case_id"]}),
        ("get_result", {"doc_ids": ["D1", "D2"]}),
        ("list_results", {}),
        ("get_result", {"result_id": 999}),
    ])
    again = payload(r2[0])
    assert again["previous_id"] == first["result_id"] and again["final_changed"] is False
    got = payload(r2[1])
    assert got["result_id"] == again["result_id"] and got["is_latest"] and got["result"] == case
    assert payload(r2[2])["result"] == web
    listed = payload(r2[3])["results"]
    assert [x["result_id"] for x in listed] == [again["result_id"], second["result_id"], first["result_id"]]
    assert [x["is_latest"] for x in listed] == [True, True, False]
    assert r2[4].is_error and "找不到" in r2[4].content[0].text
