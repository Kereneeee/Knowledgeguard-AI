"""給廖珮君前端用的兩個函式（DATA_MODE="backend" 時呼叫）。
  analyze(docs)              docs = [(檔名, bytes), ...]（2 份）→ 格式一（文件檢查）
  answer(question, profile)                                  → 格式二（學生問答）
analyze 走完整的 MCP 流程（run_pipeline：kg_tools.server＋Gemini 判斷），需要環境變數 GEMINI_API_KEY。
上傳的檔案先寫成暫存檔再把路徑交給 document_parser；代號一律由工具編 D1、D2…（不看檔名，免得「S1_…」蓋掉資料庫裡的參考文件 S1）。"""
import asyncio, os, re, tempfile, unicodedata
import run_pipeline
from stub_data import DOCS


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
        return out
    except Exception as e:                                   # 後端出錯一律回 status=error，網頁會顯示
        return _err(_why(e))


def _why(e):
    """把錯誤寫成看得懂的一句話。MCP 連線出錯時會包成 ExceptionGroup（只寫「1 sub-exception」），
    要拆開才看得到真正的原因，例如工具伺服器啟動失敗、某個套件被擋。"""
    while hasattr(e, "exceptions") and e.exceptions:         # ExceptionGroup 可能一層包一層
        e = e.exceptions[0]
    return f"{type(e).__name__}: {e}"


# 答案會因「系所、入學學年度」不同的題目關鍵字（修業規則每系每年度各有一份，同時有效）
PROFILE_KEYS = ["畢業學分", "畢業門檻", "英文門檻", "英文畢業", "必修", "修業", "畢業"]
DEPTS = ["資訊管理學系", "其他系所"]
YEARS = [str(y) for y in range(108, 115)]
HAVE = {("資訊管理學系", "111"), ("資訊管理學系", "113")}     # 文件庫目前有的修業規則（前端示範資料）


def answer(question, profile=None):
    """學生問答。profile = {"department": ..., "entry_year": ...}（可為 None 或缺欄位）。
    目前只有骨架：反問（need_info）和「沒有規定」會做；找得到規定時要等真檢索＋LLM。"""
    q = _norm(question)
    profile = profile or {}
    dept, year = profile.get("department"), profile.get("entry_year")
    if any(k in q for k in PROFILE_KEYS):                     # 答案會因系所／年度不同
        if not (dept and year):                               # profile 不齊 → 不猜，反問
            return {"question": question, "status": "need_info", "error": None,
                    "ask": {"text": "修業規則依「系所」和「入學學年度」有不同版本，畢業門檻可能不一樣。請問你是哪一系、哪一學年度入學的？",
                            "fields": [{"key": "department", "label": "系所", "options": DEPTS},
                                       {"key": "entry_year", "label": "入學學年度", "options": YEARS}]}}
        used = {"department": dept, "entry_year": year}
        if (dept, year) not in HAVE:                          # 沒有那一系那一年的版本 → 不能拿別年度的回答
            return {"question": question, "status": "ok", "error": None, "coverage": "沒有規定", "profile_used": used,
                    "answer": f"文件庫裡沒有 {dept}・{year} 學年度入學的修業規則，系統無法回答，也不會拿其他年度的版本代替。",
                    "sources": [],
                    "next_steps": [{"step": "到系網下載該學年度入學的修業規則，或向系辦詢問", "who": "系辦",
                                    "basis": None, "confirmed": False}],
                    "outdated_warnings": []}
        return {"question": question, "status": "error", "profile_used": used,
                "error": "有這一版修業規則，但還沒接上真檢索與 LLM 來回答", "coverage": None, "answer": None,
                "sources": [], "next_steps": [], "outdated_warnings": []}
    hits = [(d, p) for d, v in DOCS.items() for p in v["passages"]
            if p["topic"] != "附註" and (p["topic"] in q or any(k in q for k in re.findall(r"[\u4e00-\u9fff]{2,4}", p["topic"])))]
    if not hits:
        return {"question": question, "status": "ok", "error": None, "coverage": "沒有規定",
                "answer": "目前系統裡的文件沒有提到這件事，系統無法告訴你規定是什麼。",
                "sources": [],
                "next_steps": [{"step": "向承辦單位詢問是否有相關規定或能否專案申請", "who": "承辦單位",
                                "basis": None, "confirmed": False}],
                "outdated_warnings": []}
    return {"question": question, "status": "error", "error": "學生問答還沒接上真檢索與 LLM（目前只有假資料），請先用 mock 模式",
            "coverage": None, "answer": None, "sources": [], "next_steps": [], "outdated_warnings": []}