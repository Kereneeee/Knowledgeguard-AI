"""
kg_core.call_llm 快取的讀寫：MCP Server 和 Agent 是兩個程式、各有自己記憶體裡的快取，
寫檔時不能互相覆寫掉對方的答案，寫到一半當掉也不能留下壞掉的 llm_cache.json。
不呼叫 Gemini（_ask_gemini 換成假的），快取檔放暫存資料夾，不會動到 repo 的 llm_cache.json。
"""
import importlib.util
import json
import os
import subprocess
import sys
import textwrap

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def program(name, cache_file):
    """載入一份獨立的 kg_core（模擬一個程式：自己的記憶體快取），AI 換成假的並記錄被問了哪些題目"""
    spec = importlib.util.spec_from_file_location(f"kg_core_{name}", os.path.join(ROOT, "kg_core.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.CACHE_FILE = cache_file
    m.asked = []
    m._ask_gemini = lambda prompt: m.asked.append(prompt) or f"{name}:{prompt}"
    return m


def on_disk(path):
    with open(path, encoding="utf-8") as f:
        return {k.split("\n", 1)[1]: v for k, v in json.load(f).items()}


def test_two_programs_interleaved(tmp_path):
    cache = str(tmp_path / "llm_cache.json")
    server, agent = program("server", cache), program("agent", cache)
    server.call_llm("q1")                       # server 先寫
    agent.call_llm("q2")                        # agent 讀到 q1，再寫 q2
    server.call_llm("q3")                       # server 記憶體裡沒有 q2：舊寫法會把 q2 蓋掉
    agent.call_llm("q4")                        # agent 記憶體裡沒有 q3：舊寫法會把 q3 蓋掉
    assert on_disk(cache) == {"q1": "server:q1", "q2": "agent:q2", "q3": "server:q3", "q4": "agent:q4"}
    # 對方剛問過的題目，直接用檔案裡的答案，不重複花額度
    assert agent.call_llm("q3") == "server:q3" and "q3" not in agent.asked
    assert server.call_llm("q2") == "agent:q2" and "q2" not in server.asked
    assert not [f for f in os.listdir(tmp_path) if f != "llm_cache.json"]     # 暫存檔、鎖都清掉了


def test_crash_while_writing_keeps_old_file(tmp_path, monkeypatch):
    cache = str(tmp_path / "llm_cache.json")
    m = program("a", cache)
    m.call_llm("q1")
    before = open(cache, encoding="utf-8").read()

    def crash(*a, **k):
        raise KeyboardInterrupt("寫到一半當掉")
    monkeypatch.setattr(m.json, "dump", crash)
    with pytest.raises(KeyboardInterrupt):
        m.call_llm("q2")
    monkeypatch.undo()
    assert open(cache, encoding="utf-8").read() == before                  # 正式檔還是完整的舊內容
    assert not os.path.exists(cache + ".lock")                              # 當掉也會釋放鎖
    m.call_llm("q3")                                                        # 之後照常寫
    assert set(on_disk(cache)) >= {"q1", "q3"}


def test_broken_or_missing_file(tmp_path):
    cache = str(tmp_path / "llm_cache.json")
    with open(cache, "w", encoding="utf-8") as f:
        f.write('{"壞掉的 JSON')
    m = program("a", cache)
    assert m.call_llm("q1") == "a:q1"                                      # 壞掉的檔案當作空的，不會讓程式停掉
    assert on_disk(cache) == {"q1": "a:q1"}


def test_stale_lock_is_cleared(tmp_path):
    cache = str(tmp_path / "llm_cache.json")
    open(cache + ".lock", "w").close()
    os.utime(cache + ".lock", (0, 0))                                       # 很久以前當掉留下的鎖
    m = program("a", cache)
    m.call_llm("q1")
    assert on_disk(cache) == {"q1": "a:q1"} and not os.path.exists(cache + ".lock")


def test_two_processes_writing_at_the_same_time(tmp_path):
    # 真的開兩個程式同時寫 30 題，最後 60 題都要在、JSON 要完整
    cache = str(tmp_path / "llm_cache.json")
    go = str(tmp_path / "go")
    code = textwrap.dedent(f"""
        import importlib.util, os, sys, time
        spec = importlib.util.spec_from_file_location("kg_core", {os.path.join(ROOT, "kg_core.py")!r})
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        m.CACHE_FILE = {cache!r}
        m._ask_gemini = lambda p: "ans:" + p
        while not os.path.exists({go!r}):
            time.sleep(0.01)
        for i in range(30):
            m.call_llm(sys.argv[1] + str(i))
    """)
    procs = [subprocess.Popen([sys.executable, "-c", code, name], cwd=str(tmp_path)) for name in ("server", "agent")]
    open(go, "w").close()                                                   # 兩個都載入完再一起開始寫
    assert [p.wait(timeout=180) for p in procs] == [0, 0]
    got = on_disk(cache)
    assert len(got) == 60 and all(got[f"{n}{i}"] == f"ans:{n}{i}" for n in ("server", "agent") for i in range(30))
    assert sorted(os.listdir(tmp_path)) == ["go", "llm_cache.json"]
