"""多組段落同時判斷（12/18 評審會後的優化，詩媗）。
原本：LLMVerificationAgent 一組判斷完才問下一組，而且 kg_core 規定每次呼叫 Gemini 至少隔 CALL_DELAY（4 秒）。
現在：同一組文件的段落同時送出（最多 MAX_PARALLEL 組），改用「60 秒內最多 MAX_PER_MINUTE 次」控制用量，不用每次都等 4 秒。
判斷方法完全沒變：一樣是 verify_pair＋程式檢查＋evidence_check，結果照原本的段落順序排。
rule_extraction 沒有改成同時跑：新舊版沒改的條文要沿用前一份拆好的規則，同時拆會沿用不到。"""
import asyncio, threading, time
from collections import deque
from verification_llm import LLMVerificationAgent

MAX_PARALLEL = 4          # 一次最多同時判斷幾組段落
MAX_PER_MINUTE = 12       # 比原本的上限（60 秒 / 4 秒 = 15 次）低一點，留給 MCP server 的 rule_extraction


class RateLimiter:
    """任何連續 period 秒內最多放行 limit 次；還沒滿就馬上放行，滿了才等。可以給多個執行緒共用。"""
    def __init__(self, limit=MAX_PER_MINUTE, period=60.0, clock=time.monotonic, sleep=time.sleep):
        self.limit, self.period, self.clock, self.sleep = limit, period, clock, sleep
        self._lock, self._starts = threading.Lock(), deque()

    def wait(self):
        while True:
            with self._lock:
                now = self.clock()
                while self._starts and now - self._starts[0] >= self.period:
                    self._starts.popleft()
                if len(self._starts) < self.limit:
                    self._starts.append(now)
                    return
                left = self.period - (now - self._starts[0])
            self.sleep(max(left, 0.01))


_limiter = RateLimiter()
_cache_lock = threading.Lock()


def call_llm(prompt: str) -> str:
    """跟 kg_core.call_llm 一樣（同一份快取、同樣的重試），差別是可以同時呼叫，用量改由 _limiter 控制。"""
    import kg_core
    kg_core.CALL_DELAY = 0                      # 只影響這個程式，不影響 MCP server 和 System 1
    key = f"{kg_core.LLM_MODEL}\n{prompt}"
    with _cache_lock:
        cache = kg_core._load_cache()
        if key not in cache:                    # MCP server 可能剛寫進檔案
            on_disk = kg_core._read_cache_file()
            if key in on_disk:
                cache[key] = on_disk[key]
        if key in cache:                        # 問過的不算次數、也不用等
            return cache[key]
    _limiter.wait()
    answer = kg_core._ask_gemini(prompt)
    with _cache_lock:                           # 同一個程式裡一次只有一個執行緒寫快取
        kg_core._save_cache(key, answer)
    return answer


class ParallelVerificationAgent(LLMVerificationAgent):
    """run 的步驟跟 LLMVerificationAgent.run 相同，只有 verify_pair 改成同時跑（tests/test_parallel.py 會比對兩者結果一樣）。"""
    def __init__(self, call_llm=call_llm, max_parallel=MAX_PARALLEL):
        super().__init__(call_llm)
        self.max_parallel = max_parallel

    async def run(self, tc, pk):
        pk.findings = []
        cmp = await self.compare(tc, pk)
        if not pk.matches:
            pk.need = "找不到講同一件事的段落"
            return
        docs = {d: dict(pk.docs[d]) for d in (pk.doc_a, pk.doc_b)}
        for d in docs:
            if "header" not in docs[d] or "full_text" not in docs[d]:
                head, full = await self._doc_text(tc, d)
                docs[d].setdefault("header", head)
                docs[d].setdefault("full_text", full)
        slots = asyncio.Semaphore(self.max_parallel)

        async def judge(a, b):
            async with slots:
                return await asyncio.to_thread(self.va.verify_pair, self._pair(pk, a, b), docs, self.call_llm, cmp)

        # 有一組失敗也等其他組問完（答案會存進快取，重跑不用再問），再把錯誤往上丟
        results = await asyncio.gather(*(judge(a, b) for a, b in pk.matches), return_exceptions=True)
        for r in results:
            if isinstance(r, BaseException):
                raise r
        for (a, b), f in zip(pk.matches, results):      # 工具呼叫（很快）照原本順序做，trace 的順序也跟以前一樣
            f["topic"] = f.get("topic") or pk.match_info.get((a, b), {}).get("topic")
            tc.trace.append({"pair": pk.pair_id, "agent": self.name, "tool": "verify_pair",
                             "args": {"pair": [a, b], "result": f["result"]}})
            await self._evidence(tc, f, a, b, pk)
            pk.findings.append(f)
        if all(f["result"] == "Insufficient" for f in pk.findings):
            pk.need = "每一組段落都證據不足"
