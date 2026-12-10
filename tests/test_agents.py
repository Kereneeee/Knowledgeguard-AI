"""Agent 層（詩媗）的測試：不用 API key，用假的 MCP Server（mcp_server_stub.py）跑完整流程。
執行：python -m pytest tests/test_agents.py"""
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import run_pipeline  # noqa: E402
from agents import ExtractionAgent, Packet  # noqa: E402
from format1 import to_format1  # noqa: E402
from retrieval_real import pick_topic_pairs  # noqa: E402


def _run_stub(ids=None):
    old = run_pipeline.SERVER_CMD
    run_pipeline.SERVER_CMD = run_pipeline.STUB_SERVER
    try:
        report, trace, _ = asyncio.run(run_pipeline.run_all(ids))
        return report, trace
    finally:
        run_pipeline.SERVER_CMD = old


def test_stub_pipeline_labels():
    report, trace = _run_stub()
    got = {f["pair"]: f["label"] for f in report}
    assert got == {"P1": "Contradiction", "P2": "Consistent", "P3": "Outdated", "P4": "Contradiction"}
    tools = {t["tool"] for t in trace}
    assert {"document_parser", "passage_retrieval", "rule_extraction", "version_date_compare", "evidence_check"} <= tools
    assert all(t["pair"] for t in trace)                     # 每次工具呼叫都記得是哪一組


def test_stub_authority_uses_newer_and_higher():
    report, _ = _run_stub()
    by = {f["pair"]: f for f in report}
    assert by["P1"]["prevails"] == "R2"                      # 層級較高
    assert by["P3"]["prevails"] == "R2"                      # 新舊版：依 version_date_compare 的 newer
    assert any("指令" in w for w in by["P4"]["warnings"])     # 藏指令的段落只記錄、不執行


def test_format1_keeps_nulls():
    old = run_pipeline.SERVER_CMD
    run_pipeline.SERVER_CMD = run_pipeline.STUB_SERVER
    try:
        _, _, (pk,) = asyncio.run(run_pipeline.run_all(["P2"]))
    finally:
        run_pipeline.SERVER_CMD = old
    pk.docs[pk.doc_a]["term"], pk.docs[pk.doc_a]["date"] = None, "2026-03-02"
    pk.rules = {pid: None for pid in pk.rules}               # 沒拆出 rule
    report = [{"pair": "P2", "topic": "x", "label": "Consistent", "reason": "r", "quotes": [], "prevails": None,
               "sources": [{"doc_id": pk.doc_a, "location": "第十六段", "passage": f"{pk.doc_a}:第十六段", "text": "t"},
                           {"doc_id": pk.doc_b, "location": "第十五條", "passage": f"{pk.doc_b}:第十五條", "text": "t"}]}]
    out = to_format1(pk, report, [])
    assert out["documents"][0]["term"] is None               # 沒有學期就是 null，不拿日期補
    assert out["findings"][0]["a"]["rule"] is None           # 不會變成 "None" 字串
    assert out["findings"][0]["a"]["location"] == "第十六段"  # location 不含文件代號


def test_pick_rule_closest_quote_and_clause():
    ext = ExtractionAgent()
    ext._by_doc = {"S1": {"第四點": [
        {"rule": {"subject": "公假申請"}, "quote": "應於請假日前提出申請"},
        {"rule": {"subject": "公假核准"}, "quote": "公假超過3日者須另陳請學務長核准"}]}}
    rule, quote = ext.pick("S1:第四點", "（一）應於請假日前提出申請。（二）公假超過3日者須另陳請學務長核准。",
                           "請假日數逾5日者應送學務長核定")
    assert rule["subject"] == "公假核准"                       # 挑 quote 跟對方段落最像的
    rule, _ = ext.pick("S1:第四點(一)", "（一）應於請假日前提出申請。", "請假日數逾5日者應送學務長核定")
    assert rule["subject"] == "公假申請"                       # 只送其中一款時，只看那一款裡的
    assert ext.pick("S1:第九點", "x", "y") == (None, None)


