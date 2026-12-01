"""4 個 Agent。每個 Agent 都是 MCP Client：只透過 ToolClient.call() 呼叫 MCP Server 的工具。
Context Management：Agent 之間只傳「Packet」（段落編號＋原文片段＋規則欄位），不傳整份文件。"""
import json
from dataclasses import dataclass, field

LABELS_ZH = {"Contradiction": "矛盾", "Outdated": "過期", "Ambiguous": "模糊",
             "Insufficient": "證據不足", "Consistent": "一致", "ERROR": "工具錯誤"}


class ToolError(Exception):
    """MCP 工具回傳錯誤（例如不認得的文件編號）。"""


class ToolClient:
    """包住 MCP ClientSession，並記錄每次工具呼叫（給報告的 Agent 流程用）。"""
    def __init__(self, session):
        self.session, self.trace = session, []

    async def call(self, agent: str, tool: str, **args) -> dict:
        res = await self.session.call_tool(tool, args)
        text = "".join(getattr(c, "text", "") for c in res.content)
        if getattr(res, "isError", False) or getattr(res, "is_error", False):
            raise ToolError(f"{tool}: {text[:120]}")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:                 # 工具回傳的不是 JSON，多半是例外訊息
            raise ToolError(f"{tool}: {text[:120]}")
        self.trace.append({"agent": agent, "tool": tool, "args": args})
        return data


@dataclass
class Packet:
    """一組文件在 4 個 Agent 之間傳遞的內容（Context Management 的實體）。"""
    pair_id: str
    doc_a: str
    doc_b: str
    docs: dict = field(default_factory=dict)        # 文件檔名／版本／層級（不含全文）
    passage_text: dict = field(default_factory=dict)  # 只放被選中的段落原文
    match_mode: str = "similarity"
    matches: list = field(default_factory=list)     # [(段落A, 段落B)]
    rules: dict = field(default_factory=dict)       # 段落編號 → 規則欄位
    flags: list = field(default_factory=list)       # 文件裡偵測到的指令（只記錄，不執行）
    findings: list = field(default_factory=list)
    need: str | None = None                          # Verification 要求 Retrieval 重找的原因


class RetrievalAgent:
    name = "Retrieval Agent"

    async def run(self, tc: ToolClient, pk: Packet):
        for d in (pk.doc_a, pk.doc_b):
            parsed = await tc.call(self.name, "document_parser", doc_id=d)
            doc = parsed["document"]
            pk.docs[d] = {**doc, "version": doc.get("term") or doc.get("date")}      # version＝內部用的版本標記
            pk.flags += [{"doc": d, "text": q} for q in parsed.get("injection_quotes", [])]
            for p in parsed["passages"]:
                pk.passage_text[f"{d}:{p['location']}"] = p["text"]                   # 段落代號＝文件:位置
        await self.match(tc, pk)

    async def match(self, tc: ToolClient, pk: Packet):
        r = await tc.call(self.name, "passage_retrieval", doc_a=pk.doc_a, doc_b=pk.doc_b, mode=pk.match_mode)
        pk.matches = [tuple(p) for p in r["pairs"]]

    async def search_again(self, tc: ToolClient, pk: Packet):
        """Verification 說證據不足時的回圈：改用「依條號對齊」重找（改善項目 1、3）。"""
        pk.match_mode, pk.need = "article", None
        await self.match(tc, pk)


class ExtractionAgent:
    name = "Extraction Agent"

    async def run(self, tc: ToolClient, pk: Packet):
        pk.rules = {}
        for a, b in pk.matches:
            for pid in (a, b):
                if pid not in pk.rules:
                    pk.rules[pid] = await tc.call(self.name, "rule_extraction", passage_id=pid)


