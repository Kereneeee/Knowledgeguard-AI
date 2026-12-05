"""把 Agent 的結果轉成隊友前端／grade.py 要的格式（app_system2.py 的「後端回傳格式」）。
輸出：{case_id, system, status, error, documents, final_verdict, findings, trace}"""
import json, os, re
from agents import LABELS_ZH

PRIORITY = ["Outdated", "Contradiction", "Ambiguous", "Insufficient", "Consistent"]  # 整組結論取最嚴重的
DOC_FIELDS = ("doc_id", "file", "title", "issuer", "level", "date", "term", "date_text")


def documents(pk):
    """documents 欄位直接用 document_parser 的結果（內文沒寫的欄位就是 null，不拿日期補學期）。"""
    return [{**{k: pk.docs[d].get(k) for k in DOC_FIELDS},
             "injection_detected": bool(pk.docs[d].get("injection_detected")) or any(f["doc"] == d for f in pk.flags)}
            for d in (pk.doc_a, pk.doc_b) if d in pk.docs]


def _trace(trace):
    return [{"step": i + 1, "agent": t["agent"], "tool": t["tool"],
             "summary": json.dumps(t["args"], ensure_ascii=False)[:80]} for i, t in enumerate(trace)]


def to_format1(pk, report, trace, case_id=None, status="ok", error=None):
    """規則版 Verification 的結果。pk=這組文件的 Packet；report=Integration 後屬於這組的 findings；trace=工具呼叫紀錄。"""
    findings = []
    for f in report:
        if not f["sources"]:
            continue
        sa, sb = f["sources"]
        mk = lambda s: {"doc_id": s["doc_id"], "location": s["location"], "text": s["text"],
                        "rule": pk.rules.get(s["passage"])}            # rule 原樣放進來；沒拆出來就是 null
        auth = f.get("prevails")
        findings.append({"topic": f["topic"], "result": f["label"], "authoritative": auth,
                         "authority_basis": ("版本新舊" if f["label"] == "Outdated" else "效力層級") if auth else None,
                         "a": mk(sa), "b": mk(sb), "reason": f["reason"],
                         "evidence_quotes": f["quotes"], "suggestion": "",
                         "checks": {"evidence_cited": bool(f["quotes"]) and f["label"] != "Insufficient",
                                    "label_matches_reason": True,
                                    "injection_detected": bool(pk.flags)},
                         "warnings": f.get("warnings", [])})
    top = min((x["result"] for x in findings), key=PRIORITY.index, default="Insufficient")
    best = next((x for x in findings if x["result"] == top), None)
    fv = {"result": top, "summary": best["reason"] if best else "找不到講同一件事的段落",
          "authoritative": best["authoritative"] if best else None,
          "authority_basis": best["authority_basis"] if best else None,
          "warnings": sorted({w for x in findings for w in x["warnings"]})}
    return {"case_id": case_id, "system": "system2", "status": status, "error": error,
            "documents": documents(pk), "final_verdict": fv if status == "ok" else None,
            "findings": findings, "trace": _trace(trace)}


def tidy(text):
    """摘要是好幾句理由用「；」接起來的，每句理由本來就以「。」結尾，接起來會變成「。；」。重複的標點只留後面那個。"""
    return re.sub(r"[。，、；]\s*(?=[；。])", "", text or "")


def to_format1_llm(pk, findings, trace, case_id=None, status="ok", error=None):
    """Verification 用 LLM 版（findings 已是格式一）時的整組輸出，final_verdict 用珮君的 final_verdict()。"""
    from verification_agent import final_verdict
    findings = [{k: v for k, v in f.items() if k != "pair"} for f in findings]
    fv = final_verdict(findings)
    fv["summary"] = tidy(fv["summary"])
    return {"case_id": case_id, "system": "system2", "status": status, "error": error,
            "documents": documents(pk), "final_verdict": fv, "findings": findings,
            "trace": _trace(trace)}


def write_case(data, out_dir="results_system2"):
    os.makedirs(out_dir, exist_ok=True)
    p = os.path.join(out_dir, f"case_{int(data['case_id']):02d}.json")
    json.dump(data, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return p
