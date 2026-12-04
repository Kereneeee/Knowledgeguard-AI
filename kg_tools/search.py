"""
KnowledgeGuard AI — Search Passages（MCP 工具 6，耘卉）

學生問答用：一個問題 → 從文件庫（docs/ 的參考文件）找相關段落。不用 AI，同樣的資料和問題每次結果都一樣。

分數（0～1）：
  主題分：問題的主題（topics.py 的關鍵詞＋下面 QUERY_HINTS 的口語說法）有幾成被這段命中；
          越少段落有的主題權重越高（跟 passage_retrieval 的 topic_pairs 一樣）。
          段落的主題沿用 passage_retrieval.passage_topics：關鍵詞、AI 標的主題、標題的主題、例外條款連到的主題。
  文字分：問題和「標題＋段落」的字元 2～3 字組 TF-IDF 餘弦相似度，除以 TEXT_FULL 後最多算 1。
          TF-IDF 自己算（算法同 scikit-learn 預設：sublinear tf、平滑 idf、L2 正規化），
          不 import scikit-learn：它要載入 2 秒，每開一次 MCP Server 都會多 2 秒。
          長條文（好幾款）整段算會被稀釋，所以問題有主題時也算段落裡每一句、每一款，取最高的。
  總分 ＝ 0.6 × 主題分 ＋ 0.4 × 文字分；低於 MIN_SCORE 的不回。
  問題標不到任何主題時只看文字分，門檻提高到 NO_TOPIC_MIN_SCORE。

新舊版：標題相同（compare_docs 的 same_title）的文件是同一份規定的不同版本，用 version_date_compare 找最新的那份。
  舊版段落另外放在 outdated（格式二的 outdated_warnings 要用），不佔 top_k 的名額，結果再多也不會被擠掉；
  門檻是 results 最後一名的分數（它如果是最新版、本來就排得進 top_k 才列），最多 MAX_OUTDATED 段；
  標上新版同位置是改過、刪除還是找不到。跟新版文字完全一樣的舊版段落不回（沒有要提醒的），notes 記數量。
  入學年度不同的修業規則同時有效，標題再像也不算新舊版。

適用對象（audience）：
  系所、系學會的文件，發文單位當成適用系所。學生給了系所、跟文件不同 → 不刪，排到後面，audience 標「不能當作答案」；
  學生沒給系所 → 不篩選。
  入學年度（修業規則，例如 R25、R26）：文件的 document["entry_years"] 有值才算有限定（目前的文件都沒有，等文件進來再做抓取）。
  這類文件（格式二補充）：profile 不齊 → 不回，profile_check.needs 列出要問的欄位（Agent 回 need_info）；
  系所或入學年度不符 → 不回（不能拿別的版本回答）；符合 → 回，profile_check.profile_used 給 Agent 填 profile_used。
"""
import math
import re

from kg_tools.context_links import clause_topics, context_map
from kg_tools.document_parser import body_passages
from kg_tools.passage_retrieval import DELETED, passage_topics, title_topics, version_pairs
from kg_tools.topics import NON_PAIRING, keyword_topics
from kg_tools.version_compare import version_date_compare
from verification_agent import compare_docs, norm

TOP_K = 8
PER_DOC = 3
TOPIC_WEIGHT = 0.6
TEXT_FULL = 0.25           # 文字相似度到這個值就算滿分（問題很短，餘弦值本來就不高）
MIN_SCORE = 0.2
NO_TOPIC_MIN_SCORE = 0.5   # 問題沒有標到主題時只看文字，門檻要高一點（文字相似度至少 0.125），不然「餐廳幾點開」也會找到一堆段落
DEPT_LEVELS = ("系所", "系學會")
MAX_OUTDATED = 10          # outdated（舊版段落）最多回幾段；不佔 top_k 的名額

