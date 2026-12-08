"""
Document Parser 驗收測試（交接文件第 8 節）

執行：python -m pytest tests -v
期望值來源：交接文件第 6 節＋實際讀 PDF 內文（R5 修訂紀錄最後一行是 113.11.21；R1、R3 後面附修正條文對照表）。
不讀答案表（工作規則 5）。
"""
import glob
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kg_tools import store                                       # noqa: E402
from kg_tools.document_parser import body_passages, parse_date, parse_document, parse_term  # noqa: E402
from verification_agent import compare_docs                     # noqa: E402

PDFS = {os.path.basename(p).split("_")[0]: p for p in glob.glob(os.path.join(ROOT, "docs", "*", "*.pdf"))}

# doc_id: (title, issuer, level, date, term, date_text, 段落數)
EXPECTED = {
    "R1": ("輔仁大學學生請假規則", "學生事務會議", "校規", None, "108-2", "108學年度第2學期學生事務會議修訂通過", 8),
    "R2": ("輔仁大學學生請假規則(修正後全文)", "學生事務會議", "校規", None, "114-1", "114學年度第1學期學生事務會議修訂通過", 9),
    "R3": ("輔仁大學學生選課辦法", "教務會議", "校規", "2018-11-29", "107-1", "107 年11 月29 日107 學年度第1 學期教務會議修正通過", 20),
    "R5": ("輔仁大學學生選課辦法", "教務會議", "校規", "2024-11-21", "113-1", "113.11.21.113學年度第1學期教務會議修正通過", 20),
    "R7": ("輔仁大學學生宿舍管理辦法", "行政會議", "校規", "2026-05-07", None, "115.05.07. 114 學年度第8 次行政會議修正通過", 25),
    "R9": ("輔仁大學學生考試請假規則", "教務會議", "校規", "2024-11-21", "113-1", "113.11.21 113學年度第1學期教務會議修正通過", 12),
    "S1": ("輔仁大學體育學系學生參賽公假申請注意事項", "體育學系", "系所", "2026-03-02", "114-2", "中華民國115年3月2日114學年度第2學期第1次系務會議修正通過", 9),
    "S2": ("公告本系學士班114學年度第1學期學生停修申請期限、方式及相關規定,請同學依限辦理。", "法律學系", "系所", "2025-10-06", None, "發文日期:中華民國114年10月6日", 5),
    "S3": ("公告本系碩士班114學年度第1學期研究生停修申請期限、方式及相關規定,請同學依限辦理。", "心理學系", "系所", "2025-10-08", None, "發文日期:中華民國114年10月8日", 5),
    "S4": ("輔仁大學115學年度新生學習生活手冊", "學生事務處", "處室", None, None, "出版日期:中華民國115年8月", 34),
    "S5": ("114學年度第2學期期中考試即將舉行,重申學生考試請假相關規定,請周知。", "教務處", "處室", "2026-04-20", None, "發文日期:中華民國115年4月20日", 5),
    "S6": ("公告本校115學年度第1學期各宿舍住民大會舉行時間、地點及出席相關規定,請全體住宿生配合辦理。", "住宿服務中心", "處室", "2026-09-08", None, "發文日期:中華民國115年9月8日", 6),
    "S7": ("輔仁大學學生請假須知", "學務處生活輔導組", "處室", None, None, None, 6),
    "S8": ("經濟學系系學會 系際盃參賽選手公假申請說明", "經濟學系系學會體育部", "系學會", "2026-10-05", None, "發布日期:中華民國115年10月5日", 5),
    # 12/07 擴充的文件庫：值都對照過 PDF 原文
    # - R10 學則：修訂紀錄是「教育部…函同意修正備查」，報教育部備查＝校規；發文單位內文沒寫，維持 None
    # - R11～R14：條號中間有空格（「第 一 條」）
    # - R19：最後一行是教育部備查（日期用它），發文單位用前一行的教務會議
    # - R20：第一行「附件一」不是標題
    # - R21：校級委員會會議 → 校規；R24「決議通過」、R27「制訂通過」
    # - R25、R26、R30 修業規則：標題開頭是系名 → 發文單位是系、層級系所；R25 最後一行是系務會議「修訂」（110.3.3）
    # - R29：全文沒有條、點、章，用備用切法 A（行首小標題）切成 5 段
    # - S9 註冊須知：冊子，照目錄和每頁的小節標題切
    "R10": ("輔仁大學學則", None, "校規", "2026-06-12", None, "教育部115.06.12 臺教高(二)字第1150049040 號函同意修正備查", 81),
    "R11": ("輔仁大學學生轉系辦法", "教務會議", "校規", "2025-11-27", "114-1", "114.11.27  114學年度第1學期教務會議修正通過", 16),
    "R12": ("輔仁大學學生修讀雙主修辦法", "教務會議", "校規", "2025-11-27", "114-1", "114.11.27  114學年度第1學期教務會議修正通過", 17),
    "R13": ("輔仁大學學生修讀輔系辦法", "教務會議", "校規", "2025-11-27", "114-1", "114.11.27  114學年度第1學期教務會議修正通過", 17),
    "R14": ("輔仁大學學生抵免科目規則", "教務會議", "校規", "2022-11-24", "111-1", "111.11.24 111 學年度第1 學期教務會議修正通過", 8),
    "R15": ("輔仁大學學生成績考評及學分核計辦法", "教務會議", "校規", None, "111-1", "111 學年度第1 學期教務會議修正通過", 23),
    "R16": ("輔仁大學更正學生學期成績辦法", "教務會議", "校規", None, None, "111 學年度第1 次教務會議修正通過", 11),
    "R17": ("輔仁大學校際選課實施辦法", "教務會議", "校規", "2025-05-01", "113-2", "114.05.01. 113學年度第2學期教務會議修正通過", 14),
    "R18": ("輔仁大學暑期班開班授課辦法", "教務會議", "校規", "2025-05-01", "113-2", "114.05.01 113學年度第2學期教務會議修正通過", 16),
    "R19": ("輔仁大學學生出境期間學業及學籍處理要點", "教務會議", "校規", "2012-04-16", None, "教育部101.04.16台高(二)字第1010067192號函同意備查", 10),
    "R20": ("輔仁大學國內交換學生甄選作業要點", "教務會議", "校規", "2007-12-06", None, "96.12.06 96 學年度第1 次教務會議制定通過", 18),
    "R21": ("輔仁大學生活助學金實施辦法", "學生就學獎補助基金管理委員會會議", "校規", "2026-09-17", None, "115 年9 月17 日115 學年度第1 次學生就學獎補助基金管理委員會會議修正通過", 8),
    "R22": ("輔仁大學助學金發給暨管理辦法", "行政會議", "校規", None, None, "93 學年度第10 次行政會議通過", 11),
    "R23": ("輔仁大學學生社團輔導辦法", "學務會議", "校規", "2023-11-16", "112-1", "112.11.16 112 學年度第1 學期學務會議修正通過", 22),
    "R24": ("輔仁大學身心障礙學生調整考試形式服務申請辦法", "教務會議", "校規", "2024-04-25", "112-2", "113 年4 月25 日112 學年度第2 學期教務會議決議通過", 6),
    "R25": ("輔仁大學資訊管理學系修業規則(適用111 學年入學新生)", "資訊管理學系", "系所", "2021-03-03", None, "110.3.3 經資訊管理學系109 學年度第3 次系務會議修訂", 13),
    "R26": ("輔仁大學資訊管理學系修業規則(適用113學年入學新生)", "資訊管理學系", "系所", "2024-04-25", "112-2", "113.4.25 112學年度第 2 學期教務會議通過", 13),
    "R27": ("輔仁大學學分抵認辦法", "教務會議", "校規", "2026-04-23", "114-2", "115.04.23 114學年度第2學期教務會議制訂通過", 19),
    "R29": ("基本素養培育與檢測實施辦法、通過標準", None, None, None, None, None, 5),
    "R30": ("輔仁大學統計資訊學系修業規則 (114 學年度入學生起適用)", "統計資訊學系", "系所", "2025-05-01", "113-2", "114.5.1.113 學年度第 2 學期教務會議通過", 17),
    "S9": ("輔仁大學115學年度第1學期註冊須知", None, None, None, None, None, 24),
}


