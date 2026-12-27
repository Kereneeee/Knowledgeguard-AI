"""多組段落同時判斷（parallel_verify.py）的測試，不用 API key。"""
import asyncio
import os
import sys
import threading
import time
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import kg_core  # noqa: E402
import parallel_verify as pv  # noqa: E402
from agents import Packet  # noqa: E402
from verification_llm import LLMVerificationAgent  # noqa: E402


class TC:
    """假的 MCP：第 2 組的引用對不上原文。"""
    def __init__(self):
        self.trace = []

    async def call(self, agent, tool, **args):
        self.trace.append({"agent": agent, "tool": tool, "args": args})
        if tool == "evidence_check":
            bad = [q for q in args["quotes"] if q == "引用2"]
            return {"supported": not bad, "unsupported_quotes": bad, "header_quotes": []}
        if tool == "document_parser":
            return {"passages": [{"kind": "header", "text": "開頭"}, {"kind": "body", "text": "內文"}]}
        return {"newer": None, "higher": "R2"}


def _packet(n=5):
    pk = Packet("P", "S1", "R2", docs={"S1": {"doc_id": "S1"}, "R2": {"doc_id": "R2"}})
    pk.matches = [(f"S1:第{i}點", f"R2:第{i}條") for i in range(n)]
    pk.passage_text = {p: p for m in pk.matches for p in m}
    return pk


def _fake_va(delay=lambda i: 0, fail=None):
    state = SimpleNamespace(now=0, peak=0, done=[], lock=threading.Lock())

    def verify_pair(pair, docs, call_llm, cmp):
        i = int(pair["a"]["location"][1])
        with state.lock:
            state.now += 1
            state.peak = max(state.peak, state.now)
        time.sleep(delay(i))
        with state.lock:
            state.now -= 1
            state.done.append(i)
        if i == fail:
            raise RuntimeError("503")
        return {"result": "Contradiction", "topic": None, "evidence_quotes": [f"引用{i}"], "warnings": []}
    return SimpleNamespace(verify_pair=verify_pair), state


def _run(agent, va):
    agent.va, tc, pk = va, TC(), _packet()
    asyncio.run(agent.run(tc, pk))
    return pk, tc


def test_same_result_and_order_as_one_by_one():
    va, _ = _fake_va(lambda i: 0.02 * (5 - i))                # 越前面的越慢完成
    old, old_tc = _run(LLMVerificationAgent(None), va)
    new, new_tc = _run(pv.ParallelVerificationAgent(None), va)
    assert new.findings == old.findings and new.need == old.need
    assert new_tc.trace == old_tc.trace
    assert [f["result"] for f in new.findings].count("Insufficient") == 1   # evidence_check 照樣有擋


def test_runs_together_but_not_over_the_limit():
    va, state = _fake_va(lambda i: 0.1)
    _run(pv.ParallelVerificationAgent(None, max_parallel=3), va)
    assert state.peak == 3


def test_one_failure_waits_for_the_others():
    va, state = _fake_va(lambda i: 0.05 * i, fail=0)
    with pytest.raises(RuntimeError, match="503"):
        _run(pv.ParallelVerificationAgent(None), va)
    assert sorted(state.done) == [0, 1, 2, 3, 4]


def test_rate_limiter_allows_burst_then_waits():
    now, slept = [0.0], []

    def sleep(s):
        slept.append(s)
        now[0] += s
    lim = pv.RateLimiter(limit=3, period=60, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        lim.wait()
    assert slept == []                                         # 沒滿：馬上放行
    lim.wait()
    assert slept == [60]                                       # 第 4 次要等最早那次滿 60 秒


def test_call_llm_from_threads_keeps_every_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(kg_core, "CACHE_FILE", str(tmp_path / "c.json"))
    monkeypatch.setattr(kg_core, "_cache", None)
    monkeypatch.setattr(kg_core, "CALL_DELAY", kg_core.CALL_DELAY)          # 測完還原
    monkeypatch.setattr(pv, "_limiter", pv.RateLimiter(limit=100))
    asked = []
    monkeypatch.setattr(kg_core, "_ask_gemini", lambda p: asked.append(p) or "答" + p)
    ts = [threading.Thread(target=pv.call_llm, args=(str(i),)) for i in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(kg_core._read_cache_file()) == 12
    monkeypatch.setattr(pv, "_limiter", None)                               # 有快取時不會用到 limiter
    assert pv.call_llm("3") == "答3" and len(asked) == 12
