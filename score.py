"""對答案並記分數。
  python score.py                         假資料冒煙測試（確認流程沒壞，不寫入 scores.csv）
  python score.py --baseline              把期中 System 1（Verification Log v1.1）的分數寫進 scores.csv
  python score.py --gold gold.csv --log 備註   用真答案表跑 System 2，答對幾組寫進 scores.csv（每週日跑）
答案表與真工具都到位前，--gold 會看到大多數題目是「—」，這是正常的。"""
import argparse, asyncio, csv, datetime, os
from run_pipeline import run_all, USING_STUB
from stub_data import PAIRS

ORDER = ["ERROR", "Contradiction", "Outdated", "Ambiguous", "Insufficient", "Consistent"]  # 嚴重度


def read_gold(path):
    with open(path, encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def append_score(system, correct, partial, total, note):
    new = not os.path.exists("scores.csv")
    with open("scores.csv", "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["time", "system", "correct", "partial", "total", "note"])
        w.writerow([datetime.datetime.now().isoformat(timespec="seconds"), system, correct, partial, total, note])


def grade(pairs, expected):
    report, _ = asyncio.run(run_all(pairs=pairs))
    got = {}
    for f in report:                      # 同一組有多筆時，取最嚴重的一筆
        if f["pair"] not in got or ORDER.index(f["label"]) < ORDER.index(got[f["pair"]]):
            got[f["pair"]] = f["label"]
    for p, e in expected.items():
        mark = "✓" if got.get(p) == e else "✗"
        print(f"{p:>3}: 預期 {e:<22} 實際 {got.get(p, '—'):<22} {mark}")
    return sum(got.get(p) == e for p, e in expected.items())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", action="store_true")
    ap.add_argument("--gold")
    ap.add_argument("--log", default=None)
    a = ap.parse_args()
    if a.baseline:
        g = read_gold(a.gold or "gold.csv")
        c = sum(r["system1_v1_1"] == "correct" for r in g)
        p = sum(r["system1_v1_1"] == "partial" for r in g)
        append_score("System1 v1.1", c, p, len(g), "Verification Log v1.1（2026-11-30）")
        print(f"System 1 基準分數：完全正確 {c}、部分正確 {p}、共 {len(g)} 題")
    elif a.gold:
        g = read_gold(a.gold)
        pairs = {r["q"]: (r["doc1"], r["doc2"], r["expected"]) for r in g}
        ok = grade(pairs, {q: e for q, (_, _, e) in pairs.items() })
        print(f"\n答對 {ok}/{len(g)}")
        if USING_STUB:
            print("⚠ 目前用的是假工具（只認得少數幾組、資料是手寫的），這個分數不是成績，不寫入 scores.csv。")
        elif a.log is not None:
            append_score("System2", ok, 0, len(g), a.log)
    else:
        ok = grade(PAIRS, {p: e for p, (_, _, e) in PAIRS.items()})
        print(f"\n冒煙測試：{ok}/{len(PAIRS)}（假資料，不寫入 scores.csv）")
