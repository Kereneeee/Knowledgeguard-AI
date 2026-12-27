"""改前改後計時：同一組文件，一組一組判斷 vs 多組段落同時判斷，各跑 ROUNDS 次（真的呼叫 Gemini，不用快取）。
用法：python benchmark_parallel.py [組別，預設 2]     結果寫進 docs/parallel_timing.txt
規則抽取的結果先準備好，不算在時間裡（兩種做法一樣）；llm_cache.json 不會被讀或改。"""
import asyncio, datetime, os, sys, tempfile, time
import kg_core, parallel_verify, run_pipeline
from agents import VerificationAgent
from verification_llm import LLMVerificationAgent

ROUNDS = 2
GAP = 15              # 每次之間停幾秒，免得兩種做法加起來超過 Gemini 每分鐘上限（被擋會等 30 秒，時間就不準）
OUT = os.path.join(run_pipeline.ROOT, "docs", "parallel_timing.txt")
DELAY = kg_core.CALL_DELAY
stats = {"calls": 0, "retries": 0}
_ask = kg_core._ask_gemini


def counted(prompt):
    stats["calls"] += 1
    return _ask(prompt)


def show(*a, **k):                                   # kg_core 遇到 429／503 重試時會 print，順便記次數
    stats["retries"] += "暫時無法使用" in str(a[0])
    print(*a, **k)


def run(pair, ver):
    spent = []
    inner = ver.run

    async def timed(tc, pk):
        t = time.perf_counter()
        await inner(tc, pk)
        spent.append(time.perf_counter() - t)
    ver.run = timed
    kg_core._cache = {}
    if os.path.exists(kg_core.CACHE_FILE):
        os.remove(kg_core.CACHE_FILE)                # 只會是下面 main 開的暫存檔
    stats.update(calls=0, retries=0)
    t = time.perf_counter()
    report, _, (pk,) = asyncio.run(run_pipeline.run_all(None, pair, ver))
    total = time.perf_counter() - t
    if any(f.get("label") == "ERROR" for f in report):
        sys.exit(f"有一次沒判斷完，不能當計時結果：{report[0]['reason']}")
    return sum(spent), total, [f["result"] for f in pk.findings]


def main(nums):
    if not os.environ.get("GEMINI_API_KEY"):
        sys.exit("GEMINI_API_KEY is not set")
    gold, lines = run_pipeline.gold_pairs(), []

    def log(s):
        print(s, flush=True)
        lines.append(s)
    kg_core._ask_gemini, kg_core.print = counted, show
    log(f"{datetime.datetime.now():%Y-%m-%d %H:%M}  model={kg_core.LLM_MODEL}  max_parallel={parallel_verify.MAX_PARALLEL}")
    with tempfile.TemporaryDirectory() as tmp:
        kg_core.CACHE_FILE = os.path.join(tmp, "cache.json")
        for n in nums:
            pair = {f"Q{n}": gold[f"Q{n}"]}
            print("preparing rules (not timed)...", flush=True)
            asyncio.run(run_pipeline.run_all(None, pair, VerificationAgent()))
            log(f"pair {n}: {gold[f'Q{n}'][0]} vs {gold[f'Q{n}'][1]}")
            verify, whole = {"before": [], "after": []}, {"before": [], "after": []}
            for r in range(ROUNDS):
                for mode in (("before", "after") if r % 2 == 0 else ("after", "before")):   # 輪流先跑，避免剛好碰到 Gemini 忙
                    time.sleep(GAP)
                    if mode == "before":
                        kg_core.CALL_DELAY = DELAY
                        ver = LLMVerificationAgent(kg_core.call_llm)
                    else:
                        ver = parallel_verify.ParallelVerificationAgent()
                    v, t, labels = run(pair, ver)
                    verify[mode].append(v)
                    whole[mode].append(t)
                    log(f"  {mode:6} verification {v:5.1f}s  whole check {t:5.1f}s  calls={stats['calls']} retries={stats['retries']}  {labels}")
            avg = lambda x: sum(x) / len(x)
            for name, d in (("verification", verify), ("whole check", whole)):
                log(f"  average {name}: {avg(d['before']):.1f}s -> {avg(d['after']):.1f}s  ({avg(d['before']) / avg(d['after']):.1f}x)")
    with open(OUT, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n\n")
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main([int(a) for a in sys.argv[1:]] or [2])
