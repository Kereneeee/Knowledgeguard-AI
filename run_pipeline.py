"""跑完整流程，所有工具都透過 MCP Server 呼叫：
Retrieval → Extraction → Verification →（證據不足就回 Retrieval 重找）→ Integration。
用法：python run_pipeline.py            # 真工具（kg_tools.server）＋Gemini 判斷，跑答案表 10 組，
                                        # 寫 results_system2/case_XX.json 並在 scores.csv 記一筆分數
      python run_pipeline.py 2 8        # 只跑第 2、8 組
      python run_pipeline.py --stub     # 假工具＋規則版判斷，不用 API key，只確認 Agent 流程能跑（分數不算）
需要環境變數 GEMINI_API_KEY（rule_extraction 和 Verification 都會用到）。"""
import asyncio, csv, glob, os, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client
from agents import ExtractionAgent, IntegrationAgent, Packet, RetrievalAgent, ToolClient, ToolError, VerificationAgent

ROOT = os.path.dirname(os.path.abspath(__file__))
REAL_SERVER = [sys.executable, "-m", "kg_tools.server"]
STUB_SERVER = [sys.executable, os.path.join(ROOT, "mcp_server_stub.py")]
SERVER_CMD = REAL_SERVER
NEEDED_TOOLS = {"document_parser", "passage_retrieval", "rule_extraction", "version_date_compare", "evidence_check"}
MAX_RETRY = 1
DOCS_DIR = os.environ.get("KG_DOCS", os.path.join(ROOT, "docs"))
PASS_ENV = ("GEMINI_API_KEY", "KG_DB_PATH", "LLM_MODEL", "PYTHONIOENCODING")   # MCP 預設不把環境變數傳給 server


def using_stub():
    return any("mcp_server_stub" in c for c in SERVER_CMD)    # 還在用假工具時，分數不能當成績


def gold_pairs():
    """答案表的組別：{"Q1": (文件1, 文件2, 正確答案, {"a": 路徑, "b": 路徑})}"""
    out = {}
    for r in csv.DictReader(open(os.path.join(ROOT, "gold.csv"), encoding="utf-8")):
        find = lambda d: glob.glob(os.path.join(DOCS_DIR, "**", f"{d}_*.pdf"), recursive=True)[0]
        out[f"Q{r['q']}"] = (r["doc1"], r["doc2"], r["expected"], {"a": find(r["doc1"]), "b": find(r["doc2"])})
    return out


async def verify(tc, pk, ret, ext, ver):
    """Verification；證據不足就回 Retrieval 換個方式重找（最多 MAX_RETRY 次）。兩份內容完全相同就不用判斷。"""
    if pk.identical:
        return
    for attempt in range(MAX_RETRY + 1):
        await ver.run(tc, pk)
        if pk.need and attempt < MAX_RETRY:
            await ret.search_again(tc, pk)          # 回圈：Missing evidence → search again
            await ext.run(tc, pk)                   # 每份文件的規則已經拆過，這裡只重新挑 rule，不會再呼叫 AI
        else:
            break
    if pk.need and not pk.findings:
        pk.findings = [ver._f(pk, None, None, "Insufficient", pk.need)]


class MissingToolsError(RuntimeError):
    pass


async def run_all(ids=None, pairs=None, ver=None):
    """MCP 連線會把裡面的錯誤包成 ExceptionGroup（訊息只剩 TaskGroup），工具缺少時拆出原本的錯誤。"""
    try:
        return await _run_all(ids, pairs, ver)
    except BaseExceptionGroup as eg:
        missing = eg.subgroup(MissingToolsError)
        while isinstance(missing, BaseExceptionGroup):
            missing = missing.exceptions[0]
        if missing:
            raise missing from None
        raise


