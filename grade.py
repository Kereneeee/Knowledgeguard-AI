r"""
KnowledgeGuard AI — 自動對答案程式

用法（在 repo 最外層、已啟動 .venv 的終端機）：
    python grade.py                      對 System 1 的結果（results 資料夾）
    python grade.py --system 2           對 System 2 的結果（results_system2 資料夾）
    python grade.py --dir 某個資料夾      指定結果放在哪個資料夾

需要的套件：openpyxl（讀 Excel 用）。沒有的話先執行：
    python -m pip install openpyxl

它做的事：
    1. 讀答案表（docs 裡檔名有「答案表」的 xlsx，第 2 頁）→ 每一組的正確答案
    2. 讀系統輸出（case_01.json、case_02.json …）→ 每一組系統判斷的結果
    3. 一組一組比對，印出表格和總分，並存成 grade_report.csv

判定方式（只看結論，不看理由寫得好不好，理由還是要人工看）：
    正確     ：結果對，而且「以哪份為準」也對（答案表沒寫以哪份為準的題目，只看結果）
    部分正確 ：結果對，但「以哪份為準」錯了或沒寫
    錯誤     ：結果錯，或系統沒有輸出
"""
import argparse   # 讀取指令後面的參數，例如 --system 2
import csv        # 把結果存成 Excel 打得開的 csv
import glob       # 用萬用字元找檔案，例如 docs/*答案表*.xlsx
import json       # 讀系統輸出的 json 檔
import os         # 組合檔案路徑
import re         # 用規則從文字裡找出「以 R2 為準」這種寫法
import sys        # 印出錯誤訊息後結束程式

# ---------- 可調設定 ----------
ANSWER_SHEET = "2_答案表"          # 答案表在 Excel 的哪一頁
LABELS = ["Outdated", "Contradiction", "Ambiguous", "Insufficient", "Consistent"]  # 五種結果，也是整組判斷的優先順序（越前面越優先）
ZH_TO_LABEL = {"過期": "Outdated", "矛盾": "Contradiction", "模糊": "Ambiguous",
               "證據不足": "Insufficient", "一致": "Consistent"}  # 答案表用中文寫時，對應到英文標籤

# 答案表文字寫不清楚、或組內還沒決定的題目，在這裡直接指定正確答案（會蓋掉從答案表讀到的）
# 第 6 組：答案表原意是「證據不足」。如果組內決定改成「矛盾、以 R2 為準、依據效力層級」，
#          就把下面第一行加上 # 變成註解，再把第二行前面的 # 拿掉
EXPECTED_OVERRIDE = {
    6: {"result": "Contradiction", "authoritative": "R2", "basis": "效力層級"},
    # 6: {"result": "Contradiction", "authoritative": "R2", "basis": "效力層級"},
}


# ---------- 1. 讀答案表 ----------
def find_answer_file() -> str:
    hits = glob.glob(os.path.join("docs", "*答案表*.xlsx"))  # 在 docs 裡找檔名有「答案表」的 Excel
    if len(hits) != 1:                                       # 找不到，或找到好幾個，都沒辦法確定用哪個
        sys.exit(f"在 docs 裡找到 {len(hits)} 個答案表檔案：{hits}，請確認只有一個")
    return hits[0]


def doc_code(cell: str) -> str:
    m = re.match(r"\s*([RS]\d+)", str(cell))  # 「R1 舊版請假規則」→ 取開頭的 R1
    return m.group(1) if m else str(cell).strip()


def parse_expected(text: str, doc1: str, doc2: str) -> dict:
    text = str(text)
    result = next((lab for lab in LABELS if lab in text), None)  # 先找英文標籤，例如 Outdated
    if result is None:                                            # 沒有英文標籤，就找中文，例如「一致」
        result = next((lab for zh, lab in ZH_TO_LABEL.items() if text.startswith(zh)), None)
    auth = None
    m = re.search(r"以\s*([RS]\d+)\s*為準", text)                # 「以 R2 為準」→ R2
    if m:
        auth = m.group(1)
    else:
        m = re.search(r"([RS]\d+)\s*已過期", text)               # 「R1 已過期」→ 另一份（R2）才是準的
        if m:
            auth = doc2 if m.group(1) == doc1 else doc1
    return {"result": result, "authoritative": auth, "basis": None}


def load_answer_key() -> dict:
    try:
        import openpyxl  # 讀 Excel 的套件，放在這裡載入，沒裝的話可以給清楚的提示
    except ImportError:
        sys.exit("缺少 openpyxl，請先執行：python -m pip install openpyxl")
    path = find_answer_file()
    ws = openpyxl.load_workbook(path, data_only=True)[ANSWER_SHEET]  # 打開答案表那一頁
    rows = list(ws.iter_rows(values_only=True))                      # 每一列變成一個 tuple
    header = [str(h).strip() if h else "" for h in rows[0]]          # 第一列是標題
    col = {name: header.index(name) for name in ("編號", "文件1", "文件2", "正確答案")}  # 找出需要的欄位在第幾欄
    key = {}
    for row in rows[1:]:                                             # 從第二列開始是題目
        if row[col["編號"]] is None:                                  # 空白列跳過
            continue
        no = int(row[col["編號"]])
        d1, d2 = doc_code(row[col["文件1"]]), doc_code(row[col["文件2"]])
        exp = parse_expected(row[col["正確答案"]], d1, d2)
        exp.update(EXPECTED_OVERRIDE.get(no, {}))                     # 有手動指定的題目就用指定的
        exp.update({"docs": (d1, d2), "text": str(row[col["正確答案"]])})
        key[no] = exp
    return key


