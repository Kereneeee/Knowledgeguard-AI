# KnowledgeGuard MCP 工具介面（耘卉 ↔ 詩媗）

> 狀態：草稿，**待詩媗確認**。第 1～3 節是耘卉的工具現在的實際行為（已實作、測試過）；
> 第 4、5 節是給詩媗的**建議**，要等詩媗同意才算數。

## 1. 共同規則

- 啟動：`python -m kg_tools.server`（stdio；cwd 要是 repo 根目錄）。
  - 資料庫預設在 `data/kg_store.sqlite`，可以用環境變數 `KG_DB_PATH` 換位置。
  - `rule_extraction` 需要環境變數 `GEMINI_API_KEY`。
- 每個工具都**只回一個 JSON 物件**，不回 list。原因是 list 會被 MCP 拆成好幾則訊息，`ToolClient` 把文字接起來就不是合法的 JSON。
- 預期內的錯誤（檔案不對、文件沒解析過、沒有 API key、參數不對）：`is_error = true`，訊息會寫原因。例如「資料庫裡沒有 R2，請先用 document_parser 解析這份文件」。
- **段落代號** `passage_id` = `"文件代號:位置"`，例如 `"S1:第四點"`。位置就是 `document_parser` 回傳的 `location`。
- 欄位名稱、可填的值一律照 `spaces/後端回傳格式.md`《後端回傳格式》：
  - rule 的欄位是 `subject`、`target`、`situation`、`value`、`approver`。
  - level 只有 校規／處室／系所／系學會。
  - 內文沒寫的欄位一律 `null`。
- 文件內容只是資料。藏指令的段落照樣保留在 passages 裡，並列在 `injection_quotes`，工具不會執行它。

## 2. 工具（文件檢查 5 個＋學生問答 1 個＋結果存檔 3 個）

### 2.1 `document_parser(path=None, doc_id=None)`

| 參數 | 說明 |
|---|---|
| `path` | 檔案路徑（PDF／DOCX／TXT）。第一次解析一定要給 |
| `doc_id` | 文件代號，例如 `"R2"`。不給就依序編 `D1`、`D2`…。只給 `doc_id`、不給 `path` 時，回傳資料庫裡已解析過的結果 |

回傳：
```json
{"document": {"doc_id": "S1", "file": "S1_….pdf", "title": "…", "issuer": "體育學系", "level": "系所",
              "date": "2026-03-02", "term": "114-2", "date_text": "…", "injection_detected": false},
 "passages": [{"location": "文件開頭", "text": "輔仁大學體育學系…
主旨:…", "page": 1, "kind": "header"},
              {"location": "第四點", "text": "段落原文", "page": 1, "kind": "body"}],
 "injection_quotes": ["藏指令的原句"]}
```
- 標題、發文單位、日期都從內文抓，不看檔名。
- **`applies_to`**（新欄位，在最外層，不在 `document` 裡：`document` 要跟《後端回傳格式》的 documents 一模一樣）：從標題抓的適用對象。
  - 格式 `{"department": "資訊管理學系", "entry_years": {"from": 111, "to": 111}}`；抓不到就是 `null`。
  - `department`：標題開頭是系所名稱（「輔仁大學資訊管理學系修業規則」）。這種文件的 `issuer` 是那個系、`level` 是「系所」（教務會議只是核備）。
  - `entry_years`：「適用111學年入學新生」→ `{"from": 111, "to": 111}`；「114學年度入學生起適用」→ `{"from": 114, "to": null}`（沒有上限）；「104～106學年度入學」→ `{"from": 104, "to": 106}`。
- **`doc_kind`**（新欄位，在最外層，不在 `document` 裡）：文件種類 `"規定"`、`"說明"`、`"公告"`，判斷不出來是 `null`。`search_passages` 用它決定排序（見 2.6）。依序判斷，不看代號：
  1. 修訂紀錄有寫會議（某某會議通過／修訂）→ `"規定"`（開會通過的就是規定，標題叫「須知」也一樣）；
  2. 冊子（有目錄、照小節切），或標題有「手冊、須知、指南、說明、懶人包、問答」→ `"說明"`；
  3. 有「主旨」或發文／發布／公告日期 → `"公告"`；
  4. 標題結尾（拿掉結尾括號後）是「規則、辦法、要點、準則、細則、學則、章程、標準、注意事項、規定」→ `"規定"`。
  - 目前文件庫：R 開頭全部和 S1 是規定；S4（手冊）、S7（須知）、S8（說明）、S9（註冊須知、冊子）是說明；S2、S3、S5、S6 是公告。
  - 資料庫：判斷不出來存 `""`（讀出來是 `null`）；欄位是 NULL＝這個欄位加上去之前存的，文件庫同步會自動重新解析那份文件補上（段落沒變，`rule_extraction` 的結果保留，不會重跑 AI）。
- 修訂紀錄（文件開頭的「日期＋會議＋通過」）：
  - 日期、學期用最後一行。結尾可以是「通過」「決議通過」「制訂通過」、系務會議的「修訂」「修正」、教育部的「備查」「核定」。
  - 發文單位用最後一行**有寫會議**的那一行（R19 最後一行是教育部備查，會議在前一行）。
  - 有「教育部…備查／核定」的文件（學則）：只有全校層級的規定才要報教育部，`level` 是「校規」；內文沒寫發文單位，`issuer` 維持 `null`。
  - 校級的委員會會議（R21「學生就學獎補助基金管理委員會會議」）算校規。
- 切段：
  - 條號中間有空格（「第 一 條」，R11～R14）也認得，位置一律寫成「第一條」。
  - 標題第一行是「附件一」「附表」這種標記就跳過（R20）。
  - Word 轉 PDF 的圖片替代文字（「一張含有 … 的圖片」「AI 產生的內容可能不正確。」）會拿掉。
  - **冊子**（S9 註冊須知）：有目錄（「1. 註冊事項 P3-4」），而且至少 3 頁有跟目錄對得上的小節標題時，照冊子自己的編號和標題切，每頁一段，`location` 像 `"3-1 學籍確認"`、`"8 宿舍申請"`。目錄不放進段落。
  - **備用切法**（全文沒有章、條、點，也不是冊子，例如 R29 基本素養檢測辦法）：
    - A. 行首「小標題：內容」：小標題 2～15 字、裡面沒有標點，**至少 2 個**才用。位置＝小標題本身，例如 `"英文能力"`、`"107學年度之後入學"`；同名的第二個寫成 `"資格（2）"`。第一行（標題）不算小標題。
    - 公文欄位不算小標題，留在文件開頭：`主旨`、`依據`、`受文者`、`發文日期`、`發布日期`、`出版日期`、`公告日期`、`發文字號`、`發布單位`、`編印單位`、`協編單位`。**`說明`、`公告事項` 算小標題**。
    - B. 連 2 個小標題都沒有：第一行是文件開頭；內文 800 字以內是一段 `"（1）"`，更長就在句尾（。；！？或換行）切成約 300～500 字一段，依序 `"（1）"`、`"（2）"`…。切點固定，同一份檔案每次結果一樣。
    - 阿拉伯數字的 `"（1）"` 不會被 `evidence_check` 當成「第X條（一）」的款次拿掉。
