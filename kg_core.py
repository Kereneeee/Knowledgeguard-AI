"""
KnowledgeGuard AI — System 1 核心流程（Gemini 免費版）
故意保持簡單、不修錯：AI 犯的錯就是期中 AI Flaw 的素材。

安裝（在已啟動 .venv 的終端機）：
    pip install pymupdf python-docx chromadb sentence-transformers openai
設定 API key（每次開新終端機都要設定）：
    $env:GEMINI_API_KEY="你的key"
命令列測試：
    python kg_core.py test_docs\a.txt test_docs\b.txt test_docs\c.txt
跑答案表的 10 組測試：
    python run_tests.py
給 Streamlit 隊友用的介面：
    analyze([(檔名, bytes), ...]) -> list[dict]
"""
import io
import os
import re
import sys
import json
import time

import pymupdf as fitz  # PyMuPDF

# openai 套件會載入 jiter（加快 JSON 解析的小工具）。有些 Windows 會擋它的 DLL，整個後端就跑不起來。
# 被擋時放一個用內建 json 的替代品：openai 只在「串流回應」用到它，我們沒有用串流，結果不受影響。
try:
    import jiter  # noqa: F401
except ImportError:
    import types as _types
    _jiter = _types.ModuleType("jiter")
    _jiter.from_json = lambda data, **kw: json.loads(data)
    sys.modules["jiter"] = _jiter
# chromadb（向量資料庫）只有 System 1 的 build_index 用到，改成用到時才載入：
# System 2 只借用這裡的 call_llm，這樣就不會因為 chromadb 底下的 grpc 被 Windows 擋而整個跑不起來

# ---------- 可調參數 ----------
EMBED_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"  # 支援中文；在自己電腦跑，免費
DIST_THRESHOLD = 0.35   # cosine 距離，越小越像。抓不到結果就調大（例如 0.6）
TOP_K = 3               # 每段找幾個最像的段落
MIN_LEN = 15  # 太短的段落（標題、頁碼）丟掉
MAX_LEN = 800           # 太長的段落再切小，避免整份公告變成一段
MAX_PAIRS = 5          # 每次最多送幾組給 AI（挑最像的），省免費額度
CALL_DELAY = 4          # 每次呼叫 AI 間隔幾秒，避免每分鐘次數超過上限
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.1-flash-lite")  # Gemini 免費額度可用
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
RESULT_FILE = "results.json"  # 每次分析的結果會存在這裡，給測試隊友寫 Verification Log


# ---------- 1. 讀檔 ----------
def read_file(name: str, data: bytes) -> str:
    ext = name.lower().rsplit(".", 1)[-1]
    if ext == "pdf":
        with fitz.open(stream=data, filetype="pdf") as pdf:
            return "\n".join(page.get_text() for page in pdf)
    if ext == "docx":
        import docx  # 只有讀 Word 檔時才載入，避免 Windows 擋掉 lxml 導致整支程式跑不了
        d = docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in d.paragraphs)
    return data.decode("utf-8", errors="ignore")


# ---------- 2. 切段落 ----------
ARTICLE = r"第[一二三四五六七八九十百\d]+條"            # 法規：第一條、第二條…
ITEM = r"(?m)^\s*(?:[一二三四五六七八九十]+、|第[一二三四五六七八九十]+章)"  # 公告：一、二、 / 手冊：第一章


def _chunk(p: str) -> list[str]:
    # 段落太長就每 MAX_LEN 字切一刀
    return [p[i:i + MAX_LEN] for i in range(0, len(p), MAX_LEN)]


def split_paragraphs(text: str) -> list[str]:
    if re.search(ARTICLE, text):
        parts = re.split(f"(?={ARTICLE})", text)
    elif len(re.findall(ITEM, text)) >= 2:
        parts = re.split(f"(?={ITEM[4:]})", text, flags=re.M)
    else:
        parts = re.split(r"\n\s*\n", text)
    paras = [re.sub(r"\s+", " ", p).strip() for p in parts]
    out = []
    for p in paras:
        if len(p) >= MIN_LEN:
            out.extend(_chunk(p))
    return out


# ---------- 3. 存進向量資料庫 ----------
_ef = None


def build_index(docs: list[tuple[str, bytes]]):
    global _ef
    import chromadb                                   # 用到才載入（見檔案開頭的說明）
    from chromadb.utils import embedding_functions
    client = chromadb.Client()  # 存在記憶體，每次重來；Demo 夠用
    if _ef is None:  # 模型只載入一次，跑多組測試比較快
        _ef = embedding_functions.SentenceTransformerEmbeddingFunction(model_name=EMBED_MODEL)
    ef = _ef
    try:
        client.delete_collection("knowledgeguard")
    except Exception:
        pass
    col = client.create_collection("knowledgeguard", embedding_function=ef,
                                   metadata={"hnsw:space": "cosine"})
    ids, texts, metas = [], [], []
    for name, data in docs:
        for i, p in enumerate(split_paragraphs(read_file(name, data))):
            ids.append(f"{name}#{i}")
            texts.append(p)
            metas.append({"doc": name, "para": i})  # 結果要能點回原文
    if not ids:
        raise ValueError("沒有讀到任何段落，請確認檔案內容和編碼（UTF-8）")
    col.add(ids=ids, documents=texts, metadatas=metas)
    return col


