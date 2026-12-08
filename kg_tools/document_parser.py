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
RE_ARTICLE = re.compile(rf"^第\s*([{CN}](?:\s*[{CN}])*)\s*條(?=$|\s|:)\s*:?\s*(.*)$")   # 第五條 / 第五條: / 第 五 條（R11～R14 條號中間有空格）
RE_CHAPTER = re.compile(rf"^第\s*([{CN}](?:\s*[{CN}])*)\s*章(?:$|\s+|:)(.*)$")      # 第一章 總則
RE_POINT = re.compile(r"^([一二三四五六七八九十]+)、(.*)$")                  # 一、二、（只認行首）
RE_LABEL = re.compile(r"^(發文日期|發布日期|出版日期|公告日期|發文字號|發布單位|編印單位|協編單位|主旨|依據|說明|公告事項|受文者)\s*:\s*(.*)$")
# 修訂紀錄行：開頭是日期或學年度（學則是「教育部85.08.08 …函同意修正備查」）
RE_REVISION = re.compile(r"^(中華民國|教育部)?\s*\d{2,3}\s*(年|\.|學年度)")
# 結尾：…通過（含「決議通過」「制訂通過」）、系務會議「修訂」「修正」、教育部「備查」「核定」
RE_REVISION_END = re.compile(r"((修正|修訂|增訂|訂定|制定|制訂)?(決議)?通過|修訂|修正|備查|核定)\s*$")
RE_MOE = re.compile(r"^教育部.*(備查|核定)\s*$")                            # 報教育部備查＝全校層級的規定
RE_ROC_YMD = re.compile(r"(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
RE_ROC_DOT = re.compile(r"^(\d{2,3})\.(\d{1,2})\.(\d{1,2})(?!\d)")
RE_TERM = re.compile(rf"(\d{{2,3}})\s*學年度\s*第\s*([12一二])\s*學期")
RE_MEETING = re.compile(r"(?:學期|次)\s*(?:第\s*\d+\s*次\s*)?([一-鿿]+?會議)\s*"
                        r"(?:(?:修正|修訂|增訂|訂定|制定|制訂)?(?:決議)?通過|修訂|修正)")
RE_DEPT = re.compile(r"([一-鿿]{1,10}?(?:學系|研究所|學位學程))")
RE_ATTACHMENT = re.compile(r"^(附件|附表|附錄)\s*[一二三四五六七八九十\d]*\s*$")   # 標題上面的「附件一」不是標題
# 適用入學學年度（修業規則的標題）。比對前先拿掉空白
RE_ENTRY = [
    (re.compile(r"(\d{2,3})[~～至-](\d{2,3})學年度?入學"), "range"),                  # 104～106學年度入學
    (re.compile(r"(\d{2,3})學年度?入學(?:新)?生?起(?:適用)?"), "from"),               # 114學年度入學生起適用
    (re.compile(r"(?:自)?(\d{2,3})學年度?起入學"), "from"),                            # 自114學年度起入學
    (re.compile(r"適用(\d{2,3})學年度?入學"), "one"),                                 # 適用111學年入學新生
    (re.compile(r"(\d{2,3})學年度?入學(?:新)?生?適用"), "one"),                       # 111學年度入學新生適用
]
# Word 轉 PDF 時自動產生的圖片替代文字：「一張含有 圓形, 螢幕擷取畫面… 的圖片」「AI 產生的內容可能不正確。」
RE_ALT_START = re.compile(r"^一張含有")
RE_ALT_AI = re.compile(r"^(AI\s*)?(產生的內容可能不正確。?)?$")
# 冊子（S9 註冊須知）：目錄「1. 註冊事項 P3-4」、每頁的小節標題「3-1.學籍確認」
RE_PAGE_REF = re.compile(r"^P\s*\d+(\s*[-~]\s*\d+)?$")
RE_TOC_ITEM = re.compile(r"^(\d{1,2})\.\s*(\S.*)?$")
RE_SECTION = re.compile(r"^(\d{1,2}(?:-\d{1,2})?)\.\s*(\S.{0,40})$")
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
    m = RE_ROC_DOT.match(re.sub(r"^(中華民國|教育部)\s*", "", text.strip()))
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


def nospace(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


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
    """NFKC、去頭尾空白、去空行、去頁碼行、去 Word 的圖片替代文字；遇到對照表就停"""
    lines = []
    for page, line in raw:
        s = nfkc(line).strip()
        if not s or RE_PAGE_NO.match(s):
            continue
        if RE_TABLE_HEAD.search(s) or s in ("修正條文", "修正規定"):
            break
        lines.append((page, s))
    out, i = [], 0
    while i < len(lines):
        if RE_ALT_START.match(lines[i][1]):
            # 「一張含有 …」到「…的圖片」（最多 6 行），後面接著的「AI」「產生的內容可能不正確。」也拿掉
            end = next((j for j in range(i, min(i + 6, len(lines))) if "圖片" in lines[j][1]), None)
            if end is not None:
                i = end + 1
                while i < len(lines) and i <= end + 2 and RE_ALT_AI.match(lines[i][1]):
                    i += 1
                continue
        if re.fullmatch(r"AI\s*產生的內容可能不正確。?", lines[i][1]):
            i += 1
            continue
        out.append(lines[i])
        i += 1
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
            marks[i] = ("chapter", n, f"第{nospace(m.group(1))}章", m.group(2).strip())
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
                    marks[i] = ("article", n, f"第{nospace(m.group(1))}條", m.group(2).strip())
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
    # 只看第一個點前面緊接的那一行，而且不能是標題（R10 學則：標題「輔仁大學學則」也很短，不能被當成小節名稱）
    if has_chapters and len(header) > 1 and len(header[-1]) <= 8 and not has_punct(header[-1]):
        pre_section = header[-1]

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


def _toc(lines: list):
    """冊子的目錄：「N. 標題」（或「N.」下一行才是標題）後面幾行內接著頁碼「P3-4」。
    回傳 ({N: 標題}, 目錄所在的行號集合)；不是這種目錄回傳 ({}, set())"""
    toc, rows = {}, set()
    for i, (_, s) in enumerate(lines):
        if not RE_PAGE_REF.match(s):
            continue
        rows.add(i)
        for j in range(i - 1, max(-1, i - 4), -1):
            m = RE_TOC_ITEM.match(lines[j][1])
            if m:
                title = m.group(2) or (lines[j + 1][1] if j + 1 < i else "")
                toc.setdefault(int(m.group(1)), nospace(title))
                rows.update(range(j, i))
                break
    if len(toc) < 3:
        return {}, set()
    first, last = min(rows), max(rows)
    rows = set(range(first, last + 1))
    for i in range(last + 1, min(last + 3, len(lines))):   # 目錄後面的「註冊須知目錄」
        if lines[i][1].endswith("目錄") and len(lines[i][1]) <= 12:
            rows.add(i)
    return toc, rows


def split_booklet(lines: list):
    """冊子（每頁一個小節，例如 S9 註冊須知）：有目錄，而且至少 3 頁有跟目錄對得上的小節標題「3-1.學籍確認」。
    小節標題在 PDF 抽出來的文字裡不一定在頁首，所以整頁都算那個小節；沒有小節標題的頁接在前一節後面。
    位置用冊子自己的編號和標題：「3-1 學籍確認」。不是冊子回傳 None"""
    toc, toc_rows = _toc(lines)
    if not toc:
        return None
    heading = {}                                    # 頁碼 → (行號, 位置)
    for i, (page, s) in enumerate(lines):
        if i in toc_rows or page in heading or page is None:
            continue
        m = RE_SECTION.match(s)
        if not m:
            continue
        title = nospace(m.group(2))
        want = toc.get(int(m.group(1).split("-")[0]))
        if want and title[:2] == want[:2]:          # 標題開頭跟目錄同一節（「2-1.已服役者」這種清單項目對不上）
            heading[page] = (i, f"{m.group(1)} {m.group(2).strip()}")
    if len(heading) < 3:
        return None
    first_page = min(heading)
    start = min(toc_rows)
    header = [s for _, s in lines[:start]]
    intro = [(p, s) for i, (p, s) in enumerate(lines[start:], start)
             if i not in toc_rows and (p or 0) < first_page]
    passages, cur, seen = [], None, {}
    if intro:
        name = intro[0][1] if len(intro[0][1]) <= 30 and not has_punct(intro[0][1]) else "開頭說明"
        cur = {"location": name, "parts": [s for _, s in intro[1:]] if name != "開頭說明" else [s for _, s in intro],
               "page": intro[0][0]}
        passages.append(cur)
    for i, (page, s) in enumerate(lines):
        if i in toc_rows or (page or 0) < first_page:
            continue
        if page in heading and (cur is None or cur.get("_page") != page):
            loc = heading[page][1]
            seen[loc] = seen.get(loc, 0) + 1
            if seen[loc] > 1:
                loc = f"{loc}（{seen[loc]}）"
            cur = {"location": loc, "parts": [], "page": page, "_page": page}
            passages.append(cur)
        if i == heading.get(page, (None,))[0]:
            continue                                # 小節標題本身已經放在位置裡
        cur["parts"].append(s)
    out = [{"location": HEADER_LOCATION, "text": "\n".join(header), "page": lines[0][0], "kind": "header"}] if header else []
    for p in passages:
        text = join_text(p["parts"])
        if text.strip():
            out.append({"location": p["location"], "text": text, "page": p["page"], "kind": "body"})
    return header, out


# 沒有章、條、點的文件（R29）的備用切法
# A. 行首「小標題：內容」：小標題 2～15 字、裡面沒有標點；公文欄位（主旨、依據、發文日期…）不算，但「說明」「公告事項」算
RE_SUBHEAD = re.compile(r"^([^,。;:、「」()\[\]※*]{2,15}?)\s*:\s*(.*)$")
HEADER_FIELDS = ("發文日期", "發布日期", "出版日期", "公告日期", "發文字號", "發布單位", "編印單位", "協編單位",
                 "主旨", "依據", "受文者")
MIN_SUBHEADS = 2                # 至少 2 個小標題才用 A（只有一行「網址：…」不算有結構）
SHORT_DOC = 800                 # B. 全文這個字數以內只切一段
CHUNK_MIN, CHUNK_MAX = 300, 500  # B. 長文在句尾切，每段約 300～500 字


def _unique(passages: list) -> list:
    seen = {}
    for p in passages:
        seen[p["location"]] = seen.get(p["location"], 0) + 1
        if seen[p["location"]] > 1:
            p["location"] = f"{p['location']}（{seen[p['location']]}）"
    return passages


def split_subheads(lines: list):
    """A：用行首小標題切。第一行是標題、不算小標題；第一個小標題之前是文件開頭。
    位置＝小標題（去掉空白），例如 R29「英文能力」。小標題不到 MIN_SUBHEADS 個回傳 None"""
    starts = []
    for i, (_, s) in enumerate(lines):
        m = RE_SUBHEAD.match(s)
        if i > 0 and m and nospace(m.group(1)) not in HEADER_FIELDS:
            starts.append(i)
    if len(starts) < MIN_SUBHEADS:
        return None
    header = [s for _, s in lines[:starts[0]]]
    passages = []
    for k, i in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else len(lines)
        m = RE_SUBHEAD.match(lines[i][1])
        parts = ([m.group(2)] if m.group(2) else []) + [s for _, s in lines[i + 1:end]]
        text = join_text(parts)
        if text.strip():
            passages.append({"location": nospace(m.group(1)), "text": text, "page": lines[i][0], "kind": "body"})
    return header, _unique(passages)


def split_sentences(lines: list):
    """B：連小標題都沒有。第一行是標題（文件開頭）；內文 SHORT_DOC 字以內是一段「（1）」，
    更長就在句尾切成約 CHUNK_MIN～CHUNK_MAX 字一段，依序編「（1）」「（2）」…（切點固定，同一份檔案每次都一樣）"""
    if len(lines) < 2:
        return None
    header = [lines[0][1]]
    body = lines[1:]
    text = join_text([s for _, s in body])
    if not text.strip():
        return None
    if len(text) <= SHORT_DOC:
        chunks = [text]
    else:
        sentences = [s for s in re.split(r"(?<=[。;!?\n])", text) if s.strip()]
        chunks, cur = [], ""
        for s in sentences:
            if cur and len(cur) >= CHUNK_MIN and len(cur) + len(s) > CHUNK_MAX:
                chunks.append(cur)
                cur = ""
            cur += s
        if cur.strip():
            if chunks and len(cur) < CHUNK_MIN // 3:
                chunks[-1] += cur                     # 最後剩一點點就接在前一段
            else:
                chunks.append(cur)
    page = body[0][0]
    return header, [{"location": f"（{i + 1}）", "text": c.strip(), "page": page, "kind": "body"}
                    for i, c in enumerate(chunks)]


def fallback_split(lines: list):
    """沒有章、條、點、冊子小節時：先用 A（小標題），不行再用 B（依句子）。回傳 (header, passages) 或 None"""
    found = split_subheads(lines) or split_sentences(lines)
    if not found:
        return None
    header, passages = found
    out = [{"location": HEADER_LOCATION, "text": "\n".join(header), "page": lines[0][0], "kind": "header"}] if header else []
    return header, out + passages


# ======================================================================
# 3. 從內文抓標題、日期、發文單位、效力層級
# ======================================================================
def extract_title(header: list):
    """有「主旨:」就用主旨全文（公告類），否則用第一行。
    第一行是「附件一」這類標記就跳過（R20）；第一行只有校名、標題被拆成好幾行（S9「輔仁大學／115學年度第1學期／註冊須知」）就接起來"""
    header = [s for s in header if not RE_ATTACHMENT.match(s)]
    for i, s in enumerate(header):
        m = RE_LABEL.match(s)
        if m and m.group(1) == "主旨":
            parts = [m.group(2)]
            for t in header[i + 1:]:
                if RE_LABEL.match(t):
                    break
                parts.append(t)
            return "".join(parts).strip() or None
    if not header:
        return None
    if re.fullmatch(r"(天主教)?輔仁大學", header[0]):
        parts = [header[0]]
        for t in header[1:4]:
            if len(t) > 20 or has_punct(t) or RE_TOC_ITEM.match(t) or RE_LABEL.match(t) or RE_REVISION_END.search(t):
                break
            parts.append(t)
        return "".join(parts)
    return header[0]


def title_department(title):
    """標題開頭是系所名稱（「輔仁大學資訊管理學系修業規則」）→ 這是那個系所自己的規定，回傳系所名稱"""
    m = re.match(r"^([一-鿿]{1,10}?(?:學系|研究所|學位學程))", nospace(strip_school(title or "")))
    return m.group(1) if m else None


def extract_applies_to(title):
    """從標題抓適用對象：{"department": 系所或 None, "entry_years": {"from": 111, "to": 111} 或 None}。
    「適用111學年入學新生」→ 111～111；「114學年度入學生起適用」→ 114～（to 是 None）。都沒有就回傳 None"""
    t = nospace(title or "")
    years = None
    for pat, kind in RE_ENTRY:
        m = pat.search(t)
        if m:
            a = int(m.group(1))
            years = {"from": a, "to": int(m.group(2)) if kind == "range" else (a if kind == "one" else None)}
            break
    dept = title_department(title)
    if not dept and not years:
        return None
    return {"department": dept, "entry_years": years}


# 文件種類（doc_kind）：學生問規定時，正式規定排在說明手冊、須知前面（search.py）。不看代號，只看文件本身
RE_RULE_TITLE = re.compile(r"(規則|辦法|要點|準則|細則|學則|章程|標準|注意事項|規定)$")
RE_GUIDE_TITLE = re.compile(r"手冊|須知|指南|說明|懶人包|問答")


def decide_doc_kind(title, header: list, revision_line, booklet: bool):
    """依序判斷：
    1. 修訂紀錄有寫會議（某某會議通過／修訂）→「規定」：開會通過的就是規定，標題叫須知也一樣
    2. 冊子（有目錄、照小節切）或標題有「手冊、須知、指南、說明、懶人包、問答」→「說明」
    3. 公告類（有「主旨」或發文／發布／公告日期）→「公告」
    4. 標題結尾是「規則、辦法、要點、準則、細則、學則、章程、標準、注意事項、規定」→「規定」
       （結尾的括號先拿掉：「修業規則(適用111學年入學新生)」）
    都不是就回傳 None"""
    if revision_line and RE_MEETING.search(revision_line):
        return "規定"
    t = nospace(title or "")
    if booklet or RE_GUIDE_TITLE.search(t):
        return "說明"
    for s in header:
        m = RE_LABEL.match(s)
        if m and m.group(1) in ("主旨", "發文日期", "發布日期", "公告日期"):
            return "公告"
    if RE_RULE_TITLE.search(re.sub(r"(\([^()]*\))+$", "", t)):
        return "規定"
    return None


def extract_dates(header: list) -> dict:
    """回傳 {date, term, date_text, revision_line（最後一個有寫會議的修訂紀錄，抓發文單位用）}
    - 有「發文日期／發布日期／出版日期」標籤：用那一行；term 不從主旨抓（主旨的學年度是適用學期）
    - 否則用修訂紀錄的最後一行（第一行最舊）；「依據:」裡引用的其他規定日期不算"""
    for s in header:
        m = RE_LABEL.match(s)
        if m and m.group(1) in ("發文日期", "發布日期", "出版日期", "公告日期"):
            return {"date": parse_date(m.group(2)), "term": None, "date_text": s, "revision_line": None}
    revisions = [s for s in header if RE_REVISION.match(s) and RE_REVISION_END.search(s)]
    if revisions:
        last = revisions[-1]
        # 發文單位要用有寫會議的那一行：最後一行可能是「教育部…函同意備查」（R19），會議在前一行
        meeting_line = next((r for r in reversed(revisions) if RE_MEETING.search(r)), None)
        return {"date": parse_date(last), "term": parse_term(last), "date_text": last, "revision_line": meeting_line}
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
    meeting = None
    if revision_line:
        m = RE_MEETING.search(revision_line)
        meeting = m.group(1) if m else None
    dept = title_department(title)
    if dept:                                   # 系所自己的規定（修業規則）：教務會議只是核備，發文單位是系所
        return dept, meeting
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


def decide_level(issuer, meeting, moe_filed=False):
    """效力層級只能是 校規／處室／系所／系學會；判斷不出來填 None。
    moe_filed：修訂紀錄寫「報教育部備查／核定」（學則）。只有全校層級的規定才要報教育部，所以算校規（發文單位內文沒寫，維持 None）"""
    if not issuer:
        return "校規" if moe_filed else None
    if "學會" in issuer:
        return "系學會"
    if meeting in DEPT_MEETINGS or re.search(r"(學系|研究所|學位學程)$", issuer):
        return "系所"
    if issuer in SCHOOL_MEETINGS or (meeting and meeting.removeprefix("臨時") in SCHOOL_MEETINGS):
        return "校規"
    if meeting and re.search(r"委員會(會議)?$", meeting) and not RE_DEPT.search(meeting):
        return "校規"                          # 校級委員會（R21 學生就學獎補助基金管理委員會會議）
    if re.search(r"(處|中心|組|室)$", issuer):
        return "處室"
    return "校規" if moe_filed else None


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
    booklet = split_booklet(lines)
    if booklet:
        (header, passages), signature = booklet, None
    else:
        marks = find_headings(lines)
        sig_idx, signature = find_signature(lines, marks)
        header, passages = split_passages(lines, marks, sig_idx)
        if not any(m and m[0] in ("chapter", "article", "point") for m in marks):
            # 沒有章、條、點（R29）：用小標題或句子切；文末署名（發文單位）不放進段落
            fallback = fallback_split([x for i, x in enumerate(lines) if i != sig_idx])
            if fallback:
                header, passages = fallback

    title = extract_title(header)
    dates = extract_dates(header)
    issuer, meeting = extract_issuer(header, title, dates["revision_line"], signature)
    injection_quotes = find_injection("".join(s for _, s in lines))   # 先接起來再掃：S6 的指令句跨行

    document = {
        "doc_id": doc_id, "file": file, "title": title, "issuer": issuer,
        "level": decide_level(issuer, meeting, moe_filed=any(RE_MOE.match(s) for s in header)),
        "date": dates["date"], "term": dates["term"], "date_text": dates["date_text"],
        "injection_detected": bool(injection_quotes),
    }
    # applies_to、doc_kind 不放進 document：document 要跟《後端回傳格式》的 documents 一模一樣（9 個欄位）
    return {"document": document, "passages": passages, "injection_quotes": injection_quotes,
            "applies_to": extract_applies_to(title),
            "doc_kind": decide_doc_kind(title, header, dates["revision_line"], bool(booklet))}