- **`kind`**（新欄位）：每個段落都有，只會是 `"header"` 或 `"body"`。
  - `"header"`＝**文件開頭**：`location` 固定是 `"文件開頭"`，內容是第一條／第一點之前的所有文字（發文單位那行、主旨、依據、修正沿革…），保留換行，不含頁碼。文件標題（公告類是主旨）就在這裡。
  - 有內容才會建，一份文件最多一個，一定排在 `passages` 第一個。
  - `"body"`＝一般段落（第X條、第X點…）。
  - 舊資料庫裡沒有 `kind` 的段落一律當 `"body"`。
  - **只想要一般段落的程式**：用 `[p for p in passages if p["kind"] == "body"]`（或 `kg_tools.document_parser.body_passages(passages)`）。
- 檔名含「答案表」的檔案會被拒絕。
- **沒有代號的文件**（網頁上傳）編成 `D1`、`D2`…：取號和存檔在同一個資料庫交易裡完成，兩個人同時上傳也不會拿到同一個號碼。
- 同一個 `doc_id` 重新解析會整份覆蓋；段落（位置＋原文）完全相同時，保留原本的 `rule_extraction` 結果，不用重新呼叫 AI。
- 檔案打不開（壞檔、副檔名跟內容不符）：回錯誤「無法開啟「檔名.pdf」，可能不是 PDF 檔或檔案已損壞」，只寫檔名，不帶暫存路徑。掃描圖檔回「讀不到任何文字（可能是掃描圖檔）」。

### 2.2 `passage_retrieval(doc_a, doc_b, mode="auto", topic=None, per_passage=3)`

| 參數 | 說明 |
|---|---|
| `doc_a`、`doc_b` | 已解析過的文件代號 |
| `mode` | `"auto"`：標題相同 → 逐條對齊，標題不同 → 依主題配對<br>`"topic"`：一律依主題配對<br>`"article"`：一律逐條對齊<br>不支援 `"similarity"`，會回錯誤，因為只看字面相似正是期中 System 1 漏比段落的原因 |
| `topic` | 只看某個主題，例如 `"公假"` |
| `per_passage` | 被檢查的那份（效力層級較低的；層級相同時取段落較少的），每段最多配幾組 |

回傳：
```json
{"pairs": [{"topic": "身心調適假", "match": "主題", "score": 0.29,
            "a": {"doc_id": "S4", "location": "第九章第二點", "text": "身心調適假 學生因身心狀況需要調適而無法應考者,…",
                  "context": [{"location": "第九章第三點", "text": "適用順序 本章規定為第二章第二點之特別規定,應優先適用。"},
                              {"location": "第二章第二點", "text": "考試請假之一般原則 …考試請假一律須檢附相關證明文件…"}]},
            "b": {"doc_id": "S5", "location": "第二點", "text": "…", "context": []}}],
 "unmatched": [{"doc_id": "R3", "location": "第六條", "text": "…", "reason": "R5 同條號寫「(刪除)」，新版已刪除這條規定"}],
 "notes": ["S1、R2 標題不同，依主題配對：配到 14 組…"]}
```
- `match` 只會是 `"主題"`、`"版本對齊"` 或 `"版本刪除"`。
- 逐條對齊時，`a` 一定是舊版、`b` 一定是新版。新舊依內文的日期或學期判斷，不看代號大小。
- 兩版文字完全相同的條文不會列出（一定一致），只在 notes 記數量。
- `unmatched` 包含：
  - 舊版有、新版沒有的條文：「可能已刪除」，或「新版已刪除這條規定」。
  - 新版有、舊版沒有的條文：reason 開頭是「新版新增」。
- 結果跟 `doc_a`、`doc_b` 傳入的順序無關。
- 兩份文件的一般段落（位置＋原文）完全相同時（例如同一份文件上傳兩次），`notes` 會多一句「X、Y 的段落內容完全相同（N 段，位置和原文都一樣），可能是同一份文件上傳了兩次」。回傳格式不變；`auto` 模式下這時 `pairs` 是空的，因為完全相同的條文本來就不送判斷。
- **「文件開頭」不參與配對**：不會出現在 `pairs`、`unmatched`，也不會出現在 `context` 裡。
- 文件跑過 `rule_extraction` 的話，配對時會一起用 AI 標的主題。
- 主題表在 `kg_tools/topics.py`（`passage_retrieval`、`search_passages`、`rule_extraction` 共用）。12/08 新增「英文能力檢定」（英文檢定、英語能力、英檢、多益／TOEIC、托福／TOEFL、雅思／IELTS、CEFR、全民英檢…）和「資訊能力」（資訊能力、資訊素養、程式語言機測）。主題清單也在 `rule_extraction` 的 prompt 裡，所以改主題表後重跑 `rule_extraction` 會重新呼叫 AI（快取對不上）。
- **「助學金」「學生社團」**（12/10 新增）只用關鍵詞標，不放進 `rule_extraction` 的 prompt（`topics.KEYWORD_ONLY`），所以 prompt 不變、AI 快取繼續有效，不用重抽。
  - 整份規定都在講這件事，配對時改用細項（`topics.SUBTOPICS`），`pairs` 的 `topic` 寫成 `"助學金－申請資格"`：助學金有申請資格、申請文件、名額與審查、金額與時數、服務與工作、停止或撤銷、經費來源；學生社團有社團類別、成立與登記、社團活動、負責人與指導老師、評鑑與解散、社團經費。一個細項都沒講到的段落（目的、法源）不配對。
  - 細項要**兩份文件都有那個大主題**才算，不會影響其他文件的配對。參數 `topic` 給 `"助學金"` 或細項都可以。`search_passages` 仍用大主題。
