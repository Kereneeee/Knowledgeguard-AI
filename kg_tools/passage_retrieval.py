"""
KnowledgeGuard AI — Passage Retrieval（MCP 工具 2／5，耘卉）

把兩份文件裡「該拿來比的段落」配成一組一組，交給 Verification Agent 判斷。

兩種配法（mode="auto" 時依標題自動選；"topic"／"article" 可以指定，例如 Agent 判「證據不足」後換一種方式重找）：
  1. 不同規定（標題不同，例如 S1 公告 vs R2 請假規則）→ 依主題配對：兩段有相同主題才配（主題見 topics.py），
     不看文字像不像（VL-05、07、09、11、12：期中最嚴重的問題是「該比的段落沒被拿去比」）
  2. 同一份規定的新舊版（標題相同，例如 R3 vs R5）→ 逐條對齊：
     先用 compare_docs 判斷哪份較新（舊版放 a、新版放 b），再找同條號、內容相近的條文；條號變了就找內容最接近的；
     新版寫「(刪除)」或完全找不到對應條文 → 放進 unmatched，代表「新版已刪除這條規定」（第 8 組）；
     新版有、舊版沒有的條文也放進 unmatched（reason 寫「新版新增」）
     這裡用文字相似度是因為新舊版本來就是同一份條文改寫，跟「不同規定之間不能靠字面相似」不衝突
     兩版文字完全相同的條文不送去判斷（一定一致，省 AI 額度），只在 notes 記數量

同一份文件裡的例外條款（例如「本章規定為第二章第二點之特別規定,應優先適用」）：
  配對用到的段落如果跟例外條款有關，那一邊會帶上 context（相關段落的原文），規則見 context_links.py（第 4 組 Context loss）；
  例外條款本身沒有主題詞時，沿用它連到的段落的主題，自己也會參與配對
「文件開頭」（Document Parser 的 kind="header" 段落）不參與配對

回傳：
  {"pairs": [{"topic", "match", "score", "a": {doc_id, location, text, context: [{location, text}]}, "b": {...}}],
   "unmatched": [{"doc_id", "location", "text", "reason"}],
   "notes": [說明]}
  不支援只看字面相似的配法（similarity）：那正是期中 System 1 漏比關鍵段落的原因
  沒有任何主題的段落（例如「申請期間:…於學期考試開始一個月前截止」）沿用文件標題（公告的主旨）裡的主題，
  因為公告的每一點都在講主旨那件事；只有聯絡方式、施行日期這類段落，或已刪除的條文，不沿用
  match："主題"（依主題配到）、"版本對齊"（新舊版同一條）、"版本刪除"（新版該條寫刪除）
"""
import math
import re

from kg_tools.context_links import clause_topics, context_map, find_links
from kg_tools.document_parser import body_passages
from kg_tools.topics import NON_PAIRING, keyword_topics, pairing_topics
from verification_agent import LEVEL_RANK, compare_docs, norm

DELETED = re.compile(r"^[(（]?\s*刪除\s*[)）]?[。.]?$")
VERSION_MIN_SIM = 0.3            # 新舊版對齊：內容相似度低於這個就不算同一條
MODES = ("auto", "topic", "article")
TOP_PER_PASSAGE = 3              # 主題配對：每一段最多留幾組
B_SIDE_MIN_SCORE = 0.3           # 主題配對：另一份（不是被檢查的那份）的段落，最好的那組至少要這個分數才補留


def _bigrams(text: str) -> set:
    t = norm(text)
    return {t[i:i + 2] for i in range(len(t) - 1)}


def similarity(a: str, b: str) -> float:
    """兩段文字的字元雙字組 Dice 相似度（只用在新舊版逐條對齊，不用在主題配對）"""
    x, y = _bigrams(a), _bigrams(b)
    return 2 * len(x & y) / (len(x) + len(y)) if x and y else 0.0


def title_topics(parsed: dict) -> list:
    """文件標題（公告類是主旨）裡的主題，給沒有主題的段落沿用"""
    return [t for t in keyword_topics(parsed["document"].get("title") or "") if t not in NON_PAIRING]


def passage_topics(passage: dict, ai_topics=None, inherited=None, linked=None) -> list:
    """關鍵詞規則的主題 ∪ Rule Extraction（AI）選的主題；兩個都沒有 →
    例外條款沿用它連到的段落的主題（linked），其他段落沿用標題的主題（inherited）"""
    topics = keyword_topics(passage["text"])
    for t in ai_topics or []:
        if t not in topics:
            topics.append(t)
    if not topics and linked:
        topics = list(linked)
    if not topics and inherited and not DELETED.match(norm(passage["text"])):
        topics = list(inherited)
    return topics


