"""
KnowledgeGuard AI — Evidence Check（MCP 工具 5／5，耘卉）

檢查 Verification Agent 理由裡引用的原文，是不是真的出現在它引用的段落裡（VL-10：理由引用不存在的文字）。

參數照詩媗 Agent 的呼叫方式：
  quotes       引用的句子
  passage_ids  被引用的段落，格式「文件代號:位置」，例如 "S1:第四點"；
               Agent 只送其中一款時會寫成 "S1:第四點（二）"，會對回「第四點」整段來找
比對前兩邊都先做 norm()（NFKC＋去空白，跟 verification_agent.check_finding 一樣），
所以 R2「年」「度」的編碼差異、PDF 換行造成的空白都不會誤判。
比對範圍：引用的段落，加上同一份文件的「文件開頭」（Document Parser 的 kind="header"：發文單位、主旨、依據；
文件標題就在這裡）。引自文件開頭的句子只標記來源 source="header"，不判定通過或不通過，交給 Verification 的規則決定。

回傳：
  {"supported": true＝每句都找得到（引自文件開頭的不算失敗）／false＝有句子找不到或沒有引用／
                null＝每句都只在文件開頭找到（不判定，交給 Verification）,
   "unsupported_quotes": [找不到的句子],
   "header_quotes": [只在文件開頭找到的句子],
   "details": [{"quote", "found_in": passage_id 或 null, "source": "passage" | "header" | null}]}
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
    cited, headers, missing, docs = [], [], [], []
    for pid in passage_ids:
        doc_id, location = split_passage_id(pid)
        parsed = load(doc_id)
        p = find_passage(parsed, location)
        if p is None:
            missing.append(pid)
            continue
        cited.append((pid, norm(p["text"]), "header" if p.get("kind") == "header" else "passage"))
        if doc_id not in docs:
            docs.append(doc_id)
            head = next((x for x in parsed["passages"] if x.get("kind") == "header"), None)
            if head is not None:
                headers.append((f"{doc_id}:{head['location']}", norm(head["text"])))
    if missing:
        raise ValueError(f"找不到這些段落：{missing}（位置要跟 document_parser 回傳的 location 一樣）")

    details, bad, from_header = [], [], []
    for q in quotes:
        nq = norm(q)
        hit = next(((pid, src) for pid, t, src in cited if nq and nq in t), None)
        if hit is None:                                         # 引用的段落裡沒有 → 再找同一份文件的「文件開頭」
            hit = next(((pid, "header") for pid, t in headers if nq and nq in t), None)
        found_in, source = hit or (None, None)
        details.append({"quote": q, "found_in": found_in, "source": source})
        if source is None:
            bad.append(q)
        elif source == "header":
            from_header.append(q)
    if bad or not quotes:
        supported = False
    elif len(from_header) == len(quotes):
        supported = None                                        # 全部引自文件開頭：不判定，交給 Verification 的規則
    else:
        supported = True
    return {"supported": supported, "unsupported_quotes": bad, "header_quotes": from_header, "details": details}