def test_pick_topic_pairs_orients_to_doc_a():
    pas_a = [{"location": "第一點", "text": "宿舍門禁時間為晚上22點"}]
    pas_b = [{"location": "第四條", "text": "宿舍門禁時間為晚上23點"}, {"location": "第五條", "text": "退宿應於學期末辦理"}]
    cands = [{"topic": "門禁", "match": "主題", "score": 1,
              "a": {"doc_id": "R7", "location": "第四條", "text": pas_b[0]["text"]},
              "b": {"doc_id": "S6", "location": "第一點", "text": pas_a[0]["text"]}}]
    out = pick_topic_pairs(cands, pas_a, pas_b, "S6")
    assert len(out) == 1 and out[0][1]["a"]["doc_id"] == "S6"


def test_run_real_version_order_uses_newer_not_doc_id():
    import run_real
    old = {"doc_id": "R9", "title": "學生請假規則", "passages": [{"label": "第一條", "no": 1, "text": "第一條請假三日"}]}
    new = {"doc_id": "R2", "title": "學生請假規則", "passages": [{"label": "第一條", "no": 1, "text": "第一條請假五日"}]}
    (pair, how), = run_real.candidates(old, new, newer="R2")  # 代號較大的 R9 反而是舊版
    assert pair["a"]["doc_id"] == "R9" and pair["b"]["doc_id"] == "R2" and how.startswith("逐條對齊")


def test_context_passed_to_verify_pair_and_evidence_check():
    from verification_llm import LLMVerificationAgent
    pk = Packet("P", "S4", "S5")
    pk.passage_text = {"S4:第九章第二點": "身心調適假免附證明", "S5:第二點": "生理假免附證明"}
    ctx = [{"location": "第九章第三點", "text": "本章規定為第二章第二點之特別規定,應優先適用。"}]
    pk.context = {"S4:第九章第二點": ctx, "S5:第二點": []}
    pair = LLMVerificationAgent(None)._pair(pk, "S4:第九章第二點", "S5:第二點")
    assert pair["a"]["context"] == ctx and pair["b"]["context"] == []   # 原樣帶給 verify_pair

    class TC:
        async def call(self, agent, tool, **args):
            self.args = args
            return {"supported": True}
    tc = TC()
    f = {"result": "Consistent", "evidence_quotes": ["應優先適用"]}
    asyncio.run(LLMVerificationAgent(None)._evidence(tc, f, "S4:第九章第二點", "S5:第二點", pk))
    assert "S4:第九章第三點" in tc.args["passage_ids"]                  # 引用特別規定也算原文


def test_pick_topic_pairs_adds_exception_pair():
    ctx = [{"location": "第九章第三點", "text": "本章規定為第二章第二點之特別規定,應優先適用。"}]
    pas_a = [{"location": "第二章第三點", "text": "病假應檢附醫師診斷證明"},
             {"location": "第九章第二點", "text": "身心調適假免附證明"}]
    pas_b = [{"location": "第二點", "text": "病假應檢附醫師診斷證明；生理假、身心調適假免附證明"}]
    side = lambda d, p, c=(): {"doc_id": d, "location": p["location"], "text": p["text"], "context": list(c)}
    cands = [{"topic": "病假", "match": "主題", "score": 0.27, "a": side("S4", pas_a[0]), "b": side("S5", pas_b[0])},
             {"topic": "身心調適假", "match": "主題", "score": 0.31, "a": side("S4", pas_a[1], ctx), "b": side("S5", pas_b[0])}]
    locs = [p["a"]["location"] for _, p in pick_topic_pairs(cands, pas_a, pas_b, "S4")]
    assert "第九章第二點" in locs and len(locs) == 2                 # 一般規定和例外條款都送