# 學生問問題的口語說法 → 主題（一般用語，不是照題庫寫的）。topics.py 是給規定原文用的，這裡另外補問題常見的說法
QUERY_HINTS = {
    "病假": [r"生病", r"發燒", r"感冒", r"看醫生", r"看病", r"就醫", r"住院", r"身體不舒服", r"受傷", r"開刀", r"診斷證明"],
    "事假": [r"有事", r"私事", r"家裡有事", r"家中有事"],
    "喪假": [r"過世", r"去世", r"往生", r"告別式", r"喪禮", r"奔喪"],
    "生理假": [r"經痛", r"月經", r"生理期"],
    "產假與育兒": [r"生小孩", r"坐月子", r"陪產", r"懷孕"],
    "公假": [r"代表.{0,4}(學校|系|國家)", r"出賽", r"研討會", r"公務", r"徵召", r"校隊"],
    "考試請假": [r"(期中考|期末考|考試|小考|段考).{0,10}(請假|不能|沒辦法|無法|缺考|去不了)",
                 r"(不能|沒辦法|無法|去不了).{0,6}(考試|應考|去考|參加考試)"],
    "曠考與補考": [r"缺考", r"沒去考", r"沒考到", r"補考"],
    "曠課": [r"翹課", r"蹺課", r"曠課"],
    "請假程序": [r"怎麼請假", r"請假.{0,6}(流程|程序|手續|申請|系統)", r"請假單", r"補請假", r"事後.{0,4}請假"],
    "選課程序": [r"加選", r"退選", r"加退選", r"選不到", r"選課", r"跨系", r"外系"],
    "修習學分數": [r"幾學分", r"多少學分", r"(最少|最多|至少|最低|最高|上限|下限).{0,6}學分", r"學分.{0,4}(上限|下限)", r"超修"],
    "停修": [r"停修", r"不想修", r"(中途|期中).{0,4}(不修|放棄)", r"退掉.{0,4}課"],
    "必修課程": [r"必修", r"軍訓", r"國防"],
    "學分費": [r"學分費", r"學雜費"],
    "成績": [r"成績", r"及格", r"被當"],
    "住宿申請": [r"申請宿舍", r"申請住宿", r"抽宿舍", r"住宿舍", r"床位", r"寒暑假.{0,4}住"],
    "住民大會": [r"住民大會", r"宿舍.{0,4}大會"],
    "宿舍生活與門禁": [r"門禁", r"幾點.{0,6}(回|關門|進)", r"晚歸", r"夜歸", r"外宿", r"刷卡"],
    "退宿": [r"退宿", r"搬出宿舍", r"不住宿舍"],
    "獎懲": [r"記過", r"警告", r"獎懲", r"懲處", r"被罰"],
}


SENTENCE = re.compile(r"[。;；]|\n|(?=[一二三四五六七八九十]+、)|(?=[(（][一二三四五六七八九十]+[)）])")


def pieces(text: str) -> list:
    """段落切成句子和款（「一、」「(一)」開頭的），太短的不算"""
    return [x for x in (norm(s) for s in SENTENCE.split(text or "")) if len(x) >= 6]


class Tfidf:
    """字元 2～3 字組的 TF-IDF。idf ＝ ln((1＋文件數)／(1＋出現的文件數))＋1；tf ＝ 1＋ln(次數)；向量做 L2 正規化"""
    def __init__(self, texts: list):
        grams = [self._count(t) for t in texts]
        n, df = len(texts), {}
        for g in grams:
            for k in g:
                df[k] = df.get(k, 0) + 1
        self.idf = {k: math.log((1 + n) / (1 + c)) + 1 for k, c in df.items()}
        self.vectors = [self._weigh(g) for g in grams]

    @staticmethod
    def _count(text: str) -> dict:
        t, out = (text or "").lower(), {}
        for size in (2, 3):
            for i in range(len(t) - size + 1):
                out[t[i:i + size]] = out.get(t[i:i + size], 0) + 1
        return out

    def _weigh(self, counts: dict) -> dict:
        v = {k: (1 + math.log(c)) * self.idf[k] for k, c in counts.items() if k in self.idf}   # 沒看過的字組不算
        size = math.sqrt(sum(x * x for x in v.values()))
        return {k: x / size for k, x in v.items()} if size else {}

    def vector(self, text: str) -> dict:
        return self._weigh(self._count(text))

    @staticmethod
    def cosine(a: dict, b: dict) -> float:
        if len(a) > len(b):
            a, b = b, a
        return sum(x * b.get(k, 0.0) for k, x in a.items())


