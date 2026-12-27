"""
KnowledgeGuard AI — Search Passages（MCP 工具 6，耘卉）

學生問答用：一個問題 → 從文件庫（docs/ 的參考文件）找相關段落。不用 AI，同樣的資料和問題每次結果都一樣。

分數（0～1）：
  主題分：問題的主題（topics.py 的關鍵詞＋下面 QUERY_HINTS 的口語說法）有幾成被這段命中；
          越少段落有的主題權重越高（跟 passage_retrieval 的 topic_pairs 一樣）。
          段落的主題沿用 passage_retrieval.passage_topics：關鍵詞、AI 標的主題、標題的主題、例外條款連到的主題。
  文字分：問題和「標題＋段落」的字元 2～3 字組 TF-IDF 餘弦相似度，除以 TEXT_FULL 後最多算 1。
  長段落（超過 LONG 字，例如冊子的一整頁）：一長段什麼關鍵詞都有，所以主題只看跟問題最像的 BEST_PIECES 句；
          總分再乘上長度係數 √(LONG／字數)；回傳的 text 只給最像那句前後的摘錄（excerpt=true），不把整段塞給 AI。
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
  入學年度（修業規則，例如 R25、R26、R30）：document_parser 從標題抓的 applies_to.entry_years（{"from", "to"}，
  to 是 null ＝「N 學年度入學生起適用」）有值才算有限定。
  這類文件（格式二補充）：profile 不齊 → 不回，profile_check.needs 列出要問的欄位（Agent 回 need_info）；
  系所或入學年度不符 → 不回（不能拿別的版本回答）；符合 → 回，profile_check.profile_used 給 Agent 填 profile_used。

提問者身分（profile 的 role：student／teacher／staff）：
  沒給、或 student：跟加身分之前完全一樣（學生身分的結果不變）。
  每一段先看「誰要做這件事」（actors）：主詞是教師／任課教師／授課教師、職員／行政人員／承辦人，
  後面接動作（應、得、須、提出、核准、登錄…）。「向／請／洽／聘／送 授課教師」的教師是受詞，不算。不看文件代號。
  teacher：教師要做事的段落排在前面，其他段落不刪、排後面；不用自己的系所、入學年度
          （修業規則題照樣反問，問的是「要查哪一系、哪一年入學學生的」，由 Agent 改反問的文字）。
  staff：只回職員要做事的段落；一段都沒有 → results 是空的（沒寫就不猜，不拿學生或教師的規定回答）。
  不是學生時 profile_check 多一個 role，results 每段多一個 role_match（這段是不是這個身分要做的事）。
"""
import math
import re

from kg_tools.context_links import clause_topics, context_map
from kg_tools.document_parser import body_passages
from kg_tools.passage_retrieval import DELETED, passage_topics, title_topics, version_pairs
from kg_tools.topics import NON_PAIRING, TOPIC_KEYWORDS, keyword_topics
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
LONG = 800                 # 超過這個字數算長段落
BEST_PIECES = 3            # 長段落的主題只看跟問題最像的幾句
EXCERPT = 300              # 長段落回傳的摘錄：最像那句前後各約幾個字
# 修業規則（依系所、入學年度各有一份）的條文要夠相關，這題才算「要先知道系所、入學年度」：
# 最相關的那條要排進前 COHORT_TOP_RANK 名，而且文字相似度至少是前 TOP_K 名裡其他段落最高值的 COHORT_TEXT_RATIO 倍。
# 門檻是用自編的 12 題調出來的（5 題不該反問、7 題該反問），之後要用學生問答題庫驗證
COHORT_TOP_RANK = 3
COHORT_TEXT_RATIO = 0.6
# 上面的排名規則只用在「類別以外」的問題。下面這些類別本來就是各系、各入學年度自己訂的
# （學則第四十條「各學系規定科目與學分」、第四十五條「各學系得提高畢業學分數」、R29「英文標準由各系自訂」），
# 問題屬於這些類別、文件庫又有修業規則寫到 → 一定反問，不看排名：
COHORT_TOPICS = ("英文能力檢定", "必修課程")
# 研究所的段落：段落開頭（前 GRADUATE_HEAD 字）寫「碩士班」「碩士在職專班」「博士班」「研究生」「研究所」，例如 R26 第六條、第八條。
# 問題沒提到研究所（RE_GRADUATE_Q）時排在其他段落後面：學生沒說是研究生，多半在問學士班。
# 只看開頭：「學士班學生每學期至少…；碩、博士班學生由各系另定」（R5 第十一條）這種主要講學士班的不算
GRADUATE_HEAD = 30
RE_GRADUATE_PASSAGE = re.compile(r"碩士|博士|研究生|研究所|碩、博士")
RE_GRADUATE_Q = re.compile(r"碩士|博士|碩班|博班|研究所|研究生|在職專班|論文|口試|指導教授")
GRADUATION = "畢業條件"          # 問題問畢業學分、畢業門檻、能不能畢業（資訊能力、英文門檻都算）
RE_GRADUATION = re.compile(r"畢業.{0,8}學分|學分.{0,8}畢業|畢業(條件|門檻|資格|要求|標準)|"
                           r"(才能|才可以|才可|能不能|可不可以|可以|不能|無法)畢業|修業規則")
