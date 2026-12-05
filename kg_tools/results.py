"""
KnowledgeGuard AI — 文件檢查結果的存檔（save_result／get_result／list_results，耘卉）

詩媗的 Agent 跑完一組文件後，把格式一（《後端回傳格式》）整份存進資料庫的 results 表（跟 kg_store.sqlite 同一個）。
- 保留歷史：同一組重跑會新增一筆，不覆蓋；get_result 預設回最新一筆。
- 存檔前檢查格式一的欄位，不合格就回錯誤；存的內容一字不改（JSON 原樣存、原樣讀回）。
- run_key：同一組的代號。有 case_id → "case:3"；網頁上傳（case_id 是 null）→ "docs:D1|D2"（documents 的代號，照順序）。
- final_changed：跟同一組上一筆的整組結果（status、final_verdict 的 result／authoritative／authority_basis）不同 → true；
  第一次存 → null。
"""
import datetime
import json

from kg_tools import store

LABELS = ("Consistent", "Contradiction", "Outdated", "Ambiguous", "Insufficient")
STATUSES = ("ok", "error")
BASES = ("版本新舊", "效力層級", None)
LEVELS = ("校規", "處室", "系所", "系學會", None)
SOURCES = ("run_pipeline", "web", None)

TOP_KEYS = ["case_id", "system", "status", "error", "documents", "final_verdict", "findings", "trace"]
DOC_KEYS = ["doc_id", "file", "title", "issuer", "level", "date", "term", "date_text", "injection_detected"]
VERDICT_KEYS = ["result", "authoritative", "authority_basis", "summary", "warnings"]
FINDING_KEYS = ["topic", "result", "authoritative", "authority_basis", "a", "b", "reason", "evidence_quotes",
                "suggestion", "checks", "warnings"]
SIDE_KEYS = ["doc_id", "location", "text", "rule"]
CHECK_KEYS = ["evidence_cited", "label_matches_reason", "injection_detected"]
TRACE_KEYS = ["step", "agent", "tool", "summary"]
# results 表的定義在 store.SCHEMA（store.connect() 會建好）


def _missing(obj, keys, where, problems):
    if not isinstance(obj, dict):
        problems.append(f"{where} 要是物件")
        return False
    lack = [k for k in keys if k not in obj]
    if lack:
        problems.append(f"{where} 少了 {'、'.join(lack)}")
    return not lack


def validate(result) -> list:
    """回傳格式一的問題清單；空的 list ＝ 合格。最外層一定要剛好是格式一的 8 個欄位；
    裡面各層的必要欄位都要有，多的欄位可以（例如 finding 的 a／b 有 context）"""
    p = []
    if not isinstance(result, dict):
        return ["result 要是格式一的物件（JSON object）"]
    extra = [k for k in result if k not in TOP_KEYS]
    if extra:
        p.append(f"最外層多了格式一沒有的欄位：{'、'.join(extra)}")
    if not _missing(result, TOP_KEYS, "最外層", p):
        return p
    if result["case_id"] is not None and (isinstance(result["case_id"], bool) or not isinstance(result["case_id"], int)):
        p.append("case_id 要是整數或 null（網頁上傳填 null）")
    if not isinstance(result["system"], str) or not result["system"]:
        p.append("system 要是字串，例如 \"system2\"")
    status = result["status"]
    if status not in STATUSES:
        p.append(f"status 只能是 ok 或 error，現在是 {status!r}")
    if status == "error" and not (isinstance(result["error"], str) and result["error"].strip()):
        p.append("status 是 error 時，error 要寫錯誤原因")
    if status == "ok" and result["error"] is not None:
        p.append("status 是 ok 時，error 要是 null")

    docs = result["documents"]
    if not isinstance(docs, list):
        p.append("documents 要是 list")
        docs = []
    for i, d in enumerate(docs):
        if _missing(d, DOC_KEYS, f"documents[{i}]", p):
            if not isinstance(d["doc_id"], str) or not d["doc_id"]:
                p.append(f"documents[{i}].doc_id 要是文件代號")
            if d["level"] not in LEVELS:
                p.append(f"documents[{i}].level 只能是 校規／處室／系所／系學會 或 null，現在是 {d['level']!r}")

    fv = result["final_verdict"]
    if fv is None:
        if status == "ok":
            p.append("status 是 ok 時要有 final_verdict")
    elif _missing(fv, VERDICT_KEYS, "final_verdict", p):
        if fv["result"] not in LABELS:
            p.append(f"final_verdict.result 只能是 {'／'.join(LABELS)}，現在是 {fv['result']!r}")
        if fv["authority_basis"] not in BASES:
            p.append(f"final_verdict.authority_basis 只能是 版本新舊／效力層級 或 null，現在是 {fv['authority_basis']!r}")
        if not isinstance(fv["warnings"], list):
            p.append("final_verdict.warnings 要是 list（沒有就填 []）")

    findings = result["findings"]
    if not isinstance(findings, list):
        p.append("findings 要是 list")
        findings = []
    for i, f in enumerate(findings):
        where = f"findings[{i}]"
        if not _missing(f, FINDING_KEYS, where, p):
            continue
        if f["result"] not in LABELS:
            p.append(f"{where}.result 只能是 {'／'.join(LABELS)}，現在是 {f['result']!r}")
        if f["authority_basis"] not in BASES:
            p.append(f"{where}.authority_basis 只能是 版本新舊／效力層級 或 null，現在是 {f['authority_basis']!r}")
        for side in ("a", "b"):
            _missing(f[side], SIDE_KEYS, f"{where}.{side}", p)
        _missing(f["checks"], CHECK_KEYS, f"{where}.checks", p)
        for k in ("evidence_quotes", "warnings"):
            if not isinstance(f[k], list):
                p.append(f"{where}.{k} 要是 list")

    trace = result["trace"]
    if not isinstance(trace, list):
        p.append("trace 要是 list")
        trace = []
    for i, t in enumerate(trace):
        _missing(t, TRACE_KEYS, f"trace[{i}]", p)
    try:
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as e:
        p.append(f"result 不能轉成 JSON：{e}")
    return p


