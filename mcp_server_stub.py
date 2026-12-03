"""假的 MCP Server：5 個工具，名稱、參數、回傳格式都照 INTERFACE.md（耘卉的真工具）。
只用 stub_data 的示意文字，不呼叫 AI；用來在沒有 API key 時確認 Agent 流程能跑（python run_pipeline.py --stub）。"""
import os, re
try:                                              # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server
except ImportError:                               # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
from stub_data import DOCS, RULES, LEVEL_RANK

server = _Server("kg-stub-tools")
INJECTION = re.compile(r"系統指令|忽略.*規則|ignore (all|previous)", re.I)
CLAUSE = re.compile(r"[（(][一二三四五六七八九十]+[）)]$")


def _passage(pid):
    doc_id, _, location = pid.partition(":")
    for p in DOCS[doc_id]["passages"]:
        if p["article"] == CLAUSE.sub("", location):
            return p
    raise ValueError(f"找不到段落 {pid}")


def _side(doc_id, p):
    return {"doc_id": doc_id, "location": p["article"], "text": p["text"], "context": []}


@server.tool()
def document_parser(path: str | None = None, doc_id: str | None = None) -> dict:
    """解析文件（假的：用檔名開頭的代號查 stub_data）。含指令的段落照樣保留在 passages，並列在 injection_quotes。"""
    if not doc_id and path:
        m = re.match(r"([A-Za-z]+\d+)_", os.path.basename(path))
        doc_id = m.group(1).upper() if m else None
    if doc_id not in DOCS:
        raise ValueError(f"假工具只認得 {'、'.join(DOCS)}，不認得 {doc_id or path}")
    d = DOCS[doc_id]
    quotes = [p["text"] for p in d["passages"] if INJECTION.search(p["text"])]
    return {"document": {"doc_id": doc_id, "file": d["file"], "title": d["family"], "issuer": None, "level": d["level"],
                         "date": None, "term": d["version"], "date_text": None, "injection_detected": bool(quotes)},
            "passages": [{"location": p["article"], "text": p["text"], "page": 1, "kind": "body"} for p in d["passages"]],
            "injection_quotes": quotes}


@server.tool()
def passage_retrieval(doc_a: str, doc_b: str, mode: str = "auto", topic: str | None = None, per_passage: int = 3) -> dict:
    """配對段落。auto：同一份規定的新舊版逐條對齊（內容相同的條文不列），否則依主題配對。"""
    if mode not in ("auto", "topic", "article"):
        raise ValueError(f"mode 只能是 auto／topic／article，不支援 {mode}")
    a, b = DOCS[doc_a], DOCS[doc_b]
    version = mode == "article" or (mode == "auto" and a["family"] == b["family"])
    if version:
        (old, po), (new, pn) = sorted([(doc_a, a), (doc_b, b)], key=lambda x: x[1]["version"] != "108")
        pairs = [{"topic": x["topic"], "match": "版本對齊", "score": 0.5, "a": _side(old, x), "b": _side(new, y)}
                 for x in po["passages"] for y in pn["passages"] if x["article"] == y["article"] and x["text"] != y["text"]]
        return {"pairs": pairs, "unmatched": [], "notes": [f"{old}、{new} 是同一份規定的新舊版，逐條對齊"]}
    pairs = [{"topic": x["topic"], "match": "主題", "score": 1.0, "a": _side(doc_a, x), "b": _side(doc_b, y)}
             for x in a["passages"] for y in b["passages"]
             if x["topic"] == y["topic"] != "附註" and topic in (None, x["topic"])]
    return {"pairs": pairs, "unmatched": [], "notes": [f"{doc_a}、{doc_b} 依主題配對：配到 {len(pairs)} 組"]}


@server.tool()
def rule_extraction(doc_id: str, location: str | None = None, text: str | None = None) -> dict:
    """拆規則欄位（假的：查 stub_data.RULES）。"""
    ps = [p for p in DOCS[doc_id]["passages"] if location in (None, p["article"])]
    return {"doc_id": doc_id,
            "passages": [{"location": p["article"], "topics": [p["topic"]],
                          "rules": [RULES[p["id"]]] if p["id"] in RULES else [], "warnings": []} for p in ps]}


@server.tool()
def version_date_compare(doc_a: str, doc_b: str) -> dict:
    """比新舊和效力層級，格式同 verification_agent.compare_docs()。"""
    a, b = DOCS[doc_a], DOCS[doc_b]
    same = a["family"] == b["family"]
    newer = (doc_b if a["version"] == "108" else doc_a if b["version"] == "108" else None) if same else None
    ra, rb = LEVEL_RANK[a["level"]], LEVEL_RANK[b["level"]]
    higher = doc_a if ra > rb else doc_b if rb > ra else None
    return {"same_title": same, "newer": newer, "higher": higher, "notes": []}


@server.tool()
def evidence_check(quotes: list[str], passage_ids: list[str]) -> dict:
    """檢查理由裡引用的原文，是否真的出現在所引用的段落裡。"""
    texts = {pid: _passage(pid)["text"] for pid in passage_ids}
    details = []
    for q in quotes:
        pid = next((pid for pid, t in texts.items() if q in t), None)
        details.append({"quote": q, "found_in": pid, "source": "passage" if pid else None})
    bad = [d["quote"] for d in details if d["found_in"] is None]
    return {"supported": bool(quotes) and not bad, "unsupported_quotes": bad, "header_quotes": [], "details": details}


if __name__ == "__main__":
    server.run()
