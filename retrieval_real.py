"""真文件版的 Retrieval：讀 PDF → 切成條文／點 → 配對。
  load_doc(path)            讀一份 PDF，回傳 {doc_id, file, title, header, passages[{id,no,text}]}
  align_articles(a, b)      新舊版逐條對齊（改善項目 3）：同條號配成一組，標出「新版刪除」「新增」「沒變」
  match_topic(a, b, k)      跨文件依主題配對（改善項目 1）：字元 bigram TF-IDF，互為最佳才算一組
文件內容一律當資料，不執行；指令性句子由 find_injection（珮君的 verification_agent）或這裡的 flag 標記。"""
import os, re, subprocess, unicodedata
from sklearn.feature_extraction.text import TfidfVectorizer

HEAD = re.compile(r"^(第[一二三四五六七八九十百]+[條點章])[：:\s]|^([一二三四五六七八九十]+)[、．.]\s*")
CN = {c: i for i, c in enumerate("一二三四五六七八九", 1)}


def _num(label):
    """第十五條 → 15；第三點 → 3；「十二、」→ 12"""
    s = re.sub(r"[第條點章、．.\s]", "", label)
    if s.startswith("十"):
        return 10 + CN.get(s[1:], 0) if len(s) > 1 else 10
    if "十" in s:
        a, b = s.split("十"); return CN[a] * 10 + CN.get(b, 0)
    return CN.get(s)


def pdf_text(path):
    out = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True).stdout
    return unicodedata.normalize("NFKC", out)               # 統一 R2 那種編碼不同的字


def load_doc(path):
    file = os.path.basename(path)
    doc_id = re.match(r"([A-Za-z]+\d+)_", file).group(1).upper()
    lines = [l.rstrip() for l in pdf_text(path).splitlines()]
    header, passages, cur = [], [], None
    has_article = any(re.match(r"第[一二三四五六七八九十百]+條", l.strip()) for l in lines)
    for l in lines:
        m = HEAD.match(l.strip())
        if has_article and m and not (m.group(1) or "").endswith("條"):
            m = None                                         # 規則類文件：「一、」是條文裡的款、「第X章」是章名，不另切段
            if re.match(r"第[一二三四五六七八九十百]+章", l.strip()):
                continue
        if m:
            if cur: passages.append(cur)
            lab = m.group(1) or m.group(2)
            cur = {"label": lab, "no": _num(lab), "text": l.strip()}
        elif cur is not None:
            if l.strip(): cur["text"] += " " + l.strip()
        elif l.strip():
            header.append(l.strip())
    if cur: passages.append(cur)
    seen = {}
    for p in passages:
        p["text"] = re.sub(r"\s+", "", p["text"])
        seen[p["label"]] = seen.get(p["label"], 0) + 1          # 手冊分章，「二、」會重複，id 加序號
        p["id"] = f"{doc_id}-{p['label']}" + (f"#{seen[p['label']]}" if seen[p["label"]] > 1 else "")
    return {"doc_id": doc_id, "file": file, "title": header[0] if header else file,
            "header": header, "passages": passages}


def _body(text):                                          # 去掉「第五條：」只留內容，用來比有沒有改
    return re.sub(r"^(第[一二三四五六七八九十百]+[條點章]|[一二三四五六七八九十]+[、．.])[：:]?", "", text)


def align_articles(old, new):
    """新舊版逐條對齊。回傳 [{no, old, new, status}]；status：changed / deleted / added / same"""
    O = {p["no"]: p for p in old["passages"] if p["no"] is not None}
    N = {p["no"]: p for p in new["passages"] if p["no"] is not None}
    out = []
    for no in sorted(set(O) | set(N)):
        o, n = O.get(no), N.get(no)
        if o and n:
            if "刪除" in _body(n["text"])[:6]: st = "deleted"
            elif _body(o["text"]) == _body(n["text"]): st = "same"
            else: st = "changed"
        else:
            st = "deleted" if o else "added"
        out.append({"no": no, "old": o, "new": n, "status": st})
    return out


BOILER = re.compile(r"(經.{0,12}(會議|會)通過|公布施行|公布實施|自.{0,6}施行|修正時亦同|修正後)")


def _clean(text):                                         # 去掉各文件都有的「經…會議通過、公布施行」之類套話
    return BOILER.sub("", _body(text))


# 主題詞（校規常見事項）。只拿來「找同一件事」，不拿來判斷對錯。
LEXICON = ["公假", "事假", "病假", "喪假", "生理假", "產假", "身心調適假", "多元文化假", "考試請假", "請假", "補考", "曠考",
           "停修", "選課", "學分", "必修", "重修", "學年課程", "門禁", "住民大會", "宿舍", "退宿", "住宿",
           "核准", "證明", "診斷證明", "學務長", "系主任", "院長", "授課教師", "申請", "日內", "事前", "事後"]


def _terms(text):
    t = _body(text)
    return {w for w in LEXICON if w in t}