def _side(doc_id, p):
    return {"doc_id": doc_id, "location": p["location"], "text": p["text"]}


def topic_pairs(doc_a, pas_a, doc_b, pas_b, topic=None, ai_a=None, ai_b=None, per_passage=TOP_PER_PASSAGE, anchor="a",
                title_a=None, title_b=None, linked_a=None, linked_b=None) -> tuple:
    """依主題配對。分數＝共同主題的權重 ÷ 兩段所有主題的權重；越少段落有的主題權重越高（「住民大會」比「請假程序」重要）。
    anchor（被檢查的那份，"a" 或 "b"）的每一段只留分數最高的幾組；另一份的段落如果最好的那組分數夠高也補留，
    避免漏配也避免送出太多組。回傳 (pairs, 刪掉的組數)"""
    ai_a, ai_b, linked_a, linked_b = ai_a or {}, ai_b or {}, linked_a or {}, linked_b or {}
    # 助學金、學生社團這種「整份都在講」的大主題換成細項（topics.SUBTOPICS），不然每一條都跟每一條配
    tag = lambda p, ai, title, linked: pairing_topics(passage_topics(p, ai.get(p["location"]), title, linked.get(p["location"])),
                                                      p["text"], None if DELETED.match(norm(p["text"])) else title)
    tagged_a = [(p, tag(p, ai_a, title_a, linked_a)) for p in pas_a]
    tagged_b = [(p, tag(p, ai_b, title_b, linked_b)) for p in pas_b]
    # 細項要兩份文件都有那個大主題才算：只有一邊順帶提到助學金、社團時，不能讓細項拉低其他主題的分數
    parents = [{t.split("－")[0] for _, ts in tagged for t in ts if "－" in t} for tagged in (tagged_a, tagged_b)]
    both = parents[0] & parents[1]
    tagged_a, tagged_b = ([(p, [t for t in ts if "－" not in t or t.split("－")[0] in both]) for p, ts in tagged]
                          for tagged in (tagged_a, tagged_b))
    n = len(tagged_a) + len(tagged_b)
    df = {}
    for _, ts in tagged_a + tagged_b:
        for t in ts:
            df[t] = df.get(t, 0) + 1
    weight = {t: math.log(1 + n / c) for t, c in df.items()}

    cands = []
    for pa, ta in tagged_a:
        for pb, tb in tagged_b:
            shared = [t for t in ta if t in tb and t not in NON_PAIRING]
            # topic 可以給細項，也可以給大主題（"助學金" 包含 "助學金－申請資格"）
            if not shared or (topic and not any(t == topic or t.startswith(topic + "－") for t in shared)):
                continue
            union = (set(ta) | set(tb)) - NON_PAIRING
            score = sum(weight[t] for t in shared) / sum(weight[t] for t in union)
            cands.append({"topic": "、".join(shared), "match": "主題", "score": round(score, 3),
                          "a": _side(doc_a, pa), "b": _side(doc_b, pb)})
    cands.sort(key=lambda x: -x["score"])

    other = "b" if anchor == "a" else "a"
    keep, count, best_other = set(), {}, set()
    for i, c in enumerate(cands):                                 # 已照分數排好：被檢查那份的每段留前幾組
        loc = c[anchor]["location"]
        if count.get(loc, 0) < per_passage:
            keep.add(i)
            count[loc] = count.get(loc, 0) + 1
    for i, c in enumerate(cands):                                 # 另一份的每段：最好的那組分數夠高也要留
        loc = c[other]["location"]
        if loc not in best_other:
            best_other.add(loc)
            if c["score"] >= B_SIDE_MIN_SCORE:
                keep.add(i)
    pairs = [c for i, c in enumerate(cands) if i in keep]
    return pairs, len(cands) - len(pairs)


