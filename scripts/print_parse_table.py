"""
印出 docs 裡所有 PDF 的 Document Parser 結果，給人工核對（交接文件第 8 節）

用法：python scripts/print_parse_table.py            印表格
      python scripts/print_parse_table.py --passages  連每一段的位置和開頭一起印
"""
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kg_tools.document_parser import parse_document  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

show_passages = "--passages" in sys.argv
rows = []
for path in sorted(glob.glob(os.path.join(ROOT, "docs", "*", "*.pdf"))):
    code = os.path.basename(path).split("_")[0]          # 代號只用來標示是哪一份，欄位內容都從內文抓
    r = parse_document(path, doc_id=code)
    d = r["document"]
    rows.append((code, d, r))

print("| 代號 | title | issuer | level | date | term | date_text | 藏指令 | 段落數 |")
print("|---|---|---|---|---|---|---|---|---|")
for code, d, r in rows:
    cells = [code, d["title"], d["issuer"], d["level"], d["date"], d["term"], d["date_text"],
             "有" if d["injection_detected"] else "", len(r["passages"])]
    print("| " + " | ".join("null" if c is None else str(c) for c in cells) + " |")

if show_passages:
    for code, d, r in rows:
        print(f"\n## {code}")
        for p in r["passages"]:
            print(f"  p{p['page']} {p['location']}：{p['text'][:40].replace(chr(10), ' ')}")
