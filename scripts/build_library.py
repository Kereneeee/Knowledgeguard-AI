"""
把 docs/真實規定、docs/模擬文件 的參考文件同步進資料庫（學生問答的 search_passages 搜這些文件）

用法：python scripts/build_library.py            # 只處理新的、改過的檔案（沒變的直接跳過）
      python scripts/build_library.py --rebuild  # 全部重新解析（段落沒變的話，rule 拆解結果會保留）
search_passages 每個 server 程式第一次搜尋時也會自動同步，平常不用手動跑；新增文件後想先確認解析結果再跑這支。
不用 AI，只讀那兩個資料夾裡的 PDF／DOCX。資料庫位置：環境變數 KG_DB_PATH，沒設就是 data/kg_store.sqlite。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kg_tools import library, store   # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def main(argv):
    conn = store.connect()
    if "--rebuild" in argv:                       # 清掉檔案資訊，同步時每份都會重新解析
        with conn:
            conn.execute("UPDATE documents SET file_mtime = NULL, file_hash = NULL WHERE origin = 'library'")
    info = library.sync(conn)
    print(f"文件庫資料夾：{'、'.join(os.path.relpath(d, ROOT) for d in library.library_dirs())}")
    print(f"檔案 {info['files']} 份：沒變 {info['unchanged']} 份，重新解析 {len(info['parsed'])} 份"
          + (f"（{'、'.join(info['parsed'])}）" if info["parsed"] else "") + f"，花 {info['seconds']} 秒")
    if info["removed"]:
        print(f"檔案已經不在、不再被搜尋：{'、'.join(info['removed'])}")
    for e in info["errors"]:
        print("⚠️", e)
    for doc_id in store.library_ids(conn):
        d = store.load(conn, doc_id)
        doc = d["document"]
        body = sum(1 for p in d["passages"] if p["kind"] == "body")
        print(f"  {doc_id:<4} {doc['level'] or '—':<3} {doc['date'] or doc['term'] or '沒有日期':<10} {body:>3} 段  {doc['title']}")


if __name__ == "__main__":
    main(sys.argv[1:])