# 全校通用例外：問題點名的東西（觸發主題的詞，例如「國防教育」）只有全校的正式規定寫、修業規則都沒寫 → 不反問。
# 但全校規定把這個主題交給各系訂（「英文標準由各系自訂」）時不算例外
RE_DELEGATE = re.compile(r"由各[^。;,]{0,10}(自訂|另訂|另定|自行訂定)")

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
    # 「英文／英語」加上門檻、標準、檢定、程度：學生問英文畢業門檻的一般說法（不是針對某一題的詞）
    "英文能力檢定": [r"英(文|語).{0,6}(門檻|標準|檢定|程度)"],
    "學分費": [r"學分費", r"學雜費"],
    "成績": [r"成績", r"及格", r"被當"],
    "住宿申請": [r"申請宿舍", r"申請住宿", r"抽宿舍", r"住宿舍", r"床位", r"寒暑假.{0,4}住"],
    "住民大會": [r"住民大會", r"宿舍.{0,4}大會"],
    "宿舍生活與門禁": [r"門禁", r"幾點.{0,6}(回|關門|進)", r"晚歸", r"夜歸", r"外宿", r"刷卡"],
    "退宿": [r"退宿", r"搬出宿舍", r"不住宿舍"],
    "獎懲": [r"記過", r"警告", r"獎懲", r"懲處", r"被罰"],
}

# 只在學生問答搜尋用的細項（不放進 topics.py：passage_retrieval 的配對、rule_extraction 的 prompt 都不變）。
# 「成績」底下的「成績更正」：問題問成績錯了怎麼改，段落（或整份規定的標題）寫成績的更正、錯誤、疑義
SEARCH_SUBTOPICS = {
    "成績更正": {"parent": "成績",
                 "passage": [r"成績.{0,12}(更正|更改|錯誤|遺漏|誤計|疑義)", r"(更正|更改).{0,12}成績"],
                 "question": [r"更正|更改|改正|修正|錯誤|錯了|打錯|登錯|算錯|輸入錯|遺漏|漏登|疑義|有問題|不對"]},
}

# 提問者身分（profile 的 role）。段落裡「誰要做這件事」：身分的名詞後面接動作
ROLES = ("student", "teacher", "staff")
ROLE_NAME = {"teacher": "教師", "staff": "職員"}
ACTOR_NOUN = {"teacher": r"(?:任課|授課|開課|指導)?(?:教師|老師|教授)",
              "staff": r"(?:教?職員|行政人員|承辦人員?|工作人員)"}
ACTOR_VERB = re.compile(r"(?:(?:及|、)[^，,。;；]{1,10}?)?(?:應|得|須|需|必須|於|以|將|未|逾期|如|若|可|填|提出|送|上傳|登錄|"
                        r"更正|核准|同意|簽核|審核|評定|不予|到會|列席|辦理|負責)")
NOT_ACTOR = re.compile(r"(?:向|請|洽|聘|送|聯絡|詢問)(?:該科|該|本系|原|各)?$")   # 「向授課教師提出申請」：教師是受詞


def actors(text: str) -> set:
    """段落裡要做事的身分：{"teacher", "staff"} 的子集合（不看文件代號，只看主詞和動作）"""
    t, found = norm(text), set()
    for role, noun in ACTOR_NOUN.items():
        for m in re.finditer(noun, t):
            if not NOT_ACTOR.search(t[:m.start()]) and ACTOR_VERB.match(t, m.end()):
                found.add(role)
                break
    return found