# ---------- 4. 找「很像、可能在講同一件事」的段落對 ----------
def find_candidate_pairs(col) -> list[dict]:
    all_items = col.get()
    items_by_doc = {}
    for pid, text, meta in zip(all_items["ids"], all_items["documents"], all_items["metadatas"]):
        items_by_doc.setdefault(meta["doc"], []).append((pid, text, meta))

    seen, pairs = set(), []
    for doc, source_items in items_by_doc.items():
        other_count = len(all_items["ids"]) - len(source_items)
        if not other_count:
            continue
        res = col.query(query_texts=[text for _, text, _ in source_items],
                        n_results=min(TOP_K, other_count),
                        where={"doc": {"$ne": doc}})  # 只跟別份文件比
        for (pid, text, meta), qids, qtexts, qmetas, distances in zip(
                source_items, res["ids"], res["documents"], res["metadatas"], res["distances"]):
            for qid, qtext, qmeta, dist in zip(qids, qtexts, qmetas, distances):
                key = tuple(sorted([pid, qid]))
                if key in seen:
                    continue
                seen.add(key)
                print(f"  距離 {dist:.3f}：{pid} <-> {qid}")  # 用來調 DIST_THRESHOLD
                if dist > DIST_THRESHOLD:
                    continue
                pairs.append({"a": {"id": pid, "text": text, **meta},
                              "b": {"id": qid, "text": qtext, **qmeta},
                              "distance": round(dist, 3)})
    pairs.sort(key=lambda p: p["distance"])  # 最像的排前面
    if len(pairs) > MAX_PAIRS:
        print(f"  共 {len(pairs)} 組，只送最像的 {MAX_PAIRS} 組給 AI")
    return pairs[:MAX_PAIRS]


# ---------- 5. 丟給 AI 判斷 ----------
PROMPT = """你是一個文件比對助手。以下是兩段來自不同文件的文字，請判斷它們的關係。

【文件 A：{file_a}】
{text_a}

【文件 B：{file_b}】
{text_b}

請從以下五種結果中選擇一種：
- Consistent：兩段內容一致或不衝突
- Contradiction：兩段內容互相矛盾
- Outdated：其中一段是舊版，已被另一段取代
- Ambiguous：內容寫得不明確，無法判斷
- Insufficient：資訊不足，無法判斷

authoritative 只能填寫 doc_a、doc_b 或 unknown。只有文字能支持權威性判斷時才選擇 doc_a 或 doc_b，否則填寫 unknown。
只輸出 JSON，不要輸出其他文字，格式如下：
{{"topic": "這兩段在講什麼", "result": "五種結果之一", "authoritative": "doc_a 或 doc_b 或 unknown", "reason": "一兩句理由", "suggestion": "哪份需要修正或下架"}}"""

_client = None
LLM_TIMEOUT = 60  # 秒：Gemini 超過這麼久沒回應就放棄這次，交給 _ask_gemini 的重試機制（不設會一直卡住）
_last_llm_request_at = None
CACHE_FILE = "llm_cache.json"  # 問過 AI 的答案都存在這裡，中斷後重跑不會重複花額度
_cache = None


def _read_cache_file() -> dict:
    """讀快取檔；檔案不存在或壞掉就當作空的"""
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, PermissionError):
        return {}


def _load_cache() -> dict:
    global _cache
    if _cache is None:
        _cache = _read_cache_file()
    return _cache


class _CacheLock:
    """好幾個程式（例如 MCP Server 和 Agent）同時寫快取時，一次只讓一個寫。
    用「建立 .lock 檔」當鎖（建立成功＝拿到鎖），寫完刪掉；超過 STALE 秒的鎖當作上次當掉留下的，直接清掉"""
    WAIT, STALE = 30, 60

    def __enter__(self):
        self.path = CACHE_FILE + ".lock"
        start = time.time()
        while True:
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > self.STALE:
                        os.remove(self.path)
                        continue
                except OSError:
                    continue
                if time.time() - start > self.WAIT:
                    raise TimeoutError(f"等不到 {self.path}（別的程式正在寫快取？太久沒釋放可以手動刪掉這個檔）")
                time.sleep(0.05)

    def __exit__(self, *exc):
        try:
            os.remove(self.path)
        except OSError:
            pass


def _save_cache(key: str, answer: str) -> None:
    """先重新讀檔、合併別的程式寫進去的答案，再寫入（不會蓋掉別人的快取）；
    先寫暫存檔再 os.replace 換掉正式檔，寫到一半當掉也不會留下壞掉的 JSON"""
    global _cache
    with _CacheLock():
        merged = _read_cache_file()
        merged.update(_cache or {})
        merged[key] = answer
        tmp = f"{CACHE_FILE}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False)
        for attempt in range(20):           # Windows：別的程式剛好在讀正式檔時 os.replace 會失敗，等一下再試
            try:
                os.replace(tmp, CACHE_FILE)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.05)
        _cache = merged


