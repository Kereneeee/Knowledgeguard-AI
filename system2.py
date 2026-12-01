"""給廖珮君前端用的兩個函式（DATA_MODE="backend" 時呼叫）。
  analyze(docs)   docs = [(檔名, bytes), ...]（2 份）→ 格式一（文件檢查）
  answer(question)                                → 格式二（學生問答）
目前接的是假工具（mcp_server_stub），文件靠檔名開頭代號（S1_、R2_…）對應；真工具好了再換 run_pipeline.SERVER_CMD。"""
import asyncio, re, unicodedata
import run_pipeline
from agents import Packet, IntegrationAgent
from format1 import to_format1
from stub_data import DOCS


def _norm(s): return unicodedata.normalize("NFKC", s)      # R2 的「年」「度」編碼不同，比對前先統一


def _err(msg, **extra):
    return {"case_id": None, "system": "system2", "status": "error", "error": msg,
            "documents": [], "final_verdict": None, "findings": [], "trace": [], **extra}


def analyze(docs):
    try:
        ids = []
        for name, _data in docs:
            m = re.match(r"([A-Za-z]+\d+)_", _norm(name))
            ids.append(m.group(1).upper() if m else None)
        if len(ids) != 2 or None in ids or any(i not in DOCS for i in ids):
            return _err("目前接的是假工具，只認得檔名以 S1/R2/R1/S4/R5/S6/R7 代號開頭的文件；真的文件解析等 Document Parser 完成後接上")
        a, b = ids
        report, trace = asyncio.run(run_pipeline.run_all(None, {"D": (a, b, None)}))
        pk = run_pipeline.run_all.packets[0]
        out = to_format1(pk, [f for f in report if f["pair"] == "D"], trace, case_id=None)
        for d in out["documents"]:                          # 沒有日期和學期 → 不能比新舊，提醒人工確認
            if not d["date"] and not d["term"]:
                out["final_verdict"]["warnings"].append(f"{d['doc_id']} 沒有日期，無法判斷新舊，建議人工確認")
        return out
    except Exception as e:                                   # 後端出錯一律回 status=error，網頁會顯示
        return _err(f"{type(e).__name__}: {e}")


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
