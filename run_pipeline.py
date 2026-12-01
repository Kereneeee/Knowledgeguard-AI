"""跑完整流程：Retrieval → Extraction → Verification →（證據不足就回 Retrieval）→ Integration。
用法：python run_pipeline.py            # 跑所有假資料組別
      python run_pipeline.py P1 P3      # 只跑指定組別"""
import asyncio, json, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from agents import *
from stub_data import PAIRS

# 換成真的 MCP Server 時，只改這一行（例如 ["python", "../kg_mcp/server.py"]）
SERVER_CMD = [sys.executable, "mcp_server_stub.py"]
MAX_RETRY = 1
USING_STUB = any("mcp_server_stub" in c for c in SERVER_CMD)   # 還在用假工具時，分數不能當成績


async def run_pair(tc: ToolClient, pair_id: str, a: str, b: str, ver=None) -> Packet:
    pk = Packet(pair_id, a, b)
    ret, ext, ver = RetrievalAgent(), ExtractionAgent(), ver or VerificationAgent()
    await ret.run(tc, pk)
    for attempt in range(MAX_RETRY + 1):
        await ext.run(tc, pk)
        await ver.run(tc, pk)
        if pk.need and attempt < MAX_RETRY:
            await ret.search_again(tc, pk)          # 回圈：Missing evidence → search again
        else:
            break
    if pk.need:                                      # 重找後還是不行
        pk.findings = [ver._f(pk, None, None, "Insufficient", pk.need)]
    return pk


async def run_all(ids=None, pairs=PAIRS, ver=None):
    params = StdioServerParameters(command=SERVER_CMD[0], args=SERVER_CMD[1:])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tc = ToolClient(session)
            packets = []
            for pid, (a, b, _) in pairs.items():
                if ids and pid not in ids:
                    continue
                try:
                    packets.append(await run_pair(tc, pid, a, b, ver))
                except ToolError as e:                   # 單組出錯不影響其他組
                    pk = Packet(pid, a, b)
                    pk.findings = [VerificationAgent()._f(pk, None, None, "ERROR", f"工具錯誤（多半是假工具不認得這組文件）：{e}")]
                    packets.append(pk)
            run_all.packets = packets
            return IntegrationAgent().run(packets), tc.trace


def write_results(report, trace, out_dir="results_system2"):
    """每組文件寫成 results_system2/case_XX.json（格式同 mock_data，可直接給 grade.py --system 2）。"""
    from format1 import to_format1, write_case
    for pk in run_all.packets:
        n = int("".join(ch for ch in pk.pair_id if ch.isdigit()))
        mine = [f for f in report if f["pair"] == pk.pair_id]
        tr = [t for t in trace if t.get("pair") == pk.pair_id] or trace
        if mine and "sources" not in mine[0]:       # LLM 版 Verification（格式一 finding）
            from format1 import to_format1_llm
            data = to_format1_llm(pk, mine, tr, case_id=n)
        else:
            data = to_format1(pk, mine, tr, case_id=n)
        print("寫入", write_case(data, out_dir))


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--write"]
    report, trace = asyncio.run(run_all(args or None))
    if "--write" in sys.argv:
        write_results(report, trace)
    for f in report:
        print(f"[{f['pair']}] {f['label']}（{f['label_zh']}）｜{f['subject']}｜{f['reason']}")
        for w in f.get("warnings", []):
            print("    ⚠", w)
    print(f"\n工具呼叫共 {len(trace)} 次")