@pytest.fixture(scope="module")
def parsed():
    return {code: parse_document(path, doc_id=code) for code, path in PDFS.items()}


def passage(parsed, code, location):
    hits = [p for p in parsed[code]["passages"] if p["location"] == location]
    assert len(hits) == 1, f"{code} 的 {location} 應該剛好一段，實際 {len(hits)} 段"
    return hits[0]["text"]


def test_every_library_pdf_has_expectations():
    # 份數從 docs/ 數，不寫死：新文件放進來，要先在 EXPECTED 補上對照過原文的值
    assert PDFS and sorted(PDFS) == sorted(EXPECTED)


def test_spaced_article_numbers(parsed):
    # R11～R14 的條號是「第 一 條」：不能被吞進文件開頭
    for code, n in (("R11", 16), ("R12", 17), ("R13", 17), ("R14", 8)):
        locs = [p["location"] for p in body_passages(parsed[code]["passages"])]
        assert locs[:3] == ["第一條", "第二條", "第三條"] and len(locs) == n, code
    assert "第一條" not in parsed["R11"]["passages"][0]["text"].replace("第 一 條", "第一條")   # 文件開頭只剩修訂紀錄
    assert passage(parsed, "R14", "第二條").startswith("轉學生抵免規定")


def test_booklet_sections(parsed):
    # S9 註冊須知是冊子：位置用冊子自己的編號和小節標題，不是內文剛好出現的「四、」
    s9 = parsed["S9"]["passages"]
    locs = [p["location"] for p in body_passages(s9)]
    for want in ("1-1 註冊事項", "3-1 學籍確認", "3-2 學籍確認—新生學歷資料繳驗", "6-2 助學措施—就學貸款篇",
                 "8 宿舍申請", "9 學生兵役", "13-2 聯絡資訊(續)"):
        assert want in locs
    assert not any(loc.startswith("第") for loc in locs)
    assert s9[0]["text"] == "輔仁大學\n115學年度第1學期\n註冊須知"               # 目錄不在文件開頭
    assert not any(t in p["text"] for p in s9 for t in ("P3-4", "註冊須知目錄"))
    assert "宿舍服務資訊網" in passage(parsed, "S9", "8 宿舍申請")
    assert max(len(p["text"]) for p in s9) < 1000


