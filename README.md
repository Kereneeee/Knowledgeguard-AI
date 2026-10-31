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
   python -m venv .venv(安裝.venv的指令)
   .venv\Scripts\activate(啟動.venv的指令，如果安裝過後每次進入只需要輸入這行就可以啟動.venv)
   pip install -r requirements.txt(安裝套件們)

2. 進入Streamlit 網頁用的介面測試：
   在終端機輸入streamlit run app.py

3. 設定API Key
   進入streamlit介面後貼上在google ai studio取得的API Key即可開始測試及運算

## API key 說明
AI 判斷需要 API key。目前使用 Google AI Studio 的免費方案（Gemini 模型）。
申請方式：到 Google AI Studio 用 Google 帳號登入，點選建立 API key，然後就會得到一組API key了。
免費額度有每日上限，每個人請申請自己的 key，不要共用，也不要寫進程式碼或上傳到 GitHub。
