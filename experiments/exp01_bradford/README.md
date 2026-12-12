# BioLab Connect 實驗模組開發樣板指南

## 1. 閱讀順序與修改邊界

依序閱讀 [AGENTS.md](../../AGENTS.md)、[TASKS.md](../../TASKS.md)、
[schemas.py](../../contracts/schemas.py) 與 [base_experiment.py](../../contracts/base_experiment.py)。
先認領任務卡，僅修改該卡允許的實驗資料夾與專屬測試；契約與他人路徑不得擅改。
下列程式以 Bradford 為**軟體結構**示例，不代表其科學模型適用其他實驗。

## 2. 現有樣板的結構

- [plugin.py](./plugin.py)：卡帶資訊、範本與條件欄位、示範資料入口及診斷規則。
- [analysis.py](./analysis.py)：Bradford 教學計算、品質旗標、結果表及圖表。
- [display.py](./display.py)：隨分析快照保存的 Bradford 展示設定。
- [__init__.py](./__init__.py)：匯出卡帶類別。
- [test_exp01.py](../../tests/test_exp01.py)：合成資料、模型限制及反查測試。

其他實驗可沿用責任分離的做法，不必使用完全相同的檔案數量。

## 3. 六個必要方法

卡帶繼承 `BaseExperimentPlugin`，並提供自身 `exp_id`、標題、
`method_versions` 等屬性。方法簽名及確切型別以契約為準：

| 方法 | 輸入與輸出 | 主要用途 |
|---|---|---|
| `get_template_columns()` | 無參數；回傳字典清單，每項含 `name`、`label`、`required` 字串 | 頁籤一、二與 CSV 範本／匯入檢查 |
| `get_condition_fields()` | 無參數；回傳欄位字典清單，包含 `name`、`label`、`type`；`select` 需 `options` | 頁籤三條件表單；實際可比性仍由專屬引擎判定 |
| `get_comparability_keys()` | 無參數；回傳 `must_match`、`stratify_if_diff`、`required_info` 三組字串清單 | 跨組可比較性所需條件；串接狀態須另確認 |
| `load_demo_dataset()` | 無參數；回傳 `(RunMetadata, list[ObservationRow])` | 載入明確標記 `is_synthetic_demo=True` 的教學合成資料 |
| `analyze(rows, metadata)` | 接收觀測清單與 `RunMetadata`；回傳 `AnalysisSummary`，識別碼及方法必須與輸入一致 | 頁籤四、五，以及保存與報告 |
| `get_diagnostic_rules()` | 無參數；回傳規則字典清單；參考樣板的 `question_id`、`phenomenon`、`causes`、`prompt` | 頁籤六與 AI 證據核對；當前 Run 互動及多輪追問尚待任務 2-2 |

## 4. 資料契約與流程

`ObservationRow` 保留每筆原始值、角色、單位及生物／技術重複 ID；
`RunMetadata` 保存實驗、組別、方法、條件與操作紀錄。
`analyze()` 使用兩者產生 `AnalysisSummary`：`status` 為 `ok`、
`needs_info` 或 `error`；`missing_fields` 與 `QualityFlag` 說明缺失及限制，
`result_table` 與 `plotly_payload` 出自同一次 Python 分析，
`ThreeSentences` 分別說明算到什麼、根據什麼、不能說什麼。

網站先處理草稿；正式保存後觀測與分析快照不可覆寫。重做使用新
`run_id`，保留 `parent_run_id`、更動因素與必要操作紀錄。
不可把技術重測當作獨立生物樣本、將缺失值補零或自動刪除偏離點。

## 5. 選配分析版本資訊

由可信的卡帶程式產生 `metrics["analysis_provenance"]`，並隨快照保存；
不要讀取匯入資料中的宣稱來標記已驗證。展示層目前識別以下結構：

| 欄位 | 有效要求 |
|---|---|
| `schema_version` | 必填整數 `1`（不是布林值） |
| `module` | 必填，等於摘要及目前實驗的 `exp_id` |
| `analysis_version` | 必填非空字串，識別分析程式版本 |
| `method_version` | 必填，與摘要的 `method_version` 一致 |
| `method_support` | 必填，`supported` 或 `unsupported` |
| `is_preview` | 必填；支援的方法為布林值，未支援可為布林值或 `None` |
| `scope` | 必填，`educational` 或 `not_applicable` |
| `limitations` | 必填非空字串，明確描述可用範圍與限制 |

缺少或不符合規格時保守提示版本資訊不明；舊 Bradford 快照保留前置預覽警告。
`is_implemented` 是卡帶開放狀態，`method_support` 是方法支援狀態，
`status` 是本次分析狀態；`scope`、`is_preview` 與分析程式版本又是不同概念。
教學、非預覽或 `ok` 都不等於方法已全面驗證。

## 6. 選配展示設定

`metrics["display_spec"]` 使用 `{"version": 1, "metrics": {...}, "results": {...}}`；
兩個對照表以實際指標／結果欄位代碼為鍵。設定只接受 JSON 相容純資料，
不能放 HTML、JavaScript 或公式。未設定的欄位仍以原鍵顯示；
未知版本會回退至一般展示。設定和 `analysis_provenance` 不列入科學指標比較。

| 設定 | 實際用途 |
|---|---|
| `label`、`symbol` | 名稱與符號，皆為字串 |
| `unit`、`unit_from` | 單位字串；`unit_from` 指向 `metrics` 內的字串欄位，存在時優先 |
| `precision` | 整數 0–12，顯示小數位；無效時用 4，極小／極大數值使用科學記號 |
| `order` | 整數，愈小愈前；其他欄位保留並回退 |
| `group` | `detail` 強制列於明細；純量預設列於摘要，複雜資料列於明細 |
| `description` | 網站上的簡短說明文字 |
| `kind` | `range` 將長度為 2 的純量列表呈現為範圍 |
| `fields` | 字典／字典清單內的子欄位設定，可巢狀 |
| `true_label`、`false_label` | 布林值的語意文字 |

