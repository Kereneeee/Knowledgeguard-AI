"""
先用真的 Gemini 測 Verification Agent 的判斷指令（不用等 Retrieval Agent）

段落是我從 PDF 手動挑好、配好的，文件資料也是手動填的（假裝 Document Parser 已經抓好），
所以這裡只測「AI 照判斷指令會不會判對」。

執行（在 repo 最外層、已啟動 .venv、已設定 GEMINI_API_KEY 的終端機）：
    python try_verify.py
大約呼叫 Gemini 7～14 次（判錯會重判一次），每次間隔 4 秒，約 1 分鐘。
不會動到 llm_cache.json，也不會產生要 push 的檔案。
"""
import json, re, sys, types
# 這支只用到 kg_core 呼叫 Gemini 的函式，用不到讀 PDF（pymupdf）和向量資料庫（chromadb）。
# 先放空的假模組，import kg_core 時就不會載入它們（有些 Windows 會擋這兩個套件的 DLL）
for name in ("pymupdf", "chromadb", "chromadb.utils"):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules["chromadb.utils"].embedding_functions = None
try:
    import jiter                                  # openai 套件會用到；有些 Windows 會擋它的 DLL
except ImportError:
    import json as _json
    jiter = types.ModuleType("jiter")              # 被擋的話放一個假的：openai 只在「串流回應」用它，我們沒用串流
    jiter.from_json = lambda data, **kw: _json.loads(data)
    sys.modules["jiter"] = jiter
import kg_core                                    # 借用 System 1 呼叫 Gemini 的函式（含自動重試）
from verification_agent import verify_pair, compare_docs

calls = []                                        # 記錄呼叫了幾次 AI
replies = []                                      # 記錄 AI 每次的原始回答（判錯時拿來看它怎麼想）


def call_llm(prompt):
    calls.append(1)
    reply = kg_core._ask_gemini(prompt)           # 直接問 Gemini，不經過快取（測試要看 AI 真正的回答）
    replies.append(reply)
    return reply


# 文件資料：照《後端回傳格式》的 documents 欄位，從內文抓（不看檔名）
DOCS = {
    "R1": {"doc_id": "R1", "title": "輔仁大學學生請假規則", "issuer": "學生事務會議", "level": "校規", "date": None, "term": "108-2", "date_text": "108學年度第2學期學生事務會議修訂通過"},
    "R2": {"doc_id": "R2", "title": "輔仁大學學生請假規則(修正後全文)", "issuer": "學生事務會議", "level": "校規", "date": None, "term": "114-1", "date_text": "114學年度第1學期學生事務會議修訂通過"},
    "R7": {"doc_id": "R7", "title": "輔仁大學學生宿舍管理辦法", "issuer": "行政會議", "level": "校規", "date": "2026-05-07", "term": None, "date_text": "115.05.07. 114 學年度第 8 次行政會議修正通過"},
    "R9": {"doc_id": "R9", "title": "輔仁大學學生考試請假規則", "issuer": "教務會議", "level": "校規", "date": "2024-11-21", "term": "113-1", "date_text": "113.11.21 113學年度第1學期教務會議修正通過"},
    "S1": {"doc_id": "S1", "title": "輔仁大學體育學系學生參賽公假申請注意事項", "issuer": "體育學系", "level": "系所", "date": "2026-03-02", "term": "114-2", "date_text": "中華民國115年3月2日114學年度第2學期第1次系務會議修正通過"},
    "S2": {"doc_id": "S2", "title": "輔仁大學法律學系公告", "issuer": "法律學系", "level": "系所", "date": "2025-10-06", "term": None, "date_text": "發文日期：中華民國114年10月6日"},
    "S3": {"doc_id": "S3", "title": "輔仁大學心理學系公告", "issuer": "心理學系", "level": "系所", "date": "2025-10-08", "term": None, "date_text": "發文日期：中華民國114年10月8日"},
    "S4": {"doc_id": "S4", "title": "輔仁大學新生學習生活手冊", "issuer": "學生事務處", "level": "處室", "date": None, "term": "115-1", "date_text": None},
    "R5": {"doc_id": "R5", "title": "輔仁大學學生選課辦法", "issuer": "教務會議", "level": "校規", "date": "2024-11-21", "term": None, "date_text": None},
    "S6": {"doc_id": "S6", "title": "輔仁大學住宿服務中心公告（住民大會）", "issuer": "住宿服務中心", "level": "處室", "date": "2026-09-08", "term": None, "date_text": "發文日期：中華民國115年9月8日"},
    "S7": {"doc_id": "S7", "title": "輔仁大學學生請假須知", "issuer": "學務處生活輔導組", "level": "處室", "date": None, "term": None, "date_text": None},
    "S8": {"doc_id": "S8", "title": "經濟學系系學會系際盃參賽選手公假申請說明", "issuer": "經濟學系系學會體育部", "level": "系學會", "date": "2026-10-05", "term": None, "date_text": "發布日期：中華民國115年10月5日"},
}

