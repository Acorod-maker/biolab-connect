"""Bradford 的選配快照展示規格；只影響顯示，不改動分析數值。"""

DISPLAY_SPEC = {
    "version": 1,
    "metrics": {
        "blank_mean": {"label": "空白平均值", "precision": 4, "group": "summary", "order": 10},
        "slope": {"label": "斜率", "precision": 4, "group": "summary", "order": 20},
        "intercept": {"label": "截距", "precision": 4, "group": "summary", "order": 30},
        "r_squared": {"label": "決定係數", "symbol": "R²", "precision": 4, "group": "summary", "order": 40},
        "standard_range": {"label": "標準範圍", "unit_from": "concentration_unit", "kind": "range", "group": "summary", "order": 50},
        "model": {"label": "分析模型", "group": "summary", "order": 60},
        "concentration_unit": {"label": "濃度單位", "group": "detail"},
        "standard_count": {"label": "標準觀測數", "group": "detail"},
        "blank_count": {"label": "空白觀測數", "group": "detail"},
        "outlier_check": {"label": "偏離點檢查", "group": "detail", "fields": {
            "method": {"label": "檢查方法"}, "performed": {"label": "執行狀態", "true_label": "已執行", "false_label": "未執行"},
            "limitations": {"label": "判讀限制"},
        }},
        "residuals": {"label": "標準點殘差明細", "group": "detail", "fields": {
            "row_index": {"label": "原始列索引（由 0 起）"}, "sample_id": {"label": "樣本編號"},
            "residual": {"label": "殘差", "precision": 4},
        }},
        "repeatability": {"label": "重複性資訊", "group": "detail", "fields": {
            "sample_id": {"label": "樣本編號"}, "biological_repeat_id": {"label": "生物重複編號"},
            "technical_observations": {"label": "技術觀測數"}, "unique_technical_ids": {"label": "不同技術重測編號數"},
            "raw_signal_sd": {"label": "原始訊號標準差", "precision": 4}, "biological_n": {"label": "生物重複數"},
        }},
    },
    "results": {
        "sample_id": {"label": "樣本編號", "order": 10},
        "raw_od": {"label": "原始吸光值", "precision": 4, "order": 20},
        "net_od": {"label": "校正後吸光值", "precision": 4, "order": 30},
        "sample_conc_mg_ml": {"label": "樣本濃度", "unit": "mg/mL", "precision": 4, "order": 40},
        "dilution_factor": {"label": "稀釋倍數", "precision": 4, "order": 50},
        "stock_conc_mg_ml": {"label": "原液濃度", "unit": "mg/mL", "precision": 4, "order": 100},
        "biological_repeat_id": {"label": "生物重複編號", "order": 70},
        "technical_repeat_id": {"label": "技術重複編號", "order": 80},
        "well_pos": {"label": "孔位", "order": 90},
    },
}