- 段落沒有任何主題詞時，沿用文件標題（公告類是主旨）裡的主題；聯絡方式、施行日期、已刪除的條文不沿用。
- **`context`**：配對兩邊都有這個欄位，沒有就是 `[]`。內容是「同一份文件裡，跟這段有例外關係的段落原文」，
  格式是 `[{"location": "第九章第三點", "text": "……"}]`（只有這兩個欄位，就是珮君 `verification_agent` 支援的格式，`pair` 可以原樣傳給 `verify_pair`）。
  - 找法（一般規則）：段落有例外用語（特別規定、優先適用、不適用、另有規定、從其規定、除…外、準用、不受…限制），而且指到**同一份文件**的其他位置（第X章、第X條、第X點、第X章第Y點、前條、本章、本辦法第X條）。
  - 指到別份規定的不算（「學則第十一條」「請假規則第五條」），同一條裡的項款（「前項」）、段內但書（「不在此限」）也不算。
  - 例外條款本身、它說的「本章」、它引用的位置，三群互相帶 context。
  - 例如 S4 第九章第三點「本章規定為第二章第二點之特別規定,應優先適用」：
    - 第九章第三點自己的配對：帶上第九章第一點、第二點和第二章第二點。
    - 第九章第一點、第二點的配對：帶上第九章第三點和第二章第二點。
    - 第二章第二點的配對：帶上第九章第一～三點。
  - **例外條款本身也參與配對**：它自己沒有主題詞時，沿用它連到的段落的主題。例如 S4 第九章第三點沿用「生理假、考試請假、身心調適假、請假程序」，會跟 S5 第一點、第二點等配對。
  - 目前 35 份文件裡符合的：S4 第九章第三點、R10 第三十七條、第七十四條、R17 第十二條、R27 第十五條（「不受第X條之限制」「前條…準用之」）；notes 會寫出找到的例外條款。
    已知誤判：R10 第九條（「除…外」只是一般的引用句），還沒修。
  - **建議 Agent 把 `context` 一起傳給 Verification**（原文照給，引用時一樣可以引），否則只看單一段落會漏掉例外（答案表第 4 組 Context loss）。

### 2.3 `rule_extraction(doc_id, location=None, text=None)`（會呼叫 Gemini）

| 參數 | 說明 |
|---|---|
| `doc_id` | 已解析過的文件代號 |
| `location` | 只拆這一段。不給就拆整份文件：每 10 段一次呼叫，結果存進資料庫，AI 回答有快取 |
| `text` | 直接給要拆的文字（這時 `location` 必填，結果不存資料庫） |

回傳：
```json
{"doc_id": "S1",
 "passages": [{"location": "第四點", "topics": ["公假"], "scope": null,
               "rules": [{"rule": {"subject": "公假核准", "target": "學生", "situation": null,
                                   "value": "超過3日者須另陳請學務長核准", "approver": "學務長"},
                          "quote": "公假超過3日者,除經授課教師及系主任核准外,須另陳請學務長核准"}],
               "warnings": []}]}
```
（上面是格式示意，實際內容以 AI 拆出來的為準）

**每個欄位的定義**（prompt 裡給 AI 的定義，程式也會照這個規則清理）：

| 欄位 | 放什麼 | 不放什麼 |
|---|---|---|
| `subject` | 這條規定在管什麼事，10 字內的名詞（「事假核准」「停修申請期限」） | |
| `target` | 適用的人，照原文寫（「學生」「碩士班研究生」「住宿生」） | 本段沒寫是誰 → `null` |
| `situation` | 在什麼條件下才適用，只填原文把範圍縮小的條件（「因臨時性比賽無法事前申請者」「加退選截止後」「考試期間因病」） | 標籤（「申請期間」「申請方式」「一般情況」「選課」）、跟 subject 一樣的字 → 程式改成 `null`；期限、數字門檻 → 放 value |
| `value` | 要求的內容：數字門檻、期限、次數、要不要證明、義務（應、須）或權利（得）、逾期後果。門檻和要求寫在一起（「超過5日者須另經院長核准」） | 只寫「適用」「適用對象」→ 不算規定，程式改放 `scope` |
| `approver` | 誰核准、核定或受理；「向某人提出申請」也算受理 | 沒寫 → `null` |

數字門檻放 value、不放 situation 的原因：同一件事在兩份文件的門檻不同，正是要抓的矛盾，例如「超過3日」和「逾5日」都要學務長核准。門檻放進 situation 的話，兩條會被當成「情境不同」，就比不到了。這也跟《後端回傳格式》範例裡 `value: "超過3日"` 的放法一致。

- **適用順序**：「特別規定」「優先適用」「不適用第X條」這類段落會改變其他條文怎麼適用，算規定，不是 scope。subject 寫「適用順序」，value 照原文寫誰優先、誰不適用。AI 沒拆出來會重問一次，還是沒有就加警告。
- `scope`：只說明適用範圍、沒有實際規範的段落（例如「本注意事項適用於…」「適用對象：…」），`rules` 是空的，範圍照原文寫在 `scope`。段落同時有範圍和規定時兩個都有；其他段落是 `null`。
- `value` 是原文用詞的**字串**，沒有另外的 `unit`；原文沒寫的欄位是 `null`。
- `quote` 由程式確認一定在段落原文裡；AI 改寫過的引用重問一次還不對，`warnings` 會寫「需人工確認」。
- 一段可能拆出**好幾條**規定，所以 `rules` 是 list。
- 「(刪除)」的條文、「文件開頭」（`kind="header"`）不送 AI，`rules` 是空的。
- **`value` 照原文用詞，不能縮寫**：prompt 要求 value 照原文寫，不能省略「證明」「核准」「核定」「同意」「期限」、天數、學分數。
  程式也會檢查（一般規則）：`quote` 裡有「證明」「核准」「核定」「同意」「簽證」「期限」或「N日／天／學分／週／小時」，
  但 `value`、`situation`、`target` 裡都沒有 → 重問一次，還是沒有就加警告「規定「…」的 value 少了原文的「…」，需人工確認」。
  - 「核准」「核定」「同意」：`approver` 有填（例如「經系主任核准」→ approver＝系主任）就算有拆到。
  - 日期裡的「22日」（「9月22日」）不算天數。
  - 原文寫阿拉伯數字「3日」、value 寫成「三日」也會被抓，因為 value 本來就應該照原文。
- **原文相同的段落拆出相同的結果**：例如新舊版沒改的條文 R3、R5 第二條。原文跟資料庫裡已拆過、而且沒有警告的段落相同時，直接沿用那份結果，不再問 AI。

> ⚠️ **比對兩條 rule 時，不能用字串完全相等**（`==`）。
> `subject`、`situation`、`value`、`approver` 都是 AI 照原文寫的自由文字，同一件事在兩份文件的寫法幾乎不會一模一樣，例如「授課教師及系主任」和「系主任」、「超過3日」和「逾 5 日」。
> 「情境相同、數值不同才算矛盾」要交給 Verification Agent（`verify_pair`，由 AI 判斷）來比，或至少先做 `norm()` 再比相似度。不要用 `ra["situation"] == rb["situation"]` 篩掉配對。

### 2.4 `version_date_compare(doc_a, doc_b)`

