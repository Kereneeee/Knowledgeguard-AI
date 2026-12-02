"""LLM 版 Verification Agent：判斷交給珮君的 verification_agent.verify_pair（Gemini），
新舊／層級比較和引用檢查都透過 MCP 工具（version_date_compare、evidence_check）。
用法：run_all(..., ver=LLMVerificationAgent(call_llm))   # call_llm 傳 kg_core 的 call_llm"""
import asyncio
from agents import VerificationAgent, split_pid


class LLMVerificationAgent(VerificationAgent):
    name = "Verification Agent"

    def __init__(self, call_llm):
        import verification_agent as va            # 珮君的檔案
        self.va, self.call_llm = va, call_llm

    def _pair(self, pk, a, b):
        def side(pid):
            doc_id, location = split_pid(pid)
            return {"doc_id": doc_id, "location": location, "text": pk.passage_text[pid], "rule": pk.rules.get(pid),
                    "context": pk.context.get(pid, [])}             # 特別規定、但書：原樣交給 verify_pair
        return {"a": side(a), "b": side(b)}

    async def run(self, tc, pk):
        pk.findings = []
        cmp = await self.compare(tc, pk)            # 格式同 compare_docs，直接傳給 verify_pair
        if not pk.matches:
            pk.need = "找不到講同一件事的段落"
            return
        docs = {d: pk.docs[d] for d in (pk.doc_a, pk.doc_b)}
        for a, b in pk.matches:
            f = await asyncio.to_thread(self.va.verify_pair, self._pair(pk, a, b), docs, self.call_llm, cmp)
            f["topic"] = f.get("topic") or pk.match_info.get((a, b), {}).get("topic")
            tc.trace.append({"pair": pk.pair_id, "agent": self.name, "tool": "verify_pair",
                             "args": {"pair": [a, b], "result": f["result"]}})
            await self._evidence(tc, f, a, b, pk)
            pk.findings.append(f)
        if all(f["result"] == "Insufficient" for f in pk.findings):
            pk.need = "每一組段落都證據不足"

    async def _evidence(self, tc, f, a, b, pk):
        """再用 MCP 的 evidence_check 檢查一次理由的引用；找不到、或拿標題當引用，就降成證據不足。
        引用 context（特別規定）裡的句子也算原文，所以 context 的段落也一起給。"""
        if f["result"] == "Insufficient" or not f.get("evidence_quotes"):
            return
        ids = [a, b] + [f"{split_pid(p)[0]}:{c['location']}" for p in (a, b) for c in pk.context.get(p, [])]
        chk = await tc.call(self.name, "evidence_check", quotes=f["evidence_quotes"], passage_ids=list(dict.fromkeys(ids)))
        if chk["supported"]:
            return
        bad = "、".join(f"「{q}」" for q in chk.get("unsupported_quotes", []))
        f["warnings"] = f.get("warnings", []) + [f"Evidence Check 找不到引用的原文 {bad}，原本判 {f['result']}，改為證據不足，需人工確認"]
        f["result"], f["authoritative"], f["authority_basis"] = "Insufficient", None, None
        f.setdefault("checks", {})["evidence_cited"] = False