SENTENCE = re.compile(r"[。;；]|\n|(?=[一二三四五六七八九十]+、)|(?=[(（][一二三四五六七八九十]+[)）])")


def raw_pieces(text: str) -> list:
    """段落切成句子和款（「一、」「(一)」開頭的）：[(原文, norm 過的)]，太短的不算"""
    return [(s, n) for s in SENTENCE.split(text or "") if len(n := norm(s)) >= 6]


def pieces(text: str) -> list:
    return [n for _, n in raw_pieces(text)]


def excerpt(text: str, best) -> tuple:
    """長段落只回最像的那句前後各約 EXCERPT 字（盡量切在換行），回傳 (文字, 是不是摘錄)。
    摘錄是原文的一段（沒有加「…」），evidence_check 引用摘錄裡的句子一樣對得到"""
    if len(text) <= LONG or not best:
        return text, False
    pos = text.find(best)
    if pos < 0:
        return text, False
    start, end = max(0, pos - EXCERPT), min(len(text), pos + len(best) + EXCERPT)
    nl = text.find("\n", start, pos)
    if start > 0 and nl >= 0 and nl - start < EXCERPT // 3:
        start = nl + 1
    nl = text.rfind("\n", pos + len(best), end)
    if end < len(text) and nl >= 0 and end - nl < EXCERPT // 3:
        end = nl
    return text[start:end].strip(), True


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


def _search_subtopics(parsed: dict, p: dict, ts: list) -> list:
    """SEARCH_SUBTOPICS：段落自己寫到，或整份規定的標題就是在講這件事（「更正學生學期成績辦法」）"""
    text, title = norm(p["text"]), norm(parsed["document"].get("title") or "")
    return [sub for sub, s in SEARCH_SUBTOPICS.items()
            if sub not in ts and any(re.search(x, text) or re.search(x, title) for x in s["passage"])]


def query_topics(question: str) -> list:
    """問題的主題：規定原文的關鍵詞＋問題的口語說法；附則、聯絡資訊不算"""
    t = re.sub(r"\s+", "", norm(question))
    topics = [x for x in keyword_topics(question) if x not in NON_PAIRING]
    for topic, pats in QUERY_HINTS.items():
        if topic not in topics and any(re.search(p, t) for p in pats):
            topics.append(topic)
    for sub, s in SEARCH_SUBTOPICS.items():
        if s["parent"] in topics and any(re.search(p, t) for p in s["question"]):
            topics.append(sub)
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


def _meta(parsed: dict) -> dict:
    """document 加上 document_parser 的 applies_to（適用系所、入學年度）。applies_to 不在 document 裡，
    因為 document 要跟《後端回傳格式》的 documents 一模一樣"""
    return {**parsed["document"], "applies_to": parsed.get("applies_to")}


def years_text(years: dict) -> str:
    if years["to"] is None:
        return f"{years['from']} 學年度以後入學"
    if years["to"] == years["from"]:
        return f"{years['from']} 學年度入學"
    return f"{years['from']}～{years['to']} 學年度入學"


def in_years(year, years: dict):
    """入學年度在不在 {"from", "to"} 裡；年度不是數字回傳 None（無法判斷）"""
    try:
        y = int(str(year).strip())
    except ValueError:
        return None
    return years["from"] <= y and (years["to"] is None or y <= years["to"])


def _audience(doc: dict, profile: dict) -> dict:
    applies = doc.get("applies_to") or {}
    dept = (doc.get("issuer") if doc.get("level") in DEPT_LEVELS else None) or applies.get("department")
    years = applies.get("entry_years") or None
    want_dept, want_year = profile.get("department"), profile.get("entry_year")
    match, note = None, None
    if dept and want_dept:
        match = same_dept(dept, want_dept)
        if not match:
            note = f"適用{dept}，跟學生的系所（{want_dept}）不同，不能當作這位學生的答案"
    if years and want_year:
        ok = in_years(want_year, years)
        if ok is not None:
            match = ok if match is None else (match and ok)
            if not ok:
                note = f"適用 {years_text(years)}，跟學生的入學年度（{want_year}）不同"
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
    years = (doc.get("applies_to") or {}).get("entry_years")
    return (years["from"], years["to"]) if years else None


def _is_cohort(parsed: dict) -> bool:
    return bool((parsed.get("applies_to") or {}).get("entry_years"))


