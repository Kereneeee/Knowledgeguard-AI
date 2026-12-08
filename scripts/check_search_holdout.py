"""
學生問答 search_passages 的「沒調過參數」驗證題（holdout）。

這 17 題是 12/08 修「說明手冊排序」「依系所反問」之前寫好、先跑過一次（結果存在 check_search_holdout_before.txt），
之後題目和預期答案不再改，用來看規則是不是一般性的，而不是只對調參數用的題目有效。
- 跟 scripts/check_search.py 的 21 題、之前調 COHORT_TOP_RANK／COHORT_TEXT_RATIO 用的自編題都不重複
- 預期答案是讀文件原文決定的；不讀學生問答題庫、不讀答案表
- 已知可能失敗的題目照實記錄，不為了讓它們通過而改關鍵詞或題目

每題檢查：
  ask     要不要反問系所、入學年度（profile_check.needs 是不是空的）
  top1    沒給 profile 時第 1 名是哪份文件
  top3    沒給 profile 時前 3 名要有其中一份文件
  profile 給 PROFILE（資訊管理學系、113 學年度入學）時，results 要有這一段

用法：python scripts/check_search_holdout.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from check_search import load_docs                    # noqa: E402
from kg_tools.search import search                    # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

PROFILE = {"department": "資訊管理學系", "entry_year": "113"}

# (類別, 問題, 要反問嗎, 其他檢查)
CASES = [
    ("英文檢定", "要考過哪一種英檢才可以畢業？", True, {"top1": "R29"}),
    ("英文檢定", "雅思要幾分才算達到英文畢業標準？", True, {"top1": "R29", "profile": ("R26", "第三條")}),
    ("英文檢定", "大二英文可以用英檢成績免修嗎？", False, {"top1": "R29"}),            # 大二英文是全校規定
    ("畢業學分", "畢業總共要修滿幾學分？", True, {"profile": ("R26", "第二條")}),
    ("畢業學分", "專業選修最少要修幾學分才能畢業？", True, {"profile": ("R26", "第二條")}),
    ("必修", "系上專業必修總共幾學分？", True, {"profile": ("R26", "第二條")}),
    ("必修", "體育課是必修嗎？", False, {}),                                         # 全校通用
    ("必修", "全民國防教育課程還是必修嗎？", False, {}),                             # 全校通用
    ("資訊能力", "資訊能力沒通過可以畢業嗎？", True, {"top1": "R29"}),
    ("資訊能力", "哪些資訊證照可以抵資訊能力？", False, {"top1": "R29"}),             # R29 全校規定
    ("請假", "請事假要事先申請嗎？", False, {"top3": ["R2"]}),
    ("考試請假", "期中考當天車禍受傷不能考，可以補考嗎？", False, {"top3": ["R9"]}),
    ("選課", "加退選結束後還能加選嗎？", False, {"top3": ["R5"]}),
    ("選課", "可以修外系開的課嗎？", False, {"top3": ["R5"]}),
    ("停修", "停修申請截止日是什麼時候？", False, {"top3": ["R5", "S2", "S3"]}),
    ("宿舍", "宿舍門禁幾點？", False, {"top3": ["R7"]}),
    ("宿舍", "退宿要怎麼申請？", False, {"top3": ["R7"]}),
]


def run_case(case, docs):
    """回傳 (通過嗎, [每項檢查的說明], 沒給 profile 的結果)"""
    _, q, want_ask, more = case
    r = search(q, docs)
    got = [x["doc_id"] for x in r["results"]]
    checks = []
    asked = bool(r["profile_check"]["needs"])
    checks.append((asked == want_ask, f"反問：{'是' if asked else '否'}（應該{'是' if want_ask else '否'}）"))
    if "top1" in more:
        first = got[0] if got else None
        checks.append((first == more["top1"], f"第 1 名 {first}（應該 {more['top1']}）"))
    if "top3" in more:
        checks.append((any(d in got[:3] for d in more["top3"]),
                       f"前 3 名 {'、'.join(got[:3]) or '（沒有）'}（要有 {'或'.join(more['top3'])}）"))
    if "profile" in more:
        rp = search(q, docs, profile=PROFILE)
        locs = [(x["doc_id"], x["location"]) for x in rp["results"]]
        want = more["profile"]
        checks.append((want in locs, f"給 profile：{' '.join(want)} " +
                       (f"第 {locs.index(want) + 1} 名" if want in locs else "沒找到")))
    return all(ok for ok, _ in checks), checks, r


def main():
    docs = load_docs()
    ok = 0
    for case in CASES:
        kind, q, _, _ = case
        passed, checks, r = run_case(case, docs)
        ok += passed
        print(f"\n{'✅' if passed else '❌'} [{kind}] {q}　主題：{'、'.join(r['query_topics']) or '（沒有）'}")
        for good, why in checks:
            print(f"    {'·' if good else '✗'} {why}")
        for x in r["results"][:5]:
            print(f"    {x['score']:.3f} {x['doc_id']:<3} {x['location'][:14]:<14} {x['text'][:36].replace(chr(10), ' ')}…")
    print(f"\n通過 {ok}/{len(CASES)} 題")


if __name__ == "__main__":
    main()
