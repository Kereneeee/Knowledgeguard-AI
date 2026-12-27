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
        from parallel_verify import ParallelVerificationAgent   # 多組段落同時問 Gemini
        with tempfile.TemporaryDirectory() as tmp:
            paths = {}
            for side, (name, data) in zip("ab", docs):
                name = os.path.basename(_norm(name))
                os.makedirs(os.path.join(tmp, side))         # 各放一個資料夾：檔名保持原樣（documents 的 file 欄位會用到）
                paths[side] = os.path.join(tmp, side, name)
                with open(paths[side], "wb") as f:
                    f.write(data)
            report, trace, packets = asyncio.run(run_pipeline.run_all(None, {"D": (None, None, None, paths)},
                                                                      ParallelVerificationAgent()))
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
# 教師、職員（profile 的 role）：修業規則題問的是「要查哪一系、哪一年入學的學生」，不是自己的
LABEL_LOOKUP = {"department": "學生的系所", "entry_year": "學生的入學學年度"}
NO_STAFF_RULE = {"step": "請洽相關單位（例如人事室或業務承辦單位）確認", "who": "相關單位", "basis": None, "confirmed": False}
YEARS = [str(y) for y in range(108, 115)]                    # 照前端的 108～114；選了文件庫沒有的年度會走到「沒有規定」
NO_RULE = {"step": "向承辦單位詢問是否有相關規定或能否專案申請", "who": "承辦單位", "basis": None, "confirmed": False}
# 英文介面（lang="en"）時，程式自己寫的訊息也要換成英文；AI 寫的部分由 qa_llm 的 prompt 處理
EN = {"label": {"department": "department", "entry_year": "entry year"},
      "ask": "The rules for this question differ by department and entry year, so the answer may be different. Please tell me your {names} first.",
      "no_cohort": "The document library has no study rules for {dept}, entry year {year}. The system cannot answer, and it will not use another year's or another department's rules instead.",
      "no_cohort_step": {"step": "Download the study rules for your entry year from your department website, or ask the department office", "who": "Department office"},
      "nothing": "None of the documents in the system mention this, so the system cannot tell you what the rule is.",
      "no_rule_step": {"step": "Ask the office in charge whether there is a rule, or whether you can apply as a special case", "who": "Office in charge"},
      "unsure": " (The system could not confirm the source text. Please check the original document yourself.)",
      "label_lookup": {"department": "student's department", "entry_year": "student's entry year"},
      "ask_lookup": "The study rules for this question differ by department and entry year. Which department and entry year of students do you want to look up?",
      "no_staff": "The document library has no rules that apply to staff, so the system cannot answer. It will not use the rules for students or teachers instead.",
      "no_staff_step": {"step": "Please contact the office concerned (for example, the Personnel Office or the office in charge)", "who": "Office concerned"}}


def _qa_err(question, msg):
    return {"question": question, "status": "error", "error": msg, "coverage": None, "answer": None,
            "sources": [], "next_steps": [], "outdated_warnings": []}


def answer(question, profile=None, lang="zh"):
    """學生問答（格式二）。profile = {"role": ..., "department": ..., "entry_year": ...}（可為 None 或缺欄位）。
    role = "student"（預設）、"teacher"、"staff"：同一題依身分找各自適用的規定（search_passages 判斷段落是誰要做的事）；
    教師、職員的 department、entry_year 是修業規則題「要查的學生」的，不是自己的。
    lang = "zh"（預設）或 "en"：英文介面，回答用英文、引用原文維持中文並附翻譯。
    流程：search_passages 找段落 → profile_check 決定要不要反問 → Gemini 寫答案（qa_llm 的 prompt）
    → evidence_check 檢查 sources 的引用 → outdated 用程式轉成 outdated_warnings。"""
    try:
        return asyncio.run(_answer(question, profile or {}, lang=lang))
    except Exception as e:
        return _qa_err(question, _why(e))


