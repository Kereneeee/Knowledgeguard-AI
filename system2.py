"""給廖珮君前端用的兩個函式（DATA_MODE="backend" 時呼叫）。
  analyze(docs)              docs = [(檔名, bytes), ...]（2 份）→ 格式一（文件檢查）
  answer(question, profile)                                  → 格式二（學生問答）
analyze 走完整的 MCP 流程（run_pipeline：kg_tools.server＋Gemini 判斷），需要環境變數 GEMINI_API_KEY。
answer 用 MCP 工具 search_passages 找文件庫段落、Gemini 寫答案（prompt 在 qa_llm.py）、evidence_check 檢查引用。
上傳的檔案先寫成暫存檔再把路徑交給 document_parser；代號一律由工具編 D1、D2…（不看檔名，免得「S1_…」蓋掉資料庫裡的參考文件 S1）。"""
import asyncio, os, sys, tempfile, unicodedata
import qa_llm, run_pipeline


def _norm(s): return unicodedata.normalize("NFKC", s)      # R2 的「年」「度」編碼不同，比對前先統一


def _err(msg, **extra):
    return {"case_id": None, "system": "system2", "status": "error", "error": msg,
            "documents": [], "final_verdict": None, "findings": [], "trace": [], **extra}


def analyze(docs):
    try:
        if len(docs) != 2:
            return _err("請上傳 2 份文件")
        if not os.environ.get("GEMINI_API_KEY"):
            return _err('後端找不到 API key，請在啟動網頁的終端機先執行：$env:GEMINI_API_KEY="你的key"')
        from kg_core import call_llm
        from verification_llm import LLMVerificationAgent
        with tempfile.TemporaryDirectory() as tmp:
            paths = {}
            for side, (name, data) in zip("ab", docs):
                name = os.path.basename(_norm(name))
                os.makedirs(os.path.join(tmp, side))         # 各放一個資料夾：檔名保持原樣（documents 的 file 欄位會用到）
                paths[side] = os.path.join(tmp, side, name)
                with open(paths[side], "wb") as f:
                    f.write(data)
            report, trace, packets = asyncio.run(run_pipeline.run_all(None, {"D": (None, None, None, paths)},
                                                                      LLMVerificationAgent(call_llm)))
        pk = packets[0]
        out = run_pipeline.to_output(pk, report, trace)
        for d in out["documents"]:                          # 沒有日期和學期 → 不能比新舊，提醒人工確認
            if out["final_verdict"] and not d["date"] and not d["term"]:
                out["final_verdict"]["warnings"].append(f"{d['doc_id']} 沒有日期，無法判斷新舊，建議人工確認")
        try:                                                 # 存進資料庫（跟網頁拿到的一樣）；存失敗不能讓網頁壞掉
            asyncio.run(run_pipeline.save_results([out], "web"))
        except Exception as e:
            print(f"⚠ 結果沒有存進資料庫：{_why(e)}", file=sys.stderr)
        return out
    except Exception as e:                                   # 後端出錯一律回 status=error，網頁會顯示
        return _err(_why(e))


def _why(e):
    """把錯誤寫成看得懂的一句話。MCP 連線出錯時會包成 ExceptionGroup（只寫「1 sub-exception」），
    要拆開才看得到真正的原因，例如工具伺服器啟動失敗、某個套件被擋。"""
    while hasattr(e, "exceptions") and e.exceptions:         # ExceptionGroup 可能一層包一層
        e = e.exceptions[0]
    return f"{type(e).__name__}: {e}"


LABEL = {"department": "系所", "entry_year": "入學學年度"}
YEARS = [str(y) for y in range(108, 115)]                    # 照前端的 108～114；選了文件庫沒有的年度會走到「沒有規定」
NO_RULE = {"step": "向承辦單位詢問是否有相關規定或能否專案申請", "who": "承辦單位", "basis": None, "confirmed": False}


def _qa_err(question, msg):
    return {"question": question, "status": "error", "error": msg, "coverage": None, "answer": None,
            "sources": [], "next_steps": [], "outdated_warnings": []}


def answer(question, profile=None):
    """學生問答（格式二）。profile = {"department": ..., "entry_year": ...}（可為 None 或缺欄位）。
    流程：search_passages 找段落 → profile_check 決定要不要反問 → Gemini 寫答案（qa_llm 的 prompt）
    → evidence_check 檢查 sources 的引用 → outdated 用程式轉成 outdated_warnings。"""
    try:
        return asyncio.run(_answer(question, profile or {}))
    except Exception as e:
        return _qa_err(question, _why(e))


