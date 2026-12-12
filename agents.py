"""4 個 Agent。每個 Agent 都是 MCP Client：只透過 ToolClient.call() 呼叫 MCP Server 的工具（參數和回傳格式見 INTERFACE.md）。
Context Management：Agent 之間只傳「Packet」（段落代號＋被選中的段落原文＋規則欄位），不傳整份文件。
分工（INTERFACE.md 第 5 節）：工具負責找出所有該比的候選段落；Agent 決定哪些送去判斷、長段落只送最相關的一款。"""
import json, re, unicodedata
from dataclasses import dataclass, field
from retrieval_real import narrow, pick_topic_pairs

LABELS_ZH = {"Contradiction": "矛盾", "Outdated": "過期", "Ambiguous": "模糊",
             "Insufficient": "證據不足", "Consistent": "一致", "ERROR": "工具錯誤"}
MAX_FINDINGS = 3          # 每組文件最多送幾組段落去判斷（被檢查那份每段最多一組，依分數取前 3）；例外條款補送的另外加，不算在內
RETRY_PER_PASSAGE = 6     # 證據不足重找時，passage_retrieval 每段多給幾組候選
CLAUSE = re.compile(r"[（(][一二三四五六七八九十]+[）)]$")   # 段落代號後面的款，例如「第三點(一)」


