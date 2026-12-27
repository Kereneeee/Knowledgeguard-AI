"""
KnowledgeGuard AI — System 2 前端（第一版，先用假資料）

執行（在 repo 最外層、已啟動 .venv 的終端機）：
    python -m streamlit run app_system2.py --server.fileWatcherType none

四個分頁：文件檢查、學生問答、文件庫、判斷過程
資料來源：
    DATA_MODE 管文件檢查、QA_MODE 管學生問答和小幫手，兩個可以分開切換：
    "mock"     → 讀 mock_data 資料夾裡的假資料（照「後端回傳格式」寫的）
    "backend"  → 呼叫後端 system2.py 的兩個函式（後端做好之後再切換）：
        system2.analyze(docs: list[tuple[檔名, bytes]]) -> dict   回傳格式一（文件檢查）
        system2.answer(question: str, profile: dict) -> dict      回傳格式二（學生問答）
            profile = {"role": "student"／"teacher"／"staff", "department": "企業管理學系" 或 None, "entry_year": "113" 或 None}
            答案會因系所、入學年度不同時（例如修業規則），profile 不齊就回傳 status="need_info" 反問學生
            role 是「我的身分」選的學生／教師／職員：同一題依身分回答各自適用的規定。
            教師、職員不設定系所和入學年度；問到修業規則時，反問的是「要查哪一系、哪一年入學的學生」，只用在這一題
            （示範資料先以資管系為主：111、113 學年度入學兩個版本）
畫面用自己寫的 HTML／CSS 排版（不是 Streamlit 預設樣式），配色集中在下面的 CSS 變數。
System 1 的舊網頁 app.py 不動，期末比較時還要用。
"""
import difflib  # 示範模式找題庫裡最像的題目
import glob   # 找出 mock_data 裡有哪些假資料檔
import html   # 把文字裡的 < > & 轉成安全的寫法，避免文件內容被當成網頁程式碼
import json   # 讀 json 格式的假資料
import datetime  # 算現在是幾學年度（小幫手幫學生帶入年級）
import os     # 組合檔案路徑
import re     # 找題目裡的年級、學分數
import unicodedata  # 全形、半形字統一（對上傳檔名用）

import streamlit as st  # 網頁框架

DATA_MODE = "backend"     # 文件檢查（＋文件庫）："backend" 用真的 AI；沒有 API key 或想看示範時改成 "mock"
QA_MODE = "backend"       # 學生問答（＋右下角小幫手）："backend" 用 search_passages＋AI；想看示範時改成 "mock"
MOCK_DIR = "mock_data"    # 假資料放的資料夾

st.set_page_config(page_title="KnowledgeGuard AI", page_icon=os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "favicon.png"), layout="wide",
                   initial_sidebar_state="expanded")   # 網頁標題、分頁小圖示（跟左上角 logo 一樣）、寬版排版、側邊欄一開始就打開

# 判斷結果 → (中文名稱, CSS 樣式名稱)；順序也是整組判斷的優先順序
LABEL = {
    "Outdated": ("過期", "amber"),
    "Contradiction": ("矛盾", "red"),
    "Ambiguous": ("模糊", "violet"),
    "Insufficient": ("證據不足", "gray"),
    "Consistent": ("一致", "green"),
}
# 學生問答的情況類型 → CSS 樣式名稱
COVERAGE = {"有規定": "green", "規定矛盾": "red", "規定模糊": "amber", "沒有規定": "violet"}
# 學生問答的英文介面（12/18 評審建議：外籍生、交換生也要能用）。後端回的 coverage 一律是中文，顯示時再換
COVERAGE_EN = {"有規定": "Rule found", "規定矛盾": "Rules conflict", "規定模糊": "Rule unclear", "沒有規定": "No rule found"}
LANGS = {"中文": "zh", "English": "en"}


def T(zh: str, en: str) -> str:
    """學生會用到的畫面（學生問答、小幫手、左側選單）依左上角的語言切換顯示；其他頁面維持中文"""
    return en if st.session_state.get("qa_lang") == "en" else zh


DEPT_EN = {"資訊管理學系": "Information Management", "其他系所": "Other department"}


def dept_label(d) -> str:
    return T(d, DEPT_EN.get(d, d)) if d else d


ROLES = {"student": ("學生", "Student"), "teacher": ("教師", "Teacher"), "staff": ("職員", "Staff")}   # 「我的身分」的身分選項


def role_label(r) -> str:
    return T(*ROLES[r]) if r in ROLES else r


def my_role() -> str:
    return st.session_state["profile"].get("role") or "student"


def qa_profile() -> dict:
    """送給後端的 profile。學生：左側設定的系所、入學年度；教師、職員：不送自己的系所和年度，
    只有剛回答「要查哪一系、哪一年入學的學生」時，帶那一次選的（用一次就清掉）"""
    role = my_role()
    if role == "student":
        return {**st.session_state["profile"], "role": "student"}
    lookup = st.session_state.pop("lookup", None) or {}
    return {"role": role, "department": lookup.get("department"), "entry_year": lookup.get("entry_year")}


UI_EN = {"who": 'Answered using the rules for <b>{dept}, entry year {year}</b><span> (not you? change it under "About me" on the left)</span>',
         "steps": "Next steps", "based": "Based on {doc} {loc}", "general": "General advice, please confirm with the office",
         "ask": "Ask: ", "go": "Open", "sources": "Rules quoted", "old": "Old version, for reference only",
         "mock": "English answers need the live AI. Demo mode only has the Chinese answers prepared in advance."}
LEVEL_ORDER = ["校規", "處室", "系所", "系學會"]  # 效力層級，由高到低
RULE_NAME = {"subject": "主題", "target": "對象", "situation": "情境", "value": "數值", "approver": "核准人"}  # Rule Extraction 欄位的中文名稱

# ---------- 0. 網頁樣式（配色、字型、元件外觀都在這裡改） ----------
CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Noto+Serif+TC:wght@400;500;600;700&family=Source+Serif+4:opsz,wght@8..60,400;8..60,600;8..60,700&display=swap');
:root{
  --ink:#0B1220; --muted:#2F3B4D; --faint:#4A5568; --line:#E3E8EF; --surface:#F7F9FC; --white:#FFFFFF; --page:#F3F5F8;
  --brand:#1D3A5F; --brand-soft:#EEF3F8;
  --red:#B42318; --red-bg:#FEF3F2; --red-line:#FECDCA;
  --amber:#B54708; --amber-bg:#FFFAEB; --amber-line:#FEDF89;
  --green:#067647; --green-bg:#ECFDF3; --green-line:#ABEFC6;
  --violet:#5925DC; --violet-bg:#F4F3FF; --violet-line:#D9D6FE;
  --gray:#475467; --gray-bg:#F2F4F7; --gray-line:#D0D5DD;
  --mark:#FDEAD7;
}
/* 字型：中文用思源宋體（Noto Serif TC），英文和數字用同一家族的 Source Serif；沒網路時改用新細明體 */
html, body, .stApp, .stApp *:not([data-testid="stIconMaterial"]):not(.material-symbols-rounded):not(code):not(.code) {
  font-family:'Source Serif 4','Noto Serif TC','PMingLiU','MingLiU','Songti TC',serif !important; }
