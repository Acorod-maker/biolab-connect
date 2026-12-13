"""本卡帶隨分析快照保存的展示設定。"""

DISPLAY_SPEC = {
    "version": 1,
    "metrics": {
        "condition_kind": {"label": "條件種類", "order": 10},
        "assay_mode": {"label": "量測模式", "order": 20},
        "measurement_type": {"label": "資料類型", "order": 30},
        "reference_source": {"label": "參考組來源", "order": 40},
        "relative_sd_explanation": {"label": "相對活性標準差的意義", "group": "detail"},
        "highest_conditions": {"label": "最高已觀察平均值的條件", "group": "detail"},
        "raw_observations": {"label": "原始觀測明細", "group": "detail", "fields": {
            "sample_id": {"label": "樣本編號"}, "biological_repeat_id": {"label": "生物重複"},
            "technical_repeat_id": {"label": "技術重複"}, "condition_val": {"label": "條件值"},
            "value": {"label": "原始量測值"}, "unit": {"label": "單位"},
            "row_index": {"label": "原始列索引（由 0 起）"},
        }},
        "measurement_unit": {"label": "量測單位", "group": "detail"},
        "condition_unit": {"label": "條件單位", "group": "detail"},
    },
    "results": {
        "condition_val": {"label": "條件值", "unit_from": "condition_unit", "order": 10},
        "condition_kind": {"label": "條件種類", "order": 20},
        "assay_mode": {"label": "量測模式", "order": 30},
        "measurement_type": {"label": "資料類型", "order": 40},
        "unit": {"label": "量測單位", "order": 50},
        "raw_values": {"label": "原始觀測", "order": 60},
        "mean": {"label": "生物重複平均", "unit_from": "measurement_unit", "precision": 4, "order": 70},
        "sd": {"label": "生物重複標準差", "unit_from": "measurement_unit", "precision": 4, "order": 80},
        "biological_n": {"label": "獨立生物重複數", "order": 90},
        "technical_count": {"label": "技術觀測數", "order": 100},
        "relative_mean": {"label": "相對活性平均", "unit": "%", "precision": 4, "order": 110},
        "relative_sd": {"label": "相對活性標準差（固定參考基準）", "unit": "%", "precision": 4, "order": 120},
        "reference_source": {"label": "參考組來源", "order": 130},
        "quality": {"label": "品質提示", "order": 140},
    },
}