def test_evidence_header_only_accepts_consistent_only():
    from verification_llm import LLMVerificationAgent
    pk = Packet("P", "S2", "S3")

    class TC:
        async def call(self, agent, tool, **args):
            return {"supported": None, "unsupported_quotes": [], "header_quotes": ["輔仁大學法律學系 公告"]}
    ver = LLMVerificationAgent(None)
    ok = {"result": "Consistent", "evidence_quotes": ["輔仁大學法律學系 公告"]}
    asyncio.run(ver._evidence(TC(), ok, "S2:第二點", "S3:第二點", pk))
    assert ok["result"] == "Consistent"                                    # 文件開頭可以證明適用範圍不同
    bad = {"result": "Contradiction", "evidence_quotes": ["輔仁大學法律學系 公告"]}
    asyncio.run(ver._evidence(TC(), bad, "S2:第二點", "S3:第二點", pk))
    assert bad["result"] == "Insufficient" and "文件開頭" in bad["warnings"][0]  # 判矛盾要引段落內文
    assert "「」" not in bad["warnings"][0]


def test_error_output_has_no_verdict_and_clean_message():
    from agents import MCP_PREFIX
    assert MCP_PREFIX.sub("", "Error executing tool document_parser: 無法開啟「壞掉.pdf」") == "無法開啟「壞掉.pdf」"
    pk = Packet("D", "D1", "D2")
    report = [{"pair": "D", "topic": None, "label": "ERROR", "label_zh": "工具錯誤", "reason": "工具錯誤：無法開啟「壞掉.pdf」",
               "quotes": [], "prevails": None, "sources": []}]
    out = run_pipeline.to_output(pk, report, [])
    assert out["status"] == "error" and out["final_verdict"] is None    # 出錯時網頁不會同時顯示判斷結果
    assert out["error"] == "無法開啟「壞掉.pdf」"


def test_identical_documents_are_consistent_without_search_again():
    pk = Packet("D", "D1", "D2", identical="D1、D2 的段落內容完全相同，可能是同一份文件上傳了兩次")

    class Boom:
        async def run(self, *a):
            raise AssertionError("內容相同不該判斷或重找")
    asyncio.run(run_pipeline.verify(None, pk, Boom(), Boom(), Boom()))
    out = run_pipeline.to_output(pk, [], [])
    assert out["final_verdict"]["result"] == "Consistent" and "內容相同" in out["final_verdict"]["summary"]



def test_ai_failure_in_one_group_keeps_others():
    """Gemini 一直 503：只有那一組變 ERROR，其他組照常判斷。"""
    from agents import VerificationAgent

    class Flaky(VerificationAgent):
        async def run(self, tc, pk):
            if pk.pair_id == "P2":
                raise RuntimeError("Error code: 503 - high demand")
            return await super().run(tc, pk)

    old = run_pipeline.SERVER_CMD
    run_pipeline.SERVER_CMD = run_pipeline.STUB_SERVER
    try:
        report, trace, packets = asyncio.run(run_pipeline.run_all(None, None, Flaky()))
    finally:
        run_pipeline.SERVER_CMD = old
    got = {f["pair"]: f["label"] for f in report}
    assert got["P2"] == "ERROR" and got["P1"] == "Contradiction" and got["P3"] == "Outdated"
    out = run_pipeline.to_output(next(p for p in packets if p.pair_id == "P2"), report, trace)
    assert out["status"] == "error" and "AI 暫時無法使用" in out["error"]


def test_missing_tool_stops_before_running():
    """tools/list 查到 server 少了工具：一開始就停，並說少了哪個。"""
    import pytest
    old_cmd, old_need = run_pipeline.SERVER_CMD, run_pipeline.NEEDED_TOOLS
    run_pipeline.SERVER_CMD = run_pipeline.STUB_SERVER
    run_pipeline.NEEDED_TOOLS = old_need | {"no_such_tool"}
    try:
        with pytest.raises(run_pipeline.MissingToolsError, match="no_such_tool"):
            asyncio.run(run_pipeline.run_all())
    finally:
        run_pipeline.SERVER_CMD, run_pipeline.NEEDED_TOOLS = old_cmd, old_need