def cohort_relevant(scored: list, version) -> bool:
    """修業規則的條文跟這題夠不夠相關（夠才要依系所、入學年度回答，也才要反問學生）。
    在所有可以回答的段落（最新版）裡照分數排：最相關的修業規則條文要排進前 COHORT_TOP_RANK 名，
    而且它的文字相似度至少是「前 TOP_K 名裡其他段落」文字相似度最高值的 COHORT_TEXT_RATIO 倍
    （只跟排在前面的比：排名很後面、主題不對但字面剛好很像的段落不算）。
    只靠主題不夠：「必修」「學分」「選課」很廣，修業規則幾乎都提到，「選課衝堂怎麼辦？」也會對到"""
    current = [(score, sim, _is_cohort(parsed)) for score, sim, _, parsed, p, _ in scored
               if version(parsed["document"]["doc_id"], p["location"])["is_latest"] is not False]
    current.sort(key=lambda x: -x[0])
    rank = next((i for i, (_, _, c) in enumerate(current) if c), None)
    if rank is None or rank >= COHORT_TOP_RANK:
        return False
    other = max((sim for _, sim, c in current[:TOP_K] if not c), default=0.0)
    best = max(sim for _, sim, c in current if c)
    return best >= COHORT_TEXT_RATIO * other


def _fired(question: str, topic: str) -> list:
    """問題裡觸發這個主題的關鍵詞規則（topics.py 的規定用語＋QUERY_HINTS 的口語說法）"""
    t = norm(question)
    return [p for p in TOPIC_KEYWORDS.get(topic, []) + QUERY_HINTS.get(topic, []) if re.search(p, t)]


def category_check(question: str, q_topics: list, rows: list):
    """類別問題（依系所、入學年度各自規定）要不要反問。不是類別問題回傳 None（改用 cohort_relevant 的排名規則）。
    回傳 {"categories": [...], "counted": [...], "school_wide": [...], "covering": {doc_id: parsed},
          "cover_locs": {(doc_id, 位置)}}：
      counted：文件庫有修業規則寫到、而且不是全校通用例外的類別（有一個就要反問）
      school_wide：全校通用例外的類別和關鍵詞
    rows：search 裡所有可以搜的段落 (parsed, passage, topics)"""
    cats = [t for t in q_topics if t in COHORT_TOPICS] + ([GRADUATION] if RE_GRADUATION.search(norm(question)) else [])
    if not cats:
        return None
    cohort = [(parsed, p, ts) for parsed, p, ts in rows if _is_cohort(parsed)]
    school = [(parsed, p, ts) for parsed, p, ts in rows if not _is_cohort(parsed) and parsed.get("doc_kind") == "規定"]
    delegated = {t for _, p, _ in school for s in re.split(r"[。;\n]", norm(p["text"]))
                 if RE_DELEGATE.search(s) for t in keyword_topics(s)}
    counted, school_wide, covering, cover_locs = [], [], {}, set()
    for c in cats:
        if c == GRADUATION:
            cover = [(parsed, p) for parsed, p, _ in cohort if "畢業" in norm(p["text"])]
        else:
            cover = [(parsed, p) for parsed, p, ts in cohort if c in ts]
        if not cover:
            continue
        if c != GRADUATION and c not in delegated:
            only_school = [pat for pat in _fired(question, c)
                           if not any(re.search(pat, norm(p["text"])) for _, p, _ in cohort)
                           and any(re.search(pat, norm(p["text"])) for _, p, _ in school)]
            if only_school:
                school_wide.append((c, sorted({re.search(p, norm(question)).group(0) for p in only_school})))
                continue
        counted.append(c)
        for parsed, p in cover:
            covering[parsed["document"]["doc_id"]] = parsed
            cover_locs.add((parsed["document"]["doc_id"], p["location"]))
    return {"categories": cats, "counted": counted, "school_wide": school_wide, "covering": covering,
            "cover_locs": cover_locs}


