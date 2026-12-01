"""看真文件的 Retrieval 結果：python try_retrieval.py"""
import glob
from retrieval_real import load_doc, align_articles, match_topic
L = lambda i: load_doc(glob.glob(f"docs_real/{i}_*.pdf")[0])

print("== 第 8 組 R3→R5 新舊版逐條對齊（只列有變的）")
for r in align_articles(L("R3"), L("R5")):
    if r["status"] != "same":
        print(f"  第{r['no']}條 {r['status']}")
print("\n== 第 1 組 R1→R2 逐條對齊（兩版條號不同，用條號對不準，要改用主題配對）")
for r in align_articles(L("R1"), L("R2")):
    print(f"  第{r['no']}條 {r['status']}")
for q, (a, b) in {"第 2 組 S1 vs R2": ("S1", "R2"), "第 4 組 S5 vs S4": ("S5", "S4"),
                  "第 5 組 S6 vs R7": ("S6", "R7"), "第 7 組 S8 vs R2": ("S8", "R2"),
                  "第 9 組 R9 vs R2": ("R9", "R2"), "第 10 組 S4 vs R5": ("S4", "R5")}.items():
    print(f"\n== {q}（主題配對）")
    for s, x, y in match_topic(L(a), L(b), k=3):
        print(f"  {s:.2f}  {x['id']} <-> {y['id']}")