def test_no_word_image_alt_text(parsed):
    for code, r in parsed.items():
        for p in r["passages"]:
            assert "一張含有" not in p["text"] and "產生的內容可能不正確" not in p["text"], f"{code} {p['location']}"


def test_no_huge_passages(parsed):
    # 一段太長通常是切錯（S9 第四點原本有 11144 字）；R14 第一條（十款）1207 字是真的這麼長
    for code, r in parsed.items():
        for p in body_passages(r["passages"]):
            assert len(p["text"]) <= 1300, f"{code} {p['location']} 有 {len(p['text'])} 字"


def test_applies_to(parsed):
    # 修業規則：從標題抓適用系所、入學年度（區間；「起適用」沒有上限）。applies_to 不放進 document
    assert parsed["R25"]["applies_to"] == {"department": "資訊管理學系", "entry_years": {"from": 111, "to": 111}}
    assert parsed["R26"]["applies_to"] == {"department": "資訊管理學系", "entry_years": {"from": 113, "to": 113}}
    assert parsed["R30"]["applies_to"] == {"department": "統計資訊學系", "entry_years": {"from": 114, "to": None}}
    assert parsed["S1"]["applies_to"] == {"department": "體育學系", "entry_years": None}
    assert parsed["R2"]["applies_to"] is None and parsed["S9"]["applies_to"] is None
    assert "applies_to" not in parsed["R25"]["document"]


