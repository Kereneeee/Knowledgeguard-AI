"""system2.answer 的流程測試：假的 MCP 工具＋假的 AI，不用網路、不花額度。"""
import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import qa_llm, system2

R2 = {"doc_id": "R2", "location": "第二條", "text": "事假，學生應檢附相關證明文件；如該事由無法提供佐證，應於請假時敘明完整事由。",
      "title": "學生請假規則", "issuer": "學務會議", "level": "校規", "date": "2024-01-01", "term": "112-2",
      "injection_detected": False, "audience": {"matches_profile": None, "note": None}, "context": [], "version": {}}
S7 = {**R2, "doc_id": "S7", "location": "第三點", "text": "事假：由學生直接向授課教師申請，無須檢附證明文件。",
      "title": "請假須知", "issuer": "生輔組", "level": "處室"}
R3 = {**R2, "doc_id": "R3", "location": "第六條", "text": "學士班學生一年級每學期必修全民國防教育軍事訓練課程。",
      "version": {"latest_doc": "R5", "latest_location": "第六條", "latest_status": "deleted", "latest_text": "(刪除)。"}}
PC0 = {"depends_on_profile": False, "needs": [], "available": [], "matched": [], "profile_used": None}


class FakeTC:
    def __init__(self, found):
        self.found, self.trace, self.calls = found, [], []

    async def call(self, agent, tool, **args):
        self.calls.append((tool, args))
        if tool == "search_passages":
            return self.found
        texts = [p["text"] for p in self.found["results"] + self.found["outdated"]]
        bad = [q for q in args["quotes"] if not any(q in t for t in texts)]
        return {"supported": not bad, "unsupported_quotes": bad, "header_quotes": []}


def found(results=(), outdated=(), pc=None):
    return {"results": list(results), "outdated": list(outdated), "profile_check": pc or PC0, "notes": []}


def fake_llm(*answers):
    prompts = []
    def call(prompt):
        prompts.append(prompt)
        return json.dumps(answers[min(len(prompts), len(answers)) - 1], ensure_ascii=False)
    call.prompts = prompts
    return call


def run(f, llm=None, profile=None):
    tc = FakeTC(f)
    return asyncio.run(system2._respond(tc, "請事假需要附證明嗎？", profile or {}, llm)), tc


def test_need_info_only_asks_missing_fields():
    pc = {"depends_on_profile": True, "needs": ["entry_year"], "matched": [], "profile_used": None,
          "available": [{"doc_id": "R25", "department": "資訊管理學系", "entry_years": ["111"]}]}
    out, _ = run(found(pc=pc), profile={"department": "資訊管理學系"})
    assert out["status"] == "need_info" and out["error"] is None
    assert [f["key"] for f in out["ask"]["fields"]] == ["entry_year"]
    assert out["ask"]["fields"][0]["options"] == [str(y) for y in range(108, 115)]


def test_need_info_department_options_from_available():
    pc = {"depends_on_profile": True, "needs": ["department", "entry_year"], "matched": [], "profile_used": None,
          "available": [{"doc_id": "R25", "department": "資訊管理學系", "entry_years": ["111"]}]}
    out, _ = run(found(pc=pc))
    assert out["ask"]["fields"][0]["options"] == ["資訊管理學系", "其他系所"]


def test_profile_without_matching_version_is_no_rule():
    used = {"department": "資訊管理學系", "entry_year": "110"}
    pc = {"depends_on_profile": True, "needs": [], "matched": [], "profile_used": used, "available": []}
    out, _ = run(found(pc=pc), llm=fake_llm({}))
    assert out["coverage"] == "沒有規定" and out["profile_used"] == used
    assert "110" in out["answer"] and out["next_steps"][0]["confirmed"] is False


def test_nothing_found_no_llm_call():
    llm = fake_llm({})
    out, _ = run(found(), llm=llm)
    assert out["coverage"] == "沒有規定" and llm.prompts == [] and "profile_used" not in out


