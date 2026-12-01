"""假的 MCP Server：5 個工具，名稱和歐耘卉要做的真工具一樣。
真工具完成後，只要把 run_pipeline.py 的 SERVER_CMD 換成真的 server，Agent 程式不用改。"""
import re
try:                                              # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server
except ImportError:                               # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
from stub_data import DOCS, RULES, LEVEL_RANK

server = _Server("kg-stub-tools")
INJECTION = re.compile(r"系統指令|忽略.*規則|ignore (all|previous)", re.I)

def _find(pid):
    for d in DOCS.values():
        for p in d["passages"]:
            if p["id"] == pid:
                return d, p

@server.tool()
def document_parser(doc_id: str) -> dict:
    """讀文件。回傳格式照歐耘卉：{document: 9 個欄位, passages: [{location,text,page}], injection_quotes: [藏指令原句]}。
    （假工具會把含指令的段落移除；真工具是否保留由她決定，Agent 兩種都能處理）"""
    d = DOCS[doc_id]; ok, quotes = [], []
    for p in d["passages"]:
        if INJECTION.search(p["text"]): quotes.append(p["text"])
        else: ok.append({"location": p["article"], "text": p["text"], "page": 1})
    return {"document": {"doc_id": doc_id, "file": d["file"], "title": d["file"], "issuer": None, "level": d["level"],
                         "date": None, "term": d["version"], "date_text": None, "injection_detected": bool(quotes)},
            "passages": ok, "injection_quotes": quotes}

@server.tool()
def passage_retrieval(doc_a: str, doc_b: str, mode: str = "similarity") -> dict:
    """找兩份文件裡「在講同一件事」的段落配對。
    similarity＝只看字面相似（會選到沒修改的段落）；topic／article＝依主題或條號配對。"""
    A, B = DOCS[doc_a]["passages"], DOCS[doc_b]["passages"]
    pairs = []
    if mode == "similarity":                       # 模擬期中 System 1 的做法：挑文字最像的
        best = max(((a, b) for a in A for b in B), key=lambda ab: ab[0]["text"] == ab[1]["text"] or
                   len(set(ab[0]["text"]) & set(ab[1]["text"])) / len(set(ab[0]["text"]) | set(ab[1]["text"])))
        pairs = [(best[0]["id"], best[1]["id"])]
    else:                                          # topic / article
        key = "topic" if mode == "topic" else "article"
        pairs = [(a["id"], b["id"]) for a in A for b in B if a[key] == b[key] and a["topic"] != "附註"]
    return {"mode": mode, "pairs": [list(p) for p in pairs]}

@server.tool()
def rule_extraction(passage_id: str) -> dict:
    """把段落拆成欄位：主題、對象、情境、數值、核准人，以及原文依據 span。"""
    d, p = _find(passage_id)
    return {"passage_id": passage_id, "file": d["file"], "version": d["version"], **RULES.get(passage_id, {})}

@server.tool()
def version_date_compare(doc_a: str, doc_b: str) -> dict:
    """比新舊版與效力層級。同一規定的不同版本→old_new_version；否則比層級。"""
    a, b = DOCS[doc_a], DOCS[doc_b]
    if a["family"] == b["family"] and a["version"] != b["version"]:
        older = doc_a if a["version"] == "108" else doc_b
        return {"relation": "old_new_version", "older": older, "newer": doc_b if older == doc_a else doc_a}
    ra, rb = LEVEL_RANK[a["level"]], LEVEL_RANK[b["level"]]
    return {"relation": "different_docs", "prevails": doc_a if ra > rb else doc_b if rb > ra else None}

@server.tool()
def evidence_check(quotes: list[str], passage_ids: list[str]) -> dict:
    """檢查理由裡引用的原文，是否真的出現在所引用的段落裡。"""
    texts = [p["text"] for pid in passage_ids for _, p in [_find(pid)]]
    bad = [q for q in quotes if not any(q in t for t in texts)]
    return {"supported": not bad, "unsupported_quotes": bad}

if __name__ == "__main__":
    server.run()