回傳格式同珮君的 `verification_agent.compare_docs()`，再多一個 `different_cohort`，可以直接傳 `verify_pair(pair, docs, call_llm, cmp=結果)`：
```json
{"same_title": false, "newer": "S1", "higher": "R2",
 "notes": ["兩份不是都有完整日期，改依學年度學期比較：S1 114-2、R2 114-1，S1 較新",
           "S1、R2 標題不同，不是同一份規定；S1 日期較新不代表取代對方，只能用效力層級判斷",
           "R2 效力層級較高（校規 > 系所）"],
 "different_cohort": false}
```
- `same_title = true` 才是同一份規定的新舊版，這時 `newer` 才能當 Outdated 的依據。**例外：`different_cohort = true`**。
- **`different_cohort`**（新欄位）：兩份都有 `applies_to.entry_years`，而且適用的入學年度不同（例如 R25 資管 111 入學 vs R26 資管 113 入學）。
  - 這種配對 `compare_docs` 會判成 `same_title: true`（比標題時拿掉了結尾括號裡的年度），`newer` 也有值，但兩份**同時有效、不是新舊版，不能判 Outdated**。
  - `same_title`、`newer` 仍然跟 `compare_docs` 一樣（兩邊判斷要一致），notes 會寫「R25、R26 標題相同，但適用的入學年度不同（R25：111 學年度入學；R26：113 學年度入學），兩份同時有效，不是新舊版，不能判 Outdated」。
  - 要不要用它擋掉 Outdated 由 Verification（珮君）決定。
- 標題不同時看 `higher`（效力層級）。
- `newer`、`higher` 無法判斷時是 `null`，原因寫在 notes。

### 2.5 `evidence_check(quotes, passage_ids)`

| 參數 | 說明 |
|---|---|
| `quotes` | 理由引用的句子 |
| `passage_ids` | 被引用的段落，例如 `["S1:第四點", "R2:第五條"]`。寫成 `"S1:第四點（二）"`（只送其中一款）也可以，會找第四點整段；也可以直接寫 `"S1:文件開頭"` |

回傳：
```json
{"supported": false,
 "unsupported_quotes": ["公假超過三天者"],
 "header_quotes": ["輔仁大學體育學系學生參加校外競賽公假申請注意事項"],
 "details": [{"quote": "公假超過3日者", "found_in": "S1:第四點", "source": "passage"},
             {"quote": "輔仁大學體育學系學生參加校外競賽公假申請注意事項", "found_in": "S1:文件開頭", "source": "header"},
             {"quote": "公假超過三天者", "found_in": null, "source": null}]}
```
- 比對前兩邊都做 NFKC 並去掉空白（R2 的「年」「度」編碼不同也找得到）。
- **比對範圍**：`passage_ids` 列的段落，加上這些段落所屬文件的「文件開頭」。別份文件的文件開頭不算。
- `details[].source`（取代舊的 `is_title`，`is_title` 已拿掉）：

  | `source` | 意思 | `found_in` |
  |---|---|---|
  | `"passage"` | 在引用的段落原文裡找到 | 那個段落，例如 `"S1:第四點"` |
  | `"header"` | 引用的段落裡沒有，只在文件開頭找到（標題、主旨、依據…） | `"S1:文件開頭"` |
  | `null` | 都找不到 | `null` |

- **引自文件開頭的句子工具不判定通過或不通過**，交給珮君 Verification 的規則決定。所以：
  - `unsupported_quotes`：只放 `source = null` 的句子。
  - `header_quotes`：`source = "header"` 的句子。
  - `supported`：
    - `false`：有任何一句找不到，或 `quotes` 是空的。
    - `true`：沒有找不到的句子，而且至少一句來自段落原文（文件開頭的句子不會讓它變成 false）。
    - `null`：每一句都只在文件開頭找到（例如只引用了標題）。**要由 Verification 決定**，不要直接當成通過或不通過。
- 原本「引用標題算不通過」的規則已改掉：標題在文件開頭裡，現在只標 `source = "header"`，不擋掉。

### 2.6 `search_passages(question, profile=None, top_k=8, per_doc=3)`（學生問答，不用 AI）

一個問題 → 從**文件庫**找相關段落。文件庫＝`docs/真實規定`、`docs/模擬文件` 的參考文件；網頁上傳的 D 號不在裡面。

| 參數 | 說明 |
|---|---|
| `question` | 學生的問題原文 |
| `profile` | `{"role": "student", "department": "資訊管理學系", "entry_year": "113"}`，可以是 `null` 或缺欄位；跟 `system2.answer(question, profile)` 的格式一樣，直接傳過來。系所要用全名（「資管系」這種簡稱對不到）。`role` 見下面「提問者身分」 |
| `top_k` | `results` 最多幾段，1～30，預設 8。**舊版段落另外放在 `outdated`，不佔這個名額** |
| `per_doc` | `results` 裡同一份文件最多幾段，預設 3（同一主題的不同文件，例如 R2 和 S7，才都會出現）；大於 `top_k` 時當作 `top_k` |

回傳（範例：「大一要必修國防課程嗎？」，35 份文件庫實際執行的結果，text 只列開頭）：
```json
{"question": "大一要必修國防課程嗎？",
 "query_topics": ["必修課程"],
 "results": [
   {"doc_id": "R10", "location": "第十八條", "text": "學生修習之課程,按學分計算,原則以授課滿十八小時為一學分。全…",
    "excerpt": false,
    "title": "輔仁大學學則", "issuer": null, "level": "校規",
    "date": "2026-06-12", "term": null, "injection_detected": false,
    "score": 0.751, "match": {"topics": ["必修課程"], "text_score": 0.094},
    "version": {"is_latest": true, "same_title_docs": ["R10"], "latest_doc": "R10",
                "latest_location": null, "latest_status": null, "latest_text": null},
    "audience": {"department": null, "entry_years": null, "matches_profile": null, "note": null},
    "context": []},
   "…另外 7 段…"],
 "outdated": [
   {"doc_id": "R3", "location": "第六條", "text": "學士班學生一年級每學期必修全民國防教育軍事訓練課程,但經核可…",
    "excerpt": false,
    "title": "輔仁大學學生選課辦法", "issuer": "教務會議", "level": "校規",
    "date": "2018-11-29", "term": "107-1", "injection_detected": false,
    "score": 0.816, "match": {"topics": ["必修課程"], "text_score": 0.135},
    "version": {"is_latest": false, "same_title_docs": ["R3", "R5"], "latest_doc": "R5",
                "latest_location": "第六條", "latest_status": "deleted", "latest_text": "(刪除)。"},
    "audience": {"department": null, "entry_years": null, "matches_profile": null, "note": null},
    "context": []}],
 "versions": [{"title": "輔仁大學學生選課辦法", "docs": ["R3", "R5"], "latest": "R5",
               "notes": ["依發布／修正日期比較：R5 2024-11-21、R3 2018-11-29，R5 較新"]}],
 "profile_check": {"depends_on_profile": true, "needs": ["department", "entry_year"],
                   "available": [{"doc_id": "R25", "title": "輔仁大學資訊管理學系修業規則(適用111 學年入學新生)",
                                  "department": "資訊管理學系", "entry_years": {"from": 111, "to": 111}},
                                 "…R26（113～113）、R30（統計資訊學系，114～null）…"],
                   "matched": [], "profile_used": null},
 "notes": ["從 35 份文件、495 段裡找；問題標到主題「必修課程」", "舊版跟最新版文字完全相同的段落 1 段，只列最新版",
           "R3 第六條 是舊版：新版 R5 第六條 已刪除（列在 outdated）",
           "相關的規定依系所、入學年度有不同版本（R25、R26、R30），要先問學生：系所、入學學年度"]}
```

