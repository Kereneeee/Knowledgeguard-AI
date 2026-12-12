"""LLM 版 Verification Agent：判斷交給珮君的 verification_agent.verify_pair（Gemini），
新舊／層級比較和引用檢查都透過 MCP 工具（version_date_compare、evidence_check）。
用法：run_all(..., ver=LLMVerificationAgent(call_llm))   # call_llm 傳 kg_core 的 call_llm"""
import asyncio
from agents import VerificationAgent, split_pid


def _drop_same(warnings: list) -> list:
    """前面的程式檢查已經說過「引用跟原文對不上」，這裡要講同一件事，就把舊的那一句拿掉（其他原因保留）"""
    out = []
    for w in warnings:
        head, sep, body = w.partition("需人工確認：")
        if sep and "跟原文對不上" in body:
            rest = [x for x in body.split("；") if "跟原文對不上" not in x]
            if rest:
                out.append(head + sep + "；".join(rest))
        elif "跟原文對不上" not in w:
            out.append(w)
    return out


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
        docs = {d: dict(pk.docs[d]) for d in (pk.doc_a, pk.doc_b)}   # 複製一份，補文件開頭時不會改到 pk.docs
        for d in docs:                              # 補上「文件開頭」（系所名稱、主旨），判適用範圍不同時要用
            if "header" not in docs[d] or "full_text" not in docs[d]:
                head, full = await self._doc_text(tc, d)
                docs[d].setdefault("header", head)
                docs[d].setdefault("full_text", full)   # 全文：給珮君的 doc_relation 看兩份校規有沒有授權關係（不放進指令）
        for a, b in pk.matches:
            f = await asyncio.to_thread(self.va.verify_pair, self._pair(pk, a, b), docs, self.call_llm, cmp)
            f["topic"] = f.get("topic") or pk.match_info.get((a, b), {}).get("topic")
            tc.trace.append({"pair": pk.pair_id, "agent": self.name, "tool": "verify_pair",
                             "args": {"pair": [a, b], "result": f["result"]}})
            await self._evidence(tc, f, a, b, pk)
            pk.findings.append(f)
        if all(f["result"] == "Insufficient" for f in pk.findings):
            pk.need = "每一組段落都證據不足"

    async def _doc_text(self, tc, doc_id):
        """向 document_parser 拿這份文件的「文件開頭」和全文；拿不到就回空字串"""
        try:
            parsed = await tc.call(self.name, "document_parser", doc_id=doc_id)
        except Exception:
            return "", ""
        ps = parsed.get("passages", [])
        head = next((p for p in ps if p.get("kind") == "header"), None)
        return (head["text"] if head else ""), "".join(p.get("text", "") for p in ps)

    async def _header(self, tc, doc_id):
        """向 document_parser 拿這份文件的「文件開頭」（kind == "header" 那段）；拿不到就回空字串"""
        try:
            parsed = await tc.call(self.name, "document_parser", doc_id=doc_id)
        except Exception:
            return ""
        head = next((p for p in parsed.get("passages", []) if p.get("kind") == "header"), None)
        return head["text"] if head else ""

    async def _evidence(self, tc, f, a, b, pk):
        """再用 MCP 的 evidence_check 檢查一次理由的引用；找不到、或判一致以外的結果卻引文件開頭，就降成證據不足。
        引用 context（特別規定）裡的句子也算原文，所以 context 的段落也一起給。"""
        if f["result"] == "Insufficient" or not f.get("evidence_quotes"):
            return
        ids = [a, b] + [f"{split_pid(p)[0]}:{c['location']}" for p in (a, b) for c in pk.context.get(p, [])]
        chk = await tc.call(self.name, "evidence_check", quotes=f["evidence_quotes"], passage_ids=list(dict.fromkeys(ids)))
        header_q = chk.get("header_quotes") or []    # 只在「文件開頭」找到的句子（標題、主旨…）
        if chk["supported"] is not False and (not header_q or f["result"] == "Consistent"):
            return                                   # 都找得到；引文件開頭只用在判「適用範圍不同」→ 接受
        if chk["supported"] is False:
            bad = "、".join(f"「{q}」" for q in chk.get("unsupported_quotes", []))
            why = f"AI 引用的 {bad} 跟原文對不上（例如少了括號裡的字）"
        else:                                        # 判矛盾、過期等，卻拿文件開頭當證據
            bad = "、".join(f"「{q}」" for q in header_q)
            why = f"AI 引用的 {bad} 只在文件標題或文件開頭，不能當作段落內容的證據"
        zh = {"Contradiction": "矛盾", "Outdated": "過期", "Ambiguous": "模糊", "Consistent": "一致"}.get(f["result"], f["result"])
        f["warnings"] = _drop_same(f.get("warnings", [])) + [f"{why}，原本判{zh}，改為證據不足，需人工確認"]
        f["result"], f["authoritative"], f["authority_basis"] = "Insufficient", None, None
        f.setdefault("checks", {})["evidence_cited"] = False