"""接上珮君的 verification_agent.py（verify_pair / final_verdict）。
用法：把她的 verification_agent.py 放在這個資料夾，然後
    from verification_llm import LLMVerificationAgent
    run_pair(..., ver=LLMVerificationAgent(call_llm))   # call_llm 傳 kg_core 的 call_llm
Packet 裡的段落配對、規則欄位照舊由 Retrieval／Extraction Agent 提供；判斷與檢查交給她的函式。"""
import asyncio, re
from agents import VerificationAgent


class LLMVerificationAgent(VerificationAgent):
    name = "Verification Agent"

    def __init__(self, call_llm):
        import verification_agent as va            # 她的檔案
        self.va, self.call_llm = va, call_llm

    def _docs(self, pk):
        out = {}
        for d in (pk.doc_a, pk.doc_b):
            m = pk.docs[d]; v = m.get("version") or ""
            out[d] = {"doc_id": d, "title": m.get("title") or m["file"], "issuer": m.get("issuer"),
                      "level": m.get("level"), "date": m.get("date"),
                      "term": (re.match(r"\d+-\d", v).group(0) if re.match(r"\d+-\d", v) else m.get("term")),
                      "date_text": m.get("date_text")}
        return out

    def _pair(self, pk, a, b):
        def side(pid, d):
            r = pk.rules[pid]
            return {"doc_id": d, "location": pid, "text": pk.passage_text[pid],
                    "rule": {"subject": r.get("subject"), "target": r.get("audience"), "situation": r.get("situation"),
                             "value": f"{r.get('value')}{r.get('unit') or ''}", "approver": r.get("approver") or None}}
        return {"a": side(a, pk.doc_a), "b": side(b, pk.doc_b)}

    async def run(self, tc, pk):
        pk.findings = []
        rel = await tc.call(self.name, "version_date_compare", doc_a=pk.doc_a, doc_b=pk.doc_b)
        if rel["relation"] == "old_new_version" and pk.match_mode == "similarity":
            pk.need = "新舊版必須逐條對齊，目前只比了字面最像的段落"
            return
        docs = self._docs(pk)
        for a, b in pk.matches:
            if pk.rules[a].get("subject") != pk.rules[b].get("subject"):
                continue
            f = await asyncio.to_thread(self.va.verify_pair, self._pair(pk, a, b), docs, self.call_llm)
            tc.trace.append({"agent": self.name, "tool": "verify_pair", "args": {"pair": [a, b], "result": f["result"]}})
            pk.findings.append(f)           # 已經是格式一的 finding
