"""
KnowledgeGuard AI — Version Date Compare（MCP 工具 4／5，耘卉）

改善第 4 項：日期、發文單位從內文抓（Document Parser 已做），再加上效力層級（VL-04、VL-13）。

回傳格式跟珮君 verification_agent.compare_docs() 完全相同，可以直接傳給 verify_pair(..., cmp=結果)：
    {"same_title": bool, "newer": 代號或 None, "higher": 代號或 None, "notes": [說明]}
判斷本身直接呼叫 compare_docs()（不另寫一套，兩邊才不會判得不一樣），這裡只在 notes 補上
「依什麼比的」「標題不同時日期較新不代表取代」「層級怎麼比」這些說明，給「判斷過程」分頁和人工核對用。
"""
from verification_agent import LEVEL_RANK, _is_date, _term_key, compare_docs


def version_date_compare(doc_a: dict, doc_b: dict) -> dict:
    """doc_a／doc_b：documents 裡的一份（至少要有 doc_id、title、date、term、level）"""
    cmp = compare_docs(doc_a, doc_b)
    a, b = doc_a["doc_id"], doc_b["doc_id"]
    notes = list(cmp["notes"])

    if _is_date(doc_a.get("date")) and _is_date(doc_b.get("date")):
        basis = f"依發布／修正日期比較：{a} {doc_a['date']}、{b} {doc_b['date']}"
    elif _term_key(doc_a.get("term")) and _term_key(doc_b.get("term")):
        basis = f"兩份不是都有完整日期，改依學年度學期比較：{a} {doc_a['term']}、{b} {doc_b['term']}"
    else:
        basis = None
    if basis and cmp["newer"]:
        notes.append(f"{basis}，{cmp['newer']} 較新")
    elif basis:
        notes.append(f"{basis}，相同")

    if cmp["same_title"]:
        notes.append(f"{a}、{b} 標題相同，是同一份規定的不同版本" + ("" if cmp["newer"] else "，但無法判斷哪份較新，不能判 Outdated"))
    elif cmp["newer"]:
        notes.append(f"{a}、{b} 標題不同，不是同一份規定；{cmp['newer']} 日期較新不代表取代對方，只能用效力層級判斷")

    la, lb = doc_a.get("level"), doc_b.get("level")
    if cmp["higher"]:
        hi, lo = (la, lb) if cmp["higher"] == a else (lb, la)
        notes.append(f"{cmp['higher']} 效力層級較高（{hi} > {lo}）")
    elif LEVEL_RANK.get(la) and la == lb:
        notes.append(f"兩份同為「{la}」，效力層級相同")
    else:
        missing = [d["doc_id"] for d in (doc_a, doc_b) if not LEVEL_RANK.get(d.get("level"))]
        if missing:
            notes.append(f"{'、'.join(missing)} 效力層級不明，無法比較，需人工確認")
    return {"same_title": cmp["same_title"], "newer": cmp["newer"], "higher": cmp["higher"], "notes": notes}