# ---------- 2. 讀系統輸出，算出「整組的最終判斷」 ----------
def code_from_file(name: str) -> str:
    return os.path.basename(str(name)).split("_")[0]  # 「R2_2026_學務處_…pdf」→ R2


def verdict_system1(findings: list) -> dict:
    # System 1 沒有整組判斷，所以照共同規則 7 的優先順序，自己算出來
    if not findings:
        return {"result": None, "authoritative": None, "basis": None}  # 沒有任何輸出
    results = [f.get("result") for f in findings]
    final = min(results, key=lambda r: LABELS.index(r) if r in LABELS else 99)  # 取優先順序最前面的結果
    auths = []
    for f in findings:
        if f.get("result") != final:
            continue                                   # 只看跟最終結果一樣的那幾筆
        side = f.get("authoritative")                  # System 1 寫的是 doc_a / doc_b / unknown
        if side in ("doc_a", "doc_b"):
            auths.append(code_from_file(f["a" if side == "doc_a" else "b"]["doc"]))  # 換成文件代號
    auth = max(set(auths), key=auths.count) if auths else None  # 取最多筆同意的那份
    return {"result": final, "authoritative": auth, "basis": None}


def verdict_system2(data: dict) -> dict:
    # System 2 照後端回傳格式，直接讀 final_verdict
    if data.get("status") == "error":
        return {"result": None, "authoritative": None, "basis": None, "error": data.get("error")}
    fv = data.get("final_verdict") or {}
    return {"result": fv.get("result"), "authoritative": fv.get("authoritative"),
            "basis": fv.get("authority_basis")}


def load_output(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):        # System 1 的輸出是一串段落判斷（list）
        return verdict_system1(data)
    return verdict_system2(data)      # System 2 的輸出是一個物件（dict）


# ---------- 3. 比對 ----------
def judge(exp: dict, got: dict) -> tuple[str, str]:
    if got.get("error"):
        return "錯誤", f"系統出錯：{got['error']}"
    if got["result"] is None:
        return "錯誤", "沒有輸出"
    if got["result"] != exp["result"]:
        return "錯誤", "結果不對"
    if exp["authoritative"] and got["authoritative"] != exp["authoritative"]:
        return "部分正確", "結果對，但以哪份為準不對或沒寫"
    if exp["basis"] and got.get("basis") != exp["basis"]:
        return "部分正確", f"結果對，但依據應該是「{exp['basis']}」"
    return "正確", ""


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # 讓 Windows 終端機正常顯示中文
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", choices=["1", "2"], default="1")
    ap.add_argument("--dir", help="結果資料夾（不填就用預設）")
    args = ap.parse_args()
    out_dir = args.dir or ("results" if args.system == "1" else "results_system2")
    if not os.path.isdir(out_dir):
        sys.exit(f"找不到資料夾 {out_dir}")

    key = load_answer_key()
    print(f"答案表共 {len(key)} 組，對照資料夾：{out_dir}\n")
    rows, score = [], {"正確": 0, "部分正確": 0, "錯誤": 0}
    for no, exp in sorted(key.items()):
        path = os.path.join(out_dir, f"case_{no:02d}.json")
        got = load_output(path) if os.path.exists(path) else {"result": None, "authoritative": None, "basis": None}
        verdict, note = judge(exp, got)
        if not os.path.exists(path):
            note = "找不到結果檔"
        score[verdict] += 1
        want = exp["result"] + (f"／以 {exp['authoritative']} 為準" if exp["authoritative"] else "")
        have = (got["result"] or "—") + (f"／以 {got['authoritative']} 為準" if got["authoritative"] else "")
        rows.append([no, " vs ".join(exp["docs"]), want, have, verdict, note])
        mark = {"正確": "✅", "部分正確": "⚠️", "錯誤": "❌"}[verdict]
        print(f"{mark} 第 {no:>2} 組 {' vs '.join(exp['docs']):<9} 正確：{want:<28} 系統：{have:<28} {note}")

    total = len(key)
    print(f"\n總分：正確 {score['正確']} / {total}（部分正確 {score['部分正確']}、錯誤 {score['錯誤']}）")
    print("提醒：程式只比對結論，理由和引用的原文還是要人工抽查。")
    with open("grade_report.csv", "w", encoding="utf-8-sig", newline="") as f:  # utf-8-sig：Excel 開中文不亂碼
        w = csv.writer(f)
        w.writerow(["編號", "文件", "正確答案", "系統結果", "判定", "說明"])
        w.writerows(rows)
    print("詳細結果已存到 grade_report.csv")


if __name__ == "__main__":
    main()