def guide_order(results: list) -> list:
    """說明手冊、須知（doc_kind「說明」）的段落，不能排在「涵蓋同樣問題主題的正式規定」最好的那段前面：
    移到那段後面。沒有正式規定涵蓋（或段落沒有命中主題）就不動。回傳 [(說明段落, 排在它前面的規定段落)]"""
    moved = []
    for g in results:
        hit = set(g["match"]["topics"])
        if g["doc_kind"] != "說明" or not hit or g["audience"]["matches_profile"] is False:
            continue
        cover = [r for r in results if r["doc_kind"] == "規定" and hit <= set(r["match"]["topics"])
                 and r["audience"]["matches_profile"] is not False]
        best = max(cover, key=lambda r: (r["score"], r["doc_id"], r["location"]), default=None)
        if best and best["score"] < g["score"]:
            g["_rank_score"] = best["score"]
            moved.append((g, best))
    return moved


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
    role = profile.pop("role", None) or "student"
    if role not in ROLES:
        raise ValueError(f"role 只能是 {'、'.join(ROLES)}，收到的是 {role!r}")
    if role != "student":                       # 教師、職員不用自己的系所、入學年度（修業規則題要問的是學生的）
        profile = {k: v for k, v in profile.items() if k in ("department", "entry_year")}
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
            ts = [t for t in ts if t not in NON_PAIRING]
            ts += _search_subtopics(parsed, p, ts)
            rows.append((parsed, p, ts))
    notes.append(f"從 {len(docs)} 份文件、{len(rows)} 段裡找" +
                 (f"；問題標到主題「{'、'.join(q_topics)}」" if q_topics else "；問題沒有標到主題，只看文字相似度"))
    if not rows:
        return {"question": question, "query_topics": q_topics, "results": [], "outdated": [], "versions": [],
                "profile_check": {"depends_on_profile": False, "needs": [], "available": [], "matched": [], "profile_used": None},
                "notes": notes + ["文件庫是空的"]}

    # ---- 分數 ----
    # 文字：標題＋位置＋段落。位置是冊子的小節標題時（「6-2 助學措施—就學貸款篇」）很有用；「第五條」這種每份都有，權重很低
    tfidf = Tfidf([norm((parsed["document"].get("title") or "") + p["location"] + p["text"]) for parsed, p, _ in rows])
    qv = tfidf.vector(norm(question))
    text_sim = [Tfidf.cosine(qv, v) for v in tfidf.vectors]
    # 每一句、每一款跟問題的相似度。問題有主題時，段落的文字分取「整段」和「最像的一句」較高的；
    # 沒有主題時不用（短句的巧合字詞「餐廳」「畢業」分不出相關不相關）。長段落一定要算：主題和摘錄都看最像的句子
    best_pieces = {}                                  # 第幾段 → [(相似度, 原文的那一句)]，相似度高的在前
    for i, (_, p, _) in enumerate(rows):
        if not q_topics and len(p["text"]) <= LONG:
            continue
        sims = sorted(((Tfidf.cosine(qv, tfidf.vector(n)), raw) for raw, n in raw_pieces(p["text"])), key=lambda x: -x[0])
        best_pieces[i] = sims
        if q_topics and sims:
            text_sim[i] = max(text_sim[i], sims[0][0])
    # 長段落：主題只留最像的幾句裡真的有提到的（一長段什麼關鍵詞都有）
    for i, (parsed, p, ts) in enumerate(rows):
        if len(p["text"]) > LONG:
            near = [raw for sim, raw in best_pieces.get(i, [])[:BEST_PIECES] if sim > 0]
            kw = {t for raw in near for t in keyword_topics(raw)}
            rows[i] = (parsed, p, [t for t in ts if t in kw])
    df = {}
    for _, _, ts in rows:
        for t in ts:
            df[t] = df.get(t, 0) + 1
    weight = {t: math.log(1 + len(rows) / df.get(t, 0.5)) for t in q_topics}
    scored, below, threshold = [], {}, MIN_SCORE if q_topics else NO_TOPIC_MIN_SCORE
    for i, ((parsed, p, ts), sim) in enumerate(zip(rows, text_sim)):
        sim = float(sim)
        hit = [t for t in q_topics if t in ts]
        text_score = min(1.0, sim / TEXT_FULL)
        if q_topics:
            topic_score = sum(weight[t] for t in hit) / sum(weight.values())
            score = TOPIC_WEIGHT * topic_score + (1 - TOPIC_WEIGHT) * text_score
        else:
            score = text_score
        if len(p["text"]) > LONG:
            score *= math.sqrt(LONG / len(p["text"]))   # 長度係數：越長的段落，同樣的分數越不可靠
        top = best_pieces.get(i)
        item = (round(score, 3), round(sim, 3), hit, parsed, p, top[0][1] if top else None)
        if score >= threshold:
            scored.append(item)
        else:
            below[(parsed["document"]["doc_id"], p["location"])] = item   # 類別問題可能要補回來（見下面）

    # ---- 提問者身分 ----
    # 職員：只留職員要做事的段落（沒有就是空的，不拿學生或教師的規定回答）
    acts = {} if role == "student" else {(parsed["document"]["doc_id"], p["location"]): role in actors(p["text"])
                                          for parsed, p, _ in rows}
    if role == "staff":
        scored = [x for x in scored if acts[(x[3]["document"]["doc_id"], x[4]["location"])]]
        below = {}

    # ---- 新舊版 ----
    groups = version_groups([_meta(d) for d in docs])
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
    category = None if role == "staff" else category_check(question, q_topics, rows)   # 修業規則不是給職員的
    cohort_used = False if role == "staff" else \
        bool(category["counted"]) if category else cohort_relevant(scored, version)
    # 類別問題、學生的系所和入學年度都給了：適用這位學生的修業規則寫到這個類別的段落一定要列（回答才有依據），
    # 分數低於門檻也一樣（例如「英文畢業門檻是多少？」沒有主題，只看文字分）。不適用的版本照舊不列
    # 只在這份文件一段都沒過門檻時補，而且只補分數最高的一段（「畢業」很多條都有，全補會把不相關的條文帶進來）
    # 研究所段落在問題沒提到研究所時會排到後面，所以不算「有過門檻」，也不拿來補
    grad_q = bool(RE_GRADUATE_Q.search(norm(question)))
    is_grad = lambda text: not grad_q and bool(RE_GRADUATE_PASSAGE.search(norm(text)[:GRADUATE_HEAD]))
    pinned = set()
    if category and category["counted"] and profile.get("entry_year"):
        passed = {parsed["document"]["doc_id"] for _, _, _, parsed, p, _ in scored if not is_grad(p["text"])}
        for doc_id, parsed in sorted(category["covering"].items()):
            if doc_id in passed or _audience(_meta(parsed), profile)["matches_profile"] is not True:
                continue
            cands = [below[k] for k in sorted(category["cover_locs"])
                     if k[0] == doc_id and k in below and not is_grad(below[k][4]["text"])]
            if cands:
                item = max(cands, key=lambda x: x[0])
                scored.append(item)
                pinned.add((doc_id, item[4]["location"]))
    for score, sim, hit, parsed, p, best in scored:
        d = _meta(parsed)
        v = version(d["doc_id"], p["location"])
        if v["latest_status"] == "same":
            same_as_latest += 1
            continue
        aud = _audience(d, profile)
        if aud["entry_years"] and not cohort_used:
            continue                                    # 修業規則跟這題關係不大：不列、不用問系所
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
        text, is_excerpt = excerpt(p["text"], best)
        item = {"doc_id": d["doc_id"], "location": p["location"], "text": text, "excerpt": is_excerpt,
                "title": d.get("title"), "issuer": d.get("issuer"), "level": d.get("level"),
                "doc_kind": parsed.get("doc_kind"),
                "date": d.get("date"), "term": d.get("term"), "injection_detected": bool(d.get("injection_detected")),
                "score": score, "match": {"topics": hit, "text_score": sim},
                "version": v, "audience": aud, "context": None, "_parsed": parsed,
                "_head": norm(p["text"])[:GRADUATE_HEAD]}
        if role != "student":
            item["role_match"] = acts[(d["doc_id"], p["location"])]
        (outdated if v["is_latest"] is False else results).append(item)
    # 類別問題：文件庫有修業規則寫到這個類別 → 要反問；寫到的那條分數不夠、沒進 scored 也一樣
    if category and category["counted"]:
        for doc_id, parsed in sorted(category["covering"].items()):
            aud = _audience(_meta(parsed), profile)
            cohort_docs.setdefault(doc_id, {"doc_id": doc_id, "title": parsed["document"].get("title"),
                                            "department": aud["department"], "entry_years": aud["entry_years"]})
            needs.update(k for k, need in (("department", bool(aud["department"])), ("entry_year", True))
                         if need and not profile.get(k))
    # 排序：適用學生的 → 分數高；同分照代號、位置排（結果才會每次一樣）
    # 說明手冊、須知排在涵蓋同主題的正式規定後面（guide_order）；score 本身不改
    moved = guide_order(results)
    # 排序（依序）：1. 適用對象不同的排最後；2. 研究所段落（問題沒提到研究所時）排後面；
    # 3. 類別問題、profile 齊全時，適用這位學生的修業規則（matched）排在其他文件前面；4. 分數
    first = set(matched) if category and category["counted"] and profile.get("entry_year") else set()
    # 教師：3 之後再加一條，教師要做事的段落（role_match）排在其他段落前面。
    # 只限有命中問題主題的段落（問題沒有主題時不限）：主題不相關、只是剛好有「經任課教師同意」的條文不往前排
    lead = lambda r: r["role_match"] and bool(r["match"]["topics"] or not q_topics)
    order = lambda r: (r["audience"]["matches_profile"] is False,
                       is_grad(r["_head"]),
                       r["doc_id"] not in first,
                       *((not lead(r),) if role == "teacher" else ()),
                       -r.get("_rank_score", r["score"]), "_rank_score" in r, r["doc_id"], r["location"])
    results.sort(key=order)
    for r in results:
        r.pop("_rank_score", None)
    outdated.sort(key=order)
    out, per = [], {}
    for r in results:
        if per.get(r["doc_id"], 0) >= per_doc:
            continue
        per[r["doc_id"]] = per.get(r["doc_id"], 0) + 1
        out.append(r)
        if len(out) >= top_k:
            break
    # 類別問題：適用這位學生的修業規則（matched）至少要有一段在 results，分數再低也一樣；
    # top_k 滿了就換掉最後一段不是 matched 的
    for doc_id in matched:
        if category and category["counted"] and not any(r["doc_id"] == doc_id for r in out):
            best = next((r for r in results if r["doc_id"] == doc_id), None)
            if best:
                drop = next((r for r in reversed(out) if r["doc_id"] not in matched), None) if len(out) >= top_k else None
                if len(out) >= top_k and drop is None:
                    continue
                if drop is not None:
                    out.remove(drop)
                out.append(best)
                out.sort(key=results.index)                 # 照 results 已排好的順序（含說明手冊的排序）
    for r in out:
        if (r["doc_id"], r["location"]) in pinned:
            notes.append(f"{r['doc_id']} {r['location']} 分數低於門檻，但它是適用這位學生的修業規則、寫到這個問題的類別，一起列出")
    # 舊版段落的門檻：分數要達到 results 最後一名（如果它是最新版，本來就排得進 top_k），才算跟問題夠相關
    bar = min(r["score"] for r in out) if len(out) >= top_k else 0.0
    relevant_old = [r for r in outdated if r["score"] >= bar]
    old = relevant_old[:MAX_OUTDATED]
    ctx_cache = {}
    for r in results + outdated:
        r.pop("_head", None)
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
    if role != "student":
        profile_check["role"] = role

    shown = {(r["doc_id"], r["location"]) for r in out}
    for g, best in moved:
        if (g["doc_id"], g["location"]) in shown:
            notes.append(f"{g['doc_id']} {g['location']} 是說明手冊／須知，排在涵蓋同樣主題的正式規定 "
                         f"{best['doc_id']} {best['location']} 後面")
    if category:
        for c, pats in category["school_wide"]:
            notes.append(f"問題屬於「{c}」，但「{'、'.join(pats)}」只有全校規定寫、修業規則沒寫，當作全校通用，不依系所回答")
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
    if role == "teacher":
        mine = [f"{r['doc_id']} {r['location']}" for r in out if lead(r)]
        notes.append(f"提問者是教師：{'、'.join(mine)} 是教師要做的事，排在前面" if mine else
                     "提問者是教師：找到的段落都不是教師要做的事（照分數排，Agent 回答時要說明）")
    elif role == "staff":
        notes.append("提問者是職員：只列職員要做事的段落" if out else
                     "文件庫目前沒有適用職員的規定（找不到職員要做事的段落），不拿學生或教師的規定回答")
    if unmatched_cohort:
        notes.append(f"{'、'.join(unmatched_cohort)} 適用其他系所或入學年度，沒有列出（不能拿別的版本回答）")
    return {"question": question, "query_topics": q_topics, "results": out, "outdated": old, "versions": versions,
            "profile_check": profile_check, "notes": notes}