def query_topics(question: str) -> list:
    """問題的主題：規定原文的關鍵詞＋問題的口語說法；附則、聯絡資訊不算"""
    t = re.sub(r"\s+", "", norm(question))
    topics = [x for x in keyword_topics(question) if x not in NON_PAIRING]
    for topic, pats in QUERY_HINTS.items():
        if topic not in topics and any(re.search(p, t) for p in pats):
            topics.append(topic)
    return topics


def dept_key(name) -> str:
    """「資訊管理學系」「經濟學系系學會體育部」「心理學系碩士班」→「資訊管理」「經濟」「心理」，比對系所用。
    簡稱（「資管系」）對不到全名，前端的系所選單要用全名"""
    t = re.sub(r"\s+", "", norm(name or ""))
    t = re.sub(r"^(天主教)?輔仁大學", "", t)
    m = re.match(r"(.{2,}?)(學系|系|研究所|學位學程)", t)
    return m.group(1) if m else t


def same_dept(a, b) -> bool:
    ka, kb = dept_key(a), dept_key(b)
    return bool(ka and kb) and (ka == kb or (len(ka) >= 2 and len(kb) >= 2 and (ka in kb or kb in ka)))


def _audience(doc: dict, profile: dict) -> dict:
    dept = doc.get("issuer") if doc.get("level") in DEPT_LEVELS else None
    years = doc.get("entry_years") or None
    want_dept, want_year = profile.get("department"), profile.get("entry_year")
    match, note = None, None
    if dept and want_dept:
        match = same_dept(dept, want_dept)
        if not match:
            note = f"適用{dept}，跟學生的系所（{want_dept}）不同，不能當作這位學生的答案"
    if years and want_year:
        ok = str(want_year) in [str(y) for y in years]
        match = ok if match is None else (match and ok)
        if not ok:
            note = f"適用 {'、'.join(map(str, years))} 學年度入學，跟學生的入學年度（{want_year}）不同"
    return {"department": dept, "entry_years": years, "matches_profile": match, "note": note}


def version_groups(docs: list) -> list:
    """標題相同的文件分成一組（同一份規定的不同版本）。回傳
    [{"title", "docs": [代號], "latest": 最新的代號或 None, "notes": [說明]}]，只列 2 份以上的組"""
    groups = []
    for d in docs:
        g = next((g for g in groups if compare_docs(g["members"][0], d)["same_title"]
                  and _cohort_key(g["members"][0]) == _cohort_key(d)), None)
        if g:
            g["members"].append(d)
        else:
            groups.append({"members": [d]})
    out = []
    for g in groups:
        ms = g["members"]
        if len(ms) < 2:
            continue
        latest, notes = None, []
        for cand in ms:                                             # 比其他每一份都新，才是最新的
            cmps = [version_date_compare(cand, o) for o in ms if o is not cand]
            if all(c["newer"] == cand["doc_id"] for c in cmps):
                latest = cand["doc_id"]
                notes = [n for c in cmps for n in c["notes"] if "較新" in n or "無法判斷" in n]
                break
        if latest is None:
            notes = ["這幾份標題相同，但無法判斷哪份最新（日期或學期不足），新舊需人工確認"]
        out.append({"title": ms[0]["title"], "docs": [m["doc_id"] for m in ms], "latest": latest, "notes": notes})
    return out