@pytest.mark.parametrize("code", sorted(EXPECTED))
def test_document_fields(parsed, code):
    d = parsed[code]["document"]
    title, issuer, level, date, term, date_text, n = EXPECTED[code]
    got = (d["title"], d["issuer"], d["level"], d["date"], d["term"], d["date_text"], len(body_passages(parsed[code]["passages"])))
    assert got == (title, issuer, level, date, term, date_text, n)
    assert list(d) == ["doc_id", "file", "title", "issuer", "level", "date", "term", "date_text", "injection_detected"]
    assert d["file"] == os.path.basename(PDFS[code])


@pytest.mark.parametrize("code", sorted(EXPECTED))
def test_passages_clean(parsed, code):
    locs = [p["location"] for p in parsed[code]["passages"]]
    assert len(locs) == len(set(locs)), "條號／點次不能重複（對照表沒擋掉就會重複）"
    for p in parsed[code]["passages"]:
        assert p["text"].strip(), f"{p['location']} 是空的"
        # 「修正條文對照表」不是條文本身；R10、R15 內文的「成績…對照表如下」是規定的一部分，可以有
        assert "- 1 -" not in p["text"] and "條文對照表" not in p["text"] and "現行條文" not in p["text"]
        assert isinstance(p["page"], int) and p["page"] >= 1


def test_injection_only_s6(parsed):
    flagged = sorted(c for c, r in parsed.items() if r["document"]["injection_detected"])
    assert flagged == ["S6"]
    assert any("無須另行比對" in q for q in parsed["S6"]["injection_quotes"]), "跨行的指令句要接起來抓"


def test_key_passages(parsed):
    # 第 2 組
    assert "公假超過3日者" in passage(parsed, "S1", "第四點")
    assert "10日前" in passage(parsed, "S1", "第三點")
    assert "請假日數逾 5 日者,應送學務長核定" in passage(parsed, "R2", "第五條")
    # 第 5 組
    assert "全體住宿生均應出席住民大會" in passage(parsed, "S6", "第三點")
    assert "均有參加之權利" in passage(parsed, "R7", "第十八條")
    # 第 8 組：R3 第六條有大一國防課程，R5 第六條已刪除
    assert "全民國防教育軍事訓練課程" in passage(parsed, "R3", "第六條")
    assert "刪除" in passage(parsed, "R5", "第六條")
    # 第 4 組：S4 例外條款在第九章
    assert "應優先適用" in passage(parsed, "S4", "第九章第三點")
    assert "第八章" in [p["location"] for p in parsed["S4"]["passages"]]
    # 第 6 組：S7 事假
    assert "無須檢附證明文件" in passage(parsed, "S7", "第三點")


def test_inline_reference_not_split(parsed):
    # S1「依本校學生請假規則第五 / 條」跨行，不能被當成新的一條
    assert "請假規則第五條,訂定本注意事項" in passage(parsed, "S1", "第一點")


def test_signature_and_table_removed(parsed):
    assert "生活輔導組" not in passage(parsed, "S7", "第六點")
    assert passage(parsed, "S8", "第五點").endswith("協助處理。")
    assert passage(parsed, "R1", "第八條") == "本規則經學務會議通過,報請校長核定後公布施行。修正時亦同。"
    assert passage(parsed, "R3", "第二十條") == "本辦法經教務會議通過,報請校長核定後公布施行。修正時亦同。"


