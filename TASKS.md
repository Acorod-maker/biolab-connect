# BioLab Connect｜任務認領板 (TASKS.md)

> **認領規則（四機零衝突核心）**：
> 1. **不用預先一次分完**！誰有空就在群組喊一聲「我領 `任務編號`」，再告訴你的 AI Agent：「我認領了 `TASKS.md` 的 `X-X` 任務，請只修改該任務的獨佔路徑」。
> 2. **同一時間，一張任務卡只能有一台電腦修改**。做完後對 Agent 說 **「收工上傳」**，即可再領下一張卡！
> 3. **實驗開發順序秘訣**：先集中打通 **大任務一、二 ＋ `3-1`（Bradford 一號樣板卡帶）＋ `4-1`（配液工具）**；一旦 `3-1` 跑通，其他 `3-2`～`3-9` 直接叫 Agent 照抄 `3-1` 的結構擴充，畫面保證 100% 一致且超快！

---

## 🖥️ 大任務一：共用網站主機與資料底座（確保全站畫面一致）

| 編號 | 任務名稱 | 狀態 | 認領人 | 獨佔修改路徑（只准改這裡） | 驗收標準 |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **`1-1`** | **首頁與共用七頁籤網頁外殼** | `✅ 已完成` | 廖柏賢、陳元安 | `web/routes_home.py`<br>`web/routes_workspace.py`<br>`web/templates/base.html`<br>`web/templates/home.html`<br>`web/templates/workspace.html`<br>`web/templates/tabs/`<br>`web/static/` | 首頁顯示九大實驗卡片（區分已開放／規劃中）與一鍵載入示範；實驗頁整合單一精簡頂欄、左側滑出式導覽抽屜、七頁籤切換、Plotly 圖表渲染與點圖反查原始列。 |
| **`1-2`** | **通用匯入、SQLite 儲存與重做／匯出底座** | `✅ 已完成` | 廖柏賢、陳元安 | `core/ingest/`<br>`core/redo/`<br>`web/db.py`<br>`tests/test_ingest_redo.py` | 支援 CSV/Excel 讀取（含中文欄名與角色容錯、範例雙範本）、免 CSV 逐筆輸入與線上補填、區分 `biological_repeat_id` 與 `technical_repeat_id`；每次儲存產生新 `run_id` 不覆寫原檔；支援重做前後條件比對與報告匯出。 |

---

## 🧠 大任務二：兩大創新共用引擎（含二合一網頁 AI 小助手）

| 編號 | 任務名稱 | 狀態 | 認領人 | 獨佔修改路徑（只准改這裡） | 驗收標準 |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **`2-1`** | **跨組「四態可比較性檢查」引擎** | `✅ 已完成` | 王奕翔 | `core/comparability/`<br>`tests/test_comparability.py` | 輸入兩筆 `RunMetadata`，正確回傳四態（`可直接比較`／`需分層比較`／`資訊不足`／`不適合比較`），例如強制阻擋 Bradford 與 BCA 合併擬合，並支援去識別化摘要。 |
| **`2-2`** | **網頁右側「二合一 AI 小助手」**<br>*(按鈕引導排錯 ＋ 有護欄自由對話)* | `✅ 已完成` | 王奕翔 | `core/ai_assistant/`<br>`web/routes_api.py`<br>`web/templates/partials/ai_assistant.html`<br>`tests/test_ai_assistant.py` | **上半部**：依實驗規則樹顯示四塊診斷卡與「是/否/不知道」單題追問按鈕。<br>**下半部**：自由打字聊天框，呼叫 Gemini REST API 時強制帶入當前數據摘要與防幻覺護欄（不瞎猜器材壞掉）；無 `.env` 金鑰或斷網時自動降級「離線規則提示模式」。 |

---

## 🧪 大任務三：九大生化實驗卡帶（共用七頁籤網頁，9 個獨立小任務）

> 每個實驗小任務皆實作 `contracts/base_experiment.py` 介面，完成後將該卡帶的 `is_implemented = True` 打開，首頁就會自動點亮開放！