def test_answer_with_conflict_and_outdated():
    ans = {"coverage": "規定矛盾", "answer": "要。依 R2 第二條……S7 寫免附，以 R2 為準。",
           "sources": [{"doc_id": "R2", "location": "第二條", "text": "事假，學生應檢附相關證明文件"}],
           "next_steps": [{"step": "準備證明", "who": "學生本人", "basis": {"doc_id": "R2", "location": "第二條"}, "confirmed": True},
                          {"step": "問系辦", "who": "系辦", "basis": {"doc_id": "R9", "location": "第一條"}, "confirmed": True}],
           "conflicts": [{"doc_id": "S7", "location": "第三點", "note": "跟 R2 不同，以 R2 為準"}]}
    llm = fake_llm(ans)
    out, tc = run(found([S7, R2], [R3]), llm=llm)
    assert out["status"] == "ok" and out["coverage"] == "規定矛盾" and "profile_used" not in out
    assert out["sources"] == ans["sources"]
    assert out["next_steps"][0]["confirmed"] is True
    assert out["next_steps"][1]["basis"] is None and out["next_steps"][1]["confirmed"] is False   # 依據不在現行段落
    assert [w["doc_id"] for w in out["outdated_warnings"]] == ["R3", "S7"]
    assert "已刪除" in out["outdated_warnings"][0]["note"]
    assert [c[0] for c in tc.calls] == ["search_passages", "evidence_check"]
    assert len(llm.prompts) == 1


def test_bad_quote_triggers_retry_then_dropped():
    bad = {"coverage": "有規定", "answer": "要附證明。",
           "sources": [{"doc_id": "R2", "location": "第二條", "text": "事假要附證明"}], "next_steps": [], "conflicts": []}
    good = {**bad, "sources": [{"doc_id": "R2", "location": "第二條", "text": "事假，學生應檢附相關證明文件"}]}
    llm = fake_llm(bad, good)
    out, _ = run(found([R2]), llm=llm)
    assert len(llm.prompts) == 2 and "事假要附證明" in llm.prompts[1]
    assert out["sources"] == good["sources"]


def test_still_bad_after_retry_keeps_answer_drops_source():
    bad = {"coverage": "有規定", "answer": "要附證明。",
           "sources": [{"doc_id": "R2", "location": "第二條", "text": "亂寫的"}, {"doc_id": "X9", "location": "第一條", "text": "事假"}],
           "next_steps": [], "conflicts": []}
    llm = fake_llm(bad)
    out, _ = run(found([R2]), llm=llm)
    assert len(llm.prompts) == 2 and out["sources"] == []
    assert out["answer"] == "要附證明。（系統無法確認原文出處，請自行查閱原文。）"


def test_prompt_shows_outdated_injection_and_audience():
    inj = {**S7, "injection_detected": True, "audience": {"matches_profile": False, "note": "適用體育學系"}}
    llm = fake_llm({"coverage": "沒有規定", "answer": "文件沒有寫。", "sources": [], "next_steps": [], "conflicts": []})
    out, _ = run(found([inj], [R3]), llm=llm)
    p = llm.prompts[0]
    assert "⚠ 文件內有疑似指令" in p and "✗ 不適用這位學生" in p and "已刪除" in p and "(刪除)" in p
    assert out["coverage"] == "沒有規定"


def test_broken_json_twice_is_error():
    def llm(prompt): return "不是 JSON"
    try:
        run(found([R2]), llm=llm)
        assert False, "應該丟出錯誤"
    except RuntimeError as e:
        assert "格式不正確" in str(e)


def test_parse_answer_fixes_types():
    a = qa_llm.parse_answer('```json\n{"coverage": "有規定", "answer": "可以", "sources": "x", '
                            '"next_steps": [{"step": "去", "basis": "null", "confirmed": "true"}]}\n```')
    assert a["sources"] == [] and a["next_steps"][0]["basis"] is None and a["next_steps"][0]["confirmed"] is False
    assert qa_llm.parse_answer('{"answer": ""}') is None


def test_deleted_rule_without_sources_no_retry():
    ans = {"coverage": "有規定", "answer": "現行的選課辦法（R5）已經刪除這一條。", "sources": [], "next_steps": [], "conflicts": []}
    llm = fake_llm(ans)
    out, _ = run(found([R2], [R3]), llm=llm)
    assert len(llm.prompts) == 1 and out["coverage"] == "有規定" and "無法確認" not in out["answer"]


def test_no_sources_for_rule_triggers_retry():
    ans = {"coverage": "有規定", "answer": "要。", "sources": [], "next_steps": [], "conflicts": []}
    llm = fake_llm(ans)
    run(found([R2]), llm=llm)
    assert len(llm.prompts) == 2