def version_pairs(doc_a, pas_a, doc_b, pas_b, topic=None, title_a=None, title_b=None) -> tuple:
    """同一份規定的新舊版逐條對齊。回傳 (pairs, unmatched, notes)"""
    pairs, unmatched, identical = [], [], 0
    by_loc_b = {p["location"]: p for p in pas_b}
    used_b = set()
    for pa in pas_a:
        if DELETED.match(norm(pa["text"])):
            continue                                              # 舊版本來就刪除的條文
        same = by_loc_b.get(pa["location"])
        match, pb = None, None
        if same and DELETED.match(norm(same["text"])):
            match, pb = "版本刪除", same
        elif same and similarity(pa["text"], same["text"]) >= VERSION_MIN_SIM:
            match, pb = "版本對齊", same
        else:                                                     # 條號變了：找內容最接近、還沒被配走的
            cands = [(similarity(pa["text"], q["text"]), q) for q in pas_b
                     if q["location"] not in used_b and not DELETED.match(norm(q["text"]))]
            best = max(cands, key=lambda x: x[0], default=(0, None))
            if best[0] >= VERSION_MIN_SIM:
                match, pb = "版本對齊", best[1]
        topics = passage_topics(pa, inherited=title_a)
        if topic and topic not in topics:
            continue
        if pb is None:
            unmatched.append({"doc_id": doc_a, "location": pa["location"], "text": pa["text"],
                              "reason": f"新版 {doc_b} 找不到對應條文，可能已刪除"})
            continue
        used_b.add(pb["location"])
        if norm(pa["text"]) == norm(pb["text"]):
            identical += 1
            continue
        pairs.append({"topic": "、".join(t for t in topics if t not in NON_PAIRING) or "條文修正",
                      "match": match, "score": round(similarity(pa["text"], pb["text"]), 3),
                      "a": _side(doc_a, pa), "b": _side(doc_b, pb)})
        if match == "版本刪除":
            unmatched.append({"doc_id": doc_a, "location": pa["location"], "text": pa["text"],
                              "reason": f"{doc_b} 同條號寫「{pb['text']}」，新版已刪除這條規定"})
    added = [q for q in pas_b if q["location"] not in used_b and not DELETED.match(norm(q["text"]))
             and not (topic and topic not in passage_topics(q, inherited=title_b))]
    unmatched += [{"doc_id": doc_b, "location": q["location"], "text": q["text"],
                   "reason": f"新版新增：舊版 {doc_a} 沒有對應的條文"} for q in added]
    notes = [f"兩版文字完全相同的條文 {identical} 條，不送判斷"]
    if added:
        notes.append(f"新版 {doc_b} 新增、舊版 {doc_a} 沒有對應的條文：{'、'.join(q['location'] for q in added)}")
    return pairs, unmatched, notes


def _add_context(result: dict, parsed_a: dict, parsed_b: dict) -> dict:
    """每組配對的兩邊都加上 context（沒有相關的例外條款就是空的 list），並在 notes 說明找到哪些例外條款"""
    maps = {d["document"]["doc_id"]: (d, context_map(d)) for d in (parsed_a, parsed_b)}
    for pair in result["pairs"]:
        for side in ("a", "b"):
            cmap = maps[pair[side]["doc_id"]][1]
            pair[side]["context"] = cmap.get(pair[side]["location"], [])
    for doc_id, (parsed, _) in maps.items():
        for link in find_links(parsed):
            related = link["same_chapter"] + link["targets"]
            result["notes"].append(f"{doc_id} 的 {link['clause']} 是例外條款（{'、'.join(related)}），"
                                   f"用到這些段落的配對會帶上 context")
    return result


def parsed_by_loc(parsed: dict, location: str) -> dict:
    return next(p for p in parsed["passages"] if p["location"] == location)


def _anchor(parsed_a, parsed_b) -> str:
    """被檢查的那份：效力層級較低的（公告要符合校規）；同層級或不明時，段落較少的那份"""
    ra = LEVEL_RANK.get(parsed_a["document"].get("level"))
    rb = LEVEL_RANK.get(parsed_b["document"].get("level"))
    if ra and rb and ra != rb:
        return "a" if ra < rb else "b"
    return "a" if len(parsed_a["passages"]) <= len(parsed_b["passages"]) else "b"


def identical_note(parsed_a: dict, parsed_b: dict):
    """兩份文件的一般段落（位置＋原文，NFKC 去空白後）完全相同時回傳說明，否則 None。
    例如同一份文件上傳兩次：逐條對齊會配到 0 組，要讓 Agent 知道原因是內容相同，不是沒找到"""
    sig = lambda parsed: [(p["location"], norm(p["text"])) for p in body_passages(parsed["passages"])]
    a, b = sig(parsed_a), sig(parsed_b)
    if not a or a != b:
        return None
    return (f"{parsed_a['document']['doc_id']}、{parsed_b['document']['doc_id']} 的段落內容完全相同"
            f"（{len(a)} 段，位置和原文都一樣），可能是同一份文件上傳了兩次")


