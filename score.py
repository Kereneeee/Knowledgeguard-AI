"""對答案並記分數。
  python score.py                         假資料冒煙測試（確認流程沒壞，不寫入 scores.csv）
  python score.py --baseline              把期中 System 1（Verification Log v1.1）的分數寫進 scores.csv
  python score.py --gold                  用真答案表跑 System 2（＝ python run_pipeline.py），答對幾組寫進 scores.csv
冒煙測試用假工具（mcp_server_stub）＋規則版判斷，不用 API key。"""
import argparse, asyncio, csv, datetime, os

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
    """假工具冒煙測試：跑 stub_data 的組別，比對規則版判斷的結果。"""
    import run_pipeline
    run_pipeline.SERVER_CMD = run_pipeline.STUB_SERVER
    report, _, _ = asyncio.run(run_pipeline.run_all(pairs=pairs))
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
    ap.add_argument("--gold", nargs="?", const="gold.csv")
    a = ap.parse_args()
    if a.baseline:
        g = read_gold(a.gold or "gold.csv")
        c = sum(r["system1_v1_1"] == "correct" for r in g)
        p = sum(r["system1_v1_1"] == "partial" for r in g)
        append_score("System1 v1.1", c, p, len(g), "Verification Log v1.1（2026-11-30）")
        print(f"System 1 基準分數：完全正確 {c}、部分正確 {p}、共 {len(g)} 題")
    elif a.gold:
        import run_pipeline                # 真工具（MCP）＋Gemini，會自己寫 results_system2/ 和 scores.csv
        run_pipeline.main([])
    else:
        from stub_data import PAIRS
        ok = grade(PAIRS, {p: e for p, (_, _, e) in PAIRS.items()})
        print(f"\n冒煙測試：{ok}/{len(PAIRS)}（假資料，不寫入 scores.csv）")
