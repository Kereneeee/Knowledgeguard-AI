"""
KnowledgeGuard AI — 同一份文件裡的例外條款連結（Passage Retrieval 的 context 欄位，耘卉）

問題（答案表第 4 組，Context loss）：S4 第二章第二點寫「考試請假一律須檢附證明」，第九章才寫生理假、身心調適假
免附證明，第九章第三點又寫「本章規定為第二章第二點之特別規定,應優先適用」。只把其中一段拿去比，就會看漏例外。

做法（一般規則，不針對特定文件）：
  1. 找「例外條款」：段落裡有例外用語（特別規定、優先適用、不適用、另有規定、從其規定、除…外、準用、不受…限制），
     而且引用了「同一份文件」的其他位置（第X章、第X條、第X點、第X章第Y點、前條、前點）
     - 引用別份規定的不算（例如「學則第十一條」「請假規則第五條」「獎懲辦法第三章」：前面接著規定名稱；
       但「本辦法第五條」「本規則第三條」是同一份文件）
     - 「前項」「第一項」「第X款」是同一條裡面的項款，不算
     - 只寫「不適用本公告」「不在此限」、沒有指到其他位置的也不算（例外就在同一段裡）
  2. 一個例外條款把三群段落連在一起：
     條款本身（R）、它說的「本章」（S：同一章的其他段落）、它引用的位置（T）
  3. 配對裡只要用到 R、S、T 其中一段，那一邊就帶上另外兩群的原文（context），
     讓 Verification 看得到「一般規定＋例外＋誰優先」整個脈絡
  4. 例外條款本身沒有主題詞時，沿用 S、T 的主題，讓它也能跟另一份文件配對（clause_topics）
context 的格式照珮君 verification_agent 支援的：[{"location": "第九章第三點", "text": "……"}]
"""
import re

from kg_tools.document_parser import body_passages
from verification_agent import norm

NUM = "一二三四五六七八九十百零"
EXCEPTION = re.compile(r"特別規定|優先適用|不適用|另有規定|從其規定|除.{0,25}外|準用|不受.{0,10}限制")
# 第X章第Y點／第X章／第X條／第X點；前條／前點；本章
REF = re.compile(rf"(第[{NUM}]+章)(第[{NUM}]+[條點])?|(第[{NUM}]+[條點])|(前[條點])|(本章)")
# 引用位置前面接著規定名稱 → 是別份規定（「學則第十一條」「請假規則第五條」「獎懲辦法第三章」）
OTHER_DOC = re.compile(r"(規則|辦法|學則|須知|準則|要點|細則|條例|注意事項|公告|章程|法)$")
# 「本辦法第五條」「本規則第三條」是同一份文件
THIS_DOC = re.compile(r"本(規則|辦法|學則|須知|準則|要點|細則|條例|注意事項|公告|章程|法)$")
CHAPTER = re.compile(rf"^(第[{NUM}]+章)")


def _chapter(location: str):
    m = CHAPTER.match(location or "")
    return m.group(1) if m else None


def _refs(text: str, here: str, locations: list) -> tuple:
    """回傳 (本章的其他段落, 引用到的位置)，都是同一份文件裡的 location"""
    t = norm(text)
    own_ch = _chapter(here)
    i_here = locations.index(here)
    same_chapter, targets = [], []
    for m in REF.finditer(t):
        before = t[:m.start()]
        if OTHER_DOC.search(before) and not THIS_DOC.search(before):
            continue                                             # 別份規定的條文
        ch, ch_point, single, prev, this_ch = m.groups()
        if this_ch:
            if own_ch:
                same_chapter += [l for l in locations if _chapter(l) == own_ch and l != here]
        elif prev:
            if i_here > 0:
                targets.append(locations[i_here - 1])
        elif ch and ch_point:
            targets += [l for l in locations if l == ch + ch_point]
        elif ch:
            targets += [l for l in locations if _chapter(l) == ch]
        elif single:
            # 分章的文件（第九章第三點）裡單寫「第二點」＝同一章的第二點
            full = (own_ch + single) if own_ch and not single.endswith("條") else single
            targets += [l for l in locations if l == full]
    uniq = lambda xs: [x for i, x in enumerate(xs) if x != here and x not in xs[:i]]
    targets = uniq(targets)
    return [x for x in uniq(same_chapter) if x not in targets], targets


def find_links(parsed: dict) -> list:
    """找出一份文件裡的例外條款。回傳 [{"clause": location, "same_chapter": [...], "targets": [...]}]"""
    passages = body_passages(parsed["passages"])                # 「文件開頭」不算
    locations = [p["location"] for p in passages]
    links = []
    for p in passages:
        if not EXCEPTION.search(norm(p["text"])):
            continue
        same_chapter, targets = _refs(p["text"], p["location"], locations)
        if targets:                                              # 一定要指到同一份文件的其他位置
            links.append({"clause": p["location"], "same_chapter": same_chapter, "targets": targets})
    return links


def context_map(parsed: dict) -> dict:
    """{location: [{"location", "text"}]}：每一段要一起帶給 Verification 的相關段落
    （格式照珮君 verification_agent 支援的 context：只有 location 和 text）"""
    text = {p["location"]: p["text"] for p in body_passages(parsed["passages"])}
    out = {}
    for link in find_links(parsed):
        r, s, t = link["clause"], link["same_chapter"], link["targets"]
        for members, others in (([r], s + t), (s, [r] + t), (t, [r] + s)):
            for loc in members:
                ctx = out.setdefault(loc, [])
                for o in others:
                    if o != loc and all(c["location"] != o for c in ctx):
                        ctx.append({"location": o, "text": text[o]})
    return out


def clause_topics(parsed: dict, topics_of) -> dict:
    """{例外條款的 location: [主題]}：例外條款本身常常沒有主題詞（「本章規定為第二章第二點之特別規定,應優先適用」），
    沿用它連到的段落的主題，讓它也能參與配對。topics_of(passage) → 那一段的主題"""
    by_loc = {p["location"]: p for p in body_passages(parsed["passages"])}
    out = {}
    for link in find_links(parsed):
        topics = []
        for loc in link["same_chapter"] + link["targets"]:
            for t in topics_of(by_loc[loc]):
                if t not in topics:
                    topics.append(t)
        out[link["clause"]] = topics
    return out
