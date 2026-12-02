"""
KnowledgeGuard AI — Evidence Check（MCP 工具 5／5，耘卉）

檢查 Verification Agent 理由裡引用的原文，是不是真的出現在它引用的段落裡（VL-10：理由引用不存在的文字）。

參數照詩媗 Agent 的呼叫方式：
  quotes       引用的句子
  passage_ids  被引用的段落，格式「文件代號:位置」，例如 "S1:第四點"；
               Agent 只送其中一款時會寫成 "S1:第四點（二）"，會對回「第四點」整段來找
比對前兩邊都先做 norm()（NFKC＋去空白，跟 verification_agent.check_finding 一樣），
所以 R2「年」「度」的編碼差異、PDF 換行造成的空白都不會誤判。
引用的是文件標題（不是段落原文）算不通過，並標 is_title（第 3 組實測 AI 會拿標題當引用）。

回傳：
  {"supported": 全部都找得到,
   "unsupported_quotes": [找不到的句子],
   "details": [{"quote", "found_in": passage_id 或 null, "is_title": bool}]}
"""
import re

from verification_agent import norm

CLAUSE = re.compile(r"[（(][一二三四五六七八九十]+[）)]$")


def split_passage_id(pid: str) -> tuple:
    """"S1:第四點（二）" → ("S1", "第四點（二）")；格式不對就丟 ValueError"""
    doc_id, sep, location = str(pid).partition(":")
    if not sep or not doc_id or not location:
        raise ValueError(f"passage_id「{pid}」格式不對，要寫成「文件代號:位置」，例如 \"S1:第四點\"")
    return doc_id, location


def find_passage(parsed: dict, location: str):
    """先找完全相同的位置；找不到再把結尾的款號「（二）」去掉找整段"""
    by_loc = {p["location"]: p for p in parsed["passages"]}
    return by_loc.get(location) or by_loc.get(CLAUSE.sub("", location))


def evidence_check(quotes: list, passage_ids: list, load) -> dict:
    """load(doc_id) → Document Parser 的結果（{"document", "passages"}），找不到要丟 ValueError"""
    if not passage_ids:
        raise ValueError("passage_ids 不能是空的：要告訴我引用的是哪些段落")
    texts, titles, missing = [], [], []
    for pid in passage_ids:
        doc_id, location = split_passage_id(pid)
        parsed = load(doc_id)
        p = find_passage(parsed, location)
        if p is None:
            missing.append(pid)
            continue
        texts.append((pid, norm(p["text"])))
        titles.append(norm(parsed["document"].get("title")))
    if missing:
        raise ValueError(f"找不到這些段落：{missing}（位置要跟 document_parser 回傳的 location 一樣）")

    details, bad = [], []
    for q in quotes:
        nq = norm(q)
        found = next((pid for pid, t in texts if nq and nq in t), None)
        is_title = found is None and bool(nq) and any(t and (nq in t or t in nq) for t in titles)
        details.append({"quote": q, "found_in": found, "is_title": is_title})
        if found is None:
            bad.append(q)
    return {"supported": bool(quotes) and not bad, "unsupported_quotes": bad, "details": details}
