"""
把 Rule Extraction 抽查的 20 條規定做成 Excel 檢查表（珮君，第 2 週檢查點）

先跑耘卉的程式拆規定（會呼叫 Gemini，結果存在 data/）：
    $env:GEMINI_API_KEY="你的key"
    python scripts/run_rule_extraction.py
再跑這支（不會呼叫 AI、不花額度）：
    python scripts/rule_audit_xlsx.py
輸出：
    Rule_Extraction_抽查表.xlsx（repo 最外層）
    每一列是一條規定：左邊是段落原文和 AI 拆出的欄位，右邊黃色欄位用下拉選單填「對／錯」，
    「統計」分頁會自動算出每個欄位的正確率。

抽哪 20 條：跟 run_rule_extraction.py 印出來的表格一樣（先放答案表第 2、3、5、8 組的關鍵段落，
再輪流從其他文件依段落順序補，不挑結果好看的）。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo 最外層
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from kg_tools import store                                 # noqa: E402  讀耘卉存好的段落原文
from verification_agent import norm                        # noqa: E402  比對原文是否相同（NFKC＋去空白）

from openpyxl import Workbook                              # noqa: E402  做 Excel
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # noqa: E402
from openpyxl.worksheet.datavalidation import DataValidation           # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")               # Windows 終端機印中文不會亂碼

SRC = os.path.join("data", "rule_extraction.json")        # 耘卉的程式拆好的全部結果
OUT = "Rule_Extraction_抽查表.xlsx"
SAMPLE = 20
# 抽樣規則和 run_rule_extraction.py 一樣（兩邊要一起改）
KEY = [("S1", "第三點"), ("S1", "第四點"), ("R2", "第五條"), ("S2", "第一點"), ("S3", "第一點"),
       ("S6", "第三點"), ("R7", "第十八條"), ("R3", "第六條")]
KEY_MAX_RULES = 3

if not os.path.exists(SRC):
    sys.exit(f"找不到 {SRC}，請先執行：python scripts/run_rule_extraction.py")
with open(SRC, encoding="utf-8") as f:
    all_rows = json.load(f)                                # {文件代號: [每段一筆 {location, rules, scope, warnings}]}
codes = list(all_rows)

# ---- 讀段落原文（拆規定時存進資料庫的）----
conn = store.connect()
texts = {}
for c in codes:
    parsed = store.load(conn, c)
    texts[c] = {p["location"]: p["text"] for p in parsed["passages"]} if parsed else {}
conn.close()

# ---- 抽 20 條：先放關鍵段落，再輪流從其他文件補 ----
row_of = {(c, r["location"]): r for c, rows in all_rows.items() for r in rows}
sample, used = [], set()
for c, loc in KEY:
    r = row_of.get((c, loc))
    if r is None:
        continue
    used.add((c, loc))
    for x in r["rules"][:KEY_MAX_RULES] or [None]:         # 關鍵段落沒拆出規定也要列出來檢查
        sample.append((c, loc, x, r.get("scope"), True))
key_docs = {c for c, _ in KEY}
order = [c for c in codes if c not in key_docs] + [c for c in codes if c in key_docs]
queues = {c: [r for r in all_rows[c] if r["rules"] and (c, r["location"]) not in used] for c in order}
while len(sample) < SAMPLE and any(queues.values()):
    for c in order:
        if queues[c] and len(sample) < SAMPLE:
            r = queues[c].pop(0)
            sample.append((c, r["location"], r["rules"][0], r.get("scope"), False))

# ---- Excel 樣式 ----
FONT = "Microsoft JhengHei"
HEAD = PatternFill("solid", fgColor="1D3A5F")              # 深藍標題列
FILL_IN = PatternFill("solid", fgColor="FFF7D6")           # 黃色＝要填的欄位
KEY_FILL = PatternFill("solid", fgColor="EEF2F6")          # 灰底＝答案表關鍵段落
LINE = Side(style="thin", color="C9D2DC")
BOX = Border(left=LINE, right=LINE, top=LINE, bottom=LINE)


def style_sheet(ws, headers, widths):
    # 寫標題列、設欄寬、凍結第一列
    ws.append(headers)
    for i, (h, w) in enumerate(zip(headers, widths), 1):
        c = ws.cell(1, i)
        c.font = Font(name=FONT, bold=True, color="FFFFFF", size=11)
        c.fill = HEAD
        c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        c.border = BOX
        ws.column_dimensions[c.column_letter].width = w
    ws.row_dimensions[1].height = 36
    ws.freeze_panes = "A2"


def body_cells(ws, first_row):
    # 內文格子：換行、靠上、細框線
    for row in ws.iter_rows(min_row=first_row):
        for c in row:
            c.font = Font(name=FONT, size=10.5)
            c.alignment = Alignment(wrap_text=True, vertical="top")
            c.border = BOX


def show(v):
    return "（空白）" if v in (None, "") else str(v)      # AI 填 null 的欄位顯示成「（空白）」，比較好判斷


wb = Workbook()

# ---- 分頁 0：說明（判斷標準照 rule_extraction.py 給 AI 的規則）----
ws = wb.active
ws.title = "0_說明"
guide = [
    ("Rule Extraction 抽查表", True),
    ("每一列是 AI 從段落拆出的一條規定。對照「段落原文」，在右邊黃色欄位用下拉選單選「對」或「錯」；錯的話在最後一欄寫正確應該是什麼。", False),
    ("灰底的列是答案表第 2、3、5、8 組的關鍵段落，這幾條拆錯會直接影響判斷結果，請特別仔細看。", False),
    ("", False),
    ("各欄位怎麼算「對」", True),
    ("subject（在管什麼事）：10 字內的名詞，有講到這條規定的重點就算對，例如「事假核准」「停修申請期限」。", False),
    ("target（適用的人）：照原文寫的人，例如「學生」「碩士班研究生」。原文這段沒寫是誰，AI 應該留（空白）。", False),
    ("situation（什麼條件下才適用）：只有原文寫了縮小範圍的條件才填，例如「因臨時性比賽無法事前申請者」。"
     "「申請期間」「一般情況」這種標籤、或「超過5日」這種門檻填在這裡都算錯（門檻要放 value）。沒有條件應該是（空白）。", False),
    ("value（要求的內容）：數字門檻、期限、要不要附證明、是義務（應、須）還是權利（得、有…之權利）。"
     "數字或義務／權利跟原文不一樣就算錯；模糊的寫法（原則上、得酌予）要照原文寫。", False),
    ("approver（誰核准或受理）：照原文寫，例如「授課教師」「學務長」。原文沒寫應該是（空白）。", False),
    ("漏拆：這個段落裡還有其他規定，AI 沒有拆出來（例如段落寫了兩種天數各自的核准人，只拆了一條）。"
     "同一段有好幾列時，只在第一列填，其他列選「沒有」，統計才不會重複算。", False),
    ("顯示「—」的列：AI 這段沒有拆出規定，五個欄位不用判斷，只要看「有漏拆嗎」：段落裡其實有規定就選「有」。", False),
    ("", False),
    ("為什麼要檢查", True),
    ("期中 System 1 把「情境不同」的規定拿來比，誤判成矛盾（VL-05、VL-14）。System 2 改成先把規定拆成欄位，"
     "只有 situation 相同、value 不同才算矛盾，所以欄位拆錯會直接讓判斷出錯。", False),
]
for text, bold in guide:
    ws.append([text])
    c = ws.cell(ws.max_row, 1)
    c.font = Font(name=FONT, size=12 if bold else 11, bold=bold)
    c.alignment = Alignment(wrap_text=True, vertical="top")
ws.column_dimensions["A"].width = 110

# ---- 分頁 1：抽查 ----
ws = wb.create_sheet("1_抽查")
FIELDS = ["subject", "target", "situation", "value", "approver"]
headers = (["#", "文件", "位置", "關鍵段落", "段落原文", "AI 拆出的那一句（quote）"] + [f"AI：{x}" for x in FIELDS]
           + [f"{x} 對嗎" for x in FIELDS] + ["有漏拆嗎", "錯在哪／正確應該是"])
widths = [5, 7, 10, 8, 48, 28] + [14, 12, 16, 24, 12] + [9] * 5 + [9, 30]
style_sheet(ws, headers, widths)
for i, (c, loc, x, scope, is_key) in enumerate(sample, 1):
    passage = texts.get(c, {}).get(loc, "（資料庫裡找不到這段原文）")
    if x is None:                                          # 關鍵段落 AI 沒拆出規定
        note = f"AI 沒有拆出規定（判斷為只說明適用範圍：{scope}）" if scope else "AI 沒有拆出規定"
        ws.append([i, c, loc, "是" if is_key else "", passage, note] + ["—"] * 5 + ["—"] * 5 + ["", ""])
    else:
        r = x["rule"]
        ws.append([i, c, loc, "是" if is_key else "", passage, x.get("quote")] + [show(r.get(k)) for k in FIELDS]
                  + [""] * 5 + ["", ""])
last = ws.max_row
body_cells(ws, 2)
first_judge, last_judge = 12, 17                           # 「subject 對嗎」到「有漏拆嗎」這幾欄
for row in range(2, last + 1):
    ws.row_dimensions[row].height = 120
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row, col)
        if col >= first_judge:
            cell.fill = FILL_IN                            # 黃色＝要填
            if col < len(headers):
                cell.alignment = Alignment(horizontal="center", vertical="top")
        elif ws.cell(row, 4).value == "是":
            cell.fill = KEY_FILL                           # 灰底＝關鍵段落
ok_list = DataValidation(type="list", formula1='"對,錯,—"', allow_blank=True)
miss_list = DataValidation(type="list", formula1='"沒有,有"', allow_blank=True)
ws.add_data_validation(ok_list)
ws.add_data_validation(miss_list)
ok_list.add(f"L2:P{last}")                                 # 五個欄位的「對嗎」
miss_list.add(f"Q2:Q{last}")                               # 有漏拆嗎

# ---- 分頁 2：統計（用公式，填完會自動更新）----
ws2 = wb.create_sheet("2_統計")
style_sheet(ws2, ["欄位", "對", "錯", "正確率", "說明"], [14, 8, 8, 10, 60])
col_of = {"subject": "L", "target": "M", "situation": "N", "value": "O", "approver": "P"}
for k in FIELDS:
    col = col_of[k]
    r = ws2.max_row + 1
    ws2.append([k, f'=COUNTIF(\'1_抽查\'!{col}2:{col}{last},"對")', f'=COUNTIF(\'1_抽查\'!{col}2:{col}{last},"錯")',
                f'=IF(B{r}+C{r}=0,"",B{r}/(B{r}+C{r}))', ""])
r = ws2.max_row + 1
ws2.append(["全部欄位", f"=SUM(B2:B{r - 1})", f"=SUM(C2:C{r - 1})", f'=IF(B{r}+C{r}=0,"",B{r}/(B{r}+C{r}))',
            "五個欄位加起來的正確率"])
r = ws2.max_row + 1
ws2.append(["有漏拆的段落", f'=COUNTIF(\'1_抽查\'!Q2:Q{last},"有")', "", "", "這幾條所在的段落還有規定沒拆出來"])
r = ws2.max_row + 1
judged = (f"SUMPRODUCT(((\'1_抽查\'!L2:L{last}=\"對\")+(\'1_抽查\'!L2:L{last}=\"錯\")>0)*1)")   # 已經判斷過的條數（不含「—」和還沒填的）
ws2.append(["整條都對", f'=SUMPRODUCT((\'1_抽查\'!L2:L{last}="對")*(\'1_抽查\'!M2:M{last}="對")*(\'1_抽查\'!N2:N{last}="對")'
            f'*(\'1_抽查\'!O2:O{last}="對")*(\'1_抽查\'!P2:P{last}="對"))', f"={judged}",
            f'=IF(C{r}=0,"",B{r}/C{r})', "B＝五個欄位都對的條數，C＝已經判斷過的條數（AI 沒拆出規定的「—」不算）"])
body_cells(ws2, 2)
for row in range(2, ws2.max_row + 1):
    ws2.cell(row, 4).number_format = "0%"

# ---- 分頁 3：其他要注意的（適用範圍、一致性、AI 自己說需人工確認的）----
ws3 = wb.create_sheet("3_其他")
style_sheet(ws3, ["類型", "文件", "位置", "內容"], [16, 8, 12, 90])
for c, rows in all_rows.items():
    for r in rows:
        if r.get("scope"):
            ws3.append(["只說明適用範圍", c, r["location"], r["scope"] + (f"（另有 {len(r['rules'])} 條規定）" if r["rules"] else "")])
groups = {}
for c, locs in texts.items():
    for loc, t in locs.items():
        groups.setdefault(norm(t), []).append((c, loc))
for g in groups.values():                                  # 原文相同的段落（例如新舊版沒改的條文），拆出來要一樣
    if len({c for c, _ in g}) > 1 and all(x in row_of for x in g):
        same = len({json.dumps(row_of[x]["rules"], ensure_ascii=False, sort_keys=True) for x in g}) == 1
        ws3.append(["原文相同的段落", "、".join(c for c, _ in g), "、".join(l for _, l in g),
                    "拆出來的結果一致" if same else "❌ 拆出來的結果不一致，請檢查"])
for c, rows in all_rows.items():
    for r in rows:
        for w in r["warnings"]:
            ws3.append(["AI 說需人工確認", c, r["location"], w])
body_cells(ws3, 2)

wb.save(OUT)
print(f"已產生 {OUT}：{len(sample)} 條規定（其中 {sum(1 for s in sample if s[4])} 條是答案表的關鍵段落）")
print("打開「1_抽查」分頁，在黃色欄位選「對／錯」，「2_統計」會自動算正確率。")