def call_llm(prompt: str) -> str:
    cache = _load_cache()
    key = f"{LLM_MODEL}\n{prompt}"
    if key in cache:  # 這題之前問過了，直接用存好的答案
        return cache[key]
    on_disk = _read_cache_file()  # 別的程式可能剛問過這題（例如 MCP Server 和 Agent 同時在跑）
    if key in on_disk:
        cache[key] = on_disk[key]
        return on_disk[key]
    answer = _ask_gemini(prompt)
    _save_cache(key, answer)
    return answer


def _ask_gemini(prompt: str) -> str:
    global _client, _last_llm_request_at
    if _client is None:
        from openai import OpenAI
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise RuntimeError('找不到 API key，請先在終端機執行：$env:GEMINI_API_KEY="你的key"')
        # max_retries=0：openai 套件自己不重試，逾時、429 等一律交給下面的重試機制（不然一次卡住可能等上好幾分鐘）
        _client = OpenAI(api_key=key, base_url=GEMINI_BASE_URL, timeout=LLM_TIMEOUT, max_retries=0)
    tries = 5
    for attempt in range(tries):
        try:
            while _last_llm_request_at is not None:
                wait = CALL_DELAY - (time.monotonic() - _last_llm_request_at)
                if wait <= 0:
                    break
                time.sleep(wait)
            _last_llm_request_at = time.monotonic()
            resp = _client.chat.completions.create(
                model=LLM_MODEL,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0,
            )
            return resp.choices[0].message.content
        except Exception as e:
            msg = str(e)
            if attempt < tries - 1 and any(c in msg for c in ("429", "500", "503", "Connection", "timed out")):
                # 429 = 次數超過上限；500/503 = Google 伺服器太忙；Connection = 網路斷線；timed out = 超過 LLM_TIMEOUT 秒沒回應。等一下再試
                wait = 30 * (attempt + 1)
                print(f"  Gemini 暫時無法使用（{msg[:40]}…），等 {wait} 秒再試（第 {attempt + 1} 次）")
                time.sleep(wait)
                continue
            print("\n  Gemini 一直無法使用。已經問過的題目都存好了，晚點重新執行會從這裡接著跑。")
            if "429" in msg:
                print("  （429 通常代表今天的免費額度用完了，可以明天再跑，或改用其他模型）")
            if "Connection" in msg:
                print("  （連不到 Google：請確認電腦有連上網路，或換一個網路再試）")
            raise


def judge_pair(pair: dict) -> dict:
    raw = call_llm(PROMPT.format(file_a=pair["a"]["doc"], text_a=pair["a"]["text"],
                                 file_b=pair["b"]["doc"], text_b=pair["b"]["text"]))
    try:
        verdict = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        verdict = {
            "topic": "無法解析判斷主題",
            "result": "Insufficient",
            "authoritative": "unknown",
            "reason": f"AI 回覆不是有效 JSON，需人工確認：{str(raw)[:200]}",
            "suggestion": "請重新分析或人工檢查這兩段內容。",
        }
    allowed_results = {"Consistent", "Contradiction", "Outdated", "Ambiguous", "Insufficient"}
    if not isinstance(verdict, dict) or verdict.get("result") not in allowed_results:
        raise ValueError(f"AI 回覆缺少有效的 result 欄位：{raw!r}")
    if verdict.get("authoritative") not in {"doc_a", "doc_b", "unknown"}:
        raise ValueError(f"AI 回覆缺少有效的 authoritative 欄位：{raw!r}")
    for field in ("topic", "reason", "suggestion"):
        if not isinstance(verdict.get(field), str) or not verdict[field].strip():
            raise ValueError(f"AI 回覆缺少有效的 {field} 欄位：{raw!r}")
    return {**pair, **verdict}


# ---------- 給網頁用的總入口 ----------
def analyze(docs: list[tuple[str, bytes]], result_file: str = RESULT_FILE) -> list[dict]:
    col = build_index(docs)
    pairs = find_candidate_pairs(col)
    results = []
    for i, p in enumerate(pairs, 1):
        print(f"  AI 判斷中 {i}/{len(pairs)}")
        results.append(judge_pair(p))
    with open(result_file, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    return results


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("用法：python kg_core.py 檔案1 檔案2 [檔案3 ...]（至少兩份文件）")
        sys.exit(1)
    files = [(os.path.basename(p), open(p, "rb").read()) for p in sys.argv[1:]]
    print("比對段落相似度：")
    results = analyze(files)
    print(f"\n送給 AI 判斷 {len(results)} 組，結果：")
    for r in results:
        print(f"[{r['result']}] {r['a']['id']}  <->  {r['b']['id']}  (dist={r['distance']})")
        print("   ", r["reason"])
    print(f"\n結果已存到 {RESULT_FILE}")