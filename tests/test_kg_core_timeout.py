"""
kg_core 呼叫 Gemini 的逾時：建立 client 時要設 timeout，逾時後交給 _ask_gemini 原本的重試機制。
不真的連網：OpenAI client 換成假的。
"""
import importlib.util
import os

import httpx
import openai

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_kg_core():
    spec = importlib.util.spec_from_file_location("kg_core_timeout_test", os.path.join(ROOT, "kg_core.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class FakeOpenAI:
    """記錄建立 client 的參數；第一次呼叫丟逾時，第二次回答"""
    created = []

    def __init__(self, **kwargs):
        FakeOpenAI.created.append(kwargs)
        self.calls = 0
        self.chat = self
        self.completions = self

    def create(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            raise openai.APITimeoutError(request=httpx.Request("POST", "https://example.invalid"))
        msg = type("M", (), {"content": '{"ok": true}'})
        return type("R", (), {"choices": [type("C", (), {"message": msg})]})


def test_client_has_timeout_and_timeout_is_retried(monkeypatch):
    m = load_kg_core()
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(openai, "OpenAI", FakeOpenAI)
    sleeps = []
    monkeypatch.setattr(m.time, "sleep", lambda s: sleeps.append(s))
    FakeOpenAI.created.clear()
    assert m._ask_gemini("q") == '{"ok": true}'
    kw = FakeOpenAI.created[0]
    assert kw["timeout"] == m.LLM_TIMEOUT == 60 and kw["max_retries"] == 0   # openai 自己不重試，交給 kg_core
    assert m._client.calls == 2 and 30 in sleeps                            # 逾時 → 等 30 秒再試一次（原本的重試機制）
