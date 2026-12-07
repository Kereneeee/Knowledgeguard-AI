"""
學生問答 search_passages 檢查：用自己寫的問題（請假、公假、考試請假、選課、停修、宿舍，加上文件庫沒有的事），
看找到的段落對不對。不用 AI、不讀題庫和答案表。

用法：python scripts/check_search.py          # 每題印前 5 名
      python scripts/check_search.py --all    # 每題印全部結果
「要找到」的段落是直接讀文件原文決定的（那一段真的在講這件事），不是照題庫或答案表。
tests/test_search.py 也用這裡的 CASES。
"""
import glob
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kg_tools.document_parser import parse_document   # noqa: E402
from kg_tools.library import library_files            # noqa: E402
from kg_tools.search import search                    # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# (類別, 問題, 要找到的段落 [(代號, 位置)]；空的 list ＝ 文件庫沒有這方面的規定，結果要是空的)
# 要找到的段落可以在 results（現行規定），舊版段落要在 outdated
# 一項也可以是好幾個段落的 list：找到其中一個就算（兩份規定寫的是同一件事，例如學則第二十六條和請假規則第一條文字幾乎一樣）
CASES = [
    ("請假", "請病假要附什麼證明？", [("R2", "第二條")]),
    ("請假", "我感冒發燒三天沒去上課，事後可以補請假嗎？", [[("R2", "第一條"), ("R10", "第二十六條")]]),
    ("請假", "奶奶過世可以請喪假嗎？要附什麼？", [("R2", "第二條")]),
    ("請假", "生理假一個月可以請幾天？", [("R2", "第三條")]),
    ("公假", "代表學校參加比賽可以請公假嗎？", [("R2", "第五條")]),
    ("公假", "公假超過三天要誰核准？", [("S1", "第四點"), ("R2", "第五條")]),
    ("公假", "系際盃比賽可以請幾天公假？", [("S8", "第三點")]),
    ("考試請假", "期末考那天發燒沒辦法去考試怎麼辦？", [("R9", "第四條")]),
    ("考試請假", "家人過世沒辦法參加期中考，可以請假嗎？", [("R9", "第七條")]),
    ("選課", "大二每學期最少要修幾學分？", [("R5", "第十一條")]),
    ("選課", "選課衝堂怎麼辦？", [("R5", "第十條")]),
    ("選課", "大一要必修國防課程嗎？", [("R3", "第六條")]),
    ("停修", "這學期想停修一門課，要怎麼申請？", [("R5", "第十四條")]),
    ("停修", "延修生停修後還要修幾科？", [("S2", "第三點")]),
    ("停修", "停修的課會出現在成績單上嗎？", [("R5", "第十六條")]),
    ("宿舍", "住宿生一定要參加住民大會嗎？", [("S6", "第三點"), ("R7", "第十八條")]),
    ("宿舍", "宿舍的刷卡紀錄會保存多久？", [("R7", "第二十一條")]),
    ("宿舍", "可以在宿舍養寵物嗎？", [("S4", "第六章第二點")]),
    ("沒有規定", "學校餐廳幾點開？", []),
    ("沒有規定", "圖書館可以借幾本書？", []),
    ("沒有規定", "畢業典禮是哪一天？", []),
]


def load_docs():
    return [parse_document(p, doc_id=os.path.basename(p).split("_")[0]) for p in library_files()]


def check(case, result):
    """回傳 (通過嗎, 說明)"""
    _, _, want = case
    got = [(r["doc_id"], r["location"]) for r in result["results"]]
    old = [(r["doc_id"], r["location"]) for r in result["outdated"]]
    if not want:
        return not got, "結果是空的" if not got else f"應該找不到，卻回了 {len(got)} 段"
    want = [w if isinstance(w, list) else [w] for w in want]
    miss = [w for w in want if not any(x in got or x in old for x in w)]
    if miss:
        return False, "沒找到 " + "、".join("或".join(f"{d} {l}" for d, l in w) for w in miss)
    found = [next(x for x in w if x in got or x in old) for w in want]
    return True, "名次 " + "、".join(f"{d} {l} 第 {got.index((d, l)) + 1}" if (d, l) in got else f"{d} {l} 在 outdated"
                                      for d, l in found)


def main(argv):
    docs = load_docs()
    show = None if "--all" in argv else 5
    ok = 0
    for case in CASES:
        kind, q, _ = case
        t = time.perf_counter()
        r = search(q, docs)
        ms = (time.perf_counter() - t) * 1000
        passed, why = check(case, r)
        ok += passed
        print(f"\n{'✅' if passed else '❌'} [{kind}] {q}　主題：{'、'.join(r['query_topics']) or '（沒有）'}　{why}　（{ms:.0f} ms）")
        for x in r["results"][:show]:
            tag = "［適用對象不同］" if x["audience"]["matches_profile"] is False else ""
            print(f"    {x['score']:.3f} {x['doc_id']:<3} {x['location']:<8} {x['level']}{tag}　{x['text'][:42].replace(chr(10), ' ')}…")
        for x in r["outdated"]:
            v = x["version"]
            st = {"changed": "已修改", "deleted": "已刪除", "not_found": "找不到對應條文"}[v["latest_status"]]
            print(f"    舊版 {x['score']:.3f} {x['doc_id']:<3} {x['location']:<8} → {v['latest_doc']} {v['latest_location'] or ''} {st}"
                  f"　{x['text'][:30].replace(chr(10), ' ')}…")
        for n in r["notes"][1:]:
            print(f"    ※ {n}")
    print(f"\n通過 {ok}/{len(CASES)} 題")


if __name__ == "__main__":
    main(sys.argv[1:])
