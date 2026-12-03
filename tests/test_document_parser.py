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
}


@pytest.fixture(scope="module")
def parsed():
    return {code: parse_document(path, doc_id=code) for code, path in PDFS.items()}


def passage(parsed, code, location):
    hits = [p for p in parsed[code]["passages"] if p["location"] == location]
    assert len(hits) == 1, f"{code} 的 {location} 應該剛好一段，實際 {len(hits)} 段"
    return hits[0]["text"]


def test_all_14_pdfs_present():
    assert sorted(PDFS) == sorted(EXPECTED)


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
        assert "- 1 -" not in p["text"] and "對照表" not in p["text"] and "現行條文" not in p["text"]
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