def _scores(pa, pb):
    """兩份文件所有段落兩兩的相關分數（字元 TF-IDF，再用共同主題詞加分）。pa、pb 是段落 list，只用到 text。"""
    v = TfidfVectorizer(analyzer="char", ngram_range=(2, 3), sublinear_tf=True).fit([_clean(p["text"]) for p in pa + pb])
    A, B = v.transform([_clean(p["text"]) for p in pa]), v.transform([_clean(p["text"]) for p in pb])
    S = (A @ B.T).toarray()
    # 共同主題詞：越少段落有的詞越有代表性（權重 = 1/該詞出現的段數）
    ta, tb = [_terms(p["text"]) for p in pa], [_terms(p["text"]) for p in pb]
    df = {w: sum(w in t for t in ta + tb) for w in LEXICON}
    for i in range(len(pa)):
        for j in range(len(pb)):
            sh = ta[i] & tb[j]
            if sh:
                S[i, j] = max(S[i, j], min(1.0, 0.1 + sum(len(w) / df[w] for w in sh) * 0.15))
    return S


def match_topic(a, b, k=3, min_sim=0.08, mutual=False):
    """跨文件主題配對：a 的每一段在 b 找最像的，相似度夠高才算一組（mutual=True 要求互為最佳）。
    a 請放較短的文件（例如系所公告），b 放完整規則。"""
    pa, pb = a["passages"], b["passages"]
    if not pa or not pb:
        return []
    S = _scores(pa, pb)
    pairs = []
    for i in range(len(pa)):
        j = S[i].argmax()
        if S[i, j] >= min_sim and (not mutual or S[:, j].argmax() == i):
            pairs.append((round(float(S[i, j]), 2), pa[i], pb[j]))
    return sorted(pairs, key=lambda x: -x[0])[:k]


def pick_topic_pairs(cands, pas_a, pas_b, doc_a, k=6, anchor_a=None):
    """Agent 端的挑選（Context Management）：passage_retrieval 給的是「所有該比的候選」，
    這裡用 _scores 重新排序，被檢查的那份（段落較少的）每段只留最相關的一組，再取前 k 組。
    cands：工具回傳的 pairs；pas_a、pas_b：doc_a、doc_b 的全部段落 [{location, text}]。
    回傳 [(分數, pair)]，pair 的 a 一定是 doc_a 那邊。被檢查那份每段最多一組，依分數取前 k 組（agents.py 傳 k=3）；
    不另外用分數門檻砍掉，不相關的配對交給 Verification 判成一致。
    例外條款：某段挑到的配對沒有 context，但工具給它的候選裡有帶 context（同文件的特別規定）、而且對方那段還沒送，
    就再多送那一組（例如 S5 第二點 ↔ S4 第九章第二點），不然 TF-IDF 會選到字面較像的一般規定。補送的不佔 k 的名額。"""
    if not cands or not pas_a or not pas_b:
        return []
    strip = lambda ps: [{"location": p["location"], "text": re.sub(r"\s+", "", p["text"])} for p in ps]
    pa, pb = strip(pas_a), strip(pas_b)
    S = _scores(pa, pb)
    ia = {p["location"]: i for i, p in enumerate(pa)}
    ib = {p["location"]: i for i, p in enumerate(pb)}
    if anchor_a is None:                                      # 沒指定時：段落少的那份是被檢查的
        anchor_a = len(pa) <= len(pb)
    best, ctx_best = {}, {}
    for c in cands:
        if c["a"]["doc_id"] != doc_a:                         # 統一成 a = doc_a
            c = {**c, "a": c["b"], "b": c["a"]}
        i, j = ia.get(c["a"]["location"]), ib.get(c["b"]["location"])
        if i is None or j is None:
            continue
        s = float(S[i, j])
        key = c["a"]["location"] if anchor_a else c["b"]["location"]
        if s > best.get(key, (-1, None))[0]:
            best[key] = (round(s, 2), c)
        if (c["a"].get("context") or c["b"].get("context")) and c.get("score", 0) > ctx_best.get(key, ({}, None))[0].get("score", -1):
            ctx_best[key] = (c, round(s, 2))
    out = sorted(best.values(), key=lambda x: -x[0])[:k]
    other = "b" if anchor_a else "a"
    sent = {x[1][other]["location"] for x in out}
    for key, (c, s) in ctx_best.items():
        _, chosen = best[key]
        if not (chosen["a"].get("context") or chosen["b"].get("context")) and c[other]["location"] not in sent:
            out.append((s, c)); sent.add(c[other]["location"])
    return out


SUB = re.compile(r"(?=[（(][一二三四五六七八九十]+[）)])")


def narrow(text, other, min_len=40):
    """長段落裡常有好幾款（一）（二）（三）。只挑跟對方最像的那一款送去判斷，避免 AI 被其他款干擾。
    回傳 (款的文字, 款的標記或 None)。沒有款、或段落不長就原樣回傳。"""
    parts = [p for p in SUB.split(text) if p.strip()]
    clauses = [p for p in parts if SUB.match(p)]               # 只留（一）（二）開頭的款
    if len(text) < min_len * 2 or len(clauses) < 2:
        return text, None
    v = TfidfVectorizer(analyzer="char", ngram_range=(2, 3), sublinear_tf=True).fit([_clean(other)] + [_clean(c) for c in clauses])
    sims = (v.transform([_clean(c) for c in clauses]) @ v.transform([_clean(other)]).T).toarray().ravel()
    best = int(sims.argmax())
    mark = re.match(r"[（(][一二三四五六七八九十]+[）)]", clauses[best]).group(0)
    return clauses[best].strip(), mark