def _cohort_key(doc: dict):
    """修業規則每一個入學年度各有一份、同時有效：入學年度不同的兩份，標題再像也不是新舊版"""
    years = doc.get("entry_years")
    return tuple(sorted(map(str, years))) if years else None


def _old_version_status(old: dict, new: dict) -> dict:
    """舊版每一段在新版的狀態：{位置: (status, 新版位置, 新版原文)}；status 是 same／changed／deleted／not_found"""
    o, w = old["document"]["doc_id"], new["document"]["doc_id"]
    pas_o, pas_w = body_passages(old["passages"]), body_passages(new["passages"])
    pairs, unmatched, _ = version_pairs(o, pas_o, w, pas_w)
    status = {p["location"]: ("same", None, None) for p in pas_o}
    for p in pairs:
        kind = "deleted" if p["match"] == "版本刪除" else "changed"
        status[p["a"]["location"]] = (kind, p["b"]["location"], p["b"]["text"])
    for u in unmatched:
        if u["doc_id"] == o and status[u["location"]][0] == "same":
            status[u["location"]] = ("not_found", None, None)
    return status


def search(question: str, docs: list, ai_topics: dict = None, profile: dict = None,
           top_k: int = TOP_K, per_doc: int = PER_DOC) -> dict:
    """docs：文件庫裡每份文件 parse_document() 格式的結果；ai_topics：{doc_id: {位置: [AI 標的主題]}}"""
    if not (question or "").strip():
        raise ValueError("question 不能是空的")
    if not 1 <= top_k <= 30 or per_doc < 1:
        raise ValueError("top_k 要在 1～30 之間，per_doc 至少要 1")
    per_doc = min(per_doc, top_k)
    profile = {k: v for k, v in (profile or {}).items() if v}
    ai_topics = ai_topics or {}
    docs = sorted(docs, key=lambda d: d["document"]["doc_id"])        # 結果不受文件順序影響
    q_topics = query_topics(question)
    notes = []

    # ---- 所有可以搜的段落 ----
    rows = []                                    # (parsed, passage, topics)
    for parsed in docs:
        doc_id = parsed["document"]["doc_id"]
        ai = ai_topics.get(doc_id, {})
        inherited = title_topics(parsed)
        body = {**parsed, "passages": body_passages(parsed["passages"])}
        linked = clause_topics(body, lambda p: [t for t in passage_topics(p, ai.get(p["location"])) if t not in NON_PAIRING])
        for p in body["passages"]:
            if DELETED.match(norm(p["text"])):
                continue
            ts = passage_topics(p, ai.get(p["location"]), inherited, linked.get(p["location"]))
            if ts and all(t in NON_PAIRING for t in ts):
                continue                                            # 只有附則、聯絡資訊的段落
            rows.append((parsed, p, [t for t in ts if t not in NON_PAIRING]))
    notes.append(f"從 {len(docs)} 份文件、{len(rows)} 段裡找" +
                 (f"；問題標到主題「{'、'.join(q_topics)}」" if q_topics else "；問題沒有標到主題，只看文字相似度"))
    if not rows:
        return {"question": question, "query_topics": q_topics, "results": [], "outdated": [], "versions": [],
                "profile_check": {"depends_on_profile": False, "needs": [], "available": [], "matched": [], "profile_used": None},
                "notes": notes + ["文件庫是空的"]}

    # ---- 分數 ----
    df = {}
    for _, _, ts in rows:
        for t in ts:
            df[t] = df.get(t, 0) + 1
    weight = {t: math.log(1 + len(rows) / df.get(t, 0.5)) for t in q_topics}
    tfidf = Tfidf([norm((parsed["document"].get("title") or "") + p["text"]) for parsed, p, _ in rows])
    qv = tfidf.vector(norm(question))
    text_sim = [Tfidf.cosine(qv, v) for v in tfidf.vectors]
    # 每一句、每一款屬於第幾段。只在問題有主題時用：沒有主題時短句的巧合字詞（「餐廳」「畢業」）分不出相關不相關
    owner, texts = [], []
    for i, (_, p, _) in enumerate(rows if q_topics else []):
        for piece in pieces(p["text"]):
            owner.append(i)
            texts.append(piece)
    if texts:
        for i, sim in zip(owner, (Tfidf.cosine(qv, tfidf.vector(t)) for t in texts)):
            text_sim[i] = max(text_sim[i], sim)
    scored, threshold = [], MIN_SCORE if q_topics else NO_TOPIC_MIN_SCORE
    for (parsed, p, ts), sim in zip(rows, text_sim):
        sim = float(sim)
        hit = [t for t in q_topics if t in ts]
        text_score = min(1.0, sim / TEXT_FULL)
        if q_topics:
            topic_score = sum(weight[t] for t in hit) / sum(weight.values())
            score = TOPIC_WEIGHT * topic_score + (1 - TOPIC_WEIGHT) * text_score
        else:
            score = text_score
        if score >= threshold:
            scored.append((round(score, 3), round(sim, 3), hit, parsed, p))

    # ---- 新舊版 ----
    groups = version_groups([d["document"] for d in docs])
    by_id = {d["document"]["doc_id"]: d for d in docs}
    version_of, status_cache = {}, {}
    for g in groups:
        for d in g["docs"]:
            version_of[d] = g
    def version(doc_id, location):
        g = version_of.get(doc_id)
        if not g:
            return {"is_latest": True, "same_title_docs": [doc_id], "latest_doc": doc_id,
                    "latest_location": None, "latest_status": None, "latest_text": None}
        latest = g["latest"]
        v = {"is_latest": None if latest is None else doc_id == latest, "same_title_docs": g["docs"], "latest_doc": latest,
             "latest_location": None, "latest_status": None, "latest_text": None}
        if latest and doc_id != latest:
            if doc_id not in status_cache:
                status_cache[doc_id] = _old_version_status(by_id[doc_id], by_id[latest])
            st, loc, text = status_cache[doc_id].get(location, ("not_found", None, None))
            v.update(latest_status=st, latest_location=loc, latest_text=text)
        return v

    # ---- 組結果 ----
    # results：可以拿來回答的段落（最新版、或判斷不出新舊的）；outdated：舊版段落，只拿來提醒，不佔 top_k
    # 修業規則這類依入學年度不同的文件（cohort）：profile 不齊不回、不符合的不回，整理在 profile_check
    results, outdated, same_as_latest, needs = [], [], 0, set()
    cohort_docs, matched, unmatched_cohort = {}, [], []
    for score, sim, hit, parsed, p in scored:
        d = parsed["document"]
        v = version(d["doc_id"], p["location"])
        if v["latest_status"] == "same":
            same_as_latest += 1
            continue
        aud = _audience(d, profile)
        if aud["entry_years"]:
            cohort_docs.setdefault(d["doc_id"], {"doc_id": d["doc_id"], "title": d.get("title"),
                                                 "department": aud["department"], "entry_years": aud["entry_years"]})
            missing = [k for k, need in (("department", bool(aud["department"])), ("entry_year", True))
                       if need and not profile.get(k)]
            if missing:
                needs.update(missing)
                continue
            if aud["matches_profile"] is False:
                unmatched_cohort.append(f"{d['doc_id']} {p['location']}")
                continue
            if d["doc_id"] not in matched:
                matched.append(d["doc_id"])
        item = {"doc_id": d["doc_id"], "location": p["location"], "text": p["text"],
                "title": d.get("title"), "issuer": d.get("issuer"), "level": d.get("level"),
                "date": d.get("date"), "term": d.get("term"), "injection_detected": bool(d.get("injection_detected")),
                "score": score, "match": {"topics": hit, "text_score": sim},
                "version": v, "audience": aud, "context": None, "_parsed": parsed}
        (outdated if v["is_latest"] is False else results).append(item)
    # 排序：適用學生的 → 分數高；同分照代號、位置排（結果才會每次一樣）
    order = lambda r: (r["audience"]["matches_profile"] is False, -r["score"], r["doc_id"], r["location"])
    results.sort(key=order)
    outdated.sort(key=order)
    out, per = [], {}
    for r in results:
        if per.get(r["doc_id"], 0) >= per_doc:
            continue
        per[r["doc_id"]] = per.get(r["doc_id"], 0) + 1
        out.append(r)
        if len(out) >= top_k:
            break
    # 舊版段落的門檻：分數要達到 results 最後一名（如果它是最新版，本來就排得進 top_k），才算跟問題夠相關
    bar = min(r["score"] for r in out) if len(out) >= top_k else 0.0
    relevant_old = [r for r in outdated if r["score"] >= bar]
    old = relevant_old[:MAX_OUTDATED]
    ctx_cache = {}
    for r in out + old:
        parsed = r.pop("_parsed")
        if r["doc_id"] not in ctx_cache:
            ctx_cache[r["doc_id"]] = context_map({**parsed, "passages": body_passages(parsed["passages"])})
        r["context"] = ctx_cache[r["doc_id"]].get(r["location"], [])

    depends = bool(cohort_docs)
    want = [k for k in ("department", "entry_year") if k in needs]
    profile_check = {
        "depends_on_profile": depends,
        "needs": want,
        "available": sorted(cohort_docs.values(), key=lambda x: x["doc_id"]),
        "matched": sorted(matched),
        "profile_used": ({"department": profile.get("department"), "entry_year": profile.get("entry_year")}
                         if depends and not want else None),
    }

    hit_docs = {r["doc_id"] for r in out + old}
    versions = [g for g in groups if hit_docs & set(g["docs"])]
    if not out:
        notes.append("沒有找到相關段落（分數都低於門檻），文件庫裡可能沒有這方面的規定")
    if same_as_latest:
        notes.append(f"舊版跟最新版文字完全相同的段落 {same_as_latest} 段，只列最新版")
    for r in old:
        v = r["version"]
        what = {"changed": f"新版 {v['latest_doc']} {v['latest_location']} 已修改",
                "deleted": f"新版 {v['latest_doc']} {v['latest_location']} 已刪除",
                "not_found": f"新版 {v['latest_doc']} 找不到對應條文"}[v["latest_status"]]
        notes.append(f"{r['doc_id']} {r['location']} 是舊版：{what}（列在 outdated）")
    if len(relevant_old) > MAX_OUTDATED:
        notes.append(f"另有 {len(relevant_old) - MAX_OUTDATED} 段相關的舊版段落分數較低，沒有列出")
    mismatch = [f"{r['doc_id']} {r['location']}" for r in out if r["audience"]["matches_profile"] is False]
    if mismatch:
        notes.append(f"{'、'.join(mismatch)} 的適用對象跟學生不同，排在後面，不能當作這位學生的答案")
    if want:
        notes.append(f"相關的規定依系所、入學年度有不同版本（{'、'.join(c['doc_id'] for c in profile_check['available'])}），"
                     f"要先問學生：{'、'.join({'department': '系所', 'entry_year': '入學學年度'}[k] for k in want)}")
    elif depends and not matched:
        notes.append(f"文件庫沒有適用 {profile.get('department') or ''}・{profile.get('entry_year')} 學年度入學的版本"
                     f"（只有 {'、'.join(c['doc_id'] for c in profile_check['available'])}），不能拿別的版本回答")
    if unmatched_cohort:
        notes.append(f"{'、'.join(unmatched_cohort)} 適用其他系所或入學年度，沒有列出（不能拿別的版本回答）")
    return {"question": question, "query_topics": q_topics, "results": out, "outdated": old, "versions": versions,
            "profile_check": profile_check, "notes": notes}