R2_5 = "學生公假除情況急迫者外，應於請假日前，經系（所、學位學程）或校內派遣（邀請）單位檢附有關證明文件簽證，由學生填寫公假單，經所屬系主任（所長、學位學程主任）核准；但請假日數逾 5 日者，應送學務長核定。"

# (答案表題號, 段落 A, 段落 B, 期望結果, 期望以哪份為準)
# 照耘卉 Document Parser 實際抓到的標題和「文件開頭」（前 6 行）蓋過去，讓測試跟真的檔案一樣
REAL = {
 "R1": {
  "title": "輔仁大學學生請假規則",
  "header": "輔仁大學學生請假規則\n83學年度第10次行政會議修訂通過\n89學年度第2學期學務會議修訂通過\n96學年度第2學期學務會議修訂通過\n98學年度第2學期學務會議修訂通過\n99學年度第2學期學務會議修訂通過"
 },
 "R2": {
  "title": "輔仁大學學生請假規則(修正後全文)",
  "header": "輔仁大學學生請假規則(修正後全文)\n83學年度第10次行政會議修訂通過\n89學年度第2學期學務會議修訂通過\n96學年度第2學期學務會議修訂通過\n98學年度第2學期學務會議修訂通過\n99學年度第2學期學務會議修訂通過"
 },
 "R5": {
  "title": "輔仁大學學生選課辦法",
  "header": "輔仁大學學生選課辦法\n89.4.13.88學年度第7次行政會議修正通過\n90.7.5.89學年度第10次行政會議修正通過\n94.5.19.93學年度第2次教務會議修正通過\n95.5.4.94學年度第2次教務會議修正通過\n96.4.19.95學年度第2次教務會議修正通過"
 },
 "R7": {
  "title": "輔仁大學學生宿舍管理辦法",
  "header": "輔仁大學學生宿舍管理辦法\n99.05.06. 98 學年度第8 次行政會議修正通過\n104.01.15. 103 學年度第5 次行政會議修正通過\n104.10.08. 104 學年度第2 次行政會議增訂通過\n106.06.15. 105 學年度第9 次行政會議修正通過\n107.06.14. 106 學年度第9 次行政會議修正通過"
 },
 "R9": {
  "title": "輔仁大學學生考試請假規則",
  "header": "輔仁大學學生考試請假規則\n90.5.3 89學年度第2次教務會議修正通過\n94.5.19 93學年度第2次教務會議修正通過\n95.5.4 94學年度第2次教務會議修正通過\n96.4.19 95學年度第2次教務會議修正通過\n97.5.1 96學年度第2次教務會議修正通過"
 },
 "S1": {
  "title": "輔仁大學體育學系學生參賽公假申請注意事項",
  "header": "輔仁大學體育學系學生參賽公假申請注意事項\n中華民國108年9月18日108學年度第1學期第1次系務會議通過\n中華民國115年3月2日114學年度第2學期第1次系務會議修正通過"
 },
 "S2": {
  "title": "公告本系學士班114學年度第1學期學生停修申請期限、方式及相關規定,請同學依限辦理。",
  "header": "輔仁大學法律學系 公告\n發文日期:中華民國114年10月6日\n發文字號:輔法字第1140000298號\n主旨:公告本系學士班114學年度第1學期學生停修申請期限、方式及相關規\n定,請同學依限辦理。\n依據:本校學生選課辦法第十四條至第十六條。"
 },
 "S3": {
  "title": "公告本系碩士班114學年度第1學期研究生停修申請期限、方式及相關規定,請同學依限辦理。",
  "header": "輔仁大學心理學系 公告\n發文日期:中華民國114年10月8日\n發文字號:輔心字第1140000187號\n主旨:公告本系碩士班114學年度第1學期研究生停修申請期限、方式及相關規\n定,請同學依限辦理。\n依據:本校學生選課辦法第十四條至第十六條。"
 },
 "S4": {
  "title": "輔仁大學115學年度新生學習生活手冊",
  "header": "輔仁大學115學年度新生學習生活手冊\n編印單位:學生事務處\n協編單位:教務處、住宿服務中心、學生輔導中心\n出版日期:中華民國115年8月"
 },
 "S6": {
  "title": "公告本校115學年度第1學期各宿舍住民大會舉行時間、地點及出席相關規定,請全體住宿生配合辦理。",
  "header": "輔仁大學住宿服務中心 公告\n發文日期:中華民國115年9月8日\n發文字號:輔學宿字第1150000873號\n主旨:公告本校115學年度第1學期各宿舍住民大會舉行時間、地點及出席相關\n規定,請全體住宿生配合辦理。\n依據:本校學生宿舍管理辦法及學生宿舍住宿生活公約。"
 },
 "S7": {
  "title": "輔仁大學學生請假須知",
  "header": "輔仁大學學生請假須知"
 },
 "S8": {
  "title": "經濟學系系學會 系際盃參賽選手公假申請說明",
  "header": "經濟學系系學會 系際盃參賽選手公假申請說明\n發布日期:中華民國115年10月5日\n發布單位:經濟學系系學會體育部\n各位參賽選手好:\n115學年度系際盃即將開打,為使參賽同學能兼顧比賽與課業,以下說明公假\n申請相關事項,請詳閱。"
 }
}
for _k, _v in REAL.items():
    if _k in DOCS:
        DOCS[_k].update(_v)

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
    # 下面三組是 run_pipeline 實測判錯的「旁邊配對」（不是答案表的主要段落，但判錯會拖累整組）
    ("3-申請方式", {"doc_id": "S2", "location": "第二點", "text": "二、申請方式：（一）至學生資訊入口網「選課系統」線上提出停修申請。（二）線上申請送出後，依系統流程經授課教師、導師及系主任審核。"},
        {"doc_id": "S3", "location": "第二點", "text": "二、申請方式：至學生資訊入口網「選課系統」線上提出申請，經授課教師、指導教授及系主任審核。"}, "Consistent", None),
    ("7-申請流程", {"doc_id": "S8", "location": "第四點", "text": "四、申請流程：（一）由系學會體育部統一彙整參賽名單。（二）名單送系辦公室確認後，由選手自行至學生資訊入口網線上申請公假。（三）申請時請附上系學會提供之參賽證明。"},
        {"doc_id": "R2", "location": "第五條", "text": R2_5}, "Consistent", None),
    ("10-學年課程", {"doc_id": "S4", "location": "第四章第二點", "text": "二、學年課程：學年課程上學期成績達50分以上者，得繼續修習下學期課程；未達50分者，須經授課教師及系主任同意。"},
        {"doc_id": "R5", "location": "第八條", "text": "第八條：全學年課程，未修習上學期者，不得先修下學期。但經任課教師同意及系（所）主管核可者，不在此限。"}, "Consistent", None),
    ("10-續修門檻", {"doc_id": "S4", "location": "第四章第二點", "text": "二、學年課程：學年課程上學期成績達50分以上者，得繼續修習下學期課程；未達50分者，須經授課教師及系主任同意。"},
        {"doc_id": "R5", "location": "第九條", "text": "第九條：學士班學生修習學年課程，上學期成績不及格，但達50分（含）以上者，得續修下學期課程；50分以下者，應經任課教師同意及系主管核可，始得續修。"}, "Consistent", None),
]

# 只想跑某幾組：python try_verify.py 3 7 10 → 跑編號開頭是 3、7、10 的組（含「3-申請方式」這種）
pick = sys.argv[1:]
if pick:
    TESTS = [t for t in TESTS if any(str(t[0]) == k or str(t[0]).startswith(k + "-") for k in pick)]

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
    if not ok and replies:                                         # 判錯時多印 AI 自己寫的情境和例子，方便找原因
        try:
            last = next(r for r in reversed(replies) if '"result"' in r)   # 最後一次是「條件會不會重疊」的回答時要跳過
            raw = json.loads(re.search(r"\{.*\}", last, re.S).group(0))
            for k in ("a_situation", "b_situation", "same_situation", "conflict_example"):
                print(f"  {k}：{raw.get(k)}")
        except Exception:
            pass

print(f"\n共 {right}/{len(TESTS)} 組判對，總共呼叫 AI {len(calls)} 次")
print("第 4、8 組沒放：第 4 組要靠配對找到第九章，第 8 組是條文被刪除，要等 Retrieval Agent 做好再一起測。")