| 編號 | 實驗卡帶名稱 | 優先級 | 狀態 | 認領人 | 獨佔修改路徑（只准改這裡） | 驗收重點 |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| **`3-1`** | **實驗一：蛋白質定量 (Bradford／BCA)** | ⭐ **必做樣板** | `✅ 已完成` | 廖柏賢 | `experiments/exp01_bradford/`<br>`tests/test_exp01.py` | 04 節合成數據算出原液 `2.50 mg/mL`；漏填稀釋倍數時只報樣本濃度並提示；異常點（`0.4->0.20`）紅框保留不自動刪除；附標準曲線與殘差圖、6~10 題排錯規則。 |
| **`3-5`** | **實驗五：PCR 配液與 DNA 電泳** | ⭐ **第一版重點** | `✅ 已完成` | 陳元安 | `experiments/exp05_pcr_gel/`<br>`tests/test_exp05.py` | 頁內串接共用配液核心即時試算（兩階段流程）；電泳端支援匯入／逐筆輸入遷移距離對 $\log_{10}(\text{bp})$ 局部校正估算片段大小；陽性／無模板對照狀態與排錯追問。 |
| **`3-2`** | **實驗二：酵素動力學** | 🔹 第二階段 | `✅ 已完成` | 廖柏賢 | `experiments/exp02_enzyme_kinetics/`<br>`tests/test_exp02.py` | 時間區間求初速斜率、SciPy 擬合 $V_{\max}$ 與 $K_m$、訊號–時間圖與初速–受質濃度圖、未飽和參數不穩定提示。 |
| **`3-3`** | **實驗三：pH／溫度對酵素活性** | 🔹 第二階段 | `✅ 已完成` | 廖柏賢 | `experiments/exp03_ph_temp/`<br>`tests/test_exp03.py` | 原始／相對活性切換、平均值與 SD 所有點圖、反應當下溫度 vs 預保溫剩餘活性追問。 |
| **`3-4`** | **實驗四：ELISA（抗體辨識與定量）** | 🔹 第二階段 | `✅ 已完成` | 陳元安 | `experiments/exp04_elisa/`<br>`tests/test_exp04.py` | SciPy 4PL S 型曲線擬合、有孔位時輸出 96 孔盤熱圖（無孔位不偽造）、超出標準範圍不硬算。 |
| **`3-6`** | **實驗六：SDS-PAGE／Western blot** | 🔹 後續擴充 | `✅ 已完成` | 陳元安 | `experiments/exp06_western_blot/`<br>`tests/test_exp06.py` | 匯入量化強度表、扣背景與內參正規化倍數點圖、防單膜偽充獨立生物重複、內參穩定性與過曝追問。 |
| **`3-7`** | **實驗七：qPCR 相對表現量** | 🔹 後續擴充 | `✅ 已完成` | 陳元安 | `experiments/exp07_qpcr/`<br>`tests/test_exp07.py` | Cq 表核對參考基因與校準組、計算 $\Delta\text{Cq}$／$\Delta\Delta\text{Cq}$／$2^{-\Delta\Delta\text{Cq}}$ 點圖、未檢出禁填 `Cq=0` 防呆。 |
| **`3-8`** | **實驗八：微生物生長曲線 (OD600)** | 🔹 後續擴充 | `✅ 已完成` | 陳元安 | `experiments/exp08_growth_curve/`<br>`tests/test_exp08.py` | $\ln(\text{校正 OD})$–時間圖、指數區間斜率 $\mu$ 與倍增時間 $\ln 2/\mu$、高濁度稀釋倍數核對追問。 |
| **`3-9`** | **實驗九：蛋白質純化與分餾** | 🔹 後續擴充 | `✅ 已完成` | 陳元安 | `experiments/exp09_purification/`<br>`tests/test_exp09.py` | 分餾訊號圖與純化表（總蛋白、總活性、比活性、回收率、純化倍數）、回收率 >100% 追問檢查。 |

---

## 🧰 大任務四：獨立共用小工具與參考素材

| 編號 | 任務名稱 | 狀態 | 認領人 | 獨佔修改路徑（只准改這裡） | 驗收標準 |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **`4-1`** | **稀釋與 PCR 配液計算器（Web ＋ `tkinter` 桌面 GUI）** | `✅ 已完成` | 王奕翔 | `core/prep/`<br>`gui/prep_tkinter.py`<br>`web/routes_prep.py`<br>`web/templates/prep.html`<br>`tests/test_prep.py` | `core/prep/calculator.py` 實作純算式（$C_1V_1=C_2V_2$ 與 PCR Master Mix 共用／個別管試算）；網頁專頁與 `tkinter` 視窗呼叫同一函式且計算結果完全一致。 |
| **`4-2`** | **權威教材／文獻來源爬蟲與證據卡** | `✅ 已完成` | 王奕翔 | `tools/crawler/`<br>`fixtures/reference_cards.json` | 使用 `requests` + `BeautifulSoup4` 抓取計劃書第 19 節公開教材標題、網址、分類與取得時間，存成靜態證據卡供各實驗原理頁與 AI 小助手引用。 |
| **`4-3`** | *(選配加分)* **BioPrep-Voice 語音紀錄 & 案例練習庫** | `✅ 已完成` | 王奕翔 | `web/static/js/voice_note.js`<br>`web/routes_practice.py`<br>`web/templates/practice.html` | 瀏覽器 Web Speech API 口述事件轉文字（確認後填入操作紀錄）；以及讀取去識別化合成案例讓學生先選證據再看解析。 |

---

## 🎬 大任務五：期末驗收、影音與 AI 對話打包（12/19～12/21 收尾）

| 編號 | 任務名稱 | 狀態 | 認領人 | 產出位置 | 驗收標準 |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **`5-1`** | **全站整合測試 ＆ 全組 AI 對話記錄打包** | `待認領` | - | `ai_chat_logs/`<br>雙擊 `4_期末打包全組AI對話紀錄.bat` | 確認 5 位組員具名資料夾內皆有開發對話紀錄（`md`/`json`/`txt`），一鍵壓縮產出 `dist/第9組_AI對話記錄.zip`。 |
| **`5-2`** | **封面圖、投影片更新 ＆ 5 分鐘實機演示影片** | `待認領` | - | `docs/`（勿放超過 100MB 影片進 Git） | 更新簡報第 8 頁套件表與實際程式一致；錄製實機操作演示影片（**嚴格控制在 5 分鐘內、檔案 < 200MB**）並於 `12/21` 上傳。 |
