"""把 Agent 的結果轉成隊友前端／grade.py 要的格式（app_system2.py 的「後端回傳格式」）。
輸出：{case_id, system, status, error, documents, final_verdict, findings, trace}"""
import json, os
from agents import LABELS_ZH

PRIORITY = ["Outdated", "Contradiction", "Ambiguous", "Insufficient", "Consistent"]  # 整組結論取最嚴重的
LEVELS = {"校規", "處室", "系所", "系學會"}


def _doc_id(pk, file):
    return pk.doc_a if pk.docs[pk.doc_a]["file"] == file else pk.doc_b


def to_format1(pk, report, trace, case_id=None, status="ok", error=None):
    """pk=這組文件的 Packet；report=Integration 後屬於這組的 findings；trace=工具呼叫紀錄。"""
    docs = [{"doc_id": d, "file": pk.docs[d]["file"], "title": pk.docs[d].get("title", pk.docs[d]["file"]),
             "issuer": pk.docs[d].get("issuer"), "level": pk.docs[d].get("level"),
             "date": pk.docs[d].get("date"), "term": pk.docs[d].get("version"),
             "date_text": pk.docs[d].get("date_text"),
             "injection_detected": any(f["doc"] == d for f in pk.flags)} for d in (pk.doc_a, pk.doc_b)]
    findings = []
    for f in report:
        if not f["sources"]:
            continue
        sa, sb = f["sources"]
        ra, rb = pk.rules.get(sa["passage"], {}), pk.rules.get(sb["passage"], {})
        mk = lambda s, r: {"doc_id": _doc_id(pk, s["file"]), "location": s["passage"], "text": s["text"],
                           "rule": {"subject": r.get("subject"), "target": r.get("audience"),
                                    "situation": r.get("situation"),
                                    "value": f"{r.get('value')}{r.get('unit') or ''}", "approver": r.get("approver") or None}}
        auth = _doc_id(pk, f["prevails"]) if f.get("prevails") else None
        findings.append({"topic": f["subject"], "result": f["label"], "authoritative": auth,
                         "authority_basis": ("版本新舊" if f["label"]=="Outdated" else "效力層級") if auth else None, "a": mk(sa, ra), "b": mk(sb, rb), "reason": f["reason"],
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
    tr = [{"step": i + 1, "agent": t["agent"], "tool": t["tool"],
           "summary": json.dumps(t["args"], ensure_ascii=False)[:80]} for i, t in enumerate(trace)]
    return {"case_id": case_id, "system": "system2", "status": status, "error": error,
            "documents": docs, "final_verdict": fv, "findings": findings, "trace": tr}


def write_case(data, out_dir="results_system2"):
    os.makedirs(out_dir, exist_ok=True)
    p = os.path.join(out_dir, f"case_{int(data['case_id']):02d}.json")
    json.dump(data, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return p


def to_format1_llm(pk, findings, trace, case_id=None, status="ok", error=None):
    """Verification 用 LLM 版（findings 已是格式一）時的整組輸出，final_verdict 用珮君的 final_verdict()。"""
    from verification_agent import final_verdict
    base = to_format1(pk, [], trace, case_id, status, error)
    base["findings"] = findings
    base["final_verdict"] = final_verdict(findings)
    for d in base["documents"]:
        pass
    return base