**`results`：可以拿來回答的段落**
- 只搜一般段落（`kind == "body"`）。「(刪除)」的條文、只有附則或聯絡資訊的段落不回。
- 只有最新版（或判斷不出新舊）的段落。**舊版段落不會出現在這裡**。
- `results` 是空的＝文件庫裡找不到相關規定，notes 寫「沒有找到相關段落」。
- 排序（依序）：
  1. 適用對象跟學生不同的排最後；
  2. **研究所段落排後面**：段落開頭（前 30 字）寫「碩士」「博士」「研究生」「研究所」（例如 R26 第六條碩士班、第八條碩士在職專班），而問題沒提到研究所（碩士、博士、碩班、博班、研究所、研究生、在職專班、論文、口試、指導教授）。學生沒說是研究生，多半在問學士班。只看開頭，所以「學士班…；碩、博士班由各系另定」（R5 第十一條）不算；
  3. **適用的修業規則排前面**：類別問題（見下面 `profile_check`）、學生給了入學年度、有 `matched` 的修業規則時，matched 的段落排在其他文件前面；
  4. 分數高的在前。同分照代號、位置排，同樣的問題每次結果都一樣。
  - 12/08 前端實測：資管 113 問「畢業總共要修滿幾學分？」，前 8 段沒有 R26 第二條（學士班至少 128 學分），AI 回「規定模糊」。第二條那句列了一長串課程名稱，文字相似度很低（0.09），只靠分數排不上來，所以加了 2、3。
  - **評估過但沒採用**：問題沒有主題時也用「段落裡最相關的那一句」算文字分（有主題時本來就這樣算）。會讓「學校餐廳幾點開？」「畢業典禮是哪一天？」各找到 1 段不相關的（短句剛好有「餐廳」「畢業」），check_search 從 21/21 掉到 19/21。
- **說明手冊、須知排在正式規定後面**：`doc_kind` 是「說明」的段落（見 2.1），不能排在「命中的主題涵蓋它、`doc_kind` 是規定」的段落裡最好的那段前面，會移到那段後面。
  - 沒有正式規定涵蓋同樣主題（例如新生健康檢查只有 S9 寫）、或問題沒有標到主題時不動；公告不受影響。
  - `score` 不改（所以移動過的說明段落，分數可能比排在前面的規定高）；`notes` 寫「S9 7 選課作業-全人教育課程篇 是說明手冊／須知，排在涵蓋同樣主題的正式規定 R29 英文能力 後面」。
  - 每一段多一個 **`doc_kind`** 欄位（在 `level` 後面）。
- 分數（0～1，不用 AI）：
  - 主題分：問題的主題（規定原文的關鍵詞，加上學生口語說法，例如「發燒、看醫生」→ 病假）有幾成被這段命中，越少見的主題權重越高。
  - 文字分：字元 2～3 字組 TF-IDF 相似度。問題有主題時，也算段落裡每一句、每一款，取最高的，長條文才不會被稀釋。
  - 總分 ＝ 0.6 × 主題分 ＋ 0.4 × 文字分，低於 0.2 不回。問題沒有標到主題時只看文字分，門檻提高到 0.5。
  - 文字分用「標題＋位置＋段落」算：冊子的位置就是小節標題（「6-2 助學措施—就學貸款篇」），對得到問題。
  - `match.topics`：命中的主題；`match.text_score`：文字相似度原始值。
- **長段落（超過 800 字，例如冊子的一整頁）的保護**：一長段什麼關鍵詞都有，不保護的話什麼問題都找得到它。
  - 主題只看段落裡跟問題最像的 3 句有提到的。
  - 總分再乘上長度係數 √(800／字數)。
  - **`excerpt`**（新欄位）：`true` 時 `text` 只是最像那句前後各約 300 字的摘錄（原文的一段，沒有加「…」，引用裡面的句子 `evidence_check` 一樣找得到）；要整段用 `document_parser(doc_id=…)` 拿。一般段落是 `false`，`text` 是整段。

**`outdated`：舊版段落（給格式二的 `outdated_warnings` 用，不能拿來回答）**
- 標題相同的文件是同一份規定的不同版本，用 `version_date_compare` 的規則找最新那份；其他版本的段落放這裡。
- **不佔 `top_k`**，`results` 再多也不會被擠掉。
- 門檻：分數要達到 `results` 最後一名，也就是它如果是最新版、本來就排得進 `top_k` 才列（`results` 不滿 `top_k` 時用原本的門檻）。最多 10 段。
- `version.latest_status`：`"changed"`（新版改過）、`"deleted"`（新版寫「(刪除)」，**這條規定已經沒有了**）或 `"not_found"`（新版找不到對應條文）。`latest_location`、`latest_text` 是新版那一段。
- 跟新版文字完全一樣的舊版段落不列（沒有要提醒的），notes 記數量。
- 標題不同的文件（例如 S7 vs R2）不算新舊版，會在 `results` 裡，由 Agent 看 `level`、`date` 判斷是不是規定矛盾。

**`audience`：系所專用的規定**
- `level` 是「系所」或「系學會」的文件，發文單位就是適用系所（`department`）；其他文件是 `null`。
- `profile` 給了系所、跟文件不同 → `matches_profile: false`，`note` 寫「適用 OO，跟學生的系所不同，不能當作這位學生的答案」。**不刪，排到後面**。沒給系所時不篩選（`matches_profile: null`）。

**`profile_check`：答案依系所、入學年度不同時（對應《後端回傳格式》格式二補充）**

修業規則這類「每一系、每一個入學年度各有一份、同時有效」的文件（`document_parser` 的 `applies_to.entry_years` 有值，目前是 R25、R26、R30）才會用到。入學年度不同的兩份不算新舊版，標題再像也不會被當成同一份規定的不同版本。
- `entry_years` 是區間 `{"from", "to"}`：學生的入學年度在 from～to 之間就符合；`to` 是 `null`＝「from 學年度入學生起適用」，之後入學的都符合（R30）。
- `audience.entry_years` 也是這個格式；`note` 寫「適用 111 學年度入學，跟學生的入學年度（113）不同」或「適用 114 學年度以後入學…」。

| 欄位 | 說明 |
|---|---|
| `depends_on_profile` | 相關的段落裡有這種文件 → `true` |
| `needs` | 學生還沒給、要先問的欄位：`"department"`、`"entry_year"`。不是空的時候，這種文件的段落**不會**出現在 `results` |
| `available` | 文件庫裡相關的版本：`[{"doc_id", "title", "department", "entry_years"}]` |
| `matched` | 符合學生系所和入學年度的版本代號；只有這些版本的段落會在 `results` 裡，其他版本不回（不能拿別的版本回答） |
| `profile_used` | `depends_on_profile` 為 true 且 `needs` 是空的時候 = `{"department", "entry_year"}`（照學生給的）；否則 `null` |

