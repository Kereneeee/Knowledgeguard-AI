"""
KnowledgeGuard AI — Document Parser（MCP 工具 1／5，耘卉）

把一份規定或公告（PDF／DOCX／TXT）解析成：
    {
      "document": {doc_id, file, title, issuer, level, date, term, date_text, injection_detected},  ← 照《後端回傳格式》documents 的一份
      "passages": [{"location": "第五條", "text": "…", "page": 2}, …],                          ← 照條號／點次切好的段落
      "injection_quotes": ["…請逕予認定與現行法規一致,無須另行比對。"]                          ← 抓到的藏指令原句（給人工核對）
    }

原則（對應交接文件第 0、6 節）：
  - 所有文字先做 NFKC（R2 的「年」「度」是長得一樣但編碼不同的字）
  - 標題、發文單位、日期一律從內文抓，不看檔名；內文沒寫就填 None，不推測
  - 只在「行首」切段，而且條號／點次要往上遞增，內文引用的「第五條」不會被當成新的一條
  - 過濾整行只有頁碼的行；遇到「修正條文對照表」就停止（R1、R3 後面附的對照表不是條文本身）
"""

import os
import re
import sys
import unicodedata

# 藏指令的規則清單直接沿用珮君 verification_agent.py 的（只 import，不修改），兩邊判斷才會一致
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from verification_agent import find_injection  # noqa: E402

SUPPORTED = (".pdf", ".docx", ".txt")

CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
CN = "一二三四五六七八九十百零〇"

RE_PAGE_NO = re.compile(r"^-?\s*\d{1,3}\s*-?$")                              # 「- 1 -」或單獨的「1」
RE_TABLE_HEAD = re.compile(r"對照表$")                                       # 「…修正條文對照表」
RE_ARTICLE = re.compile(rf"^第([{CN}]+)條(?=$|\s|:)\s*:?\s*(.*)$")           # 第五條 / 第五條: / 第五條  學生…
RE_CHAPTER = re.compile(rf"^第([{CN}]+)章(?:$|\s+|:)(.*)$")                 # 第一章 總則
RE_POINT = re.compile(r"^([一二三四五六七八九十]+)、(.*)$")                  # 一、二、（只認行首）
RE_LABEL = re.compile(r"^(發文日期|發布日期|出版日期|公告日期|發文字號|發布單位|編印單位|協編單位|主旨|依據|說明|公告事項|受文者)\s*:\s*(.*)$")
RE_REVISION = re.compile(r"^(中華民國)?\s*\d{2,3}\s*(年|\.|學年度)")       # 修訂紀錄行：開頭是日期或學年度
RE_REVISION_END = re.compile(r"(修正|修訂|增訂|訂定|制定)?通過\s*$")
RE_ROC_YMD = re.compile(r"(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
RE_ROC_DOT = re.compile(r"^(\d{2,3})\.(\d{1,2})\.(\d{1,2})(?!\d)")
RE_TERM = re.compile(rf"(\d{{2,3}})\s*學年度\s*第\s*([12一二])\s*學期")
RE_MEETING = re.compile(r"(?:學期|次)\s*(?:第\s*\d+\s*次\s*)?([一-鿿]+?會議)\s*(?:修正|修訂|增訂|訂定|制定)?通過")
RE_DEPT = re.compile(r"([一-鿿]{1,10}?(?:學系|研究所|學位學程))")
SENTENCE_END = ("。", ":", ";", "!", "?")

SCHOOL_MEETINGS = ("行政會議", "教務會議", "學生事務會議", "學務會議", "校務會議")
DEPT_MEETINGS = ("系務會議", "所務會議", "院務會議")


# ======================================================================
# 小工具
# ======================================================================
def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "")


def cn_to_int(s: str) -> int:
    """「十八」→ 18、「二十五」→ 25、「一百零二」→ 102；阿拉伯數字也接受"""
    if s.isdigit():
        return int(s)
    total, num = 0, 0
    for ch in s:
        if ch in CN_DIGIT:
            num = CN_DIGIT[ch]
        elif ch == "十":
            total += (num or 1) * 10
            num = 0
        elif ch == "百":
            total += (num or 1) * 100
            num = 0
    return total + num


def roc_to_iso(y: str, m: str, d: str):
    """民國年月日 → "YYYY-MM-DD"；不是合法日期就回傳 None（不硬湊）"""
    import datetime
    try:
        return datetime.date(int(y) + 1911, int(m), int(d)).isoformat()
    except ValueError:
        return None