async def _answer(question, profile, call_llm=None, lang="zh"):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import get_default_environment, stdio_client
    from agents import ToolClient
    env = {**get_default_environment(), **{k: os.environ[k] for k in run_pipeline.PASS_ENV if k in os.environ}}
    params = StdioServerParameters(command=sys.executable, args=["-m", "kg_tools.server"], cwd=run_pipeline.ROOT, env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tc = ToolClient(session)                          # search_passages、evidence_check 用同一條連線
            return await _respond(tc, question, profile, call_llm, lang)


def _llm(call_llm):
    if call_llm is not None:
        return call_llm
    if not os.environ.get("GEMINI_API_KEY"):
        raise RuntimeError('後端找不到 API key，請在啟動網頁的終端機先執行：$env:GEMINI_API_KEY="你的key"')
    from parallel_verify import call_llm                    # 跟文件檢查共用同一個每分鐘用量上限
    return call_llm


async def _respond(tc, question, profile, call_llm=None, lang="zh"):
    en = lang == "en"
    query, notes = question, []
    if en and not any("\u4e00" <= ch <= "\u9fff" for ch in question):   # 英文問題：先翻成中文才搜得到段落
        call_llm = _llm(call_llm)
        zh = qa_llm.clean_translation(await asyncio.to_thread(call_llm, qa_llm.translate_prompt(question)))
        if zh:
            query = zh
            notes.append(f"英文問題先翻成中文再搜尋：{zh}")
    found = await tc.call("Retrieval Agent", "search_passages", question=query, profile=profile)
    pc = found["profile_check"]
    role = pc.get("role", "student")                          # 學生身分時 search_passages 不回 role
    out = {"question": question, "status": "ok", "error": None}
    if pc["needs"]:                                           # 補充 1：答案依系所／年度不同，但學生還沒給
        depts = sorted({a["department"] for a in pc["available"] if a.get("department")}) + ["其他系所"]
        options = {"department": depts, "entry_year": YEARS}
        if role != "student":                                 # 教師：問要查哪一系、哪一年入學學生的修業規則
            label = EN["label_lookup"] if en else LABEL_LOOKUP
            text = EN["ask_lookup"] if en else "這題的修業規則依系所和入學學年度有不同版本。請問要查哪一系、哪一學年度入學學生的修業規則？"
        else:
            label = EN["label"] if en else LABEL
            names = " and ".join(label[k] for k in pc["needs"]) if en else "和".join(f"「{LABEL[k]}」" for k in pc["needs"])
            text = EN["ask"].format(names=names) if en else f"這題的規定依系所和入學學年度有不同版本，答案可能不一樣。請先告訴我你的{names}。"
        return {**out, "status": "need_info",
                "ask": {"text": text,
                        "fields": [{"key": k, "label": label[k], "options": options[k]} for k in pc["needs"]]}}
    if pc["depends_on_profile"]:
        out["profile_used"] = pc["profile_used"]
        if not pc["matched"]:                                 # 補充 3：文件庫沒有這一系、這一年的版本
            used = pc["profile_used"] or {}
            if en:
                text = EN["no_cohort"].format(dept=used.get("department"), year=used.get("entry_year"))
                step = {**EN["no_cohort_step"], "basis": None, "confirmed": False}
            else:
                text = f"文件庫裡沒有 {used.get('department')}・{used.get('entry_year')} 學年度入學的修業規則，系統無法回答，也不會拿其他年度或其他系所的版本代替。"
                step = {"step": "到系網下載該學年度入學的修業規則，或向系辦詢問", "who": "系辦", "basis": None, "confirmed": False}
            return {**out, "coverage": "沒有規定", "answer": text, "sources": [], "outdated_warnings": [], "next_steps": [step]}
    warnings = qa_llm.outdated_warnings(found, lang)
    if role == "staff" and not found["results"]:              # 職員：沒有職員要做事的段落 → 不猜，不拿學生、教師的規定回答
        return {**out, "coverage": "沒有規定", "answer": EN["no_staff"] if en else "文件庫目前沒有適用職員的規定，系統無法回答，也不會拿學生或教師的規定代替。",
                "sources": [], "next_steps": [{**EN["no_staff_step"], "basis": None, "confirmed": False} if en else dict(NO_STAFF_RULE)],
                "outdated_warnings": []}
    if not found["results"] and not found["outdated"]:        # 文件庫找不到相關段落，不用問 AI
        return {**out, "coverage": "沒有規定", "answer": EN["nothing"] if en else "目前系統裡的文件沒有提到這件事，系統無法告訴你規定是什麼。",
                "sources": [], "next_steps": [{**EN["no_rule_step"], "basis": None, "confirmed": False} if en else NO_RULE],
                "outdated_warnings": []}
    call_llm = _llm(call_llm)
    ans, problems = None, None
    for _ in range(2):                                        # 引用不在原文、格式壞掉 → 把問題告訴 AI 重寫一次
        raw = await asyncio.to_thread(call_llm, qa_llm.build_prompt(question, found, profile, problems, lang, query))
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
        ans["answer"] = ans["answer"].rstrip() + (EN["unsure"] if en else "（系統無法確認原文出處，請自行查閱原文。）")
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
            "trace": tc.trace + [{"agent": "Retrieval Agent", "notes": notes + found.get("notes", [])}]}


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