def run_key(result: dict) -> str:
    if result.get("case_id") is not None:
        return f"case:{result['case_id']}"
    ids = [d["doc_id"] for d in result.get("documents") or []]
    if not ids:
        raise ValueError("case_id 是 null、documents 也是空的，分不出是哪一組文件，無法存檔")
    return "docs:" + "|".join(ids)


def _verdict(status, fv):
    fv = fv or {}
    return (status, fv.get("result"), fv.get("authoritative"), fv.get("authority_basis"))


def save(conn, result, source=None) -> dict:
    """存一筆。回傳 {"result_id", "run_key", "saved_at", "previous_id", "final_changed"}"""
    problems = validate(result)
    if problems:
        shown = problems[:10] + ([f"……另外還有 {len(problems) - 10} 個問題"] if len(problems) > 10 else [])
        raise ValueError("不是合格的格式一，沒有存檔：" + "；".join(shown))
    if source not in SOURCES:
        raise ValueError(f"source 只能是 run_pipeline、web 或 null，現在是 {source!r}")
    key = run_key(result)
    fv = result["final_verdict"] or {}
    saved_at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    with store._write_lock(conn):           # 先拿寫入鎖再查上一筆，兩個程式同時存同一組也不會拿到同一個 previous_id
        prev =conn.execute("SELECT result_id, status, final_result, authoritative, authority_basis FROM results "
                            "WHERE run_key = ? ORDER BY result_id DESC LIMIT 1", (key,)).fetchone()
        cur = conn.execute(
            "INSERT INTO results (run_key, case_id, doc_ids, system, status, final_result, authoritative, authority_basis, "
            "source, saved_at, data) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (key, result["case_id"], json.dumps([d["doc_id"] for d in result["documents"]], ensure_ascii=False),
             result["system"], result["status"], fv.get("result"), fv.get("authoritative"), fv.get("authority_basis"),
             source, saved_at, json.dumps(result, ensure_ascii=False)))
    changed = None if prev is None else tuple(prev[1:]) != _verdict(result["status"], result["final_verdict"])
    return {"result_id": cur.lastrowid, "run_key": key, "saved_at": saved_at,
            "previous_id": prev[0] if prev else None, "final_changed": changed}


def get(conn, result_id=None, case_id=None, doc_ids=None) -> dict:
    """三個參數給一個：result_id 取那一筆；case_id 或 doc_ids（["D1", "D2"]）取那一組最新的一筆"""
    given = [x is not None for x in (result_id, case_id, doc_ids)]
    if sum(given) != 1:
        raise ValueError("result_id、case_id、doc_ids 要剛好給一個")
    if result_id is not None:
        row = conn.execute("SELECT result_id, run_key, saved_at, source, data FROM results WHERE result_id = ?",
                           (result_id,)).fetchone()
        what = f"result_id {result_id}"
    else:
        key = f"case:{case_id}" if case_id is not None else "docs:" + "|".join(doc_ids)
        row = conn.execute("SELECT result_id, run_key, saved_at, source, data FROM results WHERE run_key = ? "
                           "ORDER BY result_id DESC LIMIT 1", (key,)).fetchone()
        what = key
    if row is None:
        raise ValueError(f"找不到 {what} 的結果")
    latest = conn.execute("SELECT MAX(result_id) FROM results WHERE run_key = ?", (row[1],)).fetchone()[0]
    return {"result_id": row[0], "run_key": row[1], "saved_at": row[2], "source": row[3],
            "is_latest": row[0] == latest, "result": json.loads(row[4])}


def list_all(conn, case_id=None, limit=20) -> dict:
    """最新的排前面。case_id 給了就只列那一組的歷史"""
    if not 1 <= limit <= 200:
        raise ValueError("limit 要在 1～200 之間")
    where, args = ("WHERE run_key = ?", [f"case:{case_id}"]) if case_id is not None else ("", [])
    rows = conn.execute(
        "SELECT r.result_id, r.run_key, r.case_id, r.doc_ids, r.status, r.final_result, r.authoritative, r.authority_basis, "
        "r.saved_at, r.source, r.result_id = (SELECT MAX(result_id) FROM results x WHERE x.run_key = r.run_key) "
        f"FROM results r {where} ORDER BY r.result_id DESC LIMIT ?", (*args, limit)).fetchall()
    keys = ("result_id", "run_key", "case_id", "doc_ids", "status", "final_result", "authoritative", "authority_basis",
            "saved_at", "source", "is_latest")
    out = []
    for r in rows:
        item = dict(zip(keys, r))
        item["doc_ids"] = json.loads(item["doc_ids"] or "[]")
        item["is_latest"] = bool(item["is_latest"])
        out.append(item)
    return {"results": out}