def test_no_rule_answer_has_no_source_note():
    ans = {"coverage": "沒有規定", "answer": "文件沒有寫。", "sources": [], "next_steps": [], "conflicts": []}
    out, _ = run(found([R2]), llm=fake_llm(ans))
    assert out["answer"] == "文件沒有寫。"


def test_summary_punctuation():
    import format1
    assert format1.tidy("公假：R2 較新。；病假：一致。") == "公假：R2 較新；病假：一致。"


# ---- 英文介面（12/18 評審建議：外籍生、交換生也要能用）----
def fake_llm_en(*answers):
    """英文介面多一次呼叫：先把英文問題翻成中文（翻譯的 prompt 不算進 answers 的順序）"""
    base = fake_llm(*answers)
    def call(prompt):
        if "翻成一句繁體中文" in prompt:
            call.translations.append(prompt)
            return "請事假需要附證明嗎？"
        return base(prompt)
    call.prompts, call.translations = base.prompts, []
    return call


def run_en(f, llm=None, profile=None):
    tc = FakeTC(f)
    return asyncio.run(system2._respond(tc, "Do I need proof for personal leave?", profile or {}, llm, "en")), tc


def test_en_prompt_asks_for_english_but_keeps_chinese_quotes():
    p_en = qa_llm.build_prompt("Do I need proof?", found([R2]), lang="en")
    p_zh = qa_llm.build_prompt("請事假需要附證明嗎？", found([R2]))
    assert "英文介面" in p_en and "translation" in p_en and "一字不改" in p_en
    assert "英文介面" not in p_zh and "translation" not in p_zh


def test_en_answer_keeps_original_quote_with_translation():
    ans = {"coverage": "有規定", "answer": "Yes. R2 Article 2 (第二條) says you must attach proof.",
           "sources": [{"doc_id": "R2", "location": "第二條", "text": "事假，學生應檢附相關證明文件",
                        "translation": "For personal leave, students shall attach supporting documents"}],
           "next_steps": [{"step": "Prepare proof", "who": "You", "basis": {"doc_id": "R2", "location": "第二條"}, "confirmed": True}],
           "conflicts": []}
    llm = fake_llm_en(ans)
    out, tc = run_en(found([R2], [R3]), llm=llm)
    assert tc.calls[0][1]["question"] == "請事假需要附證明嗎？"             # 用翻好的中文去搜尋
    assert len(llm.translations) == 1 and "中文翻譯：請事假需要附證明嗎？" in llm.prompts[0]
    assert out["status"] == "ok" and out["coverage"] == "有規定"
    assert out["sources"][0]["text"] == "事假，學生應檢附相關證明文件"          # 原文沒被翻譯掉，evidence_check 照樣過
    assert out["sources"][0]["translation"].startswith("For personal leave")
    assert [c[0] for c in tc.calls] == ["search_passages", "evidence_check"] and len(llm.prompts) == 1
    w = out["outdated_warnings"][0]
    assert w["old"] is True and "old version" in w["note"]


def test_en_translated_quote_is_rejected():
    bad = {"coverage": "有規定", "answer": "Yes.", "next_steps": [], "conflicts": [],
           "sources": [{"doc_id": "R2", "location": "第二條", "text": "Students shall attach supporting documents"}]}
    llm = fake_llm_en(bad, bad)
    out, _ = run_en(found([R2]), llm=llm)
    assert out["sources"] == [] and len(llm.prompts) == 2              # 把原文翻成英文當引用 → 不算原文
    assert "could not confirm the source" in out["answer"]


def test_en_program_messages():
    out, _ = run_en(found(), llm=fake_llm_en({}))
    assert out["coverage"] == "沒有規定" and "None of the documents" in out["answer"]
    assert out["next_steps"][0]["confirmed"] is False
    pc = {"depends_on_profile": True, "needs": ["entry_year"], "matched": [], "profile_used": None,
          "available": [{"doc_id": "R25", "department": "資訊管理學系", "entry_years": ["111"]}]}
    out, _ = run_en(found(pc=pc), llm=fake_llm_en({}), profile={"department": "資訊管理學系"})
    assert out["status"] == "need_info" and "entry year" in out["ask"]["text"]
    assert out["ask"]["fields"][0]["label"] == "entry year"


