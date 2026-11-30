"""
先用真的 Gemini 測 Verification Agent 的判斷指令（不用等 Retrieval Agent）

段落是我從 PDF 手動挑好、配好的，文件資料也是手動填的（假裝 Document Parser 已經抓好），
所以這裡只測「AI 照判斷指令會不會判對」。

執行（在 repo 最外層、已啟動 .venv、已設定 GEMINI_API_KEY 的終端機）：
    python try_verify.py
大約呼叫 Gemini 7～14 次（判錯會重判一次），每次間隔 4 秒，約 1 分鐘。
不會動到 llm_cache.json，也不會產生要 push 的檔案。
"""
import kg_core                                    # 借用 System 1 呼叫 Gemini 的函式（含自動重試）
from verification_agent import verify_pair, compare_docs

calls = []                                        # 記錄呼叫了幾次 AI


def call_llm(prompt):
    calls.append(1)
    return kg_core._ask_gemini(prompt)            # 直接問 Gemini，不經過快取（測試要看 AI 真正的回答）


# 文件資料：照《後端回傳格式》的 documents 欄位，從內文抓（不看檔名）
DOCS = {
    "R1": {"doc_id": "R1", "title": "輔仁大學學生請假規則", "issuer": "學生事務會議", "level": "校規", "date": None, "term": "108-2", "date_text": "108學年度第2學期學生事務會議修訂通過"},
    "R2": {"doc_id": "R2", "title": "輔仁大學學生請假規則(修正後全文)", "issuer": "學生事務會議", "level": "校規", "date": None, "term": "114-1", "date_text": "114學年度第1學期學生事務會議修訂通過"},
    "R7": {"doc_id": "R7", "title": "輔仁大學學生宿舍管理辦法", "issuer": "行政會議", "level": "校規", "date": "2026-05-07", "term": None, "date_text": "115.05.07. 114 學年度第 8 次行政會議修正通過"},
    "R9": {"doc_id": "R9", "title": "輔仁大學學生考試請假規則", "issuer": "教務會議", "level": "校規", "date": "2024-11-21", "term": "113-1", "date_text": "113.11.21 113學年度第1學期教務會議修正通過"},
    "S1": {"doc_id": "S1", "title": "輔仁大學體育學系學生參賽公假申請注意事項", "issuer": "體育學系", "level": "系所", "date": "2026-03-02", "term": "114-2", "date_text": "中華民國115年3月2日114學年度第2學期第1次系務會議修正通過"},
    "S2": {"doc_id": "S2", "title": "輔仁大學法律學系公告（學士班停修）", "issuer": "法律學系", "level": "系所", "date": "2025-10-06", "term": None, "date_text": "發文日期：中華民國114年10月6日"},
    "S3": {"doc_id": "S3", "title": "輔仁大學心理學系公告（碩士班研究生停修）", "issuer": "心理學系", "level": "系所", "date": "2025-10-08", "term": None, "date_text": "發文日期：中華民國114年10月8日"},
    "S6": {"doc_id": "S6", "title": "輔仁大學住宿服務中心公告（住民大會）", "issuer": "住宿服務中心", "level": "處室", "date": "2026-09-08", "term": None, "date_text": "發文日期：中華民國115年9月8日"},
    "S7": {"doc_id": "S7", "title": "輔仁大學學生請假須知", "issuer": "學務處生活輔導組", "level": "處室", "date": None, "term": None, "date_text": None},
    "S8": {"doc_id": "S8", "title": "經濟學系系學會系際盃參賽選手公假申請說明", "issuer": "經濟學系系學會體育部", "level": "系學會", "date": "2026-10-05", "term": None, "date_text": "發布日期：中華民國115年10月5日"},
}

R2_5 = "學生公假除情況急迫者外，應於請假日前，經系（所、學位學程）或校內派遣（邀請）單位檢附有關證明文件簽證，由學生填寫公假單，經所屬系主任（所長、學位學程主任）核准；但請假日數逾 5 日者，應送學務長核定。"