def _norm(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


def _sim(a, b):
    """兩段文字的字元 bigram 重疊比例（0～1），只拿來挑 rule、判斷情境是否完全無關。"""
    A, B = ({t[i:i + 2] for i in range(len(t) - 1)} for t in (_norm(a), _norm(b)))
    return len(A & B) / len(A | B) if A and B else 0.0


def split_pid(pid):
    """"S6:第三點(一)" → ("S6", "第三點(一)")"""
    doc_id, _, location = pid.partition(":")
    return doc_id, location


class ToolError(Exception):
    """MCP 工具回傳錯誤（例如文件沒解析過、沒有 API key）。訊息只留工具本身寫的那句（網頁會直接顯示）。"""


MCP_PREFIX = re.compile(r"^\s*(Error executing tool \w+:\s*)+")   # MCP 套件在工具的錯誤訊息前加的字


class ToolClient:
    """包住 MCP ClientSession，並記錄每次工具呼叫（給報告的 Agent 流程用）。pair＝目前在處理哪一組。"""
    def __init__(self, session):
        self.session, self.trace, self.pair = session, [], None

    async def call(self, agent: str, tool: str, **args) -> dict:
        res = await self.session.call_tool(tool, args)
        text = "".join(getattr(c, "text", "") for c in res.content)
        if getattr(res, "isError", False) or getattr(res, "is_error", False):
            raise ToolError(MCP_PREFIX.sub("", text)[:200])
        try:
            data = json.loads(text)
        except json.JSONDecodeError:                 # 工具回傳的不是 JSON，多半是例外訊息
            raise ToolError(f"{tool}: {text[:200]}")
        self.trace.append({"pair": self.pair, "agent": agent, "tool": tool, "args": args})
        return data


@dataclass
class Packet:
    """一組文件在 4 個 Agent 之間傳遞的內容（Context Management 的實體）。"""
    pair_id: str
    doc_a: str | None                                 # 文件代號；網頁上傳、檔名沒有代號時是 None，由工具編 D1、D2
    doc_b: str | None
    paths: dict = field(default_factory=dict)         # "a"／"b" → 檔案路徑（第一次解析要給）
    docs: dict = field(default_factory=dict)          # 文件代號 → document_parser 的 document 欄位（不含全文）
    passage_text: dict = field(default_factory=dict)  # 段落代號 → 原文（只放被選中的段落；narrow 過的只有那一款）
    context: dict = field(default_factory=dict)       # 段落代號 → 同文件裡的特別規定、但書 [{location, text}]（工具給的，原樣傳給 Verification）
    match_mode: str = "auto"
    per_passage: int = 3
    matches: list = field(default_factory=list)       # [(段落代號A, 段落代號B)]
    match_info: dict = field(default_factory=dict)    # (A, B) → {topic, match, score}
    unmatched: list = field(default_factory=list)     # 新舊版裡被刪除／新增的條文
    rules: dict = field(default_factory=dict)         # 段落代號 → rule（5 個欄位）或 None
    quotes: dict = field(default_factory=dict)        # 段落代號 → 那條 rule 的原文依據
    cmp: dict | None = None                           # version_date_compare 的結果
    flags: list = field(default_factory=list)         # 文件裡偵測到的指令（只記錄，不執行）
    findings: list = field(default_factory=list)
    notes: list = field(default_factory=list)         # 工具的說明、重找的原因
    need: str | None = None                           # Verification 要求 Retrieval 重找的原因
    identical: str | None = None                      # 兩份文件段落完全相同時，passage_retrieval 的說明（不用判斷、不重找）


class RetrievalAgent:
    name = "Retrieval Agent"

    def __init__(self):
        self._passages = {}                           # 文件代號 → 全部段落（只留在這個 Agent，不放進 Packet）

    async def run(self, tc: ToolClient, pk: Packet):
        ids = []
        for side, d in (("a", pk.doc_a), ("b", pk.doc_b)):
            args = {k: v for k, v in (("path", pk.paths.get(side)), ("doc_id", d)) if v}
            parsed = await tc.call(self.name, "document_parser", **args)
            doc = parsed["document"]
            ids.append(doc["doc_id"])
            pk.docs[doc["doc_id"]] = doc
            self._passages[doc["doc_id"]] = [p for p in parsed["passages"] if p.get("kind", "body") == "body"]   # 文件開頭不配對
            pk.flags += [{"doc": doc["doc_id"], "text": q} for q in parsed.get("injection_quotes", [])]
        pk.doc_a, pk.doc_b = ids
        await self.match(tc, pk)

    async def match(self, tc: ToolClient, pk: Packet):
        r = await tc.call(self.name, "passage_retrieval", doc_a=pk.doc_a, doc_b=pk.doc_b,
                          mode=pk.match_mode, per_passage=pk.per_passage)
        pk.unmatched = r.get("unmatched", [])
        pk.notes += r.get("notes", [])
        pk.identical = next((n for n in r.get("notes", []) if "段落內容完全相同" in n), None)
        version = [p for p in r["pairs"] if p["match"] in ("版本對齊", "版本刪除")]
        chosen = self._version(version) if version else self._topic(r["pairs"], pk)
        pk.matches, pk.match_info, pk.passage_text, pk.context = [], {}, {}, {}
        for p in chosen:
            a, b = (f"{p[s]['doc_id']}:{p[s]['location']}" for s in ("a", "b"))
            pk.matches.append((a, b))
            pk.match_info[(a, b)] = {"topic": p.get("topic"), "match": p["match"], "score": p.get("score")}
            pk.passage_text[a], pk.passage_text[b] = p["a"]["text"], p["b"]["text"]
            pk.context[a], pk.context[b] = p["a"].get("context") or [], p["b"].get("context") or []

    def _version(self, pairs):
        """新舊版：工具已經只列出有改、被刪的條文（a＝舊版、b＝新版），依條文順序取前幾組。"""
        order = {(d, p["location"]): i for d, ps in self._passages.items() for i, p in enumerate(ps)}
        pairs = sorted(pairs, key=lambda p: order.get((p["a"]["doc_id"], p["a"]["location"]), 10 ** 6))
        return [{**p, "a": {**p["a"], "text": _strip(p["a"]["text"])}, "b": {**p["b"], "text": _strip(p["b"]["text"])}}
                for p in pairs[:MAX_FINDINGS]]

    def _anchor_a(self, pk):
        """被檢查的那份（每段只留一組的那份）要固定，不能看上傳順序。
        原本規則不變：段落少的那份。只有段落數一樣時（例如 S1、R2 都是 9 段），才改看層級低的那份，再一樣就看標題，
        不再因為誰先上傳就換人（12/12 實測：R2+S1 和 S1+R2 配出不同的段落）"""
        from verification_agent import LEVEL_RANK
        na, nb = len(self._passages[pk.doc_a]), len(self._passages[pk.doc_b])
        if na != nb:
            return na < nb
        ra, rb = (LEVEL_RANK.get(pk.docs.get(d, {}).get("level"), 0) for d in (pk.doc_a, pk.doc_b))
        if ra != rb:
            return ra < rb
        return (pk.docs.get(pk.doc_a, {}).get("title") or "") <= (pk.docs.get(pk.doc_b, {}).get("title") or "")

    def _topic(self, pairs, pk):
        """不同文件：重新排序工具給的候選，每段只留最相關的一組；長段落只送跟對方最像的那一款。"""
        out = []
        anchor_a = self._anchor_a(pk)
        for score, p in pick_topic_pairs(pairs, self._passages[pk.doc_a], self._passages[pk.doc_b], pk.doc_a,
                                         k=MAX_FINDINGS, anchor_a=anchor_a):
            sides = {}
            for me, other in (("a", "b"), ("b", "a")):     # 對方的 context（特別規定）也算進去，例外條款才挑得到對的那一款
                ref = p[other]["text"] + "".join(c["text"] for c in p[other].get("context") or [])
                text, mark = narrow(_strip(p[me]["text"]), _strip(ref))
                sides[me] = {**p[me], "text": text, "location": p[me]["location"] + (mark or "")}
            out.append({**p, **sides, "score": score})
        return out

    async def search_again(self, tc: ToolClient, pk: Packet):
        """Verification 說證據不足時的回圈：改用主題配對、每段多給幾組候選再找一次。"""
        pk.notes.append(f"重找（{pk.need}）：改用主題配對，每段最多 {RETRY_PER_PASSAGE} 組候選")
        pk.match_mode, pk.per_passage, pk.need = "topic", RETRY_PER_PASSAGE, None
        await self.match(tc, pk)


def _strip(text):
    return re.sub(r"\s+", "", text or "")


class ExtractionAgent:
    """每份文件只呼叫一次 rule_extraction（整份一起拆，比每段各呼叫一次省 AI 額度），再依段落挑一條 rule。"""
    name = "Extraction Agent"

    def __init__(self):
        self._by_doc = {}                             # 文件代號 → {位置: [{"rule", "quote"}]}

    async def run(self, tc: ToolClient, pk: Packet):
        for d in (pk.doc_a, pk.doc_b):
            if d in self._by_doc:
                continue
            try:
                r = await tc.call(self.name, "rule_extraction", doc_id=d)
                self._by_doc[d] = {p["location"]: p.get("rules") or [] for p in r["passages"]}
            except ToolError as e:                    # 沒有 API key 或額度用完：rule 填 null，Verification 照樣能判斷
                self._by_doc[d] = {}
                pk.notes.append(f"{d} 的規則欄位沒有拆出來，rule 填 null（{e}）")
        pk.rules, pk.quotes = {}, {}
        for a, b in pk.matches:
            for me, other in ((a, b), (b, a)):
                pk.rules[me], pk.quotes[me] = self.pick(me, pk.passage_text.get(me, ""), pk.passage_text.get(other, ""))

    def pick(self, pid, own_text, other_text):
        """一段拆出好幾條 rule 時（INTERFACE.md 第 3 節）：挑 quote 跟對方段落最像的那條；
        只送其中一款時，先只看 quote 在那一款裡的；沒有 rule 就回 (None, None)。"""
        doc_id, location = split_pid(pid)
        rules = self._by_doc.get(doc_id, {}).get(CLAUSE.sub("", location), [])
        inside = [r for r in rules if r.get("quote") and _norm(r["quote"]) in _norm(own_text)]
        rules = inside or rules
        if not rules:
            return None, None
        best = max(rules, key=lambda r: _sim(r.get("quote"), other_text))
        return best.get("rule"), best.get("quote")


class VerificationAgent:
    """規則版判斷（不用 AI；假工具示範、或沒有 API key 時用）。順序：情境 → 是否模糊 → 內容是否相同 → 新舊版 → 效力層級。"""
    name = "Verification Agent"

    async def compare(self, tc: ToolClient, pk: Packet) -> dict:
        if pk.cmp is None:
            pk.cmp = await tc.call(self.name, "version_date_compare", doc_a=pk.doc_a, doc_b=pk.doc_b)
        return pk.cmp

    async def run(self, tc: ToolClient, pk: Packet):
        pk.findings = []
        cmp = await self.compare(tc, pk)
        if not pk.matches:
            pk.need = "找不到講同一件事的段落"
            return
        for a, b in pk.matches:
            label, why = self._judge(pk.rules.get(a), pk.rules.get(b), cmp)
            pk.findings.append(await self._checked(tc, pk, a, b, label, why, cmp))
        if all(f["label"] == "Insufficient" for f in pk.findings):
            pk.need = "每一組段落都證據不足"

    def _judge(self, ra, rb, cmp):
        if not ra or not rb:
            return "Insufficient", "有一邊沒有拆出規則欄位，無法比對"
        sa, sb = ra.get("situation"), rb.get("situation")
        if sa and sb and _sim(sa, sb) == 0:           # AI 寫的情境是自由文字，只有完全沒有共同字詞才算不同情境
            return "Consistent", f"適用情境不同（{sa} vs {sb}），兩條規定並不衝突"
        if ra.get("value") is None or rb.get("value") is None:
            return "Ambiguous", "其中一條沒有明確數值"
        if (_norm(ra["value"]), ra.get("approver")) == (_norm(rb["value"]), rb.get("approver")):
            return "Consistent", "兩條規定的數值與核准人相同"
        diff = f"{ra['value']}（{ra.get('approver') or '—'}）vs {rb['value']}（{rb.get('approver') or '—'}）"
        if cmp.get("same_title") and cmp.get("newer"):
            return "Outdated", f"同一份規定的新舊版，{cmp['newer']} 較新：{diff}"
        return "Contradiction", f"數值或核准人不同：{diff}"

    async def _checked(self, tc, pk, a, b, label, why, cmp):
        """Evidence Check：rule 的原文依據要真的在段落裡，沒有就降成「證據不足」。"""
        quotes = [q for q in (pk.quotes.get(a), pk.quotes.get(b)) if q]
        if label != "Insufficient":
            chk = await tc.call(self.name, "evidence_check", quotes=quotes, passage_ids=[a, b])
            if chk["supported"] is not True:          # null＝只在文件開頭找到，規則版不接受
                label, why = "Insufficient", "理由引用的原文在段落中找不到，已拒絕"
        prevails = cmp.get("newer") if label == "Outdated" else cmp.get("higher") if label == "Contradiction" else None
        return self._f(pk, a, b, label, why, quotes=quotes, prevails=prevails)

    def _f(self, pk, a, b, label, why, quotes=(), prevails=None):
        def src(pid):
            doc_id, location = split_pid(pid)
            return {"doc_id": doc_id, "location": location, "passage": pid, "text": pk.passage_text.get(pid, "")}
        return {"pair": pk.pair_id, "topic": pk.match_info.get((a, b), {}).get("topic"),
                "label": label, "label_zh": LABELS_ZH[label], "reason": why, "quotes": list(quotes),
                "prevails": prevails, "sources": [src(a), src(b)] if a else []}


class IntegrationAgent:
    """合併重複結果（改善項目 6）。同一組文件＋同主題＋同標籤＋同段落只留一筆。"""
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
                key = (f["pair"], f["topic"], f["label"], tuple(s["passage"] for s in f["sources"]))
                if key in seen:
                    continue
                seen.add(key)
                if pk.flags:
                    f = {**f, "warnings": [f"文件 {x['doc']} 含指令性文字，已當作資料處理、未執行：{x['text']}" for x in pk.flags]}
                out.append(f)
        return out