async def _answer(question, profile, call_llm=None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import get_default_environment, stdio_client
    from agents import ToolClient
    env = {**get_default_environment(), **{k: os.environ[k] for k in run_pipeline.PASS_ENV if k in os.environ}}
    params = StdioServerParameters(command=sys.executable, args=["-m", "kg_tools.server"], cwd=run_pipeline.ROOT, env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tc = ToolClient(session)                          # search_passages、evidence_check 用同一條連線
            return await _respond(tc, question, profile, call_llm)


async def _respond(tc, question, profile, call_llm=None):
    found = await tc.call("Retrieval Agent", "search_passages", question=question, profile=profile)
    pc = found["profile_check"]
    out = {"question": question, "status": "ok", "error": None}
    if pc["needs"]:                                           # 補充 1：答案依系所／年度不同，但學生還沒給
        depts = sorted({a["department"] for a in pc["available"] if a.get("department")}) + ["其他系所"]
        options = {"department": depts, "entry_year": YEARS}
        names = "和".join(f"「{LABEL[k]}」" for k in pc["needs"])
        return {**out, "status": "need_info",
                "ask": {"text": f"這題的規定依系所和入學學年度有不同版本，答案可能不一樣。請先告訴我你的{names}。",
                        "fields": [{"key": k, "label": LABEL[k], "options": options[k]} for k in pc["needs"]]}}
    if pc["depends_on_profile"]:
        out["profile_used"] = pc["profile_used"]
        if not pc["matched"]:                                 # 補充 3：文件庫沒有這一系、這一年的版本
            used = pc["profile_used"] or {}
            return {**out, "coverage": "沒有規定",
                    "answer": f"文件庫裡沒有 {used.get('department')}・{used.get('entry_year')} 學年度入學的修業規則，系統無法回答，也不會拿其他年度或其他系所的版本代替。",
                    "sources": [], "outdated_warnings": [],
                    "next_steps": [{"step": "到系網下載該學年度入學的修業規則，或向系辦詢問", "who": "系辦",
                                    "basis": None, "confirmed": False}]}
    warnings = qa_llm.outdated_warnings(found)
    if not found["results"] and not found["outdated"]:        # 文件庫找不到相關段落，不用問 AI
        return {**out, "coverage": "沒有規定", "answer": "目前系統裡的文件沒有提到這件事，系統無法告訴你規定是什麼。",
                "sources": [], "next_steps": [NO_RULE], "outdated_warnings": []}
    if call_llm is None:
        if not os.environ.get("GEMINI_API_KEY"):
            raise RuntimeError('後端找不到 API key，請在啟動網頁的終端機先執行：$env:GEMINI_API_KEY="你的key"')
        from kg_core import call_llm
    ans, problems = None, None
    for _ in range(2):                                        # 引用不在原文、格式壞掉 → 把問題告訴 AI 重寫一次
        raw = await asyncio.to_thread(call_llm, qa_llm.build_prompt(question, found, profile, problems))
        a = qa_llm.parse_answer(raw)
        if a is None:
            problems = ["回覆不是正確的 JSON，或 answer 是空的"]
            continue
        problems = await _check(tc, a, found)
        ans = a
        if not problems:
            break
    if ans is None:
        raise RuntimeError("AI 回覆的格式不正確，請再問一次")
    deleted = any((o.get("version") or {}).get("latest_status") == "deleted" for o in found["outdated"])
    if ans["coverage"] != "沒有規定" and not ans["sources"] and not deleted:   # 重試後引用還是對不上原文，全被拿掉了
        ans["answer"] = ans["answer"].rstrip() + "（系統無法確認原文出處，請自行查閱原文。）"
    current = {qa_llm.pid(p["doc_id"], p["location"]) for p in found["results"]}
    for s in ans["next_steps"]:                               # 依據只能是現行段落，不是就當一般建議
        if s["basis"] and qa_llm.pid(s["basis"]["doc_id"], s["basis"]["location"]) not in current:
            s["basis"], s["confirmed"] = None, False
    warnings = qa_llm.keep_related(warnings, ans)               # 舊版提醒只留跟這題有關的（qa_llm 的規則）
    seen = {(w["doc_id"], w["location"]) for w in warnings}
    for c in ans["conflicts"]:                                # AI 判斷的規定矛盾（較低層級那份）
        if qa_llm.pid(c["doc_id"], c["location"]) in current and (c["doc_id"], c["location"]) not in seen:
            warnings.append(c)
            seen.add((c["doc_id"], c["location"]))
    return {**out, "coverage": ans["coverage"], "answer": ans["answer"], "sources": ans["sources"],
            "next_steps": ans["next_steps"], "outdated_warnings": warnings,
            "trace": tc.trace + [{"agent": "Retrieval Agent", "notes": found.get("notes", [])}]}


async def _check(tc, a, found):
    """檢查 AI 的回答，回傳問題清單（空的＝沒問題）。sources 裡有問題的那幾筆直接拿掉。"""
    problems = []
    if a["coverage"] not in qa_llm.COVERAGES:
        problems.append(f"coverage 只能是 {'、'.join(qa_llm.COVERAGES)}，你寫的是「{a['coverage']}」")
        a["coverage"] = "規定模糊"
    known = {qa_llm.pid(p["doc_id"], p["location"]) for p in found["results"] + found["outdated"]}
    fake = [s for s in a["sources"] if qa_llm.pid(s["doc_id"], s["location"]) not in known]
    for s in fake:
        problems.append(f"sources 的出處 {s['doc_id']} {s['location']} 不在提供的段落裡")
    a["sources"] = [s for s in a["sources"] if s not in fake]
    if a["sources"]:
        chk = await tc.call("Verification Agent", "evidence_check", quotes=[s["text"] for s in a["sources"]],
                            passage_ids=list(dict.fromkeys(qa_llm.pid(s["doc_id"], s["location"]) for s in a["sources"])))
        bad = set(chk.get("unsupported_quotes") or []) | set(chk.get("header_quotes") or [])   # 只在標題找到也不算
        for q in bad:
            problems.append(f"sources 的這句不是原文（要一字不改地複製）：{q}")
        a["sources"] = [s for s in a["sources"] if s["text"] not in bad]
    deleted = any((o.get("version") or {}).get("latest_status") == "deleted" for o in found["outdated"])
    if a["coverage"] in ("有規定", "規定矛盾") and not a["sources"] and not deleted:   # 新版已刪除的規定沒有現行原文可引用
        problems.append(f"coverage 是「{a['coverage']}」但沒有任何正確的 sources 引用")
    return problems