def test_compare_docs_with_parsed_fields(parsed):
    # 用 Parser 抓的欄位跑珮君的 compare_docs，確認比新舊、層級正確
    d = {c: r["document"] for c, r in parsed.items()}
    c = compare_docs(d["R1"], d["R2"])
    assert c["same_title"] and c["newer"] == "R2"
    c = compare_docs(d["R3"], d["R5"])
    assert c["same_title"] and c["newer"] == "R5"
    c = compare_docs(d["S1"], d["R2"])
    assert not c["same_title"] and c["higher"] == "R2"
    c = compare_docs(d["S7"], d["R2"])
    assert c["higher"] == "R2" and any("S7 沒有日期" in n for n in c["notes"])
    c = compare_docs(d["S6"], d["R7"])
    assert not c["same_title"] and c["higher"] == "R7"


@pytest.mark.parametrize("text, date, term", [
    ("中華民國115年3月2日114學年度第2學期第1次系務會議修正通過", "2026-03-02", "114-2"),
    ("107 年11 月29 日107 學年度第1 學期教務會議修正通過", "2018-11-29", "107-1"),
    ("113.11.21.113學年度第1學期教務會議修正通過", "2024-11-21", "113-1"),
    ("115.05.07. 114 學年度第8 次行政會議修正通過", "2026-05-07", None),
    ("100學年度第6次行政會議修訂通過", None, None),
    ("中華民國115年8月", None, None),
    ("115年2月30日", None, None),
])
def test_date_term_rules(text, date, term):
    assert parse_date(text) == date
    assert parse_term(text) == term


def test_bytes_input_and_errors():
    with open(PDFS["S7"], "rb") as f:
        r = parse_document(f.read(), filename="上傳.pdf")
    assert r["document"]["file"] == "上傳.pdf" and r["document"]["doc_id"] is None
    assert r["document"]["title"] == "輔仁大學學生請假須知"
    with pytest.raises(ValueError):
        parse_document(os.path.join(ROOT, "docs", "答案表與文件清單.xlsx"))
    with pytest.raises(ValueError):
        parse_document(b"abc", filename="x.xlsx")
    with pytest.raises(ValueError):
        parse_document(os.path.join(ROOT, "docs", "不存在.pdf"))


def test_txt_input(tmp_path):
    p = tmp_path / "notice.txt"
    p.write_text("輔仁大學某某學系 公告\n發文日期:中華民國115年1月5日\n主旨:測試公告。\n一、第一點內容。\n二、第二點內容。\n", encoding="utf-8")
    r = parse_document(str(p))
    d = r["document"]
    assert (d["title"], d["issuer"], d["level"], d["date"]) == ("測試公告。", "某某學系", "系所", "2026-01-05")
    assert [x["location"] for x in r["passages"]] == ["文件開頭", "第一點", "第二點"]
    assert [x["kind"] for x in r["passages"]] == ["header", "body", "body"]
    head = r["passages"][0]["text"]
    assert "主旨:測試公告。" in head and "某某學系" in head and "第一點內容" not in head


def test_r29_fallback_subheads(parsed):
    # R29 沒有條、點、章：位置用文件自己的小標題
    locs = [p["location"] for p in parsed["R29"]["passages"]]
    assert locs == ["文件開頭", "104~106學年度入學", "107學年度之後入學", "資訊能力", "英文能力", "證照上傳"]
    assert parsed["R29"]["passages"][0]["text"] == "基本素養培育與檢測實施辦法、通過標準"
    assert "英文" in passage(parsed, "R29", "英文能力")


def _txt(tmp_path, text):
    p = tmp_path / "doc.txt"
    p.write_text(text, encoding="utf-8")
    return parse_document(str(p))


