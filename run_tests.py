r"""
KnowledgeGuard AI — 跑答案表的 30 組測試（System 1）

用法（先啟動 .venv、設定 GEMINI_API_KEY）：
    python run_tests.py          跑全部 30 組（已經跑過的會跳過，省額度）
    python run_tests.py 1 2 5    只跑第 1、2、5 組
    python run_tests.py --force  全部重跑

重要：這支程式「只知道每一組要比哪兩份文件」，完全不讀答案表。
答案表只給測試的人對照用，不能放進 docs 資料夾，也不能給 AI 看。

結果：
    results/case_01.json …   每組的詳細結果（每段比對、AI 理由、原文）
    results/summary.csv      每組一列，可以直接用 Excel 開，複製到答案表的
                             「System 1 實際輸出」欄
"""
import os
import sys
import csv
import json
import glob

import kg_core

DOC_DIRS = [os.path.join("docs", "真實規定"), os.path.join("docs", "模擬文件")]
OUT_DIR = "results"

# 每組要比的兩份文件：用「檔名裡一定會出現的關鍵字」找檔案（全部關鍵字都要符合）
# 如果找不到檔案，看錯誤訊息列出的實際檔名，改這裡的關鍵字就好
DOCS = {
    "R1": ["請假規則", "108"],
    "R2": ["請假規則", "114"],
    "R3": ["選課", "2018"],
    "R5": ["選課", "現行"],
    "R7": ["宿舍管理"],
    "R9": ["考試請假規則"],
    "S1": ["S1_"], "S2": ["S2_"], "S3": ["S3_"], "S4": ["S4_"],
    "S5": ["S5_"], "S6": ["S6_"], "S7": ["S7_"], "S8": ["S8_"],
    "S9": ["S9_"],
    # R10 以後直接用檔名開頭的代號（底線不能省，才不會 R1 找到 R10）
    "R10": ["R10_"], "R11": ["R11_"], "R12": ["R12_"], "R13": ["R13_"], "R14": ["R14_"],
    "R15": ["R15_"], "R16": ["R16_"], "R17": ["R17_"], "R18": ["R18_"], "R19": ["R19_"],
    "R20": ["R20_"], "R21": ["R21_"], "R22": ["R22_"], "R23": ["R23_"], "R24": ["R24_"],
    "R25": ["R25_"], "R26": ["R26_"], "R27": ["R27_"], "R29": ["R29_"], "R30": ["R30_"],
}

# 答案表的 30 組（只有編號、要比的文件、主題，沒有答案）
CASES = [
    (1, "R1", "R2", "公假核准、事假證明"),
    (2, "S1", "R2", "公假核准門檻"),
    (3, "S2", "S3", "停修後學分下限"),
    (4, "S4", "S5", "考試請假是否需證明"),
    (5, "S6", "R7", "住民大會出席"),
    (6, "S7", "R2", "事假證明、請假單"),
    (7, "S8", "R2", "公假申請時機與天數"),
    (8, "R3", "R5", "大一國防課程"),
    (9, "R2", "R9", "請假"),
    (10, "S4", "R5", "學分上下限"),
    (11, "R10", "R11", "學則、轉系"),
    (12, "R10", "R12", "學則、雙主修"),
    (13, "R10", "R13", "學則、輔系"),
    (14, "R12", "R13", "雙主修、輔系"),
    (15, "R14", "R27", "科目抵免、學分抵認"),
    (16, "R10", "R15", "學則、成績考評及學分核計"),
    (17, "R10", "R16", "學則、更正學期成績"),
    (18, "R10", "R17", "學則、校際選課"),
    (19, "R15", "R18", "學分核計、暑期班"),
    (20, "R10", "R18", "學則、暑期班"),
    (21, "R10", "R19", "學則、出境期間學籍處理"),
    (22, "R19", "R20", "出境期間學籍處理、國內交換"),
    (23, "R10", "R20", "學則、國內交換"),
    (24, "R21", "R22", "助學金"),
    (25, "R23", "S4", "學生社團"),
    (26, "R24", "R9", "調整考試形式、考試請假"),
    (27, "R25", "R26", "資管系修業規則"),
    (28, "R26", "R29", "修業規則、基本素養檢測"),
    (29, "R26", "R30", "資管系與統資系修業規則"),
    (30, "R10", "S9", "學則、註冊須知"),
]


def all_files() -> list[str]:
    files = []
    for d in DOC_DIRS:
        for ext in ("pdf", "docx", "txt"):
            files += glob.glob(os.path.join(d, f"*.{ext}"))
    return files


def find_doc(code: str, files: list[str]) -> str:
    keys = DOCS[code]
    hits = [f for f in files if all(k in os.path.basename(f) for k in keys)]
    if len(hits) == 1:
        return hits[0]
    print(f"\n找不到 {code} 的檔案（關鍵字 {keys} 符合 {len(hits)} 個）。資料夾裡的檔案有：")
    for f in files:
        print("   ", os.path.basename(f))
    print("請修改 run_tests.py 上方 DOCS 裡的關鍵字。")
    sys.exit(1)


def summarize(results: list[dict]) -> tuple[str, str]:
    if not results:
        return "沒有找到相似段落", "（可把 kg_core.py 的 DIST_THRESHOLD 調大再重跑）"
    counts = {}
    for r in results:
        result = r.get("result", r.get("type", "?"))
        counts[result] = counts.get(result, 0) + 1
    count_text = "、".join(f"{k} {v}" for k, v in counts.items())
    detail = "\n".join(
        f"[{r.get('result', r.get('type'))}] 段落{r['a']['para']} ↔ 段落{r['b']['para']}："
        f"{r.get('reason', '')} 建議：{r.get('suggestion', '未提供')}"
        for r in results)
    return count_text, detail


def main():
    args = sys.argv[1:]
    force = "--force" in args
    picked = {int(a) for a in args if a.isdigit()}
    files = all_files()
    if not files:
        print(f"在 {DOC_DIRS} 裡找不到任何文件，請先把組長給的兩個資料夾放進 docs/")
        sys.exit(1)
    os.makedirs(OUT_DIR, exist_ok=True)

    for no, c1, c2, topic in CASES:
        if picked and no not in picked:
            continue
        out = os.path.join(OUT_DIR, f"case_{no:02d}.json")
        if os.path.exists(out) and not force:
            print(f"第 {no} 組已經跑過，跳過（要重跑加 --force）")
            continue
        f1, f2 = find_doc(c1, files), find_doc(c2, files)
        print(f"\n=== 第 {no} 組：{c1} vs {c2}（{topic}）===")
        docs = [(os.path.basename(f), open(f, "rb").read()) for f in (f1, f2)]
        kg_core.analyze(docs, result_file=out)

    # 不管這次跑了哪幾組，都用已經存好的結果重新產生 summary.csv
    rows = []
    for no, c1, c2, topic in CASES:
        out = os.path.join(OUT_DIR, f"case_{no:02d}.json")
        if not os.path.exists(out):
            continue
        with open(out, encoding="utf-8") as f:
            results = json.load(f)
        count_text, detail = summarize(results)
        rows.append([no, c1, c2, topic, len(results), count_text, detail])
    path = os.path.join(OUT_DIR, "summary.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:  # utf-8-sig：Excel 開中文不亂碼
        w = csv.writer(f)
        w.writerow(["編號", "文件1", "文件2", "主題", "送AI判斷組數", "判斷統計", "System 1 實際輸出"])
        w.writerows(rows)
    print(f"\n完成，{len(rows)} 組結果已整理到 {path}")


if __name__ == "__main__":
    main()