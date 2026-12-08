"""
KnowledgeGuard AI — 文件庫同步（耘卉）

學生問答（search_passages）要搜「所有參考文件」，所以要先把 docs/ 底下的規定解析進資料庫。
sync() 只看這兩個資料夾裡的 PDF／DOCX（不往下找子資料夾）：
    docs/真實規定、docs/模擬文件
不會碰到 spaces/、xlsx（答案表、題庫）、grade_report.csv；檔名含「答案表」「題庫」的檔案也直接略過。
可以用環境變數 KG_LIBRARY_DIRS 換資料夾（多個用 os.pathsep 隔開，Windows 是「;」），測試用。

檔案沒變就跳過，不重新解析（每問一題可能都開一個新的 MCP Server，每次都會呼叫 sync）：
  1. 修改時間和大小都跟上次一樣 → 跳過（只讀檔案資訊，不讀內容）
  2. 修改時間變了 → 算 SHA-1；內容一樣只更新修改時間，不重新解析
  3. 內容變了、或是新檔案 → 用 document_parser 解析、存進資料庫（段落沒變的話 rule 結果會保留）
文件代號取檔名開頭（「R2_…」→ R2）。這兩個資料夾是我們自己管理的，跟網頁上傳不同（網頁上傳一律編 D 號）。
"""
import glob
import hashlib
import os
import re
import time

from kg_tools import store
from kg_tools.document_parser import parse_document

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIBRARY_DIRS = (os.path.join(ROOT, "docs", "真實規定"), os.path.join(ROOT, "docs", "模擬文件"))
EXTENSIONS = (".pdf", ".docx")
SKIP_NAME = re.compile(r"答案表|題庫|^~\$")                       # 答案表、題庫不能被工具讀取；~$ 是 Office 開著時的暫存檔
DOC_ID = re.compile(r"^([A-Za-z]+\d+)_")


def library_dirs() -> list:
    env = os.getenv("KG_LIBRARY_DIRS")
    return [d for d in env.split(os.pathsep) if d] if env else list(LIBRARY_DIRS)


def library_files(dirs=None) -> list:
    """文件庫裡要解析的檔案（完整路徑），照檔名排序"""
    out = []
    for d in dirs or library_dirs():
        for path in sorted(glob.glob(os.path.join(glob.escape(d), "*"))):
            name = os.path.basename(path)
            if os.path.isfile(path) and os.path.splitext(name)[1].lower() in EXTENSIONS and not SKIP_NAME.search(name):
                out.append(path)
    return out


def _sha1(path: str) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def sync(conn, dirs=None) -> dict:
    """把文件庫資料夾跟資料庫同步。回傳
    {"files": 檔案數, "unchanged": 沒變跳過的數量, "parsed": [重新解析的代號], "removed": [檔案已經不在的代號],
     "errors": [略過的原因], "seconds": 花的秒數}"""
    start = time.perf_counter()
    files = library_files(dirs)
    seen, parsed, errors, unchanged = {}, [], [], 0
    for path in files:
        name = os.path.basename(path)
        m = DOC_ID.match(name)
        if not m:
            errors.append(f"{name} 檔名開頭沒有文件代號（例如 R2_），略過")
            continue
        doc_id = m.group(1).upper()
        if doc_id in seen:
            errors.append(f"{name} 跟 {os.path.basename(seen[doc_id])} 的代號都是 {doc_id}，略過這份")
            continue
        seen[doc_id] = path
        st = os.stat(path)
        row = conn.execute("SELECT origin, source_path, file_mtime, file_size, file_hash, doc_kind FROM documents "
                           "WHERE doc_id = ?", (doc_id,)).fetchone()
        stale = bool(row) and row[5] is None                       # 還沒判斷過 doc_kind（舊資料庫）：要重新解析
        if row and not stale and row[0] == "library" and row[1] == path and row[2] == st.st_mtime_ns and row[3] == st.st_size:
            unchanged += 1                                          # 1. 檔案資訊都沒變：不讀內容
            continue
        digest = _sha1(path)
        if row and not stale and row[0] == "library" and row[4] == digest:   # 2. 只有修改時間變了，內容一樣
            with conn:
                conn.execute("UPDATE documents SET source_path = ?, file_mtime = ?, file_size = ? WHERE doc_id = ?",
                             (path, st.st_mtime_ns, st.st_size, doc_id))
            unchanged += 1
            continue
        try:                                                        # 3. 新檔案、內容變了或 doc_kind 還沒判斷過：重新解析
            result = parse_document(path, doc_id=doc_id)
        except ValueError as e:
            errors.append(f"{name} 無法解析：{e}")
            continue
        store.save(conn, result)
        with conn:
            conn.execute("UPDATE documents SET origin = 'library', source_path = ?, file_mtime = ?, file_size = ?, "
                         "file_hash = ? WHERE doc_id = ?", (path, st.st_mtime_ns, st.st_size, digest, doc_id))
        parsed.append(doc_id)
    removed = [d for (d,) in conn.execute("SELECT doc_id FROM documents WHERE origin = 'library'") if d not in seen]
    if removed:                                                     # 檔案已經不在文件庫：不再被搜尋，資料保留
        with conn:
            conn.executemany("UPDATE documents SET origin = 'removed' WHERE doc_id = ?", [(d,) for d in removed])
    return {"files": len(files), "unchanged": unchanged, "parsed": parsed, "removed": sorted(removed),
            "errors": errors, "seconds": round(time.perf_counter() - start, 3)}
