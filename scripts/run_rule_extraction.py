"""
跑 Rule Extraction（真的呼叫 Gemini），存進資料庫，並抽 20 條規定給珮君抽查（交接文件第 3 節第 2 週檢查點）

用法（PowerShell，先設定 API key，key 不要寫進任何檔案）：
    $env:GEMINI_API_KEY="你的key"
    python scripts/run_rule_extraction.py                 跑全部 14 份
    python scripts/run_rule_extraction.py S1 R2 S6 R7     只跑指定的幾份

輸出：
    data/kg_store.sqlite        解析結果＋拆出的規定（之後 passage_retrieval 會一起用 AI 標的主題）
    data/rule_extraction.json   全部拆解結果
    畫面上印出抽查用的 20 條規定（Markdown 表格，可以直接貼給珮君）
AI 的回答會快取在 llm_cache.json（kg_core 的機制），重跑不會重複花額度。
"""
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)                                             # kg_core 的快取檔 llm_cache.json 用相對路徑
from kg_tools import store                                 # noqa: E402
from kg_tools.document_parser import parse_document        # noqa: E402
from kg_tools.rule_extraction import extract_rules         # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if not os.getenv("GEMINI_API_KEY"):
    sys.exit('找不到 API key，請先在 PowerShell 執行：$env:GEMINI_API_KEY="你的key"')

SAMPLE = 20
PDFS = {os.path.basename(p).split("_")[0]: p for p in sorted(glob.glob(os.path.join("docs", "*", "*.pdf")))}
codes = [c.upper() for c in sys.argv[1:]] or list(PDFS)
unknown = [c for c in codes if c not in PDFS]
if unknown:
    sys.exit(f"找不到這些文件：{unknown}，可以用的代號：{', '.join(PDFS)}")

conn = store.connect()
all_rows = {}
for code in codes:
    parsed = parse_document(PDFS[code], doc_id=code)
    store.save(conn, parsed)
    print(f"{code}：{len(parsed['passages'])} 段，拆解中…", flush=True)
    rows = extract_rules(code, parsed["passages"], title=parsed["document"]["title"])
    store.save_rules(conn, rows)
    all_rows[code] = rows
    n_rules = sum(len(r["rules"]) for r in rows)
    n_warn = sum(len(r["warnings"]) for r in rows)
    print(f"  拆出 {n_rules} 條規定" + (f"，{n_warn} 則需人工確認" if n_warn else ""))

out = os.path.join("data", "rule_extraction.json")
with open(out, "w", encoding="utf-8") as f:
    json.dump(all_rows, f, ensure_ascii=False, indent=1)
print(f"\n全部結果已存到 {out}")

# 抽查：輪流從每份文件取一條，取滿 20 條（不挑結果好看的，照順序取）
queues = {c: [(r["location"], x) for r in rows for x in r["rules"]] for c, rows in all_rows.items()}
sample = []
while len(sample) < SAMPLE and any(queues.values()):
    for c in codes:
        if queues[c] and len(sample) < SAMPLE:
            loc, x = queues[c].pop(0)
            sample.append((c, loc, x))

print(f"\n## Rule Extraction 抽查（{len(sample)} 條）\n")
print("| # | 文件 | 位置 | subject | target | situation | value | approver | 原文 |")
print("|---|---|---|---|---|---|---|---|---|")
for i, (c, loc, x) in enumerate(sample, 1):
    r = x["rule"]
    cells = [i, c, loc, r["subject"], r["target"], r["situation"], r["value"], r["approver"], x["quote"]]
    print("| " + " | ".join("null" if v is None else str(v).replace("|", "｜") for v in cells) + " |")
warns = [(c, r["location"], w) for c, rows in all_rows.items() for r in rows for w in r["warnings"]]
if warns:
    print("\n需人工確認：")
    for c, loc, w in warns:
        print(f"- {c} {loc}：{w}")