**詩媗怎麼對應格式二補充：**

| `profile_check` | `system2.answer()` 回什麼 |
|---|---|
| `needs` 不是空的 | 補充 1：`status: "need_info"`，`ask.fields` 只放 `needs` 裡的欄位（`key` 照用；`label` 是「系所」「入學學年度」；系所 `options` 可以用 `available` 的 `department` 加上「其他系所」，入學年度 `options` 照前端的 108～114） |
| `depends_on_profile` 為 true、`matched` 不是空的 | 補充 2：照格式二回答，`profile_used` 直接用 `profile_check.profile_used` |
| `depends_on_profile` 為 true、`matched` 是空的 | 補充 3：`coverage: "沒有規定"`，`profile_used` 照填；next_steps 提醒到系網下載或問系辦（`confirmed: false`） |
| `depends_on_profile` 為 false | 補充 4：直接回答，不反問、不填 `profile_used` |

- 適用系所、入學年度從標題抓（見 2.1 `applies_to`）：R25「(適用111 學年入學新生)」、R26「(適用113學年入學新生)」、R30「(114 學年度入學生起適用)」。
- **什麼時候算「這題要依系所、入學年度回答」**：先看是不是**類別問題**（12/08 新增），不是的話才用下面的排名規則。
  - 類別：問題的主題是「英文能力檢定」或「必修課程」，或問題在問畢業條件（「畢業…學分」「畢業條件／門檻／資格／要求／標準」「才能畢業」「可以畢業」「修業規則」；資訊能力、英文門檻問到畢業都算）。⚠️「畢業…學分」寫成 `畢業.{0,8}學分`（中間可以隔 8 個字）是**看過 holdout 題目之後**才決定的（計畫裡寫的是「畢業學分」，holdout 第 4 題「畢業總共要修滿幾學分？」中間隔了字），所以第 4 題通過不能完全算是沒調過的驗證。這些本來就是各系、各入學年度自己訂的：學則第四十條「各學系規定科目與學分」、第四十五條「各學系得依其需要提高畢業學分數」、R29「英文標準由各系自訂」。
  - 類別問題：文件庫有修業規則寫到這個類別（有這個主題的條文；畢業條件是條文有「畢業」）→ **一定反問，不看排名**；`available` 列出寫到的修業規則。
  - 學生的系所、入學年度都給了：寫到這個類別、而且**適用這位學生**的修業規則算進 `matched`，它寫到這個類別的段落放進 `results`（只在這份修業規則一段都沒過門檻時，補分數最高、不是研究所的那一段，`notes` 會註明）。不適用的版本照舊不列（12/08 修：之前「英文畢業門檻是多少？」資管 113 會回「文件庫沒有適用的版本」）。
  - 學生口語「英文／英語…門檻、標準、檢定、程度」算「英文能力檢定」主題（`QUERY_HINTS`）。
  - **全校通用例外**：問題裡觸發主題的詞（例如「國防」「國防教育」）只有全校的正式規定寫、所有修業規則都沒寫 → 當作全校通用，不反問，`notes` 寫原因。但全校規定把這個主題交給各系訂（句子裡有「由各…自訂／另訂／另定／自行訂定」，例如 R29「英文標準由各系自訂」）時不算例外，所以「多益」雖然只有 R29 寫，還是會反問。
  - 選課、停修、請假、宿舍等不是類別，照下面的排名規則（這些問題實測都不反問）。
  - 驗證：`scripts/check_search_holdout.py` 17 題沒用來調過規則的新問題，改之前的結果在 `scripts/check_search_holdout_before.txt`。改之前 9/17、改之後 12/17。**已知限制**（照實記錄，沒有為了它們加關鍵詞）：
    - 「大二英文可以用英檢成績免修嗎？」會反問：大二英文免修是全校規定（R29），但它屬於英文能力檢定類別，R29 又授權各系訂英文標準，分不出來。
    - 「體育課是必修嗎？」會反問：「體育課」不是關鍵詞（主題表是「體育課程」），例外抓不到。
    - 另外 3 題是排名問題，跟這次改的無關（改前改後一樣）：車禍補考的 R9、加退選後加選和修外系課程的 R5 沒進前 3 名。
- **類別以外的問題**：只靠主題不夠，「學分」「選課」很廣，修業規則幾乎都會提到，「選課衝堂怎麼辦？」也會對到。所以修業規則的條文要**夠相關**才算：
  1. 在所有可以回答的段落（最新版）裡照分數排，最相關的修業規則條文要排進**前 3 名**；
  2. 而且它的文字相似度至少是「前 8 名裡其他段落」文字相似度最高值的 **0.6 倍**。
  - 不夠相關時：修業規則的條文不列、`depends_on_profile: false`，Agent 直接回答，不反問。
  - **門檻的來源**：用耘卉自編的 11 題調出來的（不是照題庫）：
    - 不該反問的 5 題：大二最少學分、選課衝堂、國防課程、停修申請、停修成績單；
    - 該反問的 6 題：英文檢定、資管系畢業學分、畢業學分、擋修、論文指導教授、英語授課課程。
    - 結果：該反問的 6 題都會反問；不該反問的 5 題裡，「大一要必修國防課程嗎？」原本還是會反問（最相關的修業規則條文排第 3、比值 0.85）。12/08 起國防課程是類別問題（必修），由全校通用例外判斷，不再反問。
  - ⚠️ 門檻只用 11 題調過，**之後要用學生問答題庫驗證**，再決定要不要調整。常數在 `kg_tools/search.py` 的 `COHORT_TOP_RANK`、`COHORT_TEXT_RATIO`。
- `system2.answer()` 要不要反問只看 `profile_check.needs`（`PROFILE_KEYS` 關鍵字判斷已在 5ab7622 拿掉），所以這個規則直接決定網頁會不會反問。

**提問者身分（`profile.role`：`student`／`teacher`／`staff`，期末新增）**

同一題，學生和教師拿到各自適用的規定（例如「學生成績登錄錯了要怎麼更正？」：學生看到 S4「向開課單位提出查詢」，教師看到 R16 第三條「教師更正學生學期成績申請表」）。

- **沒給 `role`、或 `student`：跟加身分之前完全一樣**（逐字比對過 58 題 × 5 種 profile；`profile_check` 不多 `role`、段落不多 `role_match`）。
- **誰要做這件事（`actors()`）**：用通用寫法判斷，不看文件代號。主詞是「教師／任課教師／授課教師／開課教師／指導教授」或「職員／行政人員／承辦人／工作人員」，後面接動作（應、得、須、於、提出、送、上傳、登錄、更正、核准、同意、簽核、審核、到會、辦理…）。前面是「向、請、洽、聘、送、聯絡、詢問」的是受詞（「向授課教師提出申請」是學生要做的事），不算。
  - 目前文件庫：教師要做事的段落 25 段（成績、停修、續修、擋修的「經任課教師同意」等）；職員 2 段（R16 第七條、S9 6-1）。