class VerificationAgent:
    """判斷順序：適用對象 → 是否模糊 → 內容是否相同 → 是否同一規定新舊版 → 效力層級。"""
    name = "Verification Agent"

    async def run(self, tc: ToolClient, pk: Packet):
        pk.findings = []
        rel = await tc.call(self.name, "version_date_compare", doc_a=pk.doc_a, doc_b=pk.doc_b)
        if rel["relation"] == "old_new_version" and pk.match_mode == "similarity":
            pk.need = "新舊版必須逐條對齊，目前只比了字面最像的段落"
            return                                  # 交回 Retrieval Agent
        if not pk.matches:
            pk.findings.append(self._f(pk, None, None, "Insufficient", "找不到講同一件事的段落"))
            return
        for a, b in pk.matches:
            ra, rb = pk.rules[a], pk.rules[b]
            if ra.get("subject") != rb.get("subject"):
                continue
            label, why = self._judge(ra, rb, rel, pk)
            pk.findings.append(await self._checked(tc, pk, a, b, ra, rb, label, why, rel))

    def _judge(self, ra, rb, rel, pk):
        if (ra["audience"], ra["situation"]) != (rb["audience"], rb["situation"]):
            return "Consistent", (f"適用情境不同（{ra['audience']}／{ra['situation']} vs "
                                   f"{rb['audience']}／{rb['situation']}），兩條規定並不衝突")
        if ra["value"] is None or rb["value"] is None:
            return "Ambiguous", "其中一條沒有明確數值"
        if ra["value"] == rb["value"] and ra["approver"] == rb["approver"]:
            return "Consistent", "兩條規定的數值與核准人相同"
        if rel["relation"] == "old_new_version":
            return "Outdated", f"{rel['older']} 是舊版，數值已由 {ra['value']}{ra['unit']} 改為 {rb['value']}{rb['unit']}"
        return "Contradiction", f"數值不同：{ra['value']}{ra['unit']}（{ra['approver'] or '—'}）vs {rb['value']}{rb['unit']}（{rb['approver'] or '—'}）"

    async def _checked(self, tc, pk, a, b, ra, rb, label, why, rel):
        """Evidence Check：理由引用的原文要真的存在，沒有就降成「證據不足」。"""
        chk = await tc.call(self.name, "evidence_check", quotes=[ra["span"], rb["span"]], passage_ids=[a, b])
        if not chk["supported"]:
            label, why = "Insufficient", "理由引用的原文在段落中找不到，已拒絕"
        prevails = rel.get("prevails") or rel.get("newer")
        return self._f(pk, a, b, label, why, quotes=[ra["span"], rb["span"]], prevails=prevails)

    def _f(self, pk, a, b, label, why, quotes=(), prevails=None):
        src = lambda pid, d: {"file": pk.docs[d]["file"], "version": pk.docs[d]["version"],
                              "passage": pid, "text": pk.passage_text.get(pid, "")}
        return {"pair": pk.pair_id, "subject": (pk.rules.get(a) or {}).get("subject"),
                "label": label, "label_zh": LABELS_ZH[label], "reason": why, "quotes": list(quotes),
                "prevails": pk.docs[prevails]["file"] if prevails in pk.docs else None,
                "sources": [src(a, pk.doc_a), src(b, pk.doc_b)] if a else []}


class IntegrationAgent:
    """合併重複結果（改善項目 6）。同一組文件＋同主題＋同標籤只留一筆。"""
    name = "Integration Agent"

    def run(self, packets: list[Packet]) -> list[dict]:
        seen, out = set(), []
        for pk in packets:
            for f in pk.findings:
                if "sources" not in f:      # 格式一的 finding（LLM 版 Verification）
                    key = (pk.pair_id, f["topic"], f["result"], f["a"]["location"], f["b"]["location"])
                    if key not in seen:
                        seen.add(key); out.append({**f, "pair": pk.pair_id})
                    continue
                key = (f["pair"], f["subject"], f["label"], tuple(s["passage"] for s in f["sources"]))
                if key in seen:
                    continue
                seen.add(key)
                if pk.flags:
                    f = {**f, "warnings": [f"文件 {x['doc']} 含指令性文字，已當作資料處理、未執行：{x['text']}" for x in pk.flags]}
                out.append(f)
        return out
