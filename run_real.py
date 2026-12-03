"""用真文件＋真 Gemini 跑答案表的 10 組（在你自己的電腦上跑）。
※ 實驗用：直接 import 工具，沒有經過 MCP Server。完整流程（MCP＋4 個 Agent）請用 run_pipeline.py。
準備：
  1. pip install google-genai mcp scikit-learn      （pdftotext 要有：Windows 可裝 poppler，或改用 pdfplumber）
  2. 設環境變數 GEMINI_API_KEY（不要寫進檔案）
  3. 把這個資料夾的檔案複製到 repo 根目錄（跟 verification_agent.py、kg_tools/ 同一層）
用法：python run_real.py            # 10 組全跑，寫 results_system2/case_XX.json 並記一筆分數
      python run_real.py 2 8        # 只跑第 2、8 組
      python run_real.py --dry      # 不呼叫 Gemini，只看配對到哪些段落"""
import csv, glob, json, os, re, sys, time
from retrieval_real import align_articles, match_topic, narrow
from format1 import write_case

DOCS_DIR = os.environ.get("KG_DOCS", "docs")    # repo 的 docs/（放在 repo 根目錄時）；不然改成 docs_real
DELAY = 4            # 每次呼叫 Gemini 間隔秒數（免費額度有每分鐘上限）
MAX_FINDINGS = 3     # 每組最多送幾組段落給 AI
MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")   # 隊友 kg_core 用 gemini-3.1-flash-lite，可用環境變數覆蓋

def call_llm(prompt):
    try:
        from kg_core import call_llm as f          # 隊友寫好的就用隊友的
        return f(prompt)
    except Exception:
        pass
    from google import genai
    time.sleep(DELAY)
    r = genai.Client(api_key=os.environ["GEMINI_API_KEY"]).models.generate_content(model=MODEL, contents=prompt)
    return r.text


def parse(path, doc_id):
    """呼叫歐耘卉的 kg_tools.document_parser（放在 repo 根目錄時可直接 import），
    回傳 (documents 那一筆, 給 retrieval_real 用的文件)。"""
    from kg_tools.document_parser import parse_document
    from retrieval_real import _num
    r = parse_document(path, doc_id=doc_id)
    d = r["document"]
    ps = [{"label": p["location"], "no": _num(p["location"]), "text": re.sub(r"\s+", "", p["text"]),
           "id": f"{doc_id}-{p['location']}"} for p in r["passages"] if p.get("kind", "body") == "body"]   # 文件開頭不配對
    return d, {"doc_id": doc_id, "file": d["file"], "title": d["title"], "header": [], "passages": ps}


def candidates(a, b, newer=None):
    """回傳 [(pair, 說明)]：同標題＝新舊版，先逐條對齊（條號對不上就改主題配對）；否則主題配對。
    newer＝compare_docs 依內文日期／學期判斷的較新那份；判斷不出新舊就不逐條對齊（不看代號大小）。"""
    from verification_agent import base_title
    seg = lambda p, d: {"doc_id": d["doc_id"], "location": p["label"], "text": p["text"], "rule": None}
    if base_title(a["title"]) == base_title(b["title"]) and newer in (a["doc_id"], b["doc_id"]):
        old, new = (b, a) if newer == a["doc_id"] else (a, b)
        al = align_articles(old, new)
        if sum(r["status"] in ("changed", "deleted") for r in al) >= sum(r["status"] == "added" for r in al):
            out = []
            for r in al:
                if r["status"] in ("changed", "deleted"):
                    out.append(({"a": seg(r["old"], old), "b": seg(r["new"], new)}, f"逐條對齊：{r['status']}"))
            return out[:MAX_FINDINGS]
    short, long_ = (a, b) if len(a["passages"]) <= len(b["passages"]) else (b, a)
    out = []
    for s, x, y in match_topic(short, long_, k=MAX_FINDINGS):
        pa, pb = seg(x, short), seg(y, long_)
        pa["text"], ma = narrow(pa["text"], y["text"])        # 長段落只留最相關的一款
        pb["text"], mb = narrow(pb["text"], x["text"])
        pa["location"] += ma or ""; pb["location"] += mb or ""
        out.append(({"a": pa, "b": pb}, f"主題配對 {s:.2f}"))
    # 分數遠低於最高分的配對多半是湊數的，不送去判斷（避免 AI 硬找出差異）
    top = max((float(h.split()[-1]) for _, h in out), default=0)
    return [(p, h) for p, h in out if float(h.split()[-1]) >= max(0.15, top * 0.4)] or out[:1]


def main():
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    dry = "--dry" in sys.argv
    import verification_agent as va
    rows = list(csv.DictReader(open("gold.csv", encoding="utf-8")))
    ok = tot = 0
    for r in rows:
        q = int(r["q"])
        if args and str(q) not in args:
            continue
        found = [glob.glob(f"{DOCS_DIR}/**/{r[k]}_*.pdf", recursive=True)[0] for k in ("doc1", "doc2")]
        (da, A), (db, B) = (parse(p, r[k]) for p, k in zip(found, ("doc1", "doc2")))
        docs = {da["doc_id"]: da, db["doc_id"]: db}
        cands = candidates(A, B, va.compare_docs(da, db)["newer"])
        print(f"\n第 {q} 組 {r['doc1']} vs {r['doc2']}（答案 {r['expected']}）配到 {len(cands)} 組段落")
        findings, trace = [], [{"step": 1, "agent": "Retrieval Agent", "tool": "passage_retrieval",
                                "summary": f"配到 {len(cands)} 組段落"}]
        for pair, how in cands:
            print("  ", how, pair["a"]["doc_id"], pair["a"]["location"], "<->", pair["b"]["doc_id"], pair["b"]["location"])
            if dry:
                continue
            f = va.verify_pair(pair, docs, call_llm)
            findings.append(f)
            trace.append({"step": len(trace) + 1, "agent": "Verification Agent", "tool": "verify_pair",
                          "summary": f"{f['a']['location']} vs {f['b']['location']} → {f['result']}"})
            print("     →", f["result"], f.get("authoritative"), f["reason"][:50])
        if dry:
            continue
        v = va.final_verdict(findings)
        write_case({"case_id": q, "system": "system2", "status": "ok", "error": None, "documents": list(docs.values()),
                    "final_verdict": v, "findings": findings, "trace": trace})
        hit = v["result"] == r["expected"]
        ok += hit; tot += 1
        print(f"   整組：{v['result']} 以 {v['authoritative']} 為準 {'✔' if hit else '✘ 答案是 ' + r['expected']}")
    if tot:
        print(f"\n對 {ok}/{tot}")
        from score import append_score
        append_score("System2-real", ok, 0, tot, "run_real.py")


if __name__ == "__main__":
    main()