async def _run_all(ids=None, pairs=None, ver=None):
    """pairs：{組別: (文件A, 文件B, 正確答案或 None[, {"a": 路徑, "b": 路徑}])}；不給就用答案表（假工具時用 stub_data）。
    回傳 (report, trace, packets)。packets 用回傳值、不放在共用變數，網頁同時有兩個人按分析也不會互相蓋掉。"""
    if pairs is None:
        from stub_data import PAIRS
        pairs = PAIRS if using_stub() else gold_pairs()
    ver = ver or VerificationAgent()
    env = {**get_default_environment(), **{k: os.environ[k] for k in PASS_ENV if k in os.environ}}
    params = StdioServerParameters(command=SERVER_CMD[0], args=SERVER_CMD[1:], cwd=ROOT, env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            # tools/list：先問 server 有哪些工具，少了 Agent 會用到的就直接停，不要跑到一半才出錯
            have = {t.name for t in (await session.list_tools()).tools}
            if missing := sorted(NEEDED_TOOLS - have):
                raise MissingToolsError(f"MCP server 少了這些工具：{', '.join(missing)}")
            tc = ToolClient(session)
            jobs = []
            # 第一階段：每組先做 Retrieval＋Extraction。rule_extraction 的 AI 呼叫在 server 那邊，
            # Verification 的在這邊；兩邊各自整份覆寫 llm_cache.json，交錯呼叫會把對方存的答案蓋掉，所以分兩階段
            for pid, (a, b, _exp, *rest) in pairs.items():
                if ids and pid not in ids:
                    continue
                pk, tc.pair = Packet(pid, a, b, paths=rest[0] if rest else {}), pid
                try:
                    ret, ext = RetrievalAgent(), ExtractionAgent()
                    await ret.run(tc, pk)
                    await ext.run(tc, pk)
                    jobs.append((pk, ret, ext))
                except ToolError as e:               # 單組出錯不影響其他組
                    pk.findings = [ver._f(pk, None, None, "ERROR", f"工具錯誤：{e}")]
                    jobs.append((pk, None, None))
            # 第二階段：Verification（證據不足就回 Retrieval 重找）
            for pk, ret, ext in jobs:
                if ret is None:
                    continue
                tc.pair = pk.pair_id
                try:
                    await verify(tc, pk, ret, ext, ver)
                except ToolError as e:
                    pk.findings = [ver._f(pk, None, None, "ERROR", f"工具錯誤：{e}")]
                except Exception as e:               # Gemini 一直 503、逾時：只算這組出錯，其他組照跑（問過的答案已存在快取）
                    pk.findings = [ver._f(pk, None, None, "ERROR", f"AI 暫時無法使用，這組沒有判斷完：{str(e)[:150]}")]
            packets = [pk for pk, *_ in jobs]
            return IntegrationAgent().run(packets), tc.trace, packets


def to_output(pk, report, trace, case_id=None):
    """一組文件的結果轉成格式一（後端回傳格式）。"""
    from format1 import to_format1, to_format1_llm
    mine = [f for f in report if f["pair"] == pk.pair_id]
    tr = [t for t in trace if t.get("pair") == pk.pair_id]
    if any(f["label"] == "ERROR" for f in mine if "label" in f):   # 出錯：final_verdict 是 null，error 只留工具的訊息
        return to_format1(pk, [], tr, case_id, status="error", error=mine[0]["reason"].removeprefix("工具錯誤："))
    if pk.identical:                                  # 同一份文件上傳兩次：不判斷，直接說明
        out = to_format1_llm(pk, [], tr, case_id=case_id)
        out["final_verdict"] = {"result": "Consistent", "authoritative": None, "authority_basis": None,
                                "summary": f"兩份文件內容相同。{pk.identical}", "warnings": []}
        return out
    if mine and "sources" not in mine[0]:            # LLM 版 Verification（格式一 finding）
        return to_format1_llm(pk, mine, tr, case_id=case_id)
    return to_format1(pk, mine, tr, case_id=case_id)


async def save_results(outputs, source):
    """把格式一存進資料庫（save_result，保留歷史）。run_all 回傳時連線已經關了，所以另外開一次。
    某一筆存失敗不影響結果，只印警告。"""
    env = {**get_default_environment(), **{k: os.environ[k] for k in PASS_ENV if k in os.environ}}
    params = StdioServerParameters(command=REAL_SERVER[0], args=REAL_SERVER[1:], cwd=ROOT, env=env)
    saved = []
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tc = ToolClient(session)
            for out in outputs:
                try:
                    saved.append(await tc.call("Integration Agent", "save_result", result=out, source=source))
                except ToolError as e:
                    print(f"⚠ 結果沒有存進資料庫：{e}", file=sys.stderr)
    return saved


def main(argv):
    global SERVER_CMD
    flags = {a for a in argv if a.startswith("--")}
    nums = [a for a in argv if not a.startswith("--")]
    if "--stub" in flags:
        SERVER_CMD = STUB_SERVER
        report, trace, _ = asyncio.run(run_all([n.upper() for n in nums] or None))
        for f in report:
            print(f"[{f['pair']}] {f['label']}（{f['label_zh']}）｜{f['topic']}｜{f['reason']}")
            for w in f.get("warnings", []):
                print("    ⚠", w)
        print(f"\n工具呼叫共 {len(trace)} 次（假工具，分數不算）")
        return
    if not os.environ.get("GEMINI_API_KEY"):
        sys.exit('找不到 API key，請先在終端機執行：$env:GEMINI_API_KEY="你的key"')
    from kg_core import call_llm
    from verification_llm import LLMVerificationAgent
    from format1 import write_case
    gold = gold_pairs()
    report, trace, packets = asyncio.run(run_all([f"Q{n}" for n in nums] or None, gold, LLMVerificationAgent(call_llm)))
    ok = tot = 0
    outputs = []
    for pk in packets:
        n = int(pk.pair_id[1:])
        data = to_output(pk, report, trace, case_id=n)
        write_case(data, os.path.join(ROOT, "results_system2"))
        outputs.append(data)
        expected = gold[pk.pair_id][2]
        print(f"\n第 {n} 組 {pk.doc_a} vs {pk.doc_b}（答案 {expected}）送出 {len(pk.matches)} 組段落")
        for note in pk.notes:
            if note.startswith("重找") or "沒有拆出來" in note:
                print("   ※", note)
        for f in data["findings"]:
            print(f"   {f['a']['doc_id']} {f['a']['location']} <-> {f['b']['doc_id']} {f['b']['location']}"
                  f" → {f['result']} {f.get('authoritative')} {f['reason'][:50]}")
        v = data["final_verdict"] or {"result": "錯誤", "authoritative": None}
        hit = data["status"] == "ok" and v["result"] == expected
        ok += hit; tot += 1
        print(f"   整組：{v['result']} 以 {v['authoritative']} 為準 {'✔' if hit else '✘ 答案是 ' + expected}"
              + (f"（{data['error']}）" if data["status"] != "ok" else ""))
    calls = {}
    for t in trace:
        calls[t["tool"]] = calls.get(t["tool"], 0) + 1
    print(f"\n對 {ok}/{tot}　工具呼叫：" + "、".join(f"{k} {v} 次" for k, v in calls.items()))
    failed = [str(o["case_id"]) for o in outputs if o["status"] != "ok"]
    if failed:                                        # 出錯的組分數不準，不記進 scores.csv、不存進資料庫
        print(f"⚠ 有 {len(failed)} 組出錯沒判斷完，分數先不記錄。晚點重跑這幾組（問過的不會重問）：python run_pipeline.py {' '.join(failed)}")
        outputs = [o for o in outputs if o["status"] == "ok"]
    elif tot:
        from score import append_score
        append_score("System2-pipeline", ok, 0, tot, "run_pipeline.py（MCP）")
    try:                                              # 結果存進資料庫；存失敗不影響上面的結果
        for s in asyncio.run(save_results(outputs, "run_pipeline")):
            if s["final_changed"]:
                print(f"※ {s['run_key']} 的整組結果跟上一次不同（上一筆 #{s['previous_id']}）")
        print(f"已存進資料庫 {len(outputs)} 組")
    except Exception as e:
        print(f"⚠ 結果沒有存進資料庫：{e}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