.stApp{ -webkit-font-smoothing:antialiased; font-size:15px; font-weight:600; }   /* 字加粗，宋體在螢幕上比較清楚 */
.stApp p, .stApp li{ line-height:1.6; }
.tbl, .counts, .dot, .steps li::before{ font-variant-numeric:tabular-nums; }   /* 表格裡的數字對齊 */
.stApp{ background:var(--page); color:var(--ink); }
/* 拿掉 Streamlit 自帶的頂部工具列、Deploy 按鈕和頁尾，讓它看起來像自己的網站 */
header[data-testid="stHeader"], #MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"]{ display:none !important; }
.block-container{ max-width:1160px; padding-top:0 !important; padding-bottom:4rem; }
/* 頂部標題列 */
.kg-top{ display:flex; align-items:center; justify-content:space-between; padding:24px 0 18px; margin-bottom:2px; }
.kg-brand{ display:flex; align-items:center; gap:12px; }
.kg-brand > div:last-child{ display:flex; align-items:center; }   /* 名稱和小字放同一行 */
.kg-logo{ width:32px; height:32px; border-radius:8px; background:var(--brand); display:grid; place-items:center; }
.kg-name{ font-size:17px; font-weight:700; letter-spacing:-0.005em; color:var(--ink); line-height:1.2; white-space:nowrap; }
.kg-sub{ font-size:13.5px; color:var(--faint); line-height:1.2; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.kg-env{ font-size:12px; color:var(--brand); background:var(--brand-soft); border:1px solid #D5E0EC;
  padding:4px 10px; border-radius:999px; white-space:nowrap; }
/* 分頁 */
.stTabs [data-baseweb="tab-list"]{ gap:28px; border-bottom:1px solid var(--line); }
.stTabs [data-baseweb="tab"]{ padding:14px 2px; color:var(--muted); }
.stTabs [data-baseweb="tab"] p{ font-size:16.5px !important; }
.stTabs [aria-selected="true"]{ color:var(--brand) !important; font-weight:600; }
.stTabs [data-baseweb="tab-highlight"]{ background:var(--brand) !important; height:2px; }
.st-key-lang_pick button[data-selected="true"], .st-key-lang_pick button[data-selected="true"] *{ background:var(--brand) !important; color:#fff !important; border-color:var(--brand) !important; }
.st-key-lang_pick{ margin-bottom:12px; }
.stTabs [data-baseweb="tab-border"]{ display:none; }
/* 說明文字 */
.kg-lead{ color:var(--muted); font-size:15px; line-height:1.6; margin:0 0 2px; }
/* 標籤（矛盾、過期…） */
.pill{ display:inline-block; font-size:13.5px; font-weight:600; padding:3px 10px; border-radius:999px; border:1px solid; line-height:1.5; }
.pill.red{ color:var(--red); background:var(--red-bg); border-color:var(--red-line); }
.pill.amber{ color:var(--amber); background:var(--amber-bg); border-color:var(--amber-line); }
.pill.green{ color:var(--green); background:var(--green-bg); border-color:var(--green-line); }
.pill.violet{ color:var(--violet); background:var(--violet-bg); border-color:var(--violet-line); }
.pill.gray{ color:var(--gray); background:var(--gray-bg); border-color:var(--gray-line); }
/* 整組判斷 */
.verdict{ border:1px solid var(--line); border-radius:14px; padding:18px 22px; margin:12px 0 12px; background:var(--white); box-shadow:0 1px 3px rgba(16,24,40,.06); }
.verdict.red{ border-color:var(--red-line); }
.verdict.amber{ border-color:var(--amber-line); }
.verdict.green{ border-color:var(--green-line); }
.verdict.violet{ border-color:var(--violet-line); }
.verdict.gray{ border-color:var(--gray-line); }
.verdict-head{ display:flex; align-items:center; gap:12px; margin-bottom:6px; }
.verdict-title{ font-size:20px; font-weight:700; color:var(--ink); }
.verdict p{ margin:0 0 6px; font-size:16.5px; color:var(--ink); line-height:1.7; }
.meta{ font-size:15px; color:var(--muted); }
.meta b{ color:var(--ink); font-weight:600; }
/* 提醒框 */
.note{ display:flex; gap:10px; align-items:flex-start; border-radius:10px; padding:10px 14px; margin:8px 0; font-size:15px; line-height:1.55; border:1px solid; }
.note svg{ flex:none; margin-top:2px; }
.note.amber{ background:var(--amber-bg); border-color:var(--amber-line); color:#7A2E0E; }
.note.red{ background:var(--red-bg); border-color:var(--red-line); color:#912018; }
.note.info{ background:var(--brand-soft); border-color:#D5E0EC; color:var(--brand); }
/* 統計 */
.counts{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; font-size:15px; color:var(--muted); margin:4px 0 12px; }
/* 段落比對卡片 */
.card{ border:1px solid var(--line); border-radius:12px; padding:22px 24px; margin:6px 0 4px; background:var(--white);
  box-shadow:0 1px 2px rgba(16,24,40,.04); }
.card-head{ display:flex; align-items:center; gap:10px; margin-bottom:14px; }
.card-title{ font-size:19px; font-weight:700; color:var(--ink); }
.pair{ display:grid; grid-template-columns:1fr 1fr; gap:18px; }
.side-label{ font-size:14px; color:var(--faint); margin-bottom:8px; line-height:1.5; }
.side-label b{ color:var(--muted); font-weight:600; }
.quote{ background:var(--surface); border:1px solid var(--line); border-radius:10px; padding:12px 16px; font-size:16.5px; line-height:1.7; font-weight:600; color:var(--ink); }
.quote mark{ background:#FFE7C2; color:inherit; padding:2px 3px; border-radius:4px; box-shadow:inset 0 -2px 0 #F5B35B; }
.fields{ display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }
.field{ font-size:13px; color:var(--muted); background:var(--gray-bg); border-radius:6px; padding:2px 8px; }
.field i{ font-style:normal; color:var(--faint); }
.rows{ display:grid; grid-template-columns:104px 1fr; gap:6px 14px; margin-top:12px; padding-top:12px; border-top:1px solid var(--line); font-size:15.5px; line-height:1.6; }
.rows dt{ color:var(--faint); }
.rows dd{ margin:0; color:var(--ink); }
/* 學生問答 */
.answer{ border:1px solid var(--line); border-radius:14px; padding:18px 22px; margin:10px 0 16px; background:var(--white); }
.answer p{ margin:10px 0 0; font-size:16.5px; line-height:1.65; color:var(--ink); }
.h3{ font-size:17px; font-weight:700; color:var(--ink); margin:18px 0 8px; }
.steps{ list-style:none; padding:0; margin:0; counter-reset:s; }
.steps li{ counter-increment:s; display:grid; grid-template-columns:28px 1fr; gap:10px; padding:9px 0; border-bottom:1px solid var(--line); font-size:15.5px; line-height:1.55; }
.steps li:last-child{ border-bottom:none; }
.steps li::before{ content:counter(s); width:24px; height:24px; border-radius:50%; background:var(--brand-soft); color:var(--brand); font-size:12.5px; font-weight:700; display:grid; place-items:center; }
.who{ color:var(--faint); font-size:14px; }
.tag{ display:inline-block; font-size:13px; padding:1px 8px; border-radius:6px; margin-left:6px; border:1px solid; }
.tag.ok{ color:var(--green); background:var(--green-bg); border-color:var(--green-line); }
.tag.check{ color:var(--amber); background:var(--amber-bg); border-color:var(--amber-line); }
.src{ border:1px solid var(--line); border-radius:12px; padding:14px 18px; margin-bottom:8px; background:var(--white); }
.src-label{ font-size:14px; color:var(--faint); margin-bottom:4px; }
.src-text{ font-size:15.5px; line-height:1.6; color:var(--ink); }
.src-tr{ font-size:14.5px; line-height:1.55; color:var(--muted); margin-top:4px; padding-top:4px; border-top:1px dashed var(--line); }
/* 表格 */
.tbl{ width:100%; border-collapse:separate; border-spacing:0; border:1px solid var(--line); border-radius:12px; overflow:hidden; background:var(--white); font-size:15.5px; margin:8px 0; }
.tbl th{ text-align:left; background:var(--surface); color:var(--muted); font-weight:600; font-size:14px; padding:10px 14px; border-bottom:1px solid var(--line); }
.tbl td{ padding:11px 14px; border-bottom:1px solid var(--line); color:var(--ink); vertical-align:top; }
.tbl tr:last-child td{ border-bottom:none; }
.tbl .dim{ color:var(--faint); }
.code{ font-family:ui-monospace,SFMono-Regular,Consolas,monospace; font-size:12px; color:var(--brand); background:var(--brand-soft); padding:1px 7px; border-radius:5px; }
/* 判斷過程 */
.timeline{ list-style:none; margin:6px 0 0; padding:0; }
.timeline li{ display:grid; grid-template-columns:32px 1fr; gap:12px; padding:0 0 14px; position:relative; }
.timeline li::after{ content:""; position:absolute; left:15px; top:30px; bottom:0; width:1px; background:var(--line); }
.timeline li:last-child::after{ display:none; }
.dot{ width:30px; height:30px; border-radius:50%; background:var(--brand); color:#fff; font-size:13px; font-weight:700; display:grid; place-items:center; }
.t-head{ display:flex; gap:8px; align-items:center; flex-wrap:wrap; font-size:16px; font-weight:600; color:var(--ink); padding-top:4px; }
.t-body{ font-size:15px; color:var(--muted); margin-top:2px; line-height:1.55; }
/* Streamlit 元件微調：選單 */
div[data-baseweb="select"] > div{ border-radius:8px !important; border-color:var(--line) !important; background:var(--white) !important; }
label p{ font-size:15px !important; color:var(--muted) !important; }
::selection{ background:#D5E0EC; }
/* 圖示：用 CSS 畫（Streamlit 會把 HTML 裡的 svg 拿掉，所以改放在樣式裡） */
.ico{ flex:none; width:16px; height:16px; margin-top:3px; background-repeat:no-repeat; background-size:16px 16px; }
.i-alert{ background-image:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20width%3D%2224%22%20height%3D%2224%22%20viewBox%3D%220%200%2024%2024%22%20fill%3D%22none%22%20stroke%3D%22%23B54708%22%20stroke-width%3D%222%22%20stroke-linecap%3D%22round%22%20stroke-linejoin%3D%22round%22%3E%3Cpath%20d%3D%22M12%209v4M12%2017h.01%22/%3E%3Cpath%20d%3D%22M10.3%203.9L1.8%2018a2%202%200%20001.7%203h17a2%202%200%20001.7-3L13.7%203.9a2%202%200%2000-3.4%200z%22/%3E%3C/svg%3E"); }
.i-lock{ background-image:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20width%3D%2224%22%20height%3D%2224%22%20viewBox%3D%220%200%2024%2024%22%20fill%3D%22none%22%20stroke%3D%22%23B42318%22%20stroke-width%3D%222%22%20stroke-linecap%3D%22round%22%20stroke-linejoin%3D%22round%22%3E%3Cpath%20d%3D%22M12%203l7%203v5c0%204.5-3%208.3-7%209.5C8%2019.3%205%2015.5%205%2011V6l7-3z%22/%3E%3C/svg%3E"); }
.i-info{ background-image:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20width%3D%2224%22%20height%3D%2224%22%20viewBox%3D%220%200%2024%2024%22%20fill%3D%22none%22%20stroke%3D%22%231D3A5F%22%20stroke-width%3D%222%22%20stroke-linecap%3D%22round%22%3E%3Ccircle%20cx%3D%2212%22%20cy%3D%2212%22%20r%3D%229%22/%3E%3Cpath%20d%3D%22M12%2011v5M12%208h.01%22/%3E%3C/svg%3E"); }
.kg-logo::before{ content:""; width:22px; height:22px; background:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%2024%2024%22%20fill%3D%22none%22%20stroke%3D%22%23FFFFFF%22%20stroke-width%3D%222%22%20stroke-linecap%3D%22round%22%20stroke-linejoin%3D%22round%22%3E%3Cpath%20d%3D%22M14%203H7a2%202%200%2000-2%202v14a2%202%200%20002%202h5%22/%3E%3Cpath%20d%3D%22M14%203v5h5%22/%3E%3Cpath%20d%3D%22M19%208v3%22/%3E%3Ccircle%20cx%3D%2216.5%22%20cy%3D%2216.5%22%20r%3D%223%22/%3E%3Cpath%20d%3D%22M21%2021l-2.2-2.2%22/%3E%3C/svg%3E") no-repeat center/22px; }  /* logo：文件＋放大鏡 */
/* 空狀態、示範按鈕、聊天 */
.empty{ border:1px dashed var(--gray-line); border-radius:14px; padding:20px; background:var(--white); text-align:center; color:var(--muted); font-size:14px; margin:12px 0; }
.empty b{ display:block; color:var(--ink); font-size:15.5px; margin-bottom:4px; }
.demo-label{ font-size:13.5px; color:var(--faint); margin:2px 0 -8px; }
[data-testid="stFileUploaderDropzone"]{ border:1.5px dashed #B9C6D6 !important; background:var(--white) !important; border-radius:12px !important; }
.stButton button{ border-radius:8px; }
[data-testid="stChatMessage"]{ background:transparent; padding:6px 0; }
[data-testid="stChatInput"] textarea{ font-size:15px; }
/* 比對卡片（用 Streamlit 的外框容器，套成跟其他卡片一樣的樣子） */
[class*="st-key-card_"]{ background:var(--white) !important; border:1px solid var(--line) !important;
  border-radius:14px !important; padding:18px 22px 10px !important; box-shadow:0 1px 3px rgba(16,24,40,.06); margin-bottom:6px; }
.card-head{ display:flex; align-items:center; gap:10px; margin:4px 0 2px; }
.st-key-pdfbtn button, [class*="st-key-pdf_"] button{ color:var(--brand) !important; font-weight:600; padding-left:0 !important; }
[data-testid="stDialog"] [role="dialog"]{ border-radius:16px; }
/* 原文預覽 */
.pv-label{ font-size:14px; color:var(--faint); margin:4px 0 8px; }
.pv-label b{ color:var(--ink); }
.pg-label{ font-size:13px; color:var(--faint); margin:6px 0 -6px; }
.st-key-pdfpages{ background:#E9EDF2; border-radius:10px; height:calc(100vh - 300px) !important; min-height:260px; }  /* PDF 捲動區：配合螢幕高度 */
.st-key-pdfpages [data-testid="stElementContainer"]{ align-self:center; width:100% !important; max-width:820px; }  /* 每頁置中 */
.st-key-pdfpages [data-testid="stImage"] img{ box-shadow:0 1px 4px rgba(16,24,40,.12); border:none; }
.pv-title{ font-size:15px; color:var(--muted); margin:0; }
.pv-title b{ color:var(--ink); }
[data-testid="stDialog"] [role="dialog"] > div:first-child{ padding-top:14px; }
[data-testid="stExpander"] details{ border:1px solid var(--line) !important; border-radius:12px !important; }
[data-testid="stExpander"] summary p{ font-size:15.5px !important; color:var(--brand) !important; font-weight:600; }
[data-testid="stImage"] img{ border:1px solid var(--line); border-radius:8px; }
/* ===== 版面：上方標題列＋左側選單＋右下角機器人 ===== */
:root{ --topbar:62px; --side:248px; --gutter:40px;
  --content-max:clamp(1180px, 80vw, 1680px); }   /* 內容最寬多少：螢幕越寬內容越寬，但最多 1680px，太寬一行字會太長 */
.kg-top{ position:fixed; top:0; left:0; right:0; height:var(--topbar); z-index:999991; background:var(--white);
  border-bottom:1px solid var(--line); padding:0 24px 0 0; margin:0; display:flex; align-items:center; justify-content:space-between; }
/* 標題列左邊和側邊欄一樣寬，小字剛好對齊下面內文的左邊 */
.kg-top .kg-brand{ gap:0; min-width:0; }
.kg-top .kg-brand > .kg-logo{ margin-left:20px; }
.kg-top .kg-brand > div:last-child{ min-width:0; }
.kg-top .kg-brand > div:last-child{ display:flex; flex-direction:column; align-items:flex-start !important; text-align:left; gap:2px; padding-left:12px; }   /* 名稱在上、小字在下 */
.kg-top .kg-name{ font-size:17px; font-weight:700 !important; line-height:1.2; }
.kg-top .kg-sub{ font-size:12.5px; line-height:1.3; padding:0; margin:0; border:none; }
.block-container{ padding-top:calc(var(--topbar) + 20px) !important; max-width:var(--content-max); margin-left:auto !important; margin-right:auto !important;
  padding-left:var(--gutter) !important; padding-right:var(--gutter) !important; }   /* 寬螢幕時內容置中，左右留白一樣多 */
[data-testid="stMain"]{ align-items:center !important; }
section[data-testid="stSidebar"]{ top:var(--topbar) !important; height:calc(100vh - var(--topbar)) !important;
  background:var(--white) !important; border-right:1px solid var(--line); width:var(--side) !important; min-width:var(--side) !important; max-width:var(--side) !important; }
section[data-testid="stSidebar"] > div{ width:var(--side) !important; }
section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"]{ padding:20px 12px !important; }
[data-testid="stSidebarCollapseButton"], [data-testid="stSidebarHeader"], [data-testid="stExpandSidebarButton"]{ display:none !important; }
section[data-testid="stSidebar"] [data-testid="stSidebarContent"]{ padding:0 !important; }
.side-title{ font-size:12px; letter-spacing:.08em; color:var(--faint); margin:2px 10px 4px; font-weight:600; }
/* 元件之間的間距縮小一點（Streamlit 預設比較鬆） */
.block-container [data-testid="stVerticalBlock"]{ gap:0.7rem; }
section[data-testid="stSidebar"] [data-testid="stVerticalBlock"]{ gap:0.2rem; }
/* 左側選單按鈕 */
section[data-testid="stSidebar"] [class*="st-key-nav_"] button{ justify-content:flex-start !important; padding:6px 10px !important;
  border-radius:8px !important; border:none !important; min-height:38px; }
section[data-testid="stSidebar"] [class*="st-key-nav_"] button p{ font-size:15px !important; font-weight:600; }
section[data-testid="stSidebar"] [class*="st-key-nav_"] button[kind="tertiary"]{ color:var(--muted) !important; }
section[data-testid="stSidebar"] [class*="st-key-nav_"] button[kind="tertiary"]:hover{ background:var(--surface) !important; color:var(--ink) !important; }
section[data-testid="stSidebar"] [class*="st-key-nav_"] button[kind="primary"]{ background:var(--brand-soft) !important; color:var(--brand) !important; box-shadow:none !important; }
section[data-testid="stSidebar"] [class*="st-key-nav_"] button[kind="primary"] p{ color:var(--brand) !important; font-weight:700; }
section[data-testid="stSidebar"] [class*="st-key-nav_"]{ margin-bottom:0; }
section[data-testid="stSidebar"] [class*="st-key-nav_"] button > div{ justify-content:flex-start !important; width:100%; gap:10px; }   /* 選單文字靠左 */
.side-note{ font-size:12.5px; color:var(--muted); background:var(--surface); border:1px solid var(--line); border-radius:10px; padding:9px 11px; line-height:1.55; margin-top:16px; }
.page-title{ font-size:23px; font-weight:700; color:var(--ink); margin:0; letter-spacing:-0.005em; line-height:1.3; }
/* 右下角的小幫手（浮動按鈕＋彈出聊天視窗） */
.st-key-kgbot{ position:fixed; right:24px; bottom:22px; z-index:999990; width:auto !important; }
.st-key-kgbot button{ border-radius:999px !important; background:var(--brand) !important; color:#fff !important; border:none !important;
  padding:6px 14px !important; min-height:0 !important; box-shadow:0 6px 18px rgba(16,24,40,.20); }
.st-key-kgbot button p{ color:#fff !important; font-size:14px !important; font-weight:700 !important; }
.st-key-kgbot button [data-testid="stIconMaterial"]{ font-size:18px !important; }
.st-key-kgbot button [data-testid="stIconMaterial"]{ color:#fff !important; }
[data-testid="stPopoverBody"]{ width:420px !important; max-width:92vw; max-height:calc(100vh - 150px); overflow-y:auto; padding:16px 18px !important; border-radius:16px !important; }   /* 視窗不超出螢幕 */
[data-testid="stPopoverBody"] [data-testid="InputInstructions"],
[data-testid="stDialog"] [data-testid="InputInstructions"]{ display:none; }   /* 拿掉英文的「Press Enter…」提示 */
[data-testid="stBottom"], [data-testid="stBottom"] > div{ background:var(--page) !important; }   /* 學生問答頁底部輸入區跟頁面同色 */
[data-testid="stBottomBlockContainer"]{ max-width:var(--content-max) !important; margin-left:auto !important; margin-right:auto !important;
  padding-left:var(--gutter) !important; padding-right:var(--gutter) !important; }   /* 輸入框跟上面內容一樣寬、一起置中 */
/* 只用來跑捲動程式的看不見小框，不要佔空間（隱藏後程式照樣會執行） */
[data-testid="stElementContainer"]:has(> [data-testid="stIFrame"][height="1"]),
[data-testid="stElementContainer"]:has(iframe[height="1"]){ display:none !important; }
.st-key-bot_expand button{ padding:4px !important; min-height:0 !important; }
.st-key-bot_expand button [data-testid="stIconMaterial"]{ font-size:20px !important; color:var(--muted); }

.qa-head{ margin:-4px 0 10px; }
.qa-head .bot-sub{ font-size:14px; }
.step-link{ margin-left:10px; font-size:13px; font-weight:700; color:var(--brand) !important; text-decoration:none;
  background:var(--brand-soft); border:1px solid #D5E0EC; border-radius:999px; padding:2px 10px; white-space:nowrap; }
.step-link:hover{ border-color:var(--brand); }
.bot-ask{ font-size:14px; line-height:1.6; color:var(--ink); margin:6px 0 2px; }
.who-chip{ font-size:13px; color:var(--brand); background:var(--brand-soft); border:1px solid #D5E0EC; border-radius:8px;
  padding:5px 10px; margin:0 0 8px; display:inline-block; }
.who-chip span{ color:var(--faint); }
[class*="st-key-askbox_"]{ background:var(--surface); border:1px solid var(--line); border-radius:12px; padding:10px 14px; }
[class*="st-key-askbox_"] [data-testid="stWidgetLabel"] p{ font-size:13px !important; color:var(--muted) !important; }
.bot-hint{ font-size:13.5px; color:var(--faint); margin:2px 0 -6px; }
.bot-tip{ color:#8A5A00; background:#FFF7E6; border:1px solid #F3D9A4; border-radius:8px; padding:6px 10px; margin:2px 0 2px; line-height:1.5; }   /* 提醒改成自己情況的黃色小框 */
/* 小幫手裡的預設問題：像小標籤一樣，點了就直接問 */
[class*="st-key-botq_"] button{ border-radius:999px !important; border:1px solid #D5E0EC !important; background:var(--brand-soft) !important;
  padding:3px 12px !important; min-height:0 !important; }
[class*="st-key-botq_"] button p{ font-size:13.5px !important; color:var(--brand) !important; font-weight:600; }
[class*="st-key-botq_"] button:hover{ border-color:var(--brand) !important; }
.st-key-botqs{ gap:6px !important; }
.bot-head{ display:flex; align-items:center; gap:10px; margin-bottom:6px; }
.bot-head .kg-logo{ width:32px; height:32px; border-radius:8px; }
.bot-head .kg-logo::before{ width:18px !important; height:18px !important; background-size:18px !important; }
.bot-name{ font-size:16.5px; font-weight:700; color:var(--ink); }
.bot-sub{ font-size:13px; color:var(--faint); }
.bubble-u{ margin:8px 0 8px 48px; background:var(--brand); color:#fff; padding:10px 14px; border-radius:14px 14px 4px 14px; font-size:15px; line-height:1.7; }
.bot-body .answer{ padding:14px 16px; margin:6px 0 10px; }
.bot-body .answer p{ font-size:15.5px; }
.bot-body .steps li{ font-size:15px; }
@media (max-width: 768px){ .kg-sub{ display:none; } .st-key-kgbot{ right:14px; bottom:14px; }
  [data-testid="stMain"]{ margin-left:var(--side); width:calc(100vw - var(--side)) !important; max-width:calc(100vw - var(--side)) !important; }   /* 視窗很窄時，選單不要蓋住內容 */
  .block-container{ padding-left:20px !important; padding-right:20px !important; } }
/* 表格裡短的欄位不要斷行 */
.tbl .nw{ white-space:nowrap; }
.rows{ padding-left:0 !important; margin-left:0 !important; }

@media (max-width: 760px){ .pair{ grid-template-columns:1fr; } .kg-env{ display:none; } }
</style>
"""

# 小圖示（線條風格一致，取代 emoji；圖案寫在上面的 CSS 裡）
ICON_ALERT = '<span class="ico i-alert"></span>'
ICON_LOCK = '<span class="ico i-lock"></span>'
ICON_INFO = '<span class="ico i-info"></span>'


# ---------- 1. 資料來源（假資料 / 後端） ----------
@st.cache_data
def load_mock_cases() -> dict:
    cases = {}
    for path in sorted(glob.glob(os.path.join(MOCK_DIR, "case_*.json"))):  # 找出所有 case_XX.json
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        cases[data["case_id"]] = data                                      # 用組別編號當 key 存起來
    return cases


@st.cache_data
def load_mock_qa() -> list:
    path = os.path.join(MOCK_DIR, "qa.json")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def check_documents(files=None, case_id=None) -> dict:
    if DATA_MODE == "backend":
        import system2                                                      # 後端做好之後才會有這個檔案
        return system2.analyze([(f.name, f.getvalue()) for f in files])     # 把上傳的檔案交給後端
    return load_mock_cases()[case_id]                                       # 假資料模式：直接讀那一組


@st.cache_data
def load_mock_cohort() -> list:
    # 示範用：答案會因「系所、入學學年度」不同的題目（修業規則）
    path = os.path.join(MOCK_DIR, "qa_cohort.json")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def mock_cohort_answer(item: dict, profile: dict) -> dict:
    # 示範模式模擬後端：資料不齊就反問；齊了就找那一系、那一年的答案
    if not all(profile.get(k) for k in item["needs"]):
        return {"question": item["question"], "status": "need_info", "error": None, "ask": item["ask"]}
    key = f'{profile["department"]}|{profile["entry_year"]}'
    used = {"department": profile["department"], "entry_year": profile["entry_year"]}
    if key in item["answers"]:
        return {"question": item["question"], "profile_used": used, **item["answers"][key]}
    return {"question": item["question"], "status": "ok", "error": None, "profile_used": used,   # 文件庫沒有那一年的修業規則
            "coverage": "沒有規定",
            "answer": (f'目前文件庫只有資管系的修業規則，還沒有你系上的。各系的畢業門檻不一樣，系統不能拿資管系的規定回答你。'
                       if profile["department"] == "其他系所" else
                       f'文件庫裡還沒有「{profile["department"]}・{profile["entry_year"]} 學年度入學」適用的修業規則，'
                       f'系統不能拿其他年度的版本回答你，因為不同年度入學的畢業門檻可能不一樣。'),
            "sources": [], "outdated_warnings": [],
            "next_steps": [
                {"step": f'到自己系上的網站下載「適用 {profile["entry_year"]} 學年度入學生」的修業規則', "who": "學生本人", "basis": None, "confirmed": False},
                {"step": "看不懂或找不到，直接問系辦", "who": f'{profile["department"]}辦公室' if profile["department"] != "其他系所" else "自己系上的系辦", "basis": None, "confirmed": False}]}


def ask_question(question: str, profile: dict, lang: str = "zh") -> dict | None:
    if QA_MODE == "backend":
        import system2
        return system2.answer(question, profile=profile, lang=lang)
    item = next((q for q in load_mock_cohort() if q["question"] == question), None)
    if item:
        return mock_cohort_answer(item, profile)
    return next((q for q in load_mock_qa() if q["question"] == question), None)  # 假資料只有題庫的題目


# ---------- 2. 共用的小工具 ----------
def esc(text) -> str:
    return html.escape("" if text is None else str(text))  # 文件內容一律轉成純文字，不會被當成網頁程式碼


def highlight(text: str, quotes: list) -> str:
    shown = esc(text)
    for q in quotes or []:                                   # 把 AI 引用的證據在原文裡標底色
        q = esc(q)
        if q and q in shown:
            shown = shown.replace(q, f"<mark>{q}</mark>")
    return shown


def pill(result: str) -> str:
    name, tone = LABEL.get(result, (result or "未知", "gray"))
    return f'<span class="pill {tone}">{esc(name)}</span>'


def note(text: str, tone: str, icon: str) -> str:
    return f'<div class="note {tone}">{icon}<div>{text}</div></div>'


def doc_name(doc_id, docs: dict) -> str:
    d = docs.get(doc_id)
    return f"{esc(doc_id)}　{esc(d['title'])}" if d else esc(doc_id)  # 「R2　輔仁大學學生請假規則」


def show(html_text: str):
    st.html(html_text)  # 直接顯示自己寫的 HTML（不經過 markdown 轉換）


def show_status_error(data: dict) -> bool:
    if data.get("status") == "error":                        # 後端回傳錯誤時，顯示原因，不要讓網頁當掉
        show(note(f"檢查沒有完成：{esc(data.get('error'))}", "red", ICON_ALERT))   # 例如壞掉的 PDF、沒設 API key；後端的訊息已經寫了原因
        return True
    return False


# ---------- 原文預覽：在 PDF 上把引用的句子標出來 ----------
DOC_DIR = "docs"   # 示範模式從這裡找原始 PDF（repo 裡的 docs 資料夾）


def find_pdf(file_name: str) -> bytes | None:
    uploaded = st.session_state.get("uploaded", {})
    nfkc = lambda n: unicodedata.normalize("NFKC", n or "")      # 後端會把檔名的全形字轉半形（NFKC），比對前兩邊都轉
    for name, data in uploaded.items():                         # 使用者剛上傳的檔案
        if nfkc(name) == nfkc(file_name):
            return data
    hits = glob.glob(os.path.join(DOC_DIR, "**", glob.escape(file_name)), recursive=True)  # docs 裡同名的檔案
    if hits:
        with open(hits[0], "rb") as f:
            return f.read()
    return None


@st.cache_data(show_spinner=False)
def render_pdf(pdf: bytes, quotes: tuple, text: str):
    """把整份 PDF 每一頁轉成圖片，系統引用的句子用藍框標出來。
    回傳 (每頁圖片的清單, 標記在第幾頁(從 1 開始，找不到是 None), 標記那一段的特寫圖)"""
    import pymupdf                                              # 讀 PDF 的套件（requirements 裡已經有）
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    quote_keys = [q for q in quotes if q]                        # 第一優先：只框證據句
    text_keys = [t for t in text.split("…") if len(t) >= 6]      # 證據句找不到時，才改框整段原文
    page, rects = None, []
    for keys in (quote_keys, text_keys):
        for p in doc:
            for q in keys:
                rects += p.search_for(q) or p.search_for(q[:12])  # 太長找不到時，用前 12 個字再找一次
            if rects:
                page = p
                break
        if rects:
            break
    crop = None
    if rects:
        # 用深藍色框＋淡藍底標出來（有些學校的 PDF 本身就有黃色螢光標記，用藍色才不會搞混）
        shape = page.new_shape()
        for r in rects:
            shape.draw_rect(r + (-3, -3, 3, 3))
        shape.finish(color=(0.11, 0.23, 0.37), width=1.6, fill=(0.62, 0.76, 0.93), fill_opacity=0.28)
        shape.commit()
        blocks = page.get_text("blocks")                        # 特寫圖：裁掉頁面左右空白，只留標記上下一段
        left = max(min(b[0] for b in blocks) - 12, 0) if blocks else page.rect.x0
        right = min(max(b[2] for b in blocks) + 12, page.rect.x1) if blocks else page.rect.x1
        clip = pymupdf.Rect(left, max(min(r.y0 for r in rects) - 90, 0), right,
                            min(max(r.y1 for r in rects) + 90, page.rect.y1))
        crop = page.get_pixmap(matrix=pymupdf.Matrix(2.2, 2.2), clip=clip).tobytes("png")
    pages = [p.get_pixmap(matrix=pymupdf.Matrix(1.8, 1.8)).tobytes("png") for p in doc]  # 整份文件，每頁一張圖
    if not rects:
        return pages, None, 0.0, None
    frac = (min(r.y0 for r in rects) - page.rect.y0) / page.rect.height  # 藍框在那一頁的多高（0＝頂端，1＝底部）
    return pages, page.number + 1, frac, crop


@st.dialog("原文 PDF", width="large")
def pdf_dialog(side: dict, doc: dict, quotes: tuple):
    # 點「查看原文 PDF」後跳出的視窗：可以從頭到尾看整份原始 PDF，系統引用的句子用藍框標出來
    pdf = find_pdf(doc.get("file", ""))
    if pdf is None:
        show(note("找不到這份文件的 PDF，沒辦法顯示原文。", "info", ICON_INFO))
        return
    with st.spinner("正在打開 PDF…"):
        pages, hit, frac, crop = render_pdf(pdf, quotes, side.get("text", ""))
    where = (f"引用的句子在 <b>第 {hit} 頁</b>（藍框）" if hit
             else "在 PDF 裡找不到引用句的位置（可能是掃描檔或排版斷行）")
    top = st.columns([4, 1], vertical_alignment="center")       # 一行放：文件名稱、頁數、下載按鈕
    top[0].markdown(f'<div class="pv-title"><b>{esc(side.get("doc_id"))}</b>　{esc(doc.get("title", ""))}　·　{esc(side.get("location") or "")}</div>'
                    f'<div class="pv-label" style="margin:2px 0 0">共 {len(pages)} 頁　·　{where}</div>', unsafe_allow_html=True)
    top[1].download_button("下載 PDF", pdf, file_name=doc.get("file") or "document.pdf", mime="application/pdf",
                           icon=":material/download:", width="stretch")
    whole, focus = st.tabs(["整份文件", "只看引用的段落"])
    with whole:
        with st.container(height=440, key="pdfpages"):          # 可以上下捲動，從第一頁看到最後一頁
            for i, png in enumerate(pages, start=1):
                mark = "　← 引用在這頁" if i == hit else ""
                show(f'<div class="pg-label" id="kgpage-{i}">第 {i} 頁{mark}</div>')
                st.image(png, width="stretch")
        if hit:                                                 # 打開時自動捲到藍框的位置
            st.iframe(f"""<script>
              setTimeout(() => {{
                const el = window.parent.document.getElementById("kgpage-{hit}");
                let box = el && el.parentElement;               // 往外找會捲動的那一層（只捲 PDF 區，不動整個視窗）
                while (box && !/(auto|scroll)/.test(window.parent.getComputedStyle(box).overflowY)) box = box.parentElement;
                const img = el.parentElement.parentElement.nextElementSibling;   // 這一頁的圖片
                const h = img ? img.getBoundingClientRect().height : 0;
                if (box) box.scrollTop += el.getBoundingClientRect().top - box.getBoundingClientRect().top + h * {frac:.3f} - 60;
              }}, 400);
            </script>""", height=1)                                     # 看不見的小框，只用來跑這段捲動程式
    with focus:
        if crop:
            st.image(crop, caption=f"第 {hit} 頁的特寫", width="stretch")
        else:
            show(note("在 PDF 裡找不到這段文字的位置。", "info", ICON_INFO))
        fields = "".join(f'<span class="field"><i>{RULE_NAME.get(k, k)}</i> {esc(v)}</span>'
                         for k, v in (side.get("rule") or {}).items() if v)  # Rule Extraction 拆出的欄位
        if fields:
            show(f'<div class="pv-label" style="margin-top:12px">系統從這段拆出的欄位</div><div class="fields">{fields}</div>')


# ---------- 3. 分頁一：文件檢查 ----------
def code_from_name(name: str) -> str:
    return os.path.basename(name).split("_")[0].upper()  # 「S1_2026_….pdf」→ S1（只有示範模式用來找假資料）


def tab_check():
    show('<div class="kg-lead">上傳兩份規定或公告，系統會找出彼此矛盾、過期或寫得模糊的地方，每個判斷都附原文證據。</div>')
    files = st.file_uploader("上傳文件（PDF，請選 2 份，可以一次選兩個）", type=["pdf"], accept_multiple_files=True)
    if st.button("開始檢查", type="primary", disabled=not files):       # 沒有上傳檔案時按鈕是灰的
        if len(files) != 2:                                             # 後端一次只比兩份（system2.analyze 只收 2 份）
            show(note(f"請上傳剛好 2 份文件，系統一次比對兩份（你現在選了 {len(files)} 份）。", "amber", ICON_ALERT))
        else:
            st.session_state["uploaded"] = {f.name: f.getvalue() for f in files}  # 留著做原文預覽
            if DATA_MODE == "backend":
                with st.spinner("檢查中，需要幾分鐘（AI 要逐段拆規定再比對），請不要關掉這一頁…"):
                    st.session_state["check_data"] = check_documents(files=files)
            else:
                # 示範模式沒有真的 AI，只能用檔名找出對應的假資料（真正的系統不看檔名）
                codes = {code_from_name(f.name) for f in files}
                hit = next((c for c in load_mock_cases().values()
                            if {d["doc_id"] for d in c["documents"]} == codes), None)
                if hit:
                    st.session_state["check_data"] = hit
                else:
                    have = "、".join(" + ".join(d["doc_id"] for d in c["documents"]) for c in load_mock_cases().values())
                    show(note(f"示範模式只準備了這幾組的結果：{esc(have)}。可以改上傳這幾組，或直接點下面的示範。", "info", ICON_INFO))

    if DATA_MODE == "mock":                                       # 不想上傳檔案的人，直接看示範
        cases = load_mock_cases()
        show('<div class="demo-label">沒有檔案？直接看示範：</div>')
        with st.container(horizontal=True, gap="small"):         # 按鈕排成一排、靠左
            for no, c in cases.items():
                if st.button(f"第 {no} 組　" + " vs ".join(d["doc_id"] for d in c["documents"]), key=f"demo_{no}"):
                    st.session_state["check_data"] = c
                    st.session_state["uploaded"] = {}             # 看示範時，原文改從 docs 資料夾讀

    data = st.session_state.get("check_data")
    if not data:                                                  # 還沒檢查時，告訴使用者可以做什麼
        show('<div class="empty"><b>還沒有檢查結果</b>上傳兩份文件後按「開始檢查」，結果會顯示在這裡。</div>')
        return
    if show_status_error(data):
        return
    render_check_result(data)


def upload_labels(data: dict) -> dict:
    """網頁上傳的文件，工具會編 D1、D2…而且一直往上加（上傳第 9 次就變 D17、D18），畫面上改成「文件A」「文件B」"""
    ids = [d.get("doc_id") for d in data.get("documents", [])]
    if len(ids) != 2 or not all(isinstance(i, str) and re.fullmatch(r"D\d+", i) for i in ids):
        return {}                                                # 示範資料（R、S 代號）不用改
    return dict(zip(ids, ("文件A", "文件B")))


def relabel(obj, names: dict):
    """把結果裡所有文字的 D 代號換成文件A／B（doc_id 欄位也一起換，左右對應才不會亂）"""
    if not names:
        return obj
    if isinstance(obj, str):
        return re.sub(r"(?<![A-Za-z0-9])(D\d+)(?!\d)", lambda m: names.get(m.group(1), m.group(1)), obj)
    if isinstance(obj, list):
        return [relabel(x, names) for x in obj]
    if isinstance(obj, dict):
        return {k: v if k == "file" else relabel(v, names) for k, v in obj.items()}   # 檔名不動：查看原文 PDF 要靠它找檔案
    return obj


def render_check_result(data: dict):
    data = relabel(data, upload_labels(data))                    # 只改顯示，不改存起來的結果
    docs = {d["doc_id"]: d for d in data.get("documents", [])}   # 用代號查文件資料
    fv = data.get("final_verdict") or {}
    name, tone = LABEL.get(fv.get("result"), ("未知", "gray"))

    parts = [f'<div class="verdict {tone}"><div class="verdict-head">{pill(fv.get("result"))}'
             f'<span class="verdict-title">整組判斷：{esc(name)}</span></div>',
             f'<p>{esc(fv.get("summary"))}</p>']
    if fv.get("authoritative"):
        parts.append(f'<div class="meta">應以 <b>{doc_name(fv["authoritative"], docs)}</b> 為準'
                     f'　·　依據：{esc(fv.get("authority_basis") or "—")}</div>')
    parts.append("</div>")
    in_cards = {w for f in data.get("findings", []) for w in f.get("warnings", [])}
    parts += [note(esc(w), "amber", ICON_ALERT) for w in fv.get("warnings", [])
              if w not in in_cards]                              # 整組層級的提醒；各筆的提醒只放在那張卡片裡，不重複
    parts += [note(f"{esc(d['doc_id'])} 裡偵測到要求系統改變判斷的文字，系統已忽略，不會照做。", "red", ICON_LOCK)
              for d in docs.values() if d.get("injection_detected")]            # 文件裡藏了指令
    show("".join(parts))                                         # 整組最終判斷＋提醒，放在同一塊

    findings = data.get("findings", [])
    if not findings:
        if "內容相同" in (fv.get("summary") or ""):                # 同一份文件上傳兩次：上面的摘要已經說明了，不用再顯示「找不到段落」
            return
        show(note("沒有找到需要比對的段落：兩份文件可能主題不同，或沒有可以比對的條文。", "info", ICON_INFO))
        return
    counts = "".join(pill(k) + f'<span>{n}</span>' for k in LABEL
                     if (n := sum(f.get("result") == k for f in findings)))      # 只列有出現的結果
    show(f'<div class="counts">共 {len(findings)} 筆段落比對　{counts}</div>')

    order = list(LABEL)
    ranked = sorted(findings, key=lambda f: order.index(f["result"]) if f.get("result") in order else 99)
    issues = [f for f in ranked if f.get("result") != "Consistent"]
    same = [f for f in ranked if f.get("result") == "Consistent"]
    if not issues or not same:                                   # 全部一致、或沒有一致的：照順序全部顯示
        for n, f in enumerate(ranked):
            render_finding(f, docs, n)
        return
    for n, f in enumerate(issues):                               # 有問題的放上面
        render_finding(f, docs, n)
    with st.expander(f"另外 {len(same)} 筆比對結果一致（點開看）"):  # 一致的收起來，畫面先看到重點
        for n, f in enumerate(same, start=len(issues)):
            render_finding(f, docs, n)


def render_finding(f: dict, docs: dict, n: int):
    with st.container(border=True, key=f"card_{n}"):             # 一筆段落比對＝一張卡片（key 讓 CSS 找得到它）
        show(f'<div class="card-head">{pill(f.get("result"))}<span class="card-title">{esc(f.get("topic"))}</span></div>')
        cols = st.columns(2, gap="medium")
        for col, key in zip(cols, ("a", "b")):                   # 左右兩份文件
            s = f.get(key, {})
            d = docs.get(s.get("doc_id"), {})
            with col:
                show(f'<div class="side-label"><b>{esc(s.get("doc_id"))}</b>　{esc(d.get("title", ""))}　·　{esc(s.get("location") or "")}</div>'
                     f'<div class="quote">{highlight(s.get("text", ""), f.get("evidence_quotes"))}</div>')
                quotes = tuple(q for q in f.get("evidence_quotes", []) if q in s.get("text", ""))
                if st.button("查看原文 PDF", key=f"pdf_{n}_{key}", icon=":material/picture_as_pdf:", type="tertiary"):
                    pdf_dialog(s, d, quotes)                     # 跳出視窗看原始 PDF
        rows = ""
        if f.get("authoritative"):
            rows += f'<dt>以哪份為準</dt><dd>{doc_name(f["authoritative"], docs)}（{esc(f.get("authority_basis") or "—")}）</dd>'
        rows += f'<dt>理由</dt><dd>{esc(f.get("reason"))}</dd><dt>建議</dt><dd>{esc(f.get("suggestion"))}</dd>'
        warn = "".join(note(esc(w), "amber", ICON_ALERT) for w in f.get("warnings", []))
        show(f'<dl class="rows">{rows}</dl>{warn}')


# ---------- 4. 分頁二：學生問答（聊天介面） ----------
def find_answer(question: str):
    profile = qa_profile()
    if QA_MODE == "backend":
        return ask_question(question, profile, st.session_state.get("qa_lang", "zh")), None
    bank = [q["question"] for q in load_mock_cohort()] + [q["question"] for q in load_mock_qa()]
    if question in bank:
        return ask_question(question, profile), None
    close = difflib.get_close_matches(question, bank, n=1, cutoff=0.35)  # 示範模式：找題庫裡最像的題目
    if not close:
        return None, None
    data = ask_question(close[0], profile)
    adapted = adapt_numbers(question, close[0], data)            # 學生改了年級、學分數、天數 → 照同一條規定重算
    return (adapted, None) if adapted else (data, close[0])


def adapt_numbers(question: str, matched: str, data: dict | None) -> dict | None:
    """示範模式：題庫裡有三題帶數字的題目（停修學分、公假天數、幾年級最少修幾學分）。
    學生把數字改掉時，照同一條規定用學生的數字重算答案；不是這三題、或讀不到數字就回傳 None（照原本的做法）。"""
    if not data or data.get("status") != "ok":
        return None
    d = json.loads(json.dumps(data, ensure_ascii=False))        # 複製一份，不要改到快取的假資料
    d["question"], d["adapted"] = question, True
    if "停修" in matched:                                        # R5 第十五條：停修後不得少於 9 學分
        now = re.search(r"修\s*(\d+)\s*學分", question)
        drop = re.search(r"停修[^\d]*(\d+)\s*學分", question)
        if not (now and drop):
            return None
        now, drop = int(now.group(1)), int(drop.group(1))
        left = now - drop
        if left >= 9:
            d["answer"] = (f"可以。選課辦法（R5）第十五條規定，學士班學生停修後修習學分總數不得少於 9 學分；停修課程的學分不計入當學期修習學分（第十六條）。"
                           f"{now} 學分停修 {drop} 學分後還有 {left} 學分，沒有低於下限。另外停修每學期以一科為限，最晚要在學期考試開始前一個月提出。")
            d["next_steps"] = [{"step": "在學期考試開始前一個月內提出停修申請", "who": "學生本人", "basis": {"doc_id": "R5", "location": "第十四條"}, "confirmed": True},
                               {"step": "經任課教師、系主管同意後送教務處", "who": "任課教師、系主任", "basis": {"doc_id": "R5", "location": "第十四條"}, "confirmed": True}]
        else:
            d["answer"] = re.sub(r"\d+ 學分停修 \d+ 學分後只剩 \d+ 學分", f"{now} 學分停修 {drop} 學分後只剩 {left} 學分", d["answer"])
        return d
    if "公假" in matched and "學務長" in matched:                 # R2 第五條逾 5 日、S1 第四點超過 3 日
        n = re.search(r"(\d+)\s*天", question)
        if not n:
            return None
        n = int(n.group(1))
        keep = [s for s in d["next_steps"] if "不一致" not in s["step"] and "更新" not in s["step"]]  # 去掉講兩份不一致的步驟
        if n <= 3:
            d["coverage"] = "有規定"
            d["answer"] = (f"不需要。學生請假規則（R2）第五條規定，公假由所屬系主任核准，逾 5 日才要送學務長核定；"
                           f"體育學系的注意事項（S1）第四點是超過 3 日才要另陳學務長。{n} 天兩份都不用學務長核准。")
            d["next_steps"] = keep
        elif n > 5:
            d["coverage"] = "有規定"
            d["answer"] = (f"需要。學生請假規則（R2）第五條規定，請假日數逾 5 日者應送學務長核定；"
                           f"體育學系的注意事項（S1）第四點也要求超過 3 日另陳學務長核准，{n} 天兩份的結論一樣。")
            d["next_steps"] = keep + [{"step": "系主任核准後，再送學務長核定", "who": "學務長", "basis": {"doc_id": "R2", "location": "第五條"}, "confirmed": True}]
        else:                                                    # 4、5 天：兩份規定剛好不一樣，照題庫原本的回答
            d["answer"] = d["answer"].replace("所以 4 天", f"所以 {n} 天")
        return d
    if "最少要修" in matched:                                    # R5 第十一條：一到三年級 12 學分、四年級 9 學分
        g = re.search(r"大([一二三四])", question)
        if not g:
            return None
        nth = {"一": "一", "二": "二", "三": "三", "四": "四"}[g.group(1)]
        low = 9 if nth == "四" else 12
        d["answer"] = re.sub(r"學士班第.學年每學期至少要修 \d+ 學分", f"學士班第{nth}學年每學期至少要修 {low} 學分", d["answer"])
        return d
    return None


def answer_html(data: dict, matched: str | None, lang: str = "zh") -> str:
    en = lang == "en"
    parts = []
    if en and QA_MODE != "backend":                               # 示範模式只有事先準備的中文答案
        parts.append(note(UI_EN["mock"], "info", ICON_INFO))
    if matched:                                                   # 示範模式用了最接近的題目，要說清楚
        parts.append(note(f"示範模式沒有即時 AI，以下是題庫中最接近的題目「{esc(matched)}」的回答。", "info", ICON_INFO))
    elif data.get("adapted"):                                     # 示範模式照同一條規定、用學生的數字重算
        parts.append(note("示範模式沒有即時 AI，以下是依題庫裡同一條規定、套用你輸入的數字算出來的回答。", "info", ICON_INFO))
    used = data.get("profile_used")
    role = my_role()
    if role != "student":                                         # 教師、職員：標出是用哪個身分回答的
        lookup = (f'，查的是 <b>{esc(used["department"])}・{esc(used["entry_year"])} 學年度入學學生</b> 的修業規則' if used and not en else
                  f', looking up the rules for <b>{esc(used["department"])} students, entry year {esc(used["entry_year"])}</b>' if used else "")
        parts.append(f'<div class="who-chip">' + (f'Answered for a <b>{esc(role_label(role))}</b>{lookup}'
                     if en else f'以 <b>{esc(role_label(role))}</b> 身分回答{lookup}') +
                     T('<span>（要換身分，到左側「我的身分」修改）</span>', '<span> (change it under "About me" on the left)</span>') + '</div>')
    elif used:                                                    # 這題是依學生的系所、入學年度回答的
        if en:
            parts.append(f'<div class="who-chip">{UI_EN["who"].format(dept=esc(used["department"]), year=esc(used["entry_year"]))}</div>')
        else:
            parts.append(f'<div class="who-chip">依 <b>{esc(used["department"])}・{esc(used["entry_year"])} 學年度入學</b> 的規定回答'
                         f'<span>（不是你的話，到左側「我的身分」修改）</span></div>')
    tone = COVERAGE.get(data.get("coverage"), "gray")
    shown = COVERAGE_EN.get(data.get("coverage"), data.get("coverage")) if en else data.get("coverage")
    parts.append(f'<div class="answer"><span class="pill {tone}">{esc(shown)}</span>'
                 f'<p>{esc(data.get("answer"))}</p></div>')
    parts += [note(f"<b>{esc(w['doc_id'])} {esc(w.get('location') or '')}</b>：{esc(w['note'])}", "amber", ICON_ALERT)
              for w in data.get("outdated_warnings", [])]          # 舊版或不一致文件的提醒
    steps = data.get("next_steps", [])
    if steps:                                                     # 下一步行動
        items = []
        for s in steps:
            b = s.get("basis")
            if s.get("confirmed") and b:
                based = UI_EN["based"].format(doc=esc(b["doc_id"]), loc=esc(b.get("location") or "")) if en \
                    else f'依據 {esc(b["doc_id"])} {esc(b.get("location") or "")}'
                tag = f'<span class="tag ok">{based}</span>'
            else:
                tag = f'<span class="tag check">{UI_EN["general"] if en else "一般做法，請向承辦單位確認"}</span>'  # 沒有文件依據，避免講得像確定的事實
            link = s.get("link") or {}
            url = str(link.get("url") or "")
            go = (f'<a class="step-link" href="{esc(url)}" target="_blank" rel="noopener">{esc(link.get("text") or (UI_EN["go"] if en else "前往"))} ↗</a>'
                  if url.startswith("https://") else "")      # 只接受 https 連結，避免奇怪的網址
            items.append(f'<li><div>{esc(s["step"])}{tag}<div class="who">{UI_EN["ask"] if en else "找："}{esc(s.get("who") or "—")}{go}</div></div></li>')
        parts.append(f'<div class="h3">{UI_EN["steps"] if en else "下一步怎麼做"}</div><ol class="steps">{"".join(items)}</ol>')
    if data.get("sources"):                                       # 回答引用的原文
        old = {(w["doc_id"], w.get("location")) for w in data.get("outdated_warnings", [])
               if w.get("old") or "舊版" in (w.get("note") or "")}   # old 是後端標的；舊資料只能看提醒文字
        old_tag = UI_EN["old"] if en else "舊版，僅供對照"
        srcs = "".join(f'<div class="src"><div class="src-label">{esc(s["doc_id"])}　{esc(s.get("location") or "")}'
                       + (f'<span class="tag check">{old_tag}</span>' if (s["doc_id"], s.get("location")) in old else "")  # 引用的是過期條文時標清楚
                       + f'</div><div class="src-text">{esc(s.get("text"))}</div>'
                       + (f'<div class="src-tr">{esc(s["translation"])}</div>' if en and s.get("translation") else "")  # 原文維持中文，下面附翻譯
                       + '</div>' for s in data["sources"])
        parts.append(f'<div class="h3">{UI_EN["sources"] if en else "引用的規定"}</div>{srcs}')
    return "".join(parts)


def handle_question(question: str, retry: bool = False, shown: bool = False):
    question = question.strip()
    if not question:
        return
    st.session_state["pending"] = None                                      # 問新問題時，取消上一題的反問
    chat = st.session_state["chat"]
    if retry:                                                               # 學生選好身分了：把剛剛的反問換成正式回答
        if chat and chat[-1].get("ask"):
            chat.pop()
    elif not shown:                                                         # shown：問題已經先放進對話了（學生問答頁）
        chat.append({"role": "user", "text": question})                      # 先記下使用者的問題
    data, matched = find_answer(question)
    if data is None:
        st.session_state["chat"].append({"role": "assistant", "html": note(
            T("現在是<b>示範資料</b>，還沒接上真的 AI，所以只能回答準備好的題目（點下面的建議題目試試看）。"
              "等後端完成、接上 AI 之後，就能自由輸入任何問題。",
              "This is <b>demo data</b> without the live AI, so only the prepared questions can be answered."), "info", ICON_INFO)})
    elif data.get("status") == "need_info":                      # 後端說要先知道學生的系所、入學年度
        ask = data["ask"]
        st.session_state["chat"].append({"role": "assistant", "ask": True,                      # 標記這則是反問
                                         "html": f'<div class="answer"><p>{esc(ask["text"])}</p></div>'})
        st.session_state["pending"] = {"question": data.get("question") or question, "asked": question, "ask": ask}  # 等學生選好再回答；asked 是學生自己打的字
        return
    elif data.get("status") == "error":
        st.session_state["chat"].append({"role": "assistant", "html": note(
            T(f"後端出錯：{esc(data.get('error'))}。請稍後再試。", f"Something went wrong: {esc(data.get('error'))}. Please try again."),
            "red", ICON_ALERT)})
    else:
        st.session_state["chat"].append({"role": "assistant", "html": answer_html(data, matched, st.session_state.get("qa_lang", "zh"))})


def ask_profile_form(where: str):
    """機器人反問時，讓學生直接點選系所和入學年度（where 用來區分學生問答頁和小幫手，避免 key 重複）"""
    pending = st.session_state.get("pending")
    if not pending:
        return
    with st.container(key=f"askbox_{where}"):
        picked = {}
        for field in pending["ask"]["fields"]:                  # 每個要問的欄位一排選項
            default = st.session_state["profile"].get(field["key"])
            if my_role() != "student":                          # 教師、職員：選的是要查的學生，不是自己的身分
                default = (st.session_state.get("lookup") or {}).get(field["key"])
            picked[field["key"]] = st.pills(field["label"], field["options"], key=f"ask_{where}_{field['key']}",
                                            default=default if default in field["options"] else None,
                                            format_func=dept_label if field["key"] == "department" else str)
        ready = all(picked.values())
        student = my_role() == "student"
        if st.button(T("用這個身分回答", "Answer for me") if student else T("查這些學生的規定", "Look up these students"),
                     key=f"ask_{where}_go", type="primary", disabled=not ready, icon=":material/check:"):
            if student:
                st.session_state["profile"].update(picked)      # 記住，之後同一類問題就不用再問
                st.session_state["sync_profile"] = True         # 下次畫面更新時，讓左側選單也顯示這個身分
            else:
                st.session_state["lookup"] = picked             # 教師、職員：只用在這一題，不存成自己的身分
            handle_question(pending["question"], retry=True)
            st.rerun()


def save_profile():
    # 左側選單改了身分、系所或年度：存成目前的身分（教師、職員的系所和年度選單不顯示，留著之前的值，切回學生時還在）
    st.session_state["profile"] = {"role": st.session_state.get("prof_role") or "student",
                                   "department": st.session_state.get("prof_dept"),
                                   "entry_year": st.session_state.get("prof_year")}


def profile_box():
    """左側「我的身分」：設定一次，之後問修業規則類的問題就不用再被問"""
    prof = st.session_state["profile"]
    role = prof.get("role") or "student"
    if role != "student":
        label = role_label(role)
    elif prof["department"] and prof["entry_year"]:
        label = T(f'{prof["department"].replace("學系", "系")}・{prof["entry_year"]} 入學',   # 例：企業管理系・113 入學
                  f'{dept_label(prof["department"])} · entered {prof["entry_year"]}')
    else:
        label = T("還沒設定", "Not set")
    with st.popover(label, icon=":material/badge:", width="stretch"):
        show(T('<div class="bot-hint">設定後，問畢業門檻、學分這類「每系、每年度不同」的問題，會直接用你的身分回答。</div>',
               '<div class="bot-hint">Rules like graduation requirements differ by department and entry year. Set yours once and answers will use it.</div>'))
        depts = ["資訊管理學系", "其他系所"]                    # 這堂課是資管系的課，先以資管系為主
        years = ["108", "109", "110", "111", "112", "113", "114"]
        if st.session_state.pop("sync_profile", True):          # 第一次、或在聊天裡選了身分：把選單同步成目前的身分
            st.session_state["prof_role"] = role
            st.session_state["prof_dept"] = prof["department"] if prof["department"] in depts else None
            st.session_state["prof_year"] = prof["entry_year"] if prof["entry_year"] in years else None
        st.segmented_control(T("我是", "I am a"), list(ROLES), key="prof_role", on_change=save_profile, format_func=role_label)
        if (st.session_state.get("prof_role") or "student") != "student":   # 教師、職員：不用設定自己的系所和年度
            show(T('<div class="bot-hint">教師、職員不用設定系所和入學年度。問到修業規則（每系、每年度不同）時，會問你要查哪一系、哪一年入學的學生。</div>',
                   '<div class="bot-hint">Teachers and staff don\'t need a department or entry year. For study rules that differ by department and year, you will be asked which students to look up.</div>'))
            return
        st.selectbox(T("系所", "Department"), depts, placeholder=T("選擇系所", "Choose a department"), key="prof_dept",
                     on_change=save_profile, format_func=dept_label)
        st.selectbox(T("入學學年度", "Entry year (ROC calendar)"), years, placeholder=T("選擇學年度", "Choose a year"),
                     key="prof_year", on_change=save_profile)


def pick_suggestion():
    q = st.session_state.get("suggest")
    if q:
        st.session_state["ask_now"] = q                           # 點了建議題目：先記下來，畫面上顯示「正在查」再回答
    st.session_state["suggest"] = None                            # 清掉選取，下次還能再點


def tab_qa():
    show(f'<div class="bot-head qa-head"><div class="kg-logo"></div><div><div class="bot-name">{T("規定小幫手", "Rules Assistant")}</div>'
         f'<div class="bot-sub">{T("用聊天的方式問學校規定：回答規定、提醒網路上的舊版文件，並告訴你下一步該怎麼做", "Ask about school rules in a chat: get the rule, a warning about old versions online, and what to do next")}</div></div></div>')
    st.session_state.setdefault("chat", [])
    with st.container(key="qachat"):                              # 包起來，讓畫面可以自動捲到最新的問題
        for m in st.session_state["chat"]:                        # 顯示之前的對話
            with st.chat_message(m["role"], avatar=":material/person:" if m["role"] == "user" else ":material/plagiarism:"):
                if m["role"] == "user":
                    st.text(m["text"])
                else:
                    show(m["html"])
        waiting = st.session_state.get("qa_waiting")
        if waiting:                                               # 問題已經顯示了，接著在下面轉圈、等答案
            st.session_state["qa_waiting"] = None                 # 先清掉：就算這次出錯，也不會一直重問
            with st.chat_message("assistant", avatar=":material/plagiarism:"):
                with st.spinner(T("正在查規定、請 AI 整理答案，大約十幾秒…", "Checking the rules and writing the answer, about 10–20 seconds…")
                                if QA_MODE == "backend" else T("查詢中…", "Searching…")):
                    handle_question(waiting, shown=True)
            st.rerun()                                            # 答案好了，重新整理顯示
    scroll_to_last_question("qachat", "[data-testid='stChatMessage']", offset=80)  # 打開時停在最新的問題（扣掉上方標題列的高度）
    if not st.session_state["chat"]:
        show(T('<div class="empty"><b>想問什麼？</b>在下面輸入問題，或點一個建議的題目開始。</div>',
               '<div class="empty"><b>What would you like to ask?</b>Type a question below, or pick a suggested one.</div>'))
    ask_profile_form("qa")                                        # 機器人反問系所、入學年度時，選項顯示在這裡
    ideas = ([q for _, q in BOT_QUESTIONS_EN] if st.session_state.get("qa_lang") == "en"
             else [q["question"] for q in load_mock_cohort()] + [q["question"] for q in load_mock_qa()])
    st.pills(T("試試這些問題", "Try these questions"), ideas, key="suggest", on_change=pick_suggestion)
    prompt = st.chat_input(T("輸入你的問題，例如：請事假需要附證明嗎？", "Type your question, e.g. Do I need proof for personal leave?")) \
        or st.session_state.pop("ask_now", None)
    if prompt and prompt.strip() and not st.session_state.get("qa_waiting"):
        st.session_state["pending"] = None                        # 問新問題時，取消上一題的反問
        st.session_state["chat"].append({"role": "user", "text": prompt.strip()})  # 先讓問題出現在對話裡
        st.session_state["qa_waiting"] = prompt.strip()           # 下一輪再去查答案（畫面先顯示問題和轉圈）
        st.rerun()
    if st.session_state["chat"] and st.button(T("清除對話", "Clear chat")):
        st.session_state["chat"] = []
        st.session_state["pending"] = None
        st.rerun()


# ---------- 5. 分頁三：文件庫 ----------
def tab_library():
    show('<div class="kg-lead">系統目前有的文件。標題、單位、日期都從內文擷取，不看檔名；內文沒寫的就留空，不會自己推測。</div>')
    docs = {}
    if DATA_MODE == "mock":
        for c in load_mock_cases().values():
            for d in c["documents"]:
                docs[d["doc_id"]] = d                            # 同一份文件出現在多組，只留一筆
    else:
        for d in (st.session_state.get("check_data") or {}).get("documents", []):
            docs[d["doc_id"]] = d
        if not docs:
            show(note("先到「文件檢查」上傳文件，這裡就會列出文件資訊。", "info", ICON_INFO))
            return
    levels = st.multiselect("效力層級", LEVEL_ORDER, default=LEVEL_ORDER)
    rows = sorted((d for d in docs.values() if d.get("level") in levels),
                  key=lambda d: (LEVEL_ORDER.index(d["level"]) if d.get("level") in LEVEL_ORDER else 9, d["doc_id"]))
    dim = lambda v, empty="—": esc(v) if v else f'<span class="dim">{empty}</span>'  # 沒有資料就顯示淡灰色
    has_injection = '<span class="pill red">有</span>'
    body = "".join(
        f'<tr><td class="nw"><b>{esc(d["doc_id"])}</b></td><td>{esc(d.get("title"))}</td><td>{dim(d.get("issuer"))}</td>'
        f'<td class="nw">{dim(d.get("level"))}</td><td class="nw">{dim(d.get("date"))}</td><td class="nw">{dim(d.get("term"))}</td>'
        f'<td>{dim(d.get("date_text"), "內文沒有日期")}</td>'
        f'<td class="nw">{has_injection if d.get("injection_detected") else dim(None)}</td></tr>' for d in rows)
    show('<table class="tbl"><thead><tr><th class="nw">代號</th><th>標題</th><th class="nw">發文單位</th><th class="nw">層級</th><th class="nw">日期</th>'
         f'<th class="nw">學年度-學期</th><th>內文的日期寫法</th><th class="nw">藏有指令</th></tr></thead><tbody>{body}</tbody></table>')


# ---------- 6. 分頁四：判斷過程 ----------
def tab_trace():
    show('<div class="kg-lead">「文件檢查」那一組是怎麼判斷出來的：每個 Agent 用了哪個工具、做了什麼。</div>')
    data = st.session_state.get("check_data")
    if not data:
        show('<div class="empty"><b>還沒有可以看的過程</b>先到「文件檢查」上傳文件或點一組示範，這裡就會顯示判斷過程。</div>')
        return
    show(f'<div class="counts">目前顯示：{esc(" vs ".join(d["doc_id"] for d in data.get("documents", [])))}</div>')
    items = []
    for t in data.get("trace", []):
        tool = f'<span class="code">{esc(t["tool"])}</span>' if t.get("tool") else ""  # 用到的 MCP 工具
        items.append(f'<li><div class="dot">{t["step"]}</div><div><div class="t-head">{esc(t["agent"])}{tool}</div>'
                     f'<div class="t-body">{esc(t.get("summary"))}</div></div></li>')
    steps = "".join(items)
    show(f'<ol class="timeline">{steps}</ol>')                   # 一步一步的時間軸

    findings = [f for f in data.get("findings", []) if f.get("checks")]
    if findings:                                                 # Verification Agent 的檢查結果
        yn = lambda v: "是" if v else '<span class="dim">否</span>'
        body = "".join(f'<tr><td>{esc(f.get("topic"))}</td><td>{pill(f.get("result"))}</td>'
                       f'<td>{yn(f["checks"].get("evidence_cited"))}</td><td>{yn(f["checks"].get("label_matches_reason"))}</td>'
                       f'<td>{yn(f["checks"].get("injection_detected"))}</td></tr>' for f in findings)
        show('<div class="h3">每筆判斷的檢查結果</div><table class="tbl"><thead><tr><th>主題</th><th>結果</th>'
             f'<th>理由有引用原文</th><th>標籤和理由一致</th><th>偵測到藏指令</th></tr></thead><tbody>{body}</tbody></table>')


# 英文介面的建議題目（要接上 AI 才答得出來：後端會先翻成中文再搜尋）
BOT_QUESTIONS_EN = [
    ("Proof for personal leave?", "Do I need proof for personal leave?"),
    ("English graduation requirement?", "What is the English graduation requirement?"),
    ("Leave after missing an exam?", "I was sick on the midterm day. Can I still apply for leave after the exam?"),
    ("Official leave for a competition?", "Can I take official leave for an inter-department competition? How many days?"),
    ("Minimum credits as a junior?", "What is the minimum and maximum number of credits per semester for a third-year student?"),
]

# 小幫手的預設問題（點了直接問）。示範模式要挑題庫裡有的題目
BOT_QUESTIONS = [                                                # (按鈕上的短字, 實際送出的完整問題)
    ("事假要附證明嗎？", "請事假需要附證明嗎？"),
    ("英文畢業門檻多少？", "英文畢業門檻是多少？"),
    ("考完才請假來得及嗎？", "期中考當天生病沒去考，考完才請假還來得及嗎？"),
    ("系際盃可以請公假嗎？", "系際盃比賽可以請公假嗎？可以請幾天？"),
    ("大三最少修幾學分？", "大三每學期最少要修幾學分？最多可以修幾學分？"),
]


def chat_box(height: int):
    """可以上下捲動的對話區；打開時自動捲到「最新的問題」，往上捲可以看之前的問答"""
    scroll_to_last_question("botchat", ".bubble-u")
    return st.container(height=height, key="botchat")


def scroll_to_last_question(box_key: str, item_selector: str, offset: int = 8):
    """讓捲動區停在最新的問題（使用者的最後一則訊息）"""
    n = f'{len(st.session_state.get("chat", []))}-{st.session_state.get("bot_big", False)}'  # 對話數或視窗大小一變，就重新捲一次
    st.iframe(f"""<script>/* {n} */ setTimeout(() => {{
        const doc = window.parent.document;
        const box = doc.querySelector('.st-key-{box_key}');
        const items = !box ? [] : [...box.querySelectorAll("{item_selector}")]
            .filter(e => e.classList.contains('bubble-u') || e.querySelector('[data-testid="stText"]'));  // 只挑使用者的訊息
        const last = items[items.length - 1];
        if (!last) {{                                            // 還沒有對話：停在頁面最上面（Streamlit 預設會捲到底）
            if ({str(offset > 8).lower()}) {{
                const top = () => {{ const m = doc.querySelector('[data-testid="stAppScrollToBottomContainer"]'); if (m) m.scrollTop = 0; }};
                top(); setTimeout(top, 600); setTimeout(top, 1500);   // Streamlit 可能晚一點又捲到底，多做幾次
            }}
            return;
        }}
        let el = last.parentElement;
        while (el && !/(auto|scroll)/.test(window.parent.getComputedStyle(el).overflowY)) el = el.parentElement;
        if (el) el.scrollTop += last.getBoundingClientRect().top - el.getBoundingClientRect().top - {offset};
        else last.scrollIntoView({{block: "start"}});            // 沒有捲動框（整頁）就捲整個頁面
    }}, 350);</script>""", height=1)


def all_questions() -> list:
    """小幫手輸入框的建議題目：預設問題＋題庫裡的題目（不重複、照原本順序）"""
    if st.session_state.get("qa_lang") == "en":
        return [q for _, q in BOT_QUESTIONS_EN]
    qs = [q for _, q in BOT_QUESTIONS] + [q["question"] for q in load_mock_cohort()] + [q["question"] for q in load_mock_qa()]
    return list(dict.fromkeys(qs))


GRADES = {1: "大一", 2: "大二", 3: "大三", 4: "大四"}
PERSONAL = re.compile(r"大[一二三四]|\d+\s*(學分|天|日)")      # 題目裡跟「個人情況」有關的字：年級、學分數、天數


def my_grade():
    """依「我的身分」的入學學年度算出現在幾年級（例如 113 學年度入學，115 學年度就是大三）；算不出來回傳 None"""
    year = st.session_state["profile"].get("entry_year")
    if not year or my_role() != "student":                         # 教師、職員沒有年級
        return None
    today = datetime.date.today()
    now = today.year - 1911 - (0 if today.month >= 8 else 1)     # 學年度從 8 月開始：2026 年 12 月是 115 學年度
    return GRADES.get(now - int(year) + 1)                         # 超過大四（延畢）就不自動帶，讓學生自己改


def personalize(q: str) -> str:
    """建議題目裡的年級換成學生自己的年級（有設定入學學年度才換）"""
    grade = my_grade()
    return re.sub(r"大[一二三四]", grade, q) if grade else q


def bot_send():
    q = st.session_state.get("bot_q")
    if q and q.strip():
        if q in all_questions():                                  # 選了建議題目：先放進下面的編輯框，可以改完再送出
            st.session_state["bot_draft"] = q
            st.session_state["bot_edit"] = personalize(q)          # 有年級的題目，先換成學生自己的年級
            st.session_state["pending"] = None                     # 改問別題了：收起上一題的反問選項，畫面才不會太長
        else:                                                     # 自己打的字按 Enter：直接送出
            handle_question(q)
    st.session_state["bot_q"] = None                              # 清空搜尋框


def bot_edit_send():
    q = (st.session_state.get("bot_edit") or "").strip()
    if q:
        handle_question(q)                                        # 送出改好的問題
    st.session_state["bot_draft"] = None


def bot_edit_cancel():
    st.session_state["bot_draft"] = None                          # 不問這題了，回到搜尋框


def bot_input_area():
    """小幫手的輸入區：平常是搜尋框；選了建議題目後變成可以修改的編輯框"""
    if st.session_state.get("bot_draft"):                 # 選了建議題目：放進編輯框，改完再送出
        draft = st.session_state["bot_draft"]
        if not st.session_state.get("bot_edit") or st.session_state["bot_edit"] in (draft, st.session_state.get("bot_auto")):
            st.session_state["bot_edit"] = personalize(draft)   # 還沒改過（或換頁被清掉）→ 依目前的身分重新帶入年級
        st.session_state["bot_auto"] = st.session_state["bot_edit"]  # 記住程式自動帶入的版本，學生改過就不再覆蓋
        if PERSONAL.search(draft):                          # 題目裡有年級、學分數、天數：提醒改成自己的情況
            grade = my_grade()
            tip = "這題有個人情況（年級、學分數、天數），請先改成你自己的再送出。"
            if re.search(r"大[一二三四]", draft):
                tip += (f"年級已依你的入學學年度帶入「{grade}」。" if grade
                        else "還沒設定入學學年度：可以到左邊「我的身分」設定，或直接改題目裡的年級。")
            show(f'<div class="bot-hint bot-tip">{esc(tip)}</div>')
        else:
            show(f'<div class="bot-hint">{T("可以先修改題目，再按送出：", "Edit the question if you like, then send:")}</div>')
        with st.form("bot_edit_form", border=False):
            st.text_input("問題", key="bot_edit", label_visibility="collapsed")
            c1, c2 = st.columns(2, gap="small")
            c1.form_submit_button(T("送出", "Send"), type="primary", width="stretch", on_click=bot_edit_send)
            c2.form_submit_button(T("換一題", "Pick another"), width="stretch", on_click=bot_edit_cancel)   # 回到搜尋框重新找題目
    else:
        # 搜尋框：打字時會跳出含有這些字的題目，選一題會放進編輯框；沒有想要的題目，直接按 Enter 送出自己打的字
        st.selectbox("問題", all_questions(), index=None, key="bot_q", on_change=bot_send,
                     accept_new_options=True, label_visibility="collapsed",
                     placeholder=T("輸入問題（打「請假」會跳出相關題目）", "Type a question (e.g. type \"leave\" to see related ones)"))


# ---------- 右下角的小幫手：不管在哪一頁都可以問 ----------
def floating_bot():
    with st.container(key="kgbot"):                              # key 讓 CSS 把它固定在右下角
        with st.popover(T("問規定", "Ask"), icon=":material/smart_toy:"):
            head, big = st.columns([5, 1], vertical_alignment="center")
            with head:
                show(f'<div class="bot-head"><div class="kg-logo"></div><div><div class="bot-name">{T("規定小幫手", "Rules Assistant")}</div>'
                     f'<div class="bot-sub">{T("問學校規定，告訴你下一步怎麼做", "Ask about school rules and what to do next")}</div></div></div>')
            is_big = st.session_state.get("bot_big", False)
            if big.button("", icon=":material/close_fullscreen:" if is_big else ":material/open_in_full:", key="bot_expand",
                          help=T("縮小視窗", "Smaller") if is_big else T("放大視窗，比較好閱讀", "Larger, easier to read"), type="tertiary"):
                st.session_state["bot_big"] = not is_big         # 切換大小，視窗還是在右下角
                st.rerun()
            if is_big:                                           # 放大：視窗變寬、對話區變高
                show('<style>[data-testid="stPopoverBody"]{ width:min(760px, calc(100vw - 80px)) !important; }'
                     '[data-testid="stLayoutWrapper"]:has(> .st-key-botchat){ height:calc(100vh - 385px) !important; min-height:220px; }'
                     '.st-key-botchat{ height:100% !important; }'
                     '[data-testid="stPopoverBody"]{ max-height:calc(100vh - 100px) !important; }</style>')
            chat = st.session_state.get("chat", [])
            pending = st.session_state.get("pending")
            if pending:                                          # 小幫手反問時：只放問題和選項，不放對話區，才不會太高
                show(f'<div class="bubble-u">{esc(pending.get("asked") or pending["question"])}</div>'
                     f'<div class="bot-ask">{esc(pending["ask"]["text"])}</div>')
                ask_profile_form("bot")
                show(f'<div class="bot-hint">{T("或改問別的問題：", "Or ask something else:")}</div>')
                bot_input_area()                                 # 反問時也能直接問別的，不用先選身分
                return
            if chat:
                with chat_box(240):                              # 整段對話都放進來，可以往上捲看之前的問答
                    for m in chat:
                        if m["role"] == "user":
                            show(f'<div class="bubble-u">{esc(m["text"])}</div>')
                        else:
                            show(f'<div class="bot-body">{m["html"]}</div>')
            asked = {m["text"] for m in chat if m["role"] == "user"}
            bank = BOT_QUESTIONS_EN if st.session_state.get("qa_lang") == "en" else BOT_QUESTIONS
            ideas = [(short, q) for short, q in bank if q not in asked][:2 if chat else 4]  # 問過的不再出現
            if st.session_state.get("bot_draft"):                # 正在改題目時先不放預設問題，視窗才不會太長
                ideas = []
            if ideas:                                            # 預設問題：點一下就直接帶入並送出
                show('<div class="bot-hint">' + (T("也可以問：", "You can also ask:") if chat
                                                 else T("點一題直接問，或在下面自己輸入：", "Pick one, or type your own below:")) + '</div>')
                with st.container(horizontal=True, gap="small", key="botqs"):
                    for i, (short, q) in enumerate(ideas):
                        if st.button(short, key=f"botq_{i}", help=q):
                            handle_question(q)
                            st.rerun()
            bot_input_area()


# ---------- 主畫面 ----------
show(CSS)                                                        # 套用樣式
# 小幫手輸入框的下拉選單：
# 1. Streamlit 內建會把「直接送出自己打的字」寫成英文「Add: …」，改成中文「直接問：…」
# 2. 還沒打字時不要跳出整份題目清單，打了字才顯示相關題目
st.iframe("""<script>
const doc = window.parent.document;
if (!window.parent.__kgBotFix) {
  window.parent.__kgBotFix = true;
  const fix = () => {
    doc.querySelectorAll('[role="option"]').forEach(li => {
      const walker = doc.createTreeWalker(li, NodeFilter.SHOW_TEXT);
      let t; while ((t = walker.nextNode())) {
        if (t.nodeValue.startsWith("Add: ")) t.nodeValue = (window.parent.__kgLang === "en" ? "Ask: " : "直接問：") + t.nodeValue.slice(5);
      }
    });
    const inp = doc.querySelector('.st-key-bot_q input');
    const typing = inp && doc.activeElement === inp;          // 只管小幫手的搜尋框，其他下拉選單不動
    doc.querySelectorAll('[role="listbox"]').forEach(lb => {
      // 整個白色下拉框（Streamlit 1.4x 以後是 stSelectboxVirtualDropdown；舊版是 baseweb 的 popover）一起藏，不能只藏裡面的清單
      const pop = lb.closest('[data-testid="stSelectboxVirtualDropdown"]') || lb.closest('[data-baseweb="popover"]') || lb;
      pop.style.visibility = (typing && !inp.value.trim()) ? "hidden" : "";
    });
  };
  new MutationObserver(fix).observe(doc.body, {childList: true, subtree: true, characterData: true});
  doc.addEventListener("input", fix, true);                    // 每打一個字就重新判斷要不要顯示
  doc.addEventListener("focusin", fix, true);
}
</script>""", height=1)
st.session_state.setdefault("chat", [])
st.session_state.setdefault("pending", None)                     # 機器人正在等學生回答的反問
st.session_state.setdefault("profile", {"role": "student", "department": None, "entry_year": None})  # 身分（學生／教師／職員）、學生的系所、入學年度
with st.sidebar:                                                 # 語言放最上面：學生問答、小幫手、選單會跟著切換
    pick = st.segmented_control("語言 Language", list(LANGS), default="中文", key="lang_pick")
st.session_state["qa_lang"] = LANGS.get(pick or "中文", "zh")    # 沒選（再點一次會取消）就當中文
st.iframe(f'<script>window.parent.__kgLang = "{st.session_state["qa_lang"]}";</script>', height=1)
env = ('<span class="kg-env">示範資料</span>' if DATA_MODE == "mock" and QA_MODE == "mock"
       else '<span class="kg-env">問答為示範資料</span>' if QA_MODE == "mock" else "")   # 右上角標示哪些還是假資料
show(f'<div class="kg-top"><div class="kg-brand"><div class="kg-logo"></div>'
     f'<div><div class="kg-name">KnowledgeGuard AI</div><div class="kg-sub">{T("學校規定查核助手：找出矛盾、提醒舊版、告訴你下一步", "School rules checker: finds conflicts, flags old versions, tells you what to do next")}</div></div></div>{env}</div>')

PAGE_EN = {"文件檢查": "Document check", "學生問答": "Student Q&A", "文件庫": "Document library", "判斷過程": "How it decided"}
PAGES = [                                                        # 左側選單：(名稱, 圖示, 頁面函式)
    ("文件檢查", ":material/fact_check:", tab_check),
    ("學生問答", ":material/forum:", tab_qa),
    ("文件庫", ":material/library_books:", tab_library),
    ("判斷過程", ":material/account_tree:", tab_trace),
]
st.session_state.setdefault("page", "文件檢查")
with st.sidebar:
    show(f'<div class="side-title">{T("功能", "Features")}</div>')
    for name, icon, _ in PAGES:                                  # 每個功能一顆按鈕，目前這頁用深色
        current = st.session_state["page"] == name
        if st.button(T(name, PAGE_EN[name]), key=f"nav_{name}", icon=icon, width="stretch",
                     type="primary" if current else "tertiary"):
            st.session_state["page"] = name
            st.rerun()
    show(f'<div class="side-title" style="margin-top:14px">{T("我的身分", "About me")}</div>')
    profile_box()
    if DATA_MODE == "mock" and QA_MODE == "mock":
        show('<div class="side-note">目前是<b>示範資料</b>：畫面照後端格式寫好，不是 AI 即時判斷。後端完成後就能上傳任何文件、自由提問。</div>')
    elif QA_MODE == "mock":
        show('<div class="side-note"><b>文件檢查</b>會即時用 AI 判斷；<b>學生問答</b>目前是示範資料，只回答題庫裡準備好的題目。</div>')

title = st.session_state["page"]
page = next(fn for name, _, fn in PAGES if name == title)
show(f'<div class="page-title">{T(title, PAGE_EN[title])}</div>')
if title != "學生問答" and st.session_state["qa_lang"] == "en":      # 這幾頁給行政人員用，內容維持中文
    show(note("This page is available in Chinese only. Student Q&A and the Ask button are fully in English.", "info", ICON_INFO))
page()                                                           # 顯示選到的那一頁
if title != "學生問答":
    floating_bot()                                               # 學生問答頁本身就是聊天，不用再放小幫手