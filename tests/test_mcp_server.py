"""
MCP Server 端到端測試：真的用 stdio 啟動 `python -m kg_tools.server`，列出工具、呼叫 document_parser。
資料庫用暫存資料夾（KG_DB_PATH），不會動到 data/。
"""
import glob
import json
import os
import sys

import anyio
from mcp.client.client import Client, StdioServerParameters

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_client(db_path: str, calls):
    params = StdioServerParameters(command=sys.executable, args=["-m", "kg_tools.server"], cwd=ROOT,
                                   env={**os.environ, "KG_DB_PATH": db_path, "PYTHONIOENCODING": "utf-8"})

    async def main():
        async with Client(params) as client:
            tools = await client.list_tools()
            results = [await client.call_tool("document_parser", args) for args in calls]
            return tools, results
    return anyio.run(main)


def payload(result):
    if getattr(result, "structured_content", None):
        return result.structured_content.get("result", result.structured_content)
    return json.loads(result.content[0].text)


def test_document_parser_over_stdio(tmp_path):
    s6 = glob.glob(os.path.join(ROOT, "docs", "模擬文件", "S6_*.pdf"))[0]
    s7 = glob.glob(os.path.join(ROOT, "docs", "模擬文件", "S7_*.pdf"))[0]
    answer = os.path.join(ROOT, "docs", "答案表與文件清單.xlsx")
    tools, (r1, r2, r3) = run_client(str(tmp_path / "t.sqlite"),
                                     [{"path": s6, "doc_id": "S6"}, {"path": s7}, {"path": answer}])
    assert "document_parser" in [t.name for t in tools.tools]

    a = payload(r1)
    assert a["document"]["doc_id"] == "S6" and a["document"]["injection_detected"] is True
    assert a["document"]["date"] == "2026-09-08" and len(a["passages"]) == 6

    b = payload(r2)
    assert b["document"]["doc_id"] == "D1"                  # 沒給代號：依序編 D1
    assert b["document"]["date"] is None and b["document"]["level"] == "處室"

    assert r3.is_error                                       # 答案表不能讀