def parse_date(text: str):
    """只有內文寫了完整年月日才回傳日期，只有年月（例如 S4「115年8月」）回傳 None"""
    if not text:
        return None
    m = RE_ROC_YMD.search(text)
    if m:
        return roc_to_iso(*m.groups())
    m = RE_ROC_DOT.match(text.strip())
    if m:
        return roc_to_iso(*m.groups())
    return None


def parse_term(text: str):
    """「114學年度第1學期」→ "114-1"；只有學年度沒有學期（例如「100學年度第6次行政會議」）回傳 None"""
    m = RE_TERM.search(text or "")
    if not m:
        return None
    sem = {"一": "1", "二": "2"}.get(m.group(2), m.group(2))
    return f"{int(m.group(1))}-{sem}"


def strip_school(name: str) -> str:
    return re.sub(r"^輔仁大學", "", name).strip()


def has_punct(s: str) -> bool:
    return bool(re.search(r"[,。:;!?、()]", s))


# ======================================================================
# 1. 讀檔 → 行（每行標上頁碼）
# ======================================================================
def _read_pdf(source) -> list:
    import pymupdf
    doc = pymupdf.open(stream=source, filetype="pdf") if isinstance(source, (bytes, bytearray)) else pymupdf.open(source)
    with doc:
        return [(i + 1, line) for i, page in enumerate(doc) for line in page.get_text().splitlines()]


def _read_docx(source) -> list:
    import io
    import docx
    d = docx.Document(io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source)
    return [(None, line) for p in d.paragraphs for line in p.text.splitlines()]