def retrieve(parsed_a: dict, parsed_b: dict, topic: str = None, ai_topics_a=None, ai_topics_b=None,
             per_passage: int = TOP_PER_PASSAGE, mode: str = "auto") -> dict:
    """parsed_a／parsed_b：Document Parser 的結果（{"document", "passages"}）
    ai_topics_x：{location: [主題]}，Rule Extraction 跑過才有，沒有就只用關鍵詞規則
    mode："auto"（標題相同→逐條對齊，不同→依主題）、"topic"（一律依主題）、"article"（一律逐條對齊）"""
    if mode not in MODES:
        why = "：只看字面相似會漏掉該比的段落（期中 System 1 的錯）" if mode == "similarity" else ""
        raise ValueError(f"mode 只能是 {'、'.join(MODES)}，不支援「{mode}」{why}")
    # 「文件開頭」（kind="header"：發文單位、主旨、依據…）不拿來配對，也不會出現在 context 裡
    parsed_a = {**parsed_a, "passages": body_passages(parsed_a["passages"])}
    parsed_b = {**parsed_b, "passages": body_passages(parsed_b["passages"])}
    da, db = parsed_a["document"], parsed_b["document"]
    a, b = da["doc_id"], db["doc_id"]
    cmp = compare_docs(da, db)
    same = identical_note(parsed_a, parsed_b)
    if mode == "article" or (mode == "auto" and cmp["same_title"]):
        # 舊版放左邊、新版放右邊，舊版有、新版沒有的條文＝已刪除
        old, new = (parsed_b, parsed_a) if cmp["newer"] == a else (parsed_a, parsed_b)
        o, w = old["document"]["doc_id"], new["document"]["doc_id"]
        pairs, unmatched, notes = version_pairs(o, old["passages"], w, new["passages"], topic,
                                                title_topics(old), title_topics(new))
        if cmp["same_title"]:
            head = f"{a}、{b} 標題相同，視為同一份規定的不同版本，逐條對齊"
        else:
            head = f"{a}、{b} 標題不同，依指定的 mode=article 逐條對齊（不同規定之間的「刪除／新增」不代表版本更新，需人工確認）"
        head += f"（{w} 較新）" if cmp["newer"] else "（無法判斷哪份較新，舊版／新版的方向只是暫定，刪除與新增需人工確認）"
        return _add_context({"pairs": pairs, "unmatched": unmatched, "notes": [head] + [same] * bool(same) + notes}, parsed_a, parsed_b)
    anchor = _anchor(parsed_a, parsed_b)
    ta, tb = title_topics(parsed_a), title_topics(parsed_b)
    ai_a, ai_b = ai_topics_a or {}, ai_topics_b or {}
    la = clause_topics(parsed_a, lambda p: [t for t in passage_topics(p, ai_a.get(p["location"])) if t not in NON_PAIRING])
    lb = clause_topics(parsed_b, lambda p: [t for t in passage_topics(p, ai_b.get(p["location"])) if t not in NON_PAIRING])
    pairs, dropped = topic_pairs(a, parsed_a["passages"], b, parsed_b["passages"], topic, ai_topics_a, ai_topics_b,
                                 per_passage, anchor, ta, tb, la, lb)
    note = f"{a}、{b} " + ("標題相同，依指定的 mode=topic 改用主題配對" if cmp["same_title"] else "標題不同，依主題配對") + (f"（只看主題「{topic}」）" if topic else "")
    note += f"：配到 {len(pairs)} 組"
    if dropped:
        checked = a if anchor == "a" else b
        note += f"，另有 {dropped} 組主題重疊較少的沒有列入（{checked} 每段最多 {per_passage} 組）"
    notes = [note] + [same] * bool(same)
    for d, parsed, inh, ai, linked in ((a, parsed_a, ta, ai_a, la), (b, parsed_b, tb, ai_b, lb)):
        used = [p["location"] for p in parsed["passages"] if inh and p["location"] not in linked
                and not passage_topics(p, ai.get(p["location"])) and passage_topics(p, inherited=inh)]
        if used:
            notes.append(f"{d} 的 {'、'.join(used)} 沒有主題詞，沿用標題的主題「{'、'.join(inh)}」")
        for loc, ts in linked.items():
            if ts and not passage_topics(parsed_by_loc(parsed, loc), ai.get(loc)):
                notes.append(f"{d} 的 {loc} 是例外條款，沿用相關段落的主題「{'、'.join(ts)}」參與配對")
    return _add_context({"pairs": pairs, "unmatched": [], "notes": notes}, parsed_a, parsed_b)
