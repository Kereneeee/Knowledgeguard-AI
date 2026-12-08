"""
KnowledgeGuard AI — 解析結果資料庫（SQLite，Python 內建，不用另外裝）

存 Document Parser 的結果，之後 Passage Retrieval、Version Date Compare 等工具用 doc_id 查。
資料庫位置：環境變數 KG_DB_PATH，沒設就用 data/kg_store.sqlite（已加進 .gitignore，不會被 commit）。
"""

import contextlib
import json
import os
import re
import sqlite3

DEFAULT_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "kg_store.sqlite")
DOC_FIELDS = ("doc_id", "file", "title", "issuer", "level", "date", "term", "date_text", "injection_detected")

# origin：文件從哪裡來。"library"＝docs/ 的參考文件（學生問答搜這些）、"upload"＝網頁上傳（D 號）、
#         "removed"＝曾經在文件庫、檔案已經不在了；NULL＝直接用 document_parser 解析的（例如 run_pipeline）
# source_path、file_mtime、file_size、file_hash：文件庫同步時用來判斷檔案有沒有變（library.py）
LIBRARY_COLUMNS = (("origin", "TEXT"), ("source_path", "TEXT"), ("file_mtime", "INTEGER"), ("file_size", "INTEGER"),
                   ("file_hash", "TEXT"), ("applies_to", "TEXT"), ("doc_kind", "TEXT"))
