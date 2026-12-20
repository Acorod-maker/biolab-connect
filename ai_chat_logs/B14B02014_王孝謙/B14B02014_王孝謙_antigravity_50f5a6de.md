# AI 開發對話紀錄 — B14B02014_王孝謙（Antigravity）

- 對話 ID：`50f5a6de-0013-42db-a507-bd2f3fda999a`
- 記錄時間：2026-12-20（UTC+8 / 依環境時間記錄）
- 工具：Antigravity
- 說明：本環境先前經過一次 context compaction，壓縮前的原始逐字稿檔案不在磁碟上，因此本檔案依據保留的使用者提問清單、進度摘要與實際 Git commit 紀錄整理成結構化對話紀錄。

## 使用者提問歷程（依時間順序）

1. 我的 colab 是 gemini pro 學生方案的額度
2. 先單純升級模型，另外看看能不能為這個專案製作一個接入 biomni agent 的接口
3. 先等等，請再 biomni 的段落補上使用說明
4. 請預設自己是一位生技相關專業的人員，以此視角去找出這個專案目前有那些缺點與應當補強的內容，在介面使用與資訊密度上是否需要改善?
5. 請依照修復難度的優先順序，這將影響我要選用的模型與思考程度
6. 請先把 tier 1 的問題修復
7. 請開始解決 tier 2 問題
8. 先推送更新
9. 應推送完成，確認後繼續維修 tier 3 和 4 的內容
10. 去吧 繼續做
11. 你上一次推送的更新有包含對話紀錄之類的檔案嗎
12. 把我們的對話紀錄補進這個檔案 `biolab-connect/ai_chat_logs`

## 已完成並合併至 `main` 的工作

### PR #2（`8c80742` / commit `564c68e`）
- 修正 ELISA 熱圖標籤對比與排版、中文化標籤、`/prep` 排版溢出與 AI 唯讀防竄改護欄。

### PR #3（`d3c90a4` / commit `42a37dc`）
- **Gemini 模型升級**：預設 `gemini-3.8-flash`，備援 `gemini-3.5-flash-lite`。
- **Biomni Agent 唯讀介面**：新增 `core/ai_assistant/biomni_client.py`、`tools/biomni_colab_bridge.py`、`/api/biomni/status` 與 `/api/biomni/query`，並在 `README.md` 補上使用說明。
- **Tier 1（項目 1–8）與 Tier 2（項目 9–15）補強**：
  - `exp09_purification` 純化表嚴謹性、圖例與標題修正、`RECOVERY_OVER_100` / `SPECIFIC_ACTIVITY_DROP` 警示。
  - `exp08_growth_curve` 光程／時間單位／lag phase 補強。
  - 工作區 `.run-strip` QC 狀態列、AI 側欄自動收合與雙圖切換、Excel TSV 貼上匯入、`/compare` 四態可比性比較頁。
  - 新增 `tests/test_tier2_features.py`，當時全套測試 242 passed。

## 進行中的 Tier 3 / 4 工作（本地分支 `feat/tier3-tier4-biotech-upgrades`）

- `experiments/exp07_qpcr/plugin.py`：新增組別平均 ± SD 與生物樣本數彙總、`LATE_CQ` (>35)、`EFFICIENCY_OUT_OF_RANGE` (90–110%)、`REFERENCE_GENE_SHIFT` (>1 cycle) 與 `LOW_BIOLOGICAL_N` 警示，並補齊 `FLAG_LABELS_ZH`。
- `experiments/exp06_western_blot/plugin.py`：新增獨立生物重複層級的組別平均 ± SD 與 `group_summary` 彙總，保留過曝旗標。
- `experiments/exp02_enzyme_kinetics/analysis.py`、`display.py`：由共變異矩陣推估 `Vmax` / `Km` 標準誤與 95% 信賴區間；在單位皆為莫耳濃度且速率為 `/min` 時換算 `kcat` 與 `kcat/Km`。
- `core/ingest/parser.py`：修正條件性必填欄位對其他樣本角色（如 `unknown` 列的 `known_conc`）的誤報。
- `web/routes_practice.py`：新增去識別化教學合成案例 `CASE-07`（exp03 pH）、`CASE-08`（exp04 ELISA）、`CASE-09`（exp07 qPCR）、`CASE-10`（exp09 純化）。
- `web/routes_workspace.py`、`web/templates/workspace.html`、`web/static/js/workspace.js`：Tab 02 原始數據表顯示中文角色標籤（保留原始代碼於 `title`）；修正 draft 序列化中 qPCR `NaN`（Undetermined）的 JSON 錯誤。
- 新增 `tests/test_tier3_features.py`，全套 pytest 248 passed（瀏覽器實機驗證發現之項目仍在修補中）。

## 安全與規範聲明
- 不包含 `.env`、API 金鑰、密碼或 `*.db` 資料庫檔案。
- 未修改 `contracts/schemas.py`、`contracts/base_experiment.py` 與 `requirements.txt`。