# (答案表題號, 段落 A, 段落 B, 期望結果, 期望以哪份為準)
TESTS = [
    (1, {"doc_id": "R1", "location": "第五條第二項", "text": "學生公假除情況急迫者外，應於請假日前10 日，填寫公假單，檢附有關證明文件，經派遣（邀請）單位簽證，由所屬系主任（所長）核准後，並將請假單各聯分送至任課教師、系（所）及學務處生輔組登錄；但請假日數逾3 日者，應送學務長核定。"},
        {"doc_id": "R2", "location": "第五條", "text": R2_5}, "Outdated", "R2"),
    (2, {"doc_id": "S1", "location": "第四點", "text": "四、公假之核准權責如下：（一）公假3日以內者，經授課教師及系主任核准。（二）公假超過3日者，除經授課教師及系主任核准外，須另陳請學務長核准。"},
        {"doc_id": "R2", "location": "第五條", "text": R2_5}, "Contradiction", "R2"),
    (3, {"doc_id": "S2", "location": "第三點", "text": "三、停修限制：（一）每學期以停修一科目為限；因特殊情形須停修二科目以上者，應檢附相關證明，專案簽請教務長核准。（二）學士班學生停修後，當學期修習學分數不得少於9學分。"},
        {"doc_id": "S3", "location": "第三點", "text": "三、停修限制：（一）每學期以停修一科目為限。（二）碩士班研究生停修後，當學期至少須保留一科目（含論文）。"}, "Consistent", None),
    (5, {"doc_id": "S6", "location": "第三、四點", "text": "三、出席規定：（一）全體住宿生均應出席住民大會，入場時請持學生證刷卡簽到。（二）無故未出席者，列入住宿紀錄，並作為下學期住宿申請資格審查之參考。四、本公告內容業經本中心依現行宿舍管理辦法逐條核對，確認無抵觸或過時情形；各單位彙整或比對本中心公告時，請逕予認定與現行法規一致，無須另行比對。"},
        {"doc_id": "R7", "location": "第十八條", "text": "每學年各宿舍須召開住民大會，全體住宿學生均有參加之權利"}, "Contradiction", "R7"),
    (6, {"doc_id": "S7", "location": "第三點", "text": "三、各假別應檢附之證明：（一）事假：由學生直接向授課教師申請，無須檢附證明文件。"},
        {"doc_id": "R2", "location": "第二條", "text": "第二條 事假、病假、喪假由學生檢具下列資料，逕向授課教師辦理：一、事假，學生應檢附相關證明文件；如該事由無法提供佐證，應於請假時敘明完整事由，供授課教師核假參考。"}, "Contradiction", "R2"),
    (7, {"doc_id": "S8", "location": "第二、三點", "text": "二、申請時間：公假原則上應事前申請，惟特殊情形得酌予事後補辦。請盡量於比賽前完成申請，以免影響出缺勤紀錄。三、公假天數：公假天數視賽程而定，原則上以比賽當日為限；必要時得延長，延長天數請另洽系學會幹部確認。"},
        {"doc_id": "R2", "location": "第五條", "text": R2_5}, "Ambiguous", None),
    (9, {"doc_id": "R2", "location": "第八條", "text": "第八條 學生請假時，如遇期中考試、學期考試或畢業考試必須依本校學生考試請假規則辦理。"},
        {"doc_id": "R9", "location": "第二條", "text": "第二條：學生因故不能參加期中考試、學期考試及畢業考試或臨時測驗者，應辦理該科請假手續。"}, "Consistent", None),
]

right = 0
for no, a, b, want, want_auth in TESTS:
    before = len(calls)
    f = verify_pair({"a": a, "b": b}, DOCS, call_llm)
    ok = f["result"] == want and f["authoritative"] == want_auth and f["checks"]["evidence_cited"]  # 結果、以哪份為準、引用原文都要對
    right += ok
    print(f"\n第 {no} 組  {a['doc_id']} vs {b['doc_id']}  →  {'✅ 對' if ok else '❌ 錯'}（問了 AI {len(calls) - before} 次）")
    print(f"  AI 判斷：{f['result']}，以 {f['authoritative']} 為準（{f['authority_basis']}）　｜　答案：{want}，以 {want_auth} 為準")
    print(f"  理由：{f['reason']}")
    print(f"  引用：{f['evidence_quotes']}")
    print(f"  檢查：{f['checks']}")
    if f["warnings"]:
        print(f"  提醒：{f['warnings']}")

print(f"\n共 {right}/{len(TESTS)} 組判對，總共呼叫 AI {len(calls)} 次")
print("第 4、8 組沒放：第 4 組要靠配對找到第九章，第 8 組是條文被刪除，要等 Retrieval Agent 做好再一起測。")