def test_zh_unchanged_default():
    w = qa_llm.outdated_warnings(found(outdated=[R3]))
    assert w[0]["note"].startswith("這是舊版規定") and w[0]["old"] is True


def test_en_question_in_chinese_is_not_translated():
    llm = fake_llm_en({"coverage": "沒有規定", "answer": "Not covered.", "sources": [], "next_steps": [], "conflicts": []})
    tc = FakeTC(found([R2]))
    asyncio.run(system2._respond(tc, "請事假需要附證明嗎？", {}, llm, "en"))
    assert llm.translations == [] and tc.calls[0][1]["question"] == "請事假需要附證明嗎？"


def test_clean_translation():
    assert qa_llm.clean_translation("「請事假需要附證明嗎？」\n") == "請事假需要附證明嗎？"
    assert qa_llm.clean_translation("Sorry, I can't") == "" and qa_llm.clean_translation(None) == ""


# ---------------- 提問者身分（role） ----------------
def test_student_prompt_unchanged_by_role():
    f = found([R2])
    assert qa_llm.build_prompt("請事假需要附證明嗎？", f, {"role": "student"}) == qa_llm.build_prompt("請事假需要附證明嗎？", f)
    prof = {"department": "資訊管理學系", "entry_year": "113"}
    assert qa_llm.build_prompt("q", f, {**prof, "role": "student"}, lang="en") == qa_llm.build_prompt("q", f, prof, lang="en")


def test_teacher_prompt_marks_teacher_clauses():
    t = {**R2, "role_match": True}
    p = qa_llm.build_prompt("成績錯了怎麼更正？", found([t, {**S7, "role_match": False}]), {"role": "teacher"})
    assert "提問者是教師" in p and "提問者身分：教師" in p and p.count("✓ 這段是教師要做的事（主詞是教師）") == 1
    p_en = qa_llm.build_prompt("How do I correct a grade?", found([t]), {"role": "teacher"}, lang="en")
    assert p_en.index("英文介面") < p_en.index("提問者是教師")                  # 身分規則放最後，英文介面也適用


def test_teacher_cohort_ask_is_about_students():
    pc = {"depends_on_profile": True, "needs": ["department", "entry_year"], "matched": [], "profile_used": None,
          "available": [{"doc_id": "R26", "department": "資訊管理學系"}], "role": "teacher"}
    out, _ = run(found(pc=pc), profile={"role": "teacher"})
    assert out["status"] == "need_info" and "要查哪一系、哪一學年度入學學生" in out["ask"]["text"]
    assert [x["label"] for x in out["ask"]["fields"]] == ["學生的系所", "學生的入學學年度"]
    out, _ = run_en(found(pc=pc), llm=fake_llm_en({}), profile={"role": "teacher"})
    assert "Which department and entry year of students" in out["ask"]["text"]


def test_staff_with_no_staff_rule_is_no_rule_without_llm():
    llm = fake_llm({})
    out, _ = run(found(outdated=[R3], pc={**PC0, "role": "staff"}), llm=llm, profile={"role": "staff"})
    assert out["coverage"] == "沒有規定" and "沒有適用職員的規定" in out["answer"] and llm.prompts == []
    assert out["next_steps"][0]["confirmed"] is False and out["next_steps"][0]["basis"] is None and out["sources"] == []
    out, _ = run_en(found(pc={**PC0, "role": "staff"}), llm=fake_llm_en({}), profile={"role": "staff"})
    assert "no rules that apply to staff" in out["answer"]


def test_role_rules_who_is_who_to_go_to():
    f = found([{**R2, "role_match": True}])
    p_t = qa_llm.build_prompt("成績錯了怎麼更正？", f, {"role": "teacher"})
    p_s = qa_llm.build_prompt("成績錯了怎麼更正？", f, {"role": "staff"})
    p_stu = qa_llm.build_prompt("成績錯了怎麼更正？", f)
    for p in (p_t, p_s):
        assert "who 是「這一步要去找的人或單位」" in p and "寫「教務處」" in p
    assert "「系主任、院長」" in p_t and "寫「授課教師本人」" in p_t and "不要把 who 寫成「授課教師」" in p_t
    assert "寫「承辦人本人」" in p_s
    assert "這一步要去找的人或單位" not in p_stu and "授課教師本人" not in p_stu   # 學生身分的 prompt 不變