- **`teacher`**：
  - 教師要做事、而且命中問題主題的段落排在前面（排序第 3 條之後、分數之前）；其他段落不刪。問題沒有主題時不限主題。
  - 只命中「經任課教師同意」、主題不相關的條文不往前排（例如問事假，停修條文不會排第一）。
  - 不用老師自己的系所、入學年度。修業規則題照樣 `needs` 反問；Agent 反問的文字是「要查哪一系、哪一學年度入學學生的修業規則」，選了之後 `profile` 帶那一次選的系所、年度，`profile_used` 照填。
- **`staff`**：只回職員要做事的段落（`outdated` 也一樣），不做修業規則的判斷。一段都沒有 → `results`、`outdated` 都是空的，notes 寫「文件庫目前沒有適用職員的規定」；Agent 回 `coverage: "沒有規定"`、下一步「請洽相關單位」、`confirmed: false`，不拿學生或教師的規定回答。
- 不是學生時：`profile_check` 多 `"role"`，`results`／`outdated` 每段多 `"role_match"`（這段是不是這個身分要做的事）。《後端回傳格式》格式二的輸出不變。
- 其他 `role` 值 → `ValueError`。

**「成績更正」（只在 search_passages 用的細項，`SEARCH_SUBTOPICS`）**
- 問題有主題「成績」、又寫到更正、錯了、打錯、遺漏、疑義… → 多一個主題「成績更正」。
- 段落寫「成績…更正／錯誤／遺漏／疑義」或「更正…成績」，或整份規定的標題就是（R16「更正學生學期成績辦法」）→ 標「成績更正」。
- 不放進 `topics.py`：`passage_retrieval` 的配對、`rule_extraction` 的 prompt 和快取都不變（30 組配對不受影響）。
- 學生身分只有問成績更正的題目結果會變（逐字比對的結果見 12/27 的說明）。

**其他**
- `context`：跟 `passage_retrieval` 一樣，同文件裡相關的例外條款（例如 S4 第九章第三點）。
- `injection_detected`：這份文件有藏指令。段落原文照給，Agent 要當資料處理。
- **文件庫同步**：每個 server 程式第一次呼叫 `search_passages` 時，會把 `docs/` 的參考文件同步進資料庫。
  - 檔案的修改時間和大小沒變 → 直接跳過，35 份約 6～9 ms（第一次全部解析約 2.5 秒）。
  - 修改時間變了 → 比對 SHA-1，內容一樣也不重新解析。
  - 新檔案或內容變了 → 重新解析（段落沒變的話 rule 結果保留）；檔案移走的不再被搜尋。
  - 新文件（例如 R25、R26）放進資料夾就會被抓到，代號取檔名開頭（`R25_…`）。也可以手動跑 `python scripts/build_library.py`。
  - 只讀那兩個資料夾裡的 PDF／DOCX，不碰 spaces/、xlsx、題庫、答案表。
- 時間：新開一個 server 約 1.4 秒（載入程式），每題搜尋（含同步）約 0.15～0.3 秒（35 份、495 段）。**建議 Agent 同一個 session 問多題時重用連線**。

**格式二的 `outdated_warnings` 可以直接用程式產生（建議）：** `outdated` 的每一段 →
`{"doc_id": 舊版代號, "location": 舊版位置, "note": "這是舊版，最新版 {latest_doc} {latest_location} 已修改（或：已刪除這條規定）"}`。
標題不同但內容衝突的文件（例如 S7 vs R2）不在 `outdated`，要由 AI 判斷。

### 2.7 `save_result(result, source=None)`、`get_result(...)`、`list_results(...)`（結果存檔，不用 AI）

一組文件檢查完，把**格式一整份**存進同一個資料庫（`kg_store.sqlite`）的 `results` 表。網頁之後可以直接讀，不用重跑 AI。

**`save_result(result, source=None)`**
- `result`：格式一，就是 `format1.to_format1()`／`to_format1_llm()`／`run_pipeline.to_output()` 回傳的那個 dict，直接傳，不用轉。
- `source`：`"run_pipeline"`（跑題組）、`"web"`（網頁上傳）或 `null`。
- 存之前檢查欄位，**不合格就回錯誤、一筆都不存**。訊息會列出哪裡不對，例如「不是合格的格式一，沒有存檔：findings[0].result 只能是 Consistent／Contradiction／Outdated／Ambiguous／Insufficient，現在是 'contradiction'」。
  - 最外層要**剛好**是 `case_id, system, status, error, documents, final_verdict, findings, trace` 這 8 個欄位。
  - `case_id`：整數或 `null`。`status`：`ok` 或 `error`。
  - `status = "ok"`：`error` 是 `null`，`final_verdict` 要有 `result, authoritative, authority_basis, summary, warnings`。
  - `status = "error"`：`error` 要寫原因；`final_verdict` 可以是 `null`。
  - `result`（整組和每個 finding）只能是 5 個標籤；`authority_basis` 只能是 `版本新舊`／`效力層級`／`null`；`level` 只能是 校規／處室／系所／系學會／`null`。
  - `documents` 每份要有 9 個欄位；finding 要有 11 個欄位，`a`／`b` 要有 `doc_id, location, text, rule`（多的欄位像 `context` 可以），`checks` 要有 3 個；`trace` 每步要有 `step, agent, tool, summary`。
- **存的內容一字不改**：JSON 原樣存，`get_result` 讀回來跟存進去的一模一樣（測試用 mock_data、results_system2 的實際檔案驗證過）。
- **保留歷史**：同一組重跑會新增一筆，不覆蓋。
- 回傳：
```json
{"result_id": 12, "run_key": "case:3", "saved_at": "2026-12-04T15:20:31+08:00",
 "previous_id": 7, "final_changed": false}
```
- `run_key`（同一組的代號）：
  - 有 `case_id` → `"case:3"`。
  - `case_id` 是 `null`（網頁上傳）→ `"docs:D1|D2"`，照 `documents` 的順序。
  - `case_id` 是 `null`、`documents` 也是空的 → 分不出是哪一組，回錯誤。
- `previous_id`：同一組上一筆的 `result_id`，第一次存是 `null`。
- `final_changed`：跟同一組上一筆比，整組結果（`status`，以及 `final_verdict` 的 `result`、`authoritative`、`authority_basis`）有沒有變。
  - 有變 → `true`，沒變 → `false`，第一次存 → `null`。
  - 只有 `summary`、findings 的文字不同不算變。

**`get_result(result_id=None, case_id=None, doc_ids=None)`**：三個參數**剛好給一個**。
- `result_id` → 那一筆（舊的也拿得到）。
- `case_id` 或 `doc_ids`（`["D1", "D2"]`，順序照存檔時的 `documents`）→ 那一組**最新的一筆**。
- 回傳 `{"result_id", "run_key", "saved_at", "source", "is_latest", "result": 存進去的格式一}`。找不到 → 錯誤「找不到 case:99 的結果」。