下例同時示範數值、單位、詳細表、布林與範圍，可直接以專案 Python 執行；
數據僅供格式測試，不代表任何科學方法：

```python
import json
from contracts.schemas import AnalysisSummary, QualityFlag, ThreeSentences
from core.redo.presentation import display_context

summary = AnalysisSummary(
    run_id="SYNTHETIC-1", exp_id="synthetic_example", method_version="demo",
    status="needs_info", missing_fields=["calibration"],
    quality_flags=[QualityFlag("CALIBRATION_MISSING", "warning", "請核對校正紀錄。")],
    metrics={
        "rate": 1.23456, "unit_name": "mm/s", "checked": False,
        "interval": [0.1, 0.9], "details": [{"item": "A", "reading": 1.2}],
        "analysis_provenance": {
            "schema_version": 1, "module": "synthetic_example", "analysis_version": "1.0",
            "method_version": "demo", "method_support": "supported", "is_preview": False,
            "scope": "educational", "limitations": "合成格式示例，不能推論真實實驗。",
        },
        "display_spec": {
            "version": 1,
            "metrics": {
                "rate": {"label": "速率", "symbol": "v", "unit_from": "unit_name",
                         "precision": 3, "order": 1, "group": "summary", "description": "合成數值"},
                "checked": {"label": "校正狀態", "true_label": "已核對", "false_label": "未核對"},
                "interval": {"label": "範圍", "kind": "range", "unit": "mm"},
                "details": {"label": "明細", "group": "detail", "fields": {
                    "item": {"label": "項目"}, "reading": {"label": "讀值", "precision": 2}}},
            },
            "results": {"distance": {"label": "距離", "unit": "mm", "precision": 3, "order": 1}},
        },
    },
    result_table=[{"distance": 1.23456, "code": "A"}],
    plotly_payload={"traces": [{"x": [1], "y": [1.23456], "mode": "markers",
                                "customdata": [{"row_indices": [0]}]}], "layout": {}},
    three_sentences=ThreeSentences("提供一筆合成結果。", "來自合成觀測。", "不可推論真實實驗。"),
)
assert "距離（mm）" in display_context(summary)["columns"]
assert any(item["label"] == "明細" for item in display_context(summary)["details"])
json.dumps(summary.to_dict(), ensure_ascii=False, allow_nan=False)
```

此處索引 `0` 僅假定呼叫者傳入的第一筆觀測確實對應該點。
實際資料不足時應如例子回報 `needs_info` 與缺失項，不可包裝成完整結論。

## 7. 圖表及原始資料反查

`plotly_payload` 為純 JSON 資料，`traces` 為 Plotly 資料清單，`layout`
為軸、標題等設定。`figures` 是額外圖表清單；下列三種形狀均可使用：

```python
main = {"traces": [{"x": [1], "y": [2], "mode": "markers",
                    "customdata": [{"row_indices": [0]}]}], "layout": {"title": "主圖"}}
with_extras = {**main, "figures": [
    {"title": "副圖一", "traces": [{"x": [1], "y": [3]}], "layout": {}},
    {"title": "副圖二", "traces": [{"x": [1], "y": [4]}], "layout": {}},
]}
figures_only = {"figures": [{"title": "單張副圖", "traces": [{"x": [1], "y": [2]}], "layout": {}}]}
```

每個點的 `customdata` 可提供 `{"row_indices": [0, 1]}` 指向多筆輸入列，
或提供 `row_ids` 字典清單；每個識別字典至少含非空 `sample_id`、
`biological_repeat_id`、`technical_repeat_id`，並須唯一匹配目前原始列。
索引由 0 起，必須對應傳入 `analyze()` 的**原始順序**；排序或分組後不可直接改用新位置。
無可靠關聯的點與擬合線不要附假索引。瀏覽器只渲染保存的圖，不重算模型。

## 8. 保存與四種匯出

保存時將 `AnalysisSummary` 作為快照；開啟舊版本不會自動套用新版卡帶計算或展示設定。
頁籤七提供原始觀測 CSV、分析結果 CSV、Excel 七工作表及圖文 HTML。
原始 CSV 保留契約欄名，可重新匯入；結果 CSV 使用欄位聯集，並以
`__biolab_run_id`、`__biolab_exp_id`、`__biolab_method_version` 與
`__biolab_units` 紀錄識別與單位對照，不是原始匯入檔。
結果數值不拼接單位。Excel 數值格受試算表精度限制，摘要另附 Python 原始數值文字；
公式風險文字以單引號防護。HTML 圖表需 Plotly CDN，離線仍可閱讀表格與摘要。
這些展示格式不修改保存的原始數值。

## 9. 交付前驗收

- 檢查角色、數值、單位及必填資料；準備正常、異常與缺失的合成案例。
- 分開生物重複與技術重複，保留偏離點，明確顯示資料不足及方法限制。
- 驗證表格與圖表同源、原始列反查、`json.dumps(..., allow_nan=False)`。
- 保存並重新開啟歷史版本，確認重做產生新版本且原始資料未覆寫。
- 測試四種匯出、報告內容與快照一致、實際網站操作及完整回歸測試。
- 通過方法及整合驗收後才調整卡帶開放狀態；BCA 目前仍未支援。

其他實驗可以參考 Bradford 的軟體架構；各自科學模型、條件與判讀規則必須獨立確認。
