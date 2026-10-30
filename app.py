"""Streamlit front end for uploading and comparing school policy PDFs."""
import os

import streamlit as st

st.set_page_config(page_title="KnowledgeGuard AI", page_icon="🛡️", layout="wide")

LABEL = {
    "Contradiction": ("❌ 矛盾", "red"),
    "Outdated": ("⚠️ 過期", "orange"),
    "Ambiguous": ("❓ 模糊", "blue"),
    "Insufficient": ("🔍 證據不足", "gray"),
    "Consistent": ("✅ 一致", "green"),
}
ORDER = list(LABEL)


@st.cache_resource(show_spinner="第一次載入模型中，請稍等…")
def load_core():
    import kg_core
    return kg_core


def _document_for_display(result: dict, key: str) -> dict:
    source = result.get(key, result.get("a" if key == "doc_a" else "b", {}))
    para = source.get("para")
    location = source.get("location", f"第 {para + 1} 段" if isinstance(para, int) else "")
    return {
        "file": source.get("file", source.get("doc", "")),
        "location": location,
        "text": source.get("text", ""),
    }


with st.sidebar:
    if not os.getenv("GEMINI_API_KEY"):
        api_key = st.text_input("Gemini API key", type="password")
        if api_key:
            os.environ["GEMINI_API_KEY"] = api_key.strip()

st.title("KnowledgeGuard AI")
st.caption("上傳學校規定與公告，自動找出矛盾或過期的內容")

files = st.file_uploader("上傳文件（PDF）", type=["pdf"], accept_multiple_files=True)

if files and st.button("開始檢查", type="primary"):
    if len(files) < 2:
        st.warning("請至少上傳兩份 PDF 文件。")
    elif not os.getenv("GEMINI_API_KEY"):
        st.warning("請先在側邊欄輸入 Gemini API key。")
    else:
        try:
            with st.spinner("比對中…"):
                core = load_core()
                st.session_state["live_results"] = core.analyze(
                    [(file.name, file.getvalue()) for file in files]
                )
        except Exception as error:
            st.error(f"比對失敗：{str(error)[:300]}")

if "live_results" in st.session_state:
    results = sorted(
        st.session_state["live_results"],
        key=lambda result: ORDER.index(result.get("result")) if result.get("result") in ORDER else 99,
    )

    for column, key in zip(st.columns(5), ORDER):
        column.metric(
            LABEL[key][0],
            sum(result.get("result") == key for result in results),
        )

    if not results:
        st.info("沒有找到內容相近的段落，沒有可供 AI 判斷的比對結果。")

    for result in results:
        label, color = LABEL.get(result.get("result"), ("？ 未知", "gray"))
        doc_a = _document_for_display(result, "doc_a")
        doc_b = _document_for_display(result, "doc_b")
        names = {"doc_a": doc_a["file"], "doc_b": doc_b["file"]}

        with st.container(border=True):
            st.markdown(f"### :{color}[{label}]｜{result.get('topic', '')}")
            left, right = st.columns(2)
            for column, document in ((left, doc_a), (right, doc_b)):
                column.caption(f"{document['file']}　{document['location']}")
                column.info(document["text"])
            authoritative = result.get("authoritative")
            st.markdown(f"**應以哪份為準**：{names.get(authoritative, '需人工確認')}")
            st.markdown(f"**理由**：{result.get('reason', '')}")
            st.markdown(f"**建議**：{result.get('suggestion', '')}")