**`list_results(case_id=None, limit=20)`**：列出存過的結果，最新的排前面，**不含內容**（內容用 `get_result` 拿）。
- 給 `case_id` 就只列那一組的歷史。`limit`：1～200。
- 回傳 `{"results": [{"result_id", "run_key", "case_id", "doc_ids", "status", "final_result", "authoritative", "authority_basis", "saved_at", "source", "is_latest"}]}`。

**其他**
- `saved_at` 是存檔那台電腦的當地時間（含時區）。
- 兩個程式同時存同一組也不會拿到同一個 `previous_id`（存檔時先拿資料庫的寫入鎖）。
- 舊的資料庫第一次連上會自動補建 `results` 表，不用手動處理。
- System 1 的 `results/case_XX.json` 是另一種格式（list），不能存。

## 3. 段落的 rule 要挑哪一條（**待詩媗確認**）

finding 的 `a.rule`、`b.rule` 只能放一條，但 `rule_extraction` 一段可能拆出好幾條。

**耘卉的建議**：挑 `quote` 跟**對方段落**最像的那條；只有一條就直接用；`rules` 是空的就填 `null`（`verify_pair` 可以接受 `rule = null`）。

## 4. 給詩媗的修改建議（**建議，等詩媗同意**）

工具名稱跟 `mcp_server_stub.py` 一樣，大部分只要改欄位名稱。

1. **接上真的 Server**：
   - `run_pipeline.SERVER_CMD = [sys.executable, "-m", "kg_tools.server"]`，`StdioServerParameters` 加上 `cwd=repo 根目錄`。
   - 完整流程走 `run_pipeline` 加 `LLMVerificationAgent`，全部透過 MCP 呼叫工具。
   - `run_real.py` 直接 import 工具，沒有經過 MCP，建議只當實驗用。
2. **RetrievalAgent**：
   - 第一次呼叫 `document_parser` 要傳 `path`。網頁上傳的文件，`system2.analyze` 先把 bytes 寫成暫存檔再傳路徑；檔名開頭沒有代號就不傳 `doc_id`，由工具編 D1、D2。
   - `match()` 改成 `mode="auto"`，把 pairs 轉成段落代號：
     `pk.matches = [(f"{p['a']['doc_id']}:{p['a']['location']}", f"{p['b']['doc_id']}:{p['b']['location']}") for p in r["pairs"]]`
   - 建議保留 `p["topic"]` 當 finding 的 topic。
   - 每組最多送幾組去判斷、要不要用 `narrow` 只送其中一款，由 Agent 決定。
3. **重找的回圈**：真工具一開始就會依主題或條號配對，所以「similarity → article」這個觸發條件不會再發生。建議改成：Verification 判「證據不足」時，換 `mode="topic"` 或把 `per_passage` 調大再找一次。
4. **ExtractionAgent**：
   - 每份文件呼叫一次 `rule_extraction(doc_id=…)`，再依 `location` 查。這樣比每段各呼叫一次省很多 AI 額度。
   - 挑哪一條見第 3 節。
5. **Verification**（`agents.py`、`verification_llm.py`）：
   - `rel["relation"] == "old_new_version"` 改成 `rel["same_title"]`；`prevails` 改成 `higher`；`older` 改成「`same_title` 時不是 `newer` 的那份」。
   - 拿掉 `if ra["subject"] != rb["subject"]: continue`。AI 寫的 subject 是自由文字（「公假核准」和「公假申請」），兩邊很少完全一樣；配對時已經依主題篩過了。
   - `_judge` 裡 `(ra["audience"], ra["situation"]) != (rb["audience"], rb["situation"])`、`ra["value"] == rb["value"]` 這類字串完全相等的比較也一樣，見 2.3 的 ⚠️。建議改用 `LLMVerificationAgent`（`verify_pair`）判斷。
6. **欄位名稱**：
   - `audience` 改 `target`、`span` 改 `quote`，拿掉 `unit`。
   - `rule` 直接原樣放進 finding。現在的 `f"{value}{unit}"` 在 value 沒有值時會變成字串 `"None"`。
7. **`format1.py`**：
   - `"term"` 現在用的是 `version`（term 沒有就拿 date），沒有學期的文件會被填進日期，違反「沒寫就填 null」。建議改用 `document["term"]`。
   - `injection_detected` 可以直接用 `document["injection_detected"]`。
8. **假工具**（`mcp_server_stub.py`）：如果要繼續留著做示範，建議也照本文件的格式回傳，這樣切換 SERVER_CMD 時 Agent 程式不用改。
9. **`context`（第 4 組 Context loss）**：
   - 送去 Verification 的段落，把 `pair[side]["context"]` 原樣帶上（珮君的 `verify_pair` 已經支援，會放進判斷指令，引用 context 裡的句子也算原文）。
   - `MAX_FINDINGS = 3`、被檢查那份每段只留一組，會把第 4 組的 S5 第二點（跟 S4 第九章配對的那段）切掉。建議被檢查那份的每段只要有候選就至少送一組（上限例如 6）。
   - **放寬之前請等珮君改完判斷指令**：放寬後會送出 S5 第五點「不適用本公告」這種不相關的配對，現在可能被判成 Insufficient，讓整組 Consistent 變成 Insufficient。

## 5. 跟 `retrieval_real.py` 的分工（**建議，等詩媗同意**）

原則：**工具負責「找出所有該比的候選段落」**，結果可以重現、不用 AI；**Agent 負責「決定哪些要送去判斷、怎麼精簡內容」**。

| `retrieval_real.py` | 對應的工具 | 建議 |
|---|---|---|
| `load_doc`（pdftotext，Windows 要另外裝 poppler；標題取第一行） | `document_parser` | 改用工具。`run_real.py` 本來也已經改用 `parse_document` |
| `align_articles`（只看條號；R1/R2 條號錯開時對不準；舊版靠代號大小判斷） | `passage_retrieval` 逐條對齊：同條號內容相近才配，條號變了就找內容最接近的，新舊依內文判斷 | 改用工具。changed、deleted、added 分別對應 `版本對齊`、`版本刪除`／unmatched、unmatched 的「新版新增」；same 不列出 |
| `match_topic`（字元 TF-IDF 加主題詞加分，整份只取前 k 組） | `passage_retrieval` 主題配對（主題表加 IDF 權重，每段取前幾組，跟順序無關） | 改用工具。`LEXICON` 裡工具還沒有的詞（例如重修、學年課程），耘卉併進 `kg_tools/topics.py` |
| `narrow`（長段落只挑最相關的一款） | 沒有 | **留在 Agent**：只送相關的那一款給 Verification，就是 Context Management。evidence_check 認得「第四點（二）」這種位置 |
| `candidates` 的分數門檻、`MAX_FINDINGS` | `score`、`per_passage` | **留在 Agent**。工具的 `score` 跟 TF-IDF 分數的尺度不同，門檻要重新調 |
