# KnowledgeGuard AI — System 1

## 設計說明
System 1 核心流程（Gemini 免費版）。
故意保持簡單、不修錯：AI 犯的錯就是期中 AI Flaw 的素材。

## 檔案說明
- kg_core.py：主程式
- test_docs/：測試用的假文件
- requirements.txt：需要安裝的套件清單
- .gitignore：設定哪些檔案不上傳 GitHub
- .venv/：虛擬環境（不會上傳，每個人自己建）
- results.json：執行結果（不會上傳，執行後自動產生）

## 執行步驟
1. 建虛擬環境並安裝套件：
   python -m venv .venv (這個是安裝.venv)
   .venv\Scripts\activate(安裝過每次只要打這行.venv就會開了)
   pip install -r requirements.txt(安裝套件們)

2. 進入Streamlit介面：
   在終端機輸入streamlit run app.py即可開啟

4. Streamlit介面操作：
   在API Key輸入欄填入申請好的API Key就可以進行比對功能了

## API key 說明
AI 判斷需要 API key。目前使用 Google AI Studio 的免費方案（Gemini 模型）。
申請方式：到 Google AI Studio 用 Google 帳號登入，點選建立 API key，然後就會獲得一組API Key。
免費額度有每日上限，每個人請申請自己的 key，不要共用，也不要寫進程式碼或上傳到 GitHub。