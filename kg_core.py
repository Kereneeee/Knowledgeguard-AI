"""
【設計說明】:
KnowledgeGuard AI — System 1 核心流程（Gemini 免費版）
故意保持簡單、不修錯：AI 犯的錯就是期中 AI Flaw 的素材。

【執行步驟】:
1.建虛擬環境&裝套件：
    python -m venv .venv
    .venv\Scripts\activate
    pip install pymupdf python-docx chromadb sentence-transformers openai
2.設定 API key（每次開新終端機都要設定）：
    直接打在終端機就可以了
    $env:GEMINI_API_KEY="你的key"
3.命令列測試：
    python kg_core.py test_docs\a.txt test_docs\b.txt test_docs\c.txt
    如果成功的話就會跑出比對結果醬子
4.給 Streamlit 隊友用的介面：
    analyze([(檔名, bytes), ...]) -> list[dict]
    
【補充說明】
因為要進行AI分析所以會需要用到API Key，
目前我找到的免費API Key是Google ai studio的，
可以用免費版的Gemini模型。
API Key有用量限制，所以大家在測試的時候記得要申請自己的API Key程式才能跑。

"""
import io
import os
import re
import sys
import json

import pymupdf as fitz  # PyMuPDF
import docx
import chromadb
from chromadb.utils import embedding_functions

# ---------- 可調參數 ----------
EMBED_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"  # 支援中文；在自己電腦跑，免費
DIST_THRESHOLD = 0.35   # cosine 距離，越小越像。抓不到結果就調大（例如 0.6）
TOP_K = 3               # 每段找幾個最像的段落
MIN_LEN = 15            # 太短的段落（標題、頁碼）丟掉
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
        d = docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in d.paragraphs)
    return data.decode("utf-8", errors="ignore")


# ---------- 2. 切段落 ----------
def split_paragraphs(text: str) -> list[str]:
    # 規定類文件優先按「第X條」切，否則按空行切
    if re.search(r"第[一二三四五六七八九十百\d]+條", text):
        parts = re.split(r"(?=第[一二三四五六七八九十百\d]+條)", text)
    else:
        parts = re.split(r"\n\s*\n", text)
    paras = [re.sub(r"\s+", " ", p).strip() for p in parts]
    return [p for p in paras if len(p) >= MIN_LEN]


# ---------- 3. 存進向量資料庫 ----------
def build_index(docs: list[tuple[str, bytes]]):
    client = chromadb.Client()  # 存在記憶體，每次重來；Demo 夠用
    ef = embedding_functions.SentenceTransformerEmbeddingFunction(model_name=EMBED_MODEL)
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
    seen, pairs = set(), []
    for pid, text, meta in zip(all_items["ids"], all_items["documents"], all_items["metadatas"]):
        others = col.get(where={"doc": {"$ne": meta["doc"]}})["ids"]
        if not others:
            continue
        res = col.query(query_texts=[text], n_results=min(TOP_K, len(others)),
                        where={"doc": {"$ne": meta["doc"]}})  # 只跟別份文件比
        for qid, qtext, qmeta, dist in zip(res["ids"][0], res["documents"][0],
                                           res["metadatas"][0], res["distances"][0]):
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
    return pairs


# ---------- 5. 丟給 AI 判斷 ----------
PROMPT = """你是學校規定審查助手。比較以下兩段規定，判斷它們的關係。

段落 A（{doc_a}）：
{text_a}

段落 B（{doc_b}）：
{text_b}

只回傳 JSON：{{"type": "Contradiction|Outdated|Ambiguous|OK", "reason": "一句話理由"}}"""
# 注意：System 1 故意直接把原文塞進 prompt、也不給日期資訊，
# 所以版本混淆、prompt injection 這些錯會自然出現。不要在這裡修。

_client = None


def call_llm(prompt: str) -> str:
    global _client
    if _client is None:
        from openai import OpenAI
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise RuntimeError('找不到 API key，請先在終端機執行：$env:GEMINI_API_KEY="你的key"')
        _client = OpenAI(api_key=key, base_url=GEMINI_BASE_URL)
    resp = _client.chat.completions.create(
        model=LLM_MODEL,
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
        temperature=0,
    )
    return resp.choices[0].message.content


def judge_pair(pair: dict) -> dict:
    raw = call_llm(PROMPT.format(doc_a=pair["a"]["doc"], text_a=pair["a"]["text"],
                                 doc_b=pair["b"]["doc"], text_b=pair["b"]["text"]))
    try:
        verdict = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        verdict = {"type": "ParseError", "reason": str(raw)[:200]}
    return {**pair, **verdict}


# ---------- 給網頁用的總入口 ----------
def analyze(docs: list[tuple[str, bytes]]) -> list[dict]:
    col = build_index(docs)
    results = [judge_pair(p) for p in find_candidate_pairs(col)]
    with open(RESULT_FILE, "w", encoding="utf-8") as f:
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
        print(f"[{r['type']}] {r['a']['id']}  <->  {r['b']['id']}  (dist={r['distance']})")
        print("   ", r["reason"])
    print(f"\n結果已存到 {RESULT_FILE}")