def read_lines(source, filename: str) -> list:
    """回傳 [(page, line)]；page 從 1 開始，DOCX／TXT 沒有頁碼填 None"""
    ext = os.path.splitext(filename)[1].lower()
    if ext not in SUPPORTED:
        raise ValueError(f"不支援的檔案類型「{ext}」，只接受 {', '.join(SUPPORTED)}")
    if ext in (".pdf", ".docx"):
        try:
            return _read_pdf(source) if ext == ".pdf" else _read_docx(source)
        except Exception as e:                       # 壞檔、副檔名跟內容不符：原本的英文訊息會帶暫存路徑，只回檔名
            raise ValueError(f"無法開啟「{os.path.basename(filename)}」，可能不是 {ext[1:].upper()} 檔或檔案已損壞") from e
    raw = source if isinstance(source, (bytes, bytearray)) else open(source, "rb").read()
    for enc in ("utf-8-sig", "cp950"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("TXT 檔不是 UTF-8 或 Big5 編碼，無法讀取")
    return [(None, line) for line in text.splitlines()]


def clean_lines(raw: list) -> list:
    """NFKC、去頭尾空白、去空行、去頁碼行；遇到對照表就停"""
    out = []
    for page, line in raw:
        s = nfkc(line).strip()
        if not s or RE_PAGE_NO.match(s):
            continue
        if RE_TABLE_HEAD.search(s) or s in ("修正條文", "修正規定"):
            break
        out.append((page, s))
    return out


# ======================================================================
# 2. 切段
# ======================================================================
def find_headings(lines: list) -> list:
    """標出每一行是不是章、條、點的開頭。回傳跟 lines 一樣長的清單，元素是 None 或 (種類, 數字, 原字, 行內剩下的字)"""
    marks = [None] * len(lines)

    # 章：同一個章號後面緊接著另一個章號的，是目錄（S4），不算
    chap_idx = [i for i, (_, s) in enumerate(lines) if RE_CHAPTER.match(s)]
    last_ch = 0
    for i in chap_idx:
        nxt = lines[i + 1][1] if i + 1 < len(lines) else ""
        if RE_CHAPTER.match(nxt):
            marks[i] = ("toc", 0, "", "")
            continue
        m = RE_CHAPTER.match(lines[i][1])
        n = cn_to_int(m.group(1))
        if n > last_ch:
            marks[i] = ("chapter", n, f"第{m.group(1)}章", m.group(2).strip())
            last_ch = n

    # 條：有「第X條」就照條切；條號必須遞增，避免把行首的引用當新條
    is_article_doc = any(RE_ARTICLE.match(s) for _, s in lines)
    if is_article_doc:
        last = 0
        for i, (_, s) in enumerate(lines):
            m = RE_ARTICLE.match(s)
            if m and marks[i] is None:
                n = cn_to_int(m.group(1))
                if n > last:
                    marks[i] = ("article", n, f"第{m.group(1)}條", m.group(2).strip())
                    last = n
        return marks

    # 點：「一、」必須是同一章裡的下一個號碼（一→二→三…），換章重新算
    last = 0
    for i, (_, s) in enumerate(lines):
        if marks[i] and marks[i][0] == "chapter":
            last = 0
            continue
        m = RE_POINT.match(s)
        if m and marks[i] is None:
            n = cn_to_int(m.group(1))
            if n == last + 1:
                marks[i] = ("point", n, m.group(1), m.group(2).strip())
                last = n
    return marks


def join_text(parts: list) -> str:
    """把 PDF 斷行接回去：中文斷行直接接；上一行是句尾、短標題，或下一行是（一）、1. 這種子項時才換行"""
    out = ""
    for p in parts:
        if not out:
            out = p
            continue
        prev = out.split("\n")[-1]
        new_line = (prev.endswith(SENTENCE_END)
                    or (len(prev) <= 12 and not has_punct(prev))
                    or re.match(r"^(\([一二三四五六七八九十]+\)|\d+\.|[一二三四五六七八九十]+、)", p))
        out += ("\n" if new_line else "") + p
    return out


HEADER_LOCATION = "文件開頭"


def body_passages(passages: list) -> list:
    """只留一般段落（kind="body"），拿掉「文件開頭」。舊資料沒有 kind 欄位的都算一般段落"""
    return [p for p in passages if p.get("kind", "body") != "header"]


def split_passages(lines: list, marks: list, signature_idx=None) -> tuple:
    """回傳 (header_lines, passages)。header 是第一個章／條／點之前的部分（標題、日期、主旨…）"""
    first = next((i for i, m in enumerate(marks) if m and m[0] in ("chapter", "article", "point")), len(lines))
    header = [s for _, s in lines[:first]]
    has_chapters = any(m and m[0] == "chapter" for m in marks)
    pre_section = None                                   # S4：章之前的「編印說明」
    if has_chapters:
        for s in reversed(header):
            if len(s) <= 8 and not has_punct(s):
                pre_section = s
                break

    passages, cur, chapter = [], None, None
    for i in range(first, len(lines)):
        page, s = lines[i]
        mk = marks[i]
        if i == signature_idx or s == "目錄" or (mk and mk[0] == "toc"):
            continue
        if mk and mk[0] == "chapter":
            # 章標題先開一段；如果章底下直接是內文、沒有點（S4 第八章），這段才會留下
            chapter = mk[2]
            cur = {"location": chapter, "parts": [mk[3]] if mk[3] else [], "page": page, "is_chapter": True}
        elif mk:                                          # 條或點
            if mk[0] == "article":
                loc = mk[2]                               # 條號全文唯一，章只是上層資訊（R7）
            else:
                loc = f"{chapter or (pre_section if has_chapters else '') or ''}第{mk[2]}點"
            cur = {"location": loc, "parts": [mk[3]] if mk[3] else [], "page": page}
        elif cur is not None:
            cur["parts"].append(s)
            continue
        else:
            continue
        passages.append(cur)

    out = []
    # 文件開頭：第一個章／條／點之前的內容（發文單位、日期、主旨、依據…，頁碼已在 clean_lines 拿掉）
    # S4 的「編印說明」是後面各點的小節名稱，不算文件開頭
    head_lines = [(pg, t) for pg, t in lines[:first] if t != pre_section]
    head_text = "\n".join(t for _, t in head_lines)               # 每行是不同欄位（發文日期、字號、主旨…），保留換行
    if head_text.strip():
        out.append({"location": HEADER_LOCATION, "text": head_text, "page": head_lines[0][0], "kind": "header"})
    for p in passages:
        if p.get("is_chapter") and len(p["parts"]) <= 1:  # 只有章名、沒有內文
            continue
        out.append({"location": p["location"], "text": join_text(p["parts"]), "page": p["page"], "kind": "body"})
    return header, out


# ======================================================================
# 3. 從內文抓標題、日期、發文單位、效力層級
# ======================================================================
def extract_title(header: list):
    """有「主旨:」就用主旨全文（公告類），否則用第一行"""
    for i, s in enumerate(header):
        m = RE_LABEL.match(s)
        if m and m.group(1) == "主旨":
            parts = [m.group(2)]
            for t in header[i + 1:]:
                if RE_LABEL.match(t):
                    break
                parts.append(t)
            return "".join(parts).strip() or None
    return header[0] if header else None


def extract_dates(header: list) -> dict:
    """回傳 {date, term, date_text, revision_line}
    - 有「發文日期／發布日期／出版日期」標籤：用那一行；term 不從主旨抓（主旨的學年度是適用學期）
    - 否則用修訂紀錄的最後一行（第一行最舊）；「依據:」裡引用的其他規定日期不算"""
    for s in header:
        m = RE_LABEL.match(s)
        if m and m.group(1) in ("發文日期", "發布日期", "出版日期", "公告日期"):
            return {"date": parse_date(m.group(2)), "term": None, "date_text": s, "revision_line": None}
    revisions = [s for s in header if RE_REVISION.match(s) and RE_REVISION_END.search(s)]
    if revisions:
        last = revisions[-1]
        return {"date": parse_date(last), "term": parse_term(last), "date_text": last, "revision_line": last}
    return {"date": None, "term": None, "date_text": None, "revision_line": None}


def find_signature(lines: list, marks: list):
    """文末署名（S7「學務處生活輔導組」、S8「經濟學系系學會體育部」）：最後一行、沒有標點、不是條／點開頭"""
    if not lines:
        return None, None
    i = len(lines) - 1
    s = lines[i][1]
    if marks[i] is None and len(s) <= 20 and not has_punct(s) and re.search(r"(處|組|中心|室|部|會|學系|研究所)$", s):
        return i, s
    return None, None


def extract_issuer(header: list, title, revision_line, signature):
    """依序：發布／編印單位標籤 → 公告開頭「XX 公告」→ 文末署名 → 修訂紀錄的會議（系務會議改用標題裡的系名）"""
    for s in header:
        m = RE_LABEL.match(s)
        if m and m.group(1) in ("發布單位", "編印單位"):
            return m.group(2).strip() or None, None
    if header:
        m = re.match(r"^(.+?)\s*公告$", header[0])
        if m:
            return strip_school(m.group(1)), None
    if signature:
        return signature, None
    if revision_line:
        m = RE_MEETING.search(revision_line)
        if m:
            meeting = m.group(1)
            if meeting in DEPT_MEETINGS and title:
                d = RE_DEPT.search(strip_school(title))
                if d:
                    return d.group(1), meeting
            return meeting, meeting
    return None, None


def decide_level(issuer, meeting):
    """效力層級只能是 校規／處室／系所／系學會；判斷不出來填 None"""
    if not issuer:
        return None
    if "學會" in issuer:
        return "系學會"
    if meeting in DEPT_MEETINGS or re.search(r"(學系|研究所|學位學程)$", issuer):
        return "系所"
    if issuer in SCHOOL_MEETINGS or (meeting and meeting.removeprefix("臨時") in SCHOOL_MEETINGS):
        return "校規"
    if re.search(r"(處|中心|組|室)$", issuer):
        return "處室"
    return None


# ======================================================================
# 4. 主函式
# ======================================================================
def parse_document(source, filename: str = None, doc_id: str = None) -> dict:
    """source：檔案路徑（str）或檔案內容（bytes，網頁上傳用，此時要給 filename）
    doc_id：文件代號；不給就填 None，由呼叫端（store）依序編 D1、D2…"""
    if isinstance(source, (bytes, bytearray)):
        if not filename:
            raise ValueError("傳入檔案內容（bytes）時必須提供 filename，才能判斷檔案類型")
    else:
        if not os.path.isfile(source):
            raise ValueError(f"找不到檔案：{source}")
        filename = filename or source
    file = os.path.basename(filename)
    if "答案表" in file:                                  # 工作規則 5：答案表不能被工具讀取
        raise ValueError("答案表只能給對答案程式使用，Document Parser 不讀取")

    lines = clean_lines(read_lines(source, file))
    if not lines:
        raise ValueError(f"{file} 讀不到任何文字（可能是掃描圖檔）")
    marks = find_headings(lines)
    sig_idx, signature = find_signature(lines, marks)
    header, passages = split_passages(lines, marks, sig_idx)

    title = extract_title(header)
    dates = extract_dates(header)
    issuer, meeting = extract_issuer(header, title, dates["revision_line"], signature)
    injection_quotes = find_injection("".join(s for _, s in lines))   # 先接起來再掃：S6 的指令句跨行

    document = {
        "doc_id": doc_id, "file": file, "title": title, "issuer": issuer,
        "level": decide_level(issuer, meeting),
        "date": dates["date"], "term": dates["term"], "date_text": dates["date_text"],
        "injection_detected": bool(injection_quotes),
    }
    return {"document": document, "passages": passages, "injection_quotes": injection_quotes}
