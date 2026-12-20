# BioLab Connect｜生化實驗學習平台（第 9 組期末專題）

> **課程**：Vibe Coding 實踐：AI 時代的程式設計（期末報告截止日：`2026-12-21`）  
> **核心主張**：比較前查條件 ｜ 解釋前查證據 ｜ 修改後查結果

---

## 組員快速上手入口（4 台 Windows 電腦協作）

1. **第一次連線與環境安裝**：請先閱讀 **[TEAM_GUIDE.md](./TEAM_GUIDE.md)**，依序雙擊：
   - `0_安裝Git工具.bat`（若電腦尚未安裝 Git）
   - `1_安裝環境與初始化.bat`（自動建置虛擬環境、安裝套件、初始化 SQLite 示範庫與測試）
   - `2_啟動網站預覽.bat`（開啟 `http://127.0.0.1:5000` 查看三欄七頁籤與二合一 AI 小助手基底）
2. **認領任務不撞車**：打開 **[TASKS.md](./TASKS.md)** 挑選任務卡（5 大任務；其中大任務三包含 9 個共用七頁籤外殼的獨立實驗卡帶 `exp01`～`exp09`）。
3. **AI 自動協作規範**：
   - Antigravity 自動讀取：**[AGENTS.md](./AGENTS.md)**
   - VS Code (GitHub Copilot) 自動讀取：**[.github/copilot-instructions.md](./.github/copilot-instructions.md)**
   - 日常直接對 Agent 說三句口訣：**「開工同步」**、**「自我測試」**、**「收工上傳」**。
4. **期末必交 AI 對話記錄**：全組紀錄集中於 **[ai_chat_logs/](./ai_chat_logs/)**，繳交前雙擊 `4_期末打包全組AI對話紀錄.bat` 即可產出 `dist/第9組_AI對話記錄.zip`。

---

## 🔬 選配擴充：接入外部 Biomni Agent（Google Colab A100／L4）

主網站的右側「二合一 AI 小助手」預設使用 **Gemini API**（`gemini-3.8-flash`，遇限流自動備援 `gemini-3.5-flash-lite`；無金鑰自動走離線規則模式）。若需要針對進階研究題（如跨生醫資料庫查詢、多步驟實驗設計）串接跑在 Google Colab 上的 **Stanford Biomni Agent**，可透過專案內建的唯讀橋接介面啟用，**本機不需安裝任何 Biomni／Conda／R 重型套件**。

### 1. 在 Google Colab 啟動橋接伺服器
1. 開啟 Google Colab，於 **「執行階段 → 變更執行階段類型」** 選擇 **A100** 或 **L4 GPU**（Google AI Pro 學生方案每月含 200 Compute Units）。
2. 將本專案的 **[tools/biomni_colab_bridge.py](./tools/biomni_colab_bridge.py)** 上傳到 Colab 工作目錄（或直接 `git clone` 本倉庫）。
3. 在 Colab 儲存格依序執行：
   ```bash
   # 安裝橋接所需最小套件與 Biomni（依 Biomni 官方環境設定）
   !pip install -q flask biomni

   # 設定高強度存取權杖與模型（請自行替換權杖與金鑰）
   %env BIOMNI_API_TOKEN=換成你自己的高強度隨機密碼
   %env BIOMNI_LLM_MODEL=gemini-3.8-flash
   # 若使用雲端模型（如 Gemini / Claude / OpenAI），請於 Colab 填入對應 API Key（如 %env GEMINI_API_KEY=...）
   # 若改在 Colab A100 以 vLLM / SGLang 自架開源模型（例如 Gemma 4 31B），則設定：
   # %env BIOMNI_BASE_URL=http://127.0.0.1:30000/v1

   # 背景啟動橋接伺服器（預設埠號 8008）
   !nohup python tools/biomni_colab_bridge.py > bridge.log 2>&1 &

   # 使用 cloudflared 建立臨時 HTTPS 通道
   !wget -q https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -O cloudflared
   !chmod +x cloudflared
   !./cloudflared tunnel --url http://127.0.0.1:8008
   ```
4. 複製終端機輸出的 `https://xxxx.trycloudflare.com` 網址。

### 2. 在本機 `.env` 填入連線設定
打開專案根目錄的 `.env`（由 `.env.example` 複製而來，不會被 Git 追蹤），填入剛剛取得的網址與相同權杖，然後重啟本機網站：
```ini
BIOMNI_API_URL=https://xxxx.trycloudflare.com
BIOMNI_API_TOKEN=換成你自己的高強度隨機密碼
BIOMNI_TIMEOUT_SEC=45
```

### 3. 驗證連線與查詢 API 範例
- **檢查設定與健康狀態**（絕不回傳 `BIOMNI_API_TOKEN`）：
  ```bash
  curl "http://127.0.0.1:5000/api/biomni/status?ping=1"
  ```
- **發送唯讀實驗分析查詢**（主站會自動將組別／學號去識別化後送出）：
  ```bash
  curl -X POST "http://127.0.0.1:5000/api/biomni/query" \
    -H "Content-Type: application/json" \
    -d '{"exp_id":"exp04_elisa","question":"UNK-High 超出標準曲線上限，請建議梯度稀釋與重測設計"}'
  ```
- 若停用或 Colab 關閉，清空 `BIOMNI_API_URL` 即可；主站九大實驗與內建 AI 小助手完全不受影響。

### 4. 安全與算力提醒
- **唯讀防竄改保護**：所有送往 `/api/biomni/query` 的提問皆會先經主站 [`core/ai_assistant/biomni_client.py`](./core/ai_assistant/biomni_client.py) 執行防竄改前濾器與 SSRF 網址驗證，且強制去識別化；任何企圖修改程式碼、執行指令或提示詞注入的輸入都會在送出前直接攔截（HTTP 400）。
- **隔離與扣點提醒**：Biomni 屬於會執行生成程式碼的 Agent，請務必**僅在獨立 Colab VM 執行**，勿將敏感金鑰放於同一 Colab 環境；展示或測試結束後請記得中斷並刪除 Colab 執行階段，避免持續消耗 Compute Units。