# applies_to：從標題抓的適用對象 {"department", "entry_years": {"from", "to"}}（修業規則），JSON；沒有就是 NULL
# doc_kind：文件種類「規定」「說明」「公告」（document_parser.decide_doc_kind）。判斷過但判斷不出來存 ""；
#          NULL＝還沒判斷過（這個欄位加上去之前存的），文件庫同步會重新解析（library.py）

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY, file TEXT, title TEXT, issuer TEXT, level TEXT,
    date TEXT, term TEXT, date_text TEXT, injection_detected INTEGER,
    injection_quotes TEXT, parsed_at TEXT DEFAULT CURRENT_TIMESTAMP,
    origin TEXT, source_path TEXT, file_mtime INTEGER, file_size INTEGER, file_hash TEXT, applies_to TEXT, doc_kind TEXT
);
CREATE TABLE IF NOT EXISTS passages (
    doc_id TEXT, seq INTEGER, location TEXT, text TEXT, page INTEGER, kind TEXT,
    PRIMARY KEY (doc_id, seq)
);
CREATE TABLE IF NOT EXISTS rules (
    doc_id TEXT, location TEXT, topics TEXT, rules TEXT, warnings TEXT, scope TEXT,
    extracted_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (doc_id, location)
);
CREATE TABLE IF NOT EXISTS results (
    result_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_key TEXT NOT NULL, case_id INTEGER, doc_ids TEXT, system TEXT, status TEXT,
    final_result TEXT, authoritative TEXT, authority_basis TEXT,
    source TEXT, saved_at TEXT, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS results_run_key ON results (run_key, result_id);
"""


def connect(db_path: str = None) -> sqlite3.Connection:
    path = db_path or os.getenv("KG_DB_PATH") or DEFAULT_DB
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)             # 別的程式正在寫時最多等 30 秒，不直接報錯
    conn.executescript(SCHEMA)
    if "scope" not in [c[1] for c in conn.execute("PRAGMA table_info(rules)")]:   # 舊的資料庫：補上 scope 欄位
        conn.execute("ALTER TABLE rules ADD COLUMN scope TEXT")
    if "kind" not in [c[1] for c in conn.execute("PRAGMA table_info(passages)")]:   # 舊的資料庫：補上 kind 欄位
        conn.execute("ALTER TABLE passages ADD COLUMN kind TEXT")
    have = [c[1] for c in conn.execute("PRAGMA table_info(documents)")]
    for col, typ in LIBRARY_COLUMNS:                       # 舊的資料庫：補上文件來源、檔案資訊欄位
        if col not in have:
            conn.execute(f"ALTER TABLE documents ADD COLUMN {col} {typ}")
    return conn


def next_doc_id(conn) -> str:
    """沒有代號的文件（網頁上傳）依序編 D1、D2…（《後端回傳格式》共同規則 6）"""
    nums = [int(m.group(1)) for (d,) in conn.execute("SELECT doc_id FROM documents")
            if (m := re.fullmatch(r"D(\d+)", d or ""))]
    return f"D{max(nums, default=0) + 1}"


@contextlib.contextmanager
def _write_lock(conn):
    """BEGIN IMMEDIATE：一開始就拿到寫入鎖，別的程式（另一個 MCP Server）要等這個交易結束才能寫"""
    level = conn.isolation_level
    conn.isolation_level = None                      # 自己控制 BEGIN／COMMIT
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    finally:
        conn.isolation_level = level


def _write(conn, parsed: dict) -> None:
    d = parsed["document"]
    old = conn.execute("SELECT location, text FROM passages WHERE doc_id = ? ORDER BY seq", (d["doc_id"],)).fetchall()
    new = [(p["location"], p["text"]) for p in parsed["passages"]]
    conn.execute("DELETE FROM passages WHERE doc_id = ?", (d["doc_id"],))
    if old != new:                                   # 段落有變，舊的拆解結果作廢；內容完全相同就保留，不用再花 AI 額度
        conn.execute("DELETE FROM rules WHERE doc_id = ?", (d["doc_id"],))
    # 只更新解析出來的欄位，origin 和檔案資訊（文件庫同步用的）保留；
    # 內容變了就清掉 file_mtime、file_hash，下次同步一定重新解析檔案（例如有人用同一個代號解析了別的檔案）
    conn.execute("INSERT INTO documents (doc_id, file, title, issuer, level, date, term, date_text, "
                 "injection_detected, injection_quotes, applies_to, doc_kind) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                 "ON CONFLICT(doc_id) DO UPDATE SET file=excluded.file, title=excluded.title, issuer=excluded.issuer, "
                 "level=excluded.level, date=excluded.date, term=excluded.term, date_text=excluded.date_text, "
                 "injection_detected=excluded.injection_detected, injection_quotes=excluded.injection_quotes, "
                 "applies_to=excluded.applies_to, doc_kind=excluded.doc_kind, "
                 "parsed_at=CURRENT_TIMESTAMP" + (", file_mtime=NULL, file_hash=NULL" if old and old != new else ""),
                 (*(d[k] for k in DOC_FIELDS[:-1]), int(d["injection_detected"]),
                  json.dumps(parsed.get("injection_quotes", []), ensure_ascii=False),
                  json.dumps(parsed["applies_to"], ensure_ascii=False) if parsed.get("applies_to") else None,
                  parsed.get("doc_kind") or ""))
    conn.executemany("INSERT INTO passages (doc_id, seq, location, text, page, kind) VALUES (?,?,?,?,?,?)",
                     [(d["doc_id"], i, p["location"], p["text"], p["page"], p.get("kind", "body"))
                      for i, p in enumerate(parsed["passages"])])


def save(conn, parsed: dict) -> None:
    """存一份 parse_document() 的結果；同一個 doc_id 重新解析會整份覆蓋。
    段落（位置＋原文）跟資料庫裡的完全相同時，保留原本的 Rule Extraction 結果"""
    with _write_lock(conn):
        _write(conn, parsed)


def save_new(conn, parsed: dict) -> str:
    """沒有代號的文件（網頁上傳）：取號（D1、D2…）和存檔在同一個交易裡完成，
    兩個程式同時上傳也不會拿到同一個號碼、互相覆蓋。會把號碼填進 parsed["document"]["doc_id"]，並回傳號碼"""
    with _write_lock(conn):
        doc_id = next_doc_id(conn)
        parsed["document"]["doc_id"] = doc_id
        _write(conn, parsed)
        conn.execute("UPDATE documents SET origin = 'upload' WHERE doc_id = ?", (doc_id,))
    return doc_id


def library_ids(conn) -> list:
    """文件庫（docs/ 的參考文件）裡的文件代號，照代號排序"""
    return sorted(d for (d,) in conn.execute("SELECT doc_id FROM documents WHERE origin = 'library'"))


def load(conn, doc_id: str):
    """用 doc_id 取回跟 parse_document() 一樣格式的結果；沒有就回傳 None"""
    row = conn.execute(f"SELECT {', '.join(DOC_FIELDS)}, injection_quotes, applies_to, doc_kind FROM documents WHERE doc_id = ?",
                       (doc_id,)).fetchone()
    if not row:
        return None
    document = dict(zip(DOC_FIELDS, row[:-3]))
    document["injection_detected"] = bool(document["injection_detected"])
    passages = [{"location": loc, "text": text, "page": page, "kind": kind or "body"} for loc, text, page, kind in
                conn.execute("SELECT location, text, page, kind FROM passages WHERE doc_id = ? ORDER BY seq", (doc_id,))]
    return {"document": document, "passages": passages, "injection_quotes": json.loads(row[-3] or "[]"),
            "applies_to": json.loads(row[-2]) if row[-2] else None, "doc_kind": row[-1] or None}


def save_rules(conn, rows: list) -> None:
    """存 Rule Extraction 的結果（每段一筆）"""
    with conn:
        conn.executemany("INSERT OR REPLACE INTO rules (doc_id, location, topics, rules, warnings, scope) VALUES (?,?,?,?,?,?)",
                         [(r["doc_id"], r["location"], json.dumps(r["topics"], ensure_ascii=False),
                           json.dumps(r["rules"], ensure_ascii=False), json.dumps(r["warnings"], ensure_ascii=False),
                           r.get("scope")) for r in rows])


def load_rules(conn, doc_id: str) -> dict:
    """{location: {"doc_id", "location", "topics", "scope", "rules", "warnings"}}；沒跑過 Rule Extraction 就是空的"""
    return {loc: {"doc_id": doc_id, "location": loc, "topics": json.loads(t), "scope": sc, "rules": json.loads(r),
                  "warnings": json.loads(w)}
            for loc, t, sc, r, w in conn.execute("SELECT location, topics, scope, rules, warnings FROM rules WHERE doc_id = ?",
                                                 (doc_id,))}


def known_rules(conn) -> dict:
    """{norm(段落原文): {"topics", "scope", "rules", "warnings"}}：拆過、而且沒有警告的段落。
    給 rule_extraction 沿用：原文相同的段落（新舊版沒改的條文）拆出一樣的結果，也不用再花 AI 額度。
    同一段原文出現在好幾份文件時，用最早拆的那一筆。"""
    from verification_agent import norm
    out = {}
    rows = conn.execute("SELECT p.text, r.topics, r.scope, r.rules, r.warnings FROM rules r "
                        "JOIN passages p ON p.doc_id = r.doc_id AND p.location = r.location ORDER BY r.rowid")
    for text, t, sc, r, w in rows:
        if json.loads(w):
            continue
        out.setdefault(norm(text), {"topics": json.loads(t), "scope": sc, "rules": json.loads(r), "warnings": []})
    return out