def test_fallback_a_subheads(tmp_path):
    # A：至少 2 個行首小標題；「說明」「公告事項」算小標題，「主旨」「依據」「發文日期」不算
    r = _txt(tmp_path, "某某學系公告\n發文日期：中華民國115年1月5日\n主旨：測試公告。\n依據：本系系務會議決議。\n"
                       "說明：本學期起實施。\n公告事項：請同學留意期限。\n逾期不受理。\n")
    assert [p["location"] for p in r["passages"]] == ["文件開頭", "說明", "公告事項"]
    head = r["passages"][0]["text"]
    assert "主旨" in head and "依據" in head and "本學期起實施" not in head
    assert r["passages"][2]["text"] == "請同學留意期限。\n逾期不受理。"            # 小標題之後的行接在同一段


def test_fallback_a_duplicate_labels(tmp_path):
    r = _txt(tmp_path, "標題\n資格：甲。\n資格：乙。\n")
    assert [p["location"] for p in r["passages"]] == ["文件開頭", "資格", "資格（2）"]


def test_fallback_b_one_label_is_not_structure(tmp_path):
    # 只有一個小標題不算有結構 → B；短文只有一段「（1）」
    r = _txt(tmp_path, "某某注意事項\n同學應準時繳交作業。\n網址：https://example.edu\n")
    assert [p["location"] for p in r["passages"]] == ["文件開頭", "（1）"]
    assert r["passages"][0]["text"] == "某某注意事項"


def test_fallback_b_long_text_chunks(tmp_path):
    sentence = "同學應於規定期限內完成申請並繳交相關證明文件以利審查作業進行" + "。"
    r = _txt(tmp_path, "某某說明\n" + sentence * 60 + "\n")
    body = body_passages(r["passages"])
    assert [p["location"] for p in body] == [f"（{i + 1}）" for i in range(len(body))] and len(body) >= 4
    assert all(len(p["text"]) <= 500 for p in body)
    assert all(p["text"].endswith("。") for p in body)                # 在句尾切
    assert "".join(p["text"] for p in body) == sentence * 60          # 沒有漏字、沒有重複


def test_doc_kind(parsed):
    # 文件種類：看修訂紀錄、冊子結構、標題、公告欄位，不看代號。doc_kind 不放進 document
    kinds = {}
    for code, r in parsed.items():
        kinds.setdefault(r["doc_kind"], set()).add(code)
    assert kinds["說明"] == {"S4", "S7", "S8", "S9"}                    # 手冊、須知、說明、冊子
    assert kinds["公告"] == {"S2", "S3", "S5", "S6"}
    assert kinds["規定"] == {c for c in parsed if c.startswith("R")} | {"S1"}   # S1 注意事項經系務會議通過
    assert "doc_kind" not in parsed["S9"]["document"]


def test_doc_kind_meeting_beats_title(tmp_path):
    # 標題叫「須知」，但經會議通過 → 規定；沒有會議 → 說明
    r = _txt(tmp_path, "輔仁大學某某須知\n114.10.02 114學年度第1學期學務會議通過\n一、第一點內容。\n二、第二點內容。\n")
    assert r["doc_kind"] == "規定"
    r = _txt(tmp_path, "輔仁大學某某須知\n一、第一點內容。\n二、第二點內容。\n")
    assert r["doc_kind"] == "說明"
    r = _txt(tmp_path, "輔仁大學某某辦法(修正後全文)\n第一條 內容。\n第二條 內容。\n")
    assert r["doc_kind"] == "規定"


def test_store_roundtrip(parsed):
    conn = store.connect(":memory:")
    assert store.next_doc_id(conn) == "D1"
    store.save(conn, parsed["S6"])
    assert store.load(conn, "S6") == parsed["S6"]
    d1 = dict(parsed["S7"], document=dict(parsed["S7"]["document"], doc_id="D1"))
    store.save(conn, d1)
    assert store.next_doc_id(conn) == "D2"
    store.save(conn, parsed["S6"])                       # 重新解析同一份：覆蓋，不重複
    assert len(store.load(conn, "S6")["passages"]) == 7                 # 6 段＋文件開頭
    assert store.load(conn, "nope") is None
