"""
跑 Rule Extraction（真的呼叫 Gemini），存進資料庫，並抽 20 條規定給珮君抽查（交接文件第 3 節第 2 週檢查點）

用法（PowerShell，先設定 API key，key 不要寫進任何檔案）：
    $env:GEMINI_API_KEY="你的key"
    python scripts/run_rule_extraction.py                 跑文件庫全部（docs/ 底下每一份）
    python scripts/run_rule_extraction.py S1 R2 S6 R7     只跑指定的幾份

輸出：
    data/kg_store.sqlite        解析結果＋拆出的規定（之後 passage_retrieval 會一起用 AI 標的主題）
    data/rule_extraction.json   全部拆解結果
    畫面上印出抽查用的 20 條規定（Markdown 表格，可以直接貼給珮君）：先放答案表第 2、3、5、8 組的關鍵段落，
    再輪流從其他文件補；另外列出只說明適用範圍的段落，以及原文相同的段落結果是否一致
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
from verification_agent import norm                         # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if not os.getenv("GEMINI_API_KEY"):
    sys.exit('找不到 API key，請先在 PowerShell 執行：$env:GEMINI_API_KEY="你的key"')

SAMPLE = 20
# 一定要抽查的關鍵段落（答案表第 2、3、5、8 組；位置照交接文件第 8 節，不讀答案表）
KEY = [("S1", "第三點"), ("S1", "第四點"), ("R2", "第五條"), ("S2", "第一點"), ("S3", "第一點"),
       ("S6", "第三點"), ("R7", "第十八條"), ("R3", "第六條")]
KEY_MAX_RULES = 3                                          # 每個關鍵段落最多列幾條，留位置給其他文件
PDFS = {os.path.basename(p).split("_")[0]: p for p in sorted(glob.glob(os.path.join("docs", "*", "*.pdf")))}
codes = [c.upper() for c in sys.argv[1:]] or list(PDFS)
unknown = [c for c in codes if c not in PDFS]
if unknown:
    sys.exit(f"找不到這些文件：{unknown}，可以用的代號：{', '.join(PDFS)}")

conn = store.connect()
all_rows, texts, known = {}, {}, {}
for code in codes:
    parsed = parse_document(PDFS[code], doc_id=code)
    store.save(conn, parsed)
    texts[code] = {p["location"]: p["text"] for p in parsed["passages"]}
    print(f"{code}：{len(parsed['passages'])} 段，拆解中…", flush=True)
    # known 只用這次執行拆出來的結果（不沿用資料庫裡舊 prompt 的結果）
    rows = extract_rules(code, parsed["passages"], title=parsed["document"]["title"], known=known)
    store.save_rules(conn, rows)
    for p, r in zip(parsed["passages"], rows):
        if not r["warnings"]:
            known.setdefault(norm(p["text"]), r)
    all_rows[code] = rows
    n_rules = sum(len(r["rules"]) for r in rows)
    n_warn = sum(len(r["warnings"]) for r in rows)
    print(f"  拆出 {n_rules} 條規定" + (f"，{n_warn} 則需人工確認" if n_warn else ""))

out = os.path.join("data", "rule_extraction.json")
with open(out, "w", encoding="utf-8") as f:
    json.dump(all_rows, f, ensure_ascii=False, indent=1)
print(f"\n全部結果已存到 {out}")

# ---- 抽查 20 條：先放關鍵段落，再輪流從其他文件的不同段落補（照段落順序取，不挑結果好看的）----
row_of = {(c, r["location"]): r for c, rows in all_rows.items() for r in rows}
sample, used = [], set()
for c, loc in KEY:
    r = row_of.get((c, loc))
    if r is None:
        continue
    used.add((c, loc))
    for x in r["rules"][:KEY_MAX_RULES] or [None]:
        sample.append((c, loc, x, r.get("scope")))
key_docs = {c for c, _ in KEY}
order = [c for c in codes if c not in key_docs] + [c for c in codes if c in key_docs]
queues = {c: [r for r in all_rows[c] if r["rules"] and (c, r["location"]) not in used] for c in order}
while len(sample) < SAMPLE and any(queues.values()):
    for c in order:
        if queues[c] and len(sample) < SAMPLE:
            r = queues[c].pop(0)
            sample.append((c, r["location"], r["rules"][0], r.get("scope")))


def cell(v):
    return "null" if v is None else str(v).replace("|", "｜").replace("\n", " ")


print(f"\n## Rule Extraction 抽查（{len(sample)} 條，前面 {sum((c, l) in set(KEY) for c, l, _, _ in sample)} 條是答案表第 2、3、5、8 組的關鍵段落）\n")
print("| # | 文件 | 位置 | subject | target | situation | value | approver | 原文 |")
print("|---|---|---|---|---|---|---|---|---|")
for i, (c, loc, x, scope) in enumerate(sample, 1):
    if x is None:                                         # 關鍵段落沒有拆出規定
        cells = [i, c, loc, "（沒有規定）", None, None, None, None, f"適用範圍：{scope}" if scope else None]
    else:
        r = x["rule"]
        cells = [i, c, loc, r["subject"], r["target"], r["situation"], r["value"], r["approver"], x["quote"]]
    print("| " + " | ".join(cell(v) for v in cells) + " |")

# ---- 只說明適用範圍的段落 ----
scopes = [(c, r["location"], r["scope"], len(r["rules"])) for c, rows in all_rows.items() for r in rows if r.get("scope")]
if scopes:
    print("\n只說明適用範圍的段落（scope）：")
    for c, loc, sc, n in scopes:
        print(f"- {c} {loc}：{sc}" + (f"（另有 {n} 條規定）" if n else "（沒有規定）"))

# ---- 一致性：原文相同的段落，拆出來的結果要一樣 ----
groups = {}
for c, locs in texts.items():
    for loc, t in locs.items():
        groups.setdefault(norm(t), []).append((c, loc))
same = [g for g in groups.values() if len({c for c, _ in g}) > 1 and all((c, l) in row_of for c, l in g)]
if same:
    bad = [g for g in same if len({json.dumps(row_of[x]["rules"], ensure_ascii=False, sort_keys=True) for x in g}) > 1]
    print(f"\n原文相同的段落 {len(same)} 組，結果一致 {len(same) - len(bad)} 組")
    for g in bad:
        print("  ❌ 不一致：" + "、".join(f"{c} {l}" for c, l in g))

warns = [(c, r["location"], w) for c, rows in all_rows.items() for r in rows for w in r["warnings"]]
if warns:
    print("\n需人工確認：")
    for c, loc, w in warns:
        print(f"- {c} {loc}：{w}")
