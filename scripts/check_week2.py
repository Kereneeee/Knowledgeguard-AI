"""
第 2 週檢查點：答案表第 2、5、8 組的關鍵段落有沒有被 Passage Retrieval 配到（交接文件第 8 節）

用法：python scripts/check_week2.py
每組印出：比新舊／層級的結果、配到的段落組數、關鍵段落有沒有配到（附原文開頭）。
不用 AI、不讀答案表；要比的段落位置照交接文件第 8 節。
"""
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kg_tools.document_parser import parse_document        # noqa: E402
from kg_tools.passage_retrieval import retrieve            # noqa: E402
from kg_tools.version_compare import version_date_compare  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

CHECKS = [
    (2, "S1", "R2", [("第四點", "第五條", "公假超過3日須學務長 ↔ 逾 5 日送學務長"),
                     ("第三點", "第五條", "10日前申請 ↔ 應於請假日前")]),
    (5, "S6", "R7", [("第三點", "第十八條", "全體均應出席 ↔ 均有參加之權利")]),
    (8, "R3", "R5", [("第六條", "第六條", "大一必修國防課程 ↔ 新版已刪除")]),
]


def doc(code):
    path = glob.glob(os.path.join(ROOT, "docs", "*", f"{code}_*.pdf"))[0]
    return parse_document(path, doc_id=code)


ok = total = 0
for no, a, b, wanted in CHECKS:
    pa, pb = doc(a), doc(b)
    cmp = version_date_compare(pa["document"], pb["document"])
    r = retrieve(pa, pb)
    print(f"\n=== 第 {no} 組 {a} vs {b} ===")
    print("比新舊／層級：", "；".join(cmp["notes"]))
    print("配對：", "；".join(r["notes"]))
    for la, lb, desc in wanted:
        hit = next((x for x in r["pairs"] if {x["a"]["location"], x["b"]["location"]} == {la, lb}
                    and {x["a"]["doc_id"], x["b"]["doc_id"]} == {a, b}
                    and (la != lb or x["a"]["location"] == la)), None)
        total += 1
        ok += hit is not None
        print(f"  {'✅' if hit else '❌'} {a} {la} ↔ {b} {lb}（{desc}）"
              + (f"　主題：{hit['topic']}／{hit['match']}" if hit else ""))
        if hit:
            for side in ("a", "b"):
                print(f"       {hit[side]['doc_id']} {hit[side]['location']}：{hit[side]['text'][:60].replace(chr(10), ' ')}…")
    for u in r["unmatched"]:
        print(f"  ⚠️ 沒有對應條文：{u['doc_id']} {u['location']}（{u['reason']}）")

print(f"\n檢查點：{ok}/{total} 組關鍵段落有配到")
