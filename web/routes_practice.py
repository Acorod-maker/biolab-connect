"""去識別化案例練習庫路由 (web/routes_practice.py) — 對應任務卡 4-3"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from flask import Blueprint, render_template, request

bp_practice = Blueprint("practice", __name__)

ROOT_DIR = Path(__file__).resolve().parents[1]
REFERENCE_CARDS_PATH = ROOT_DIR / "fixtures" / "reference_cards.json"

# 明確標註的「去識別化教學合成案例」：無任何學生姓名、學號或真實組別識別資訊
SYNTHETIC_CASES: list[dict[str, Any]] = [
    {
        "case_id": "CASE-01",
        "exp_id": "exp01_bradford",
        "exp_label": "實驗一：蛋白質定量 (Bradford)",
        "difficulty": "基礎",
        "title": "標準曲線單點偏低 ＋ 未知樣本漏填稀釋倍數",
        "is_synthetic_demo": True,
        "anonymized_tag": "去識別化教學合成案例｜無個人或組別識別資訊",
        "scenario": (
            "某次 Bradford 595 nm 蛋白質定量練習中，0.4 mg/mL 標準品吸光值明顯低於線性趨勢，"
            "且未知樣本 U1 的「稀釋倍數」欄位留空（實際上實驗筆記疑似稀釋過，但未補登記）。"
        ),
        "conditions": [
            "定量方法：Bradford (595 nm)",
            "標準品：BSA (0.0 ~ 1.0 mg/mL)",
            "未知樣本 U1 稀釋倍數：未填寫",
        ],
        "data_columns": ["樣本編號", "角色", "已知濃度 (mg/mL)", "OD595 均值", "備註旗標"],
        "data_rows": [
            ["STD-0.2", "standard", "0.20", "0.142", "正常"],
            ["STD-0.4", "standard", "0.40", "0.200", "OUTLIER_RETAINED（明顯偏低）"],
            ["STD-0.6", "standard", "0.60", "0.425", "正常"],
            ["STD-0.8", "standard", "0.80", "0.562", "正常"],
            ["Unknown-U1", "unknown", "-", "0.355", "稀釋倍數未填"],
        ],
        "question": "在解釋這批數據前，哪些證據與處理原則才是科學上正確的？（可複選）",
        "evidence_options": [
            {
                "id": "E1",
                "text": "保留 STD-0.4 異常點並標記紅框（OUTLIER_RETAINED），先回查移液／混合紀錄而非自動刪除衝高 R²。",
            },
            {
                "id": "E2",
                "text": "因 Unknown-U1 缺少稀釋倍數，僅能報告「上機樣本濃度」，不可直接宣稱原液濃度。",
            },
            {
                "id": "E3",
                "text": "直接刪除 STD-0.4 讓 R² 達到 0.999，並預設稀釋倍數為 5 倍算出原液濃度。",
            },
            {
                "id": "E4",
                "text": "由單點偏低即可斷定分光光度計光源故障（機率 85%），不需檢查移液操作。",
            },
        ],
        "correct_evidence_ids": ["E1", "E2"],
        "explanation": {
            "what_observed": "STD-0.4 殘差明顯偏低（標記 OUTLIER_RETAINED），且 Unknown-U1 缺少稀釋倍數欄位。",
            "based_on": "依據蛋白質定量數據分析原則：異常點須保留查因，原液濃度推算必須依賴已紀錄之稀釋倍數。",
            "what_cannot_claim": "未核對移液紀錄前不可自動刪除異常點，也不可在未填稀釋倍數時推測原液濃度或瞎猜儀器故障機率。",
            "next_action": "1. 補查 STD-0.4 配液與混合紀錄，若重做應建立新 run_id 保留原版；2. 補填 U1 稀釋倍數後再重新計算原液濃度。",
        },
        "reference_ids": ["REF-01", "REF-02"],
    },
    {
        "case_id": "CASE-02",
        "exp_id": "exp01_bradford",
        "exp_label": "跨組比較：Bradford vs BCA",
        "difficulty": "基礎",
        "title": "不同組別分別用 Bradford 與 BCA，想合併在同一條標準曲線比較",
        "is_synthetic_demo": True,
        "anonymized_tag": "去識別化教學合成案例｜無個人或組別識別資訊",
        "scenario": (
            "兩組同學測定同一批粗萃蛋白液：Run-A 使用 Bradford（595 nm，BSA 標準品），"
            "Run-B 使用 BCA（562 nm，BSA 標準品），兩組打算將所有標準點合併成一條總標準曲線並直接比較吸光值。"
        ),
        "conditions": [
            "Run-A：Bradford 法、595 nm、BSA 標準品",
            "Run-B：BCA 法、562 nm、BSA 標準品",
        ],
        "data_columns": ["版本", "定量方法", "測定波長", "0.5 mg/mL 標準品吸光值"],
        "data_rows": [
            ["Run-A", "Bradford", "595 nm", "0.352"],
            ["Run-B", "BCA", "562 nm", "0.518"],
        ],
        "question": "比較前先查條件：這兩筆資料的可比較性狀態與正確處置為何？（可複選）",
        "evidence_options": [
            {
                "id": "E1",
                "text": "兩者屬跨方法（Bradford vs BCA）且波長與呈色化學機制不同，應判定為「不適合比較」並阻擋合併擬合。",
            },
            {
                "id": "E2",
                "text": "各自在所屬方法內建立標準曲線算出濃度後，仍須註明不同方法對緩衝液干擾與蛋白胺基酸組成靈敏度不同。",
            },
            {
                "id": "E3",
                "text": "因為兩組都使用 BSA 當標準品，可以直接把 595 nm 與 562 nm 吸光值合併做線性回歸。",
            },
            {
                "id": "E4",
                "text": "只要把 Run-B 的吸光值乘以 0.68 校正成與 Run-A 接近，就能直接合併分析。",
            },
        ],
        "correct_evidence_ids": ["E1", "E2"],
        "explanation": {
            "what_observed": "Run-A（Bradford 595 nm）與 Run-B（BCA 562 nm）採用不同呈色化學原理與波長。",
            "based_on": "四態可比較性檢查規則：關鍵方法欄位（assay_method、wavelength_nm）不匹配即為「不適合比較（incomparable）」。",
            "what_cannot_claim": "不可將兩組原始吸光值合併擬合，也不可隨意乘以經驗係數硬湊成同一條曲線。",
            "next_action": "各自以同方法標準曲線獨立計算濃度，並檢查樣本緩衝液是否含去垢劑或還原劑干擾。",
        },
        "reference_ids": ["REF-01", "REF-02"],
    },
    {
        "case_id": "CASE-03",
        "exp_id": "exp02_enzyme_kinetics",
        "exp_label": "實驗二：酵素動力學",
        "difficulty": "進階",
        "title": "受質濃度尚未達飽和平台，直接外推 Vmax 與 Km",
        "is_synthetic_demo": True,
        "anonymized_tag": "去識別化教學合成案例｜無個人或組別識別資訊",
        "scenario": (
            "某酵素動力學合成實驗測試受質濃度 0.2 ~ 2.0 mM，初速 v0 隨受質濃度幾乎仍呈直線上升，"
            "尚未出現明顯彎折趨近平台，但擬合程式仍吐出一組 Vmax = 18.4、Km = 9.6 mM。"
        ),
        "conditions": [
            "最大測試受質濃度 [S]max：2.0 mM",
            "擬合估算 Km：9.6 mM（約為 [S]max 的 4.8 倍）",
        ],
        "data_columns": ["受質濃度 [S] (mM)", "初速 v0 (µM/min)", "曲線位置"],
        "data_rows": [
            ["0.2", "0.38", "近似線性上升"],
            ["0.5", "0.91", "近似線性上升"],
            ["1.0", "1.72", "近似線性上升"],
            ["2.0", "3.15", "仍未達飽和平台"],
        ],
        "question": "面對這組未飽和的動力學數據，應引用哪些證據判讀？（可複選）",
        "evidence_options": [
            {
                "id": "E1",
                "text": "估算 Km (9.6 mM) 遠高於最高測試受質濃度 [S]max (2.0 mM)，代表受質未達飽和，Vmax 與 Km 參數高度不穩定。",
            },
            {
                "id": "E2",
                "text": "應優先檢查反應初期線性區段確認初速正確，並規劃補足更高受質濃度（涵蓋數倍 Km）再重做擬合。",
            },
            {
                "id": "E3",
                "text": "只要改用 Lineweaver-Burk 雙倒數作圖，就能準確解出真實 Vmax 與 Km，不需補測高濃度。",
            },
            {
                "id": "E4",
                "text": "曲線接近直線代表酵素已經完全變性失活。",
            },
        ],
        "correct_evidence_ids": ["E1", "E2"],
        "explanation": {
            "what_observed": "v0–[S] 曲線在 0.2 ~ 2.0 mM 幾乎呈線性，且擬合 Km 遠大於 [S]max。",
            "based_on": "米氏動力學非線性擬合原則：若最高受質濃度未能覆蓋飽和彎折區，Vmax 與 Km 高度共線且誤差極大。",
            "what_cannot_claim": "不可將此未飽和外推的 Vmax/Km 當作可靠常數，也無法靠雙倒數轉換憑空補出缺失的高濃度資訊。",
            "next_action": "在受質溶解度與酵素活性允許範圍內提高受質濃度梯度（例如 5、10、20 mM）重新量測初速。",
        },
        "reference_ids": ["REF-03", "REF-04"],
    },
    {
        "case_id": "CASE-04",
        "exp_id": "exp05_pcr_gel",
        "exp_label": "實驗五：PCR 配液與 DNA 電泳",
        "difficulty": "基礎",
        "title": "樣本與無模板對照（NTC）同時出現 500 bp 條帶",
        "is_synthetic_demo": True,
        "anonymized_tag": "去識別化教學合成案例｜無個人或組別識別資訊",
        "scenario": (
            "1.5% 瓊脂糖電泳結果顯示：陽性對照（POS）、待測樣本 WT 以及無模板對照（NTC）"
            "在約 500 bp 位置皆出現清晰亮帶。"
        ),
        "conditions": [
            "預期產物長度：500 bp",
            "凝膠編號：GEL-01（1.5% Agarose）",
            "NTC 管：僅加共用 Master Mix ＋ 無核酸酶水",
        ],
        "data_columns": ["泳道", "樣本編號", "角色", "估算大小 (bp)"],
        "data_rows": [
            ["L2", "POS-CTRL", "positive_ctrl", "502 bp"],
            ["L3", "NTC-1", "negative_ctrl", "498 bp（異常亮帶）"],
            ["L4", "Sample-WT", "unknown", "501 bp"],
        ],
        "question": "依據電泳與對照組證據，下列哪項判斷正確？（可複選）",
        "evidence_options": [
            {
                "id": "E1",
                "text": "NTC 出現與預期產物相近大小的條帶，指向試劑、引子或加樣交叉污染（NTC_CONTAMINATION）。",
            },
            {
                "id": "E2",
                "text": "本次實驗不可直接宣稱 Sample-WT 為真陽性，必須更換新分裝試劑與濾芯吸頭後重配驗證。",
            },
            {
                "id": "E3",
                "text": "因為 POS-CTRL 與 Sample-WT 都有 500 bp 亮帶，只要忽略 NTC 泳道就能結案報告成功。",
            },
            {
                "id": "E4",
                "text": "498 bp 條帶一定是引子二聚體（primer-dimer），不影響實驗判讀。",
            },
        ],
        "correct_evidence_ids": ["E1", "E2"],
        "explanation": {
            "what_observed": "無模板對照（NTC）出現約 498 bp 條帶，與目標產物（500 bp）高度重疊。",
            "based_on": "PCR 品質控制原則：NTC 用於監控外源 DNA 或交叉污染，一旦污染即失去陰性基準（引子二聚體通常 < 100 bp，非 500 bp）。",
            "what_cannot_claim": "在 NTC 未排除污染前，不能宣稱 Sample-WT 的 500 bp 條帶來自樣本本身。",
            "next_action": "更換無核酸酶水與新分裝 Master Mix／引子，最後才開蓋加陽性對照並使用帶濾芯吸頭重新進行 PCR。",
        },
        "reference_ids": ["REF-06", "REF-07"],
    },
    {
        "case_id": "CASE-05",
        "exp_id": "exp06_western_blot",
        "exp_label": "實驗六：SDS-PAGE / Western Blot",
        "difficulty": "進階",
        "title": "同一張轉印膜重複曝光 3 次，當作獨立生物重複 n = 3",
        "is_synthetic_demo": True,
        "anonymized_tag": "去識別化教學合成案例｜無個人或組別識別資訊",
        "scenario": (
            "某合成資料表中，處理組只有 1 份細胞裂解液上樣於單一轉印膜，但連續拍攝 30s、60s、90s 三張影像量化，"
            "並將 3 筆數值都填作不同的 biological_repeat_id 以計算 p 值。"
        ),
        "conditions": [
            "轉印膜數量：1 張（Membrane-1）",
            "實際獨立樣本：Control 1 管、Treated 1 管",
            "重複來源：同膜三次不同曝光時間",
        ],
        "data_columns": ["sample_id", "實際來源", "誤填欄位", "正規化倍數"],
        "data_rows": [
            ["Treated-30s", "同一份樣本 / 同膜", "誤填 Bio-1", "2.12"],
            ["Treated-60s", "同一份樣本 / 同膜", "誤填 Bio-2", "2.08"],
            ["Treated-90s", "同一份樣本 / 同膜", "誤填 Bio-3（接近過曝）", "1.65"],
        ],
        "question": "請選出符合科學工程紅線的證據判讀：（可複選）",
        "evidence_options": [
            {
                "id": "E1",
                "text": "同膜多次曝光屬於技術重測（technical_repeat_id），不可混充為獨立生物重複樣本數 n = 3。",
            },
            {
                "id": "E2",
                "text": "90s 曝光倍數明顯下降，需檢核是否因訊號飽和過曝（saturation）壓縮高低差異。",
            },
            {
                "id": "E3",
                "text": "只要三次曝光的數值標準差很小，就能證明處理組具統計顯著上升（p < 0.05）。",
            },
            {
                "id": "E4",
                "text": "為提高倍數，只需保留 30s 與 60s 並刪除 90s 紀錄即可。",
            },
        ],
        "correct_evidence_ids": ["E1", "E2"],
        "explanation": {
            "what_observed": "單一生物樣本在同膜上的三次曝光被誤記為三個獨立生物重複，且高曝光時間出現倍數壓縮。",
            "based_on": "紅線二「區分生物重複與技術重複」與 Western Blot 線性動態範圍原則：n 必須由獨立培養／處理之生物樣本數決定。",
            "what_cannot_claim": "本資料實際獨立樣本數僅 n = 1，不可宣稱具組間統計顯著性。",
            "next_action": "修正 biological_repeat_id 與 technical_repeat_id 分類，避開過曝曝光條件，並補齊獨立生物重複實驗。",
        },
        "reference_ids": ["REF-08"],
    },
    {
        "case_id": "CASE-06",
        "exp_id": "exp08_growth_curve",
        "exp_label": "實驗八：微生物生長曲線 (OD600)",
        "difficulty": "基礎",
        "title": "OD600 超過 1.3 未稀釋量測，導致指數生長期斜率低估",
        "is_synthetic_demo": True,
        "anonymized_tag": "去識別化教學合成案例｜無個人或組別識別資訊",
        "scenario": (
            "菌液培養 4 小時後直接未稀釋測得 OD600 = 1.35，5 小時測得 OD600 = 1.48，"
            "同學直接將全部時間點納入 ln(OD600) 線性回歸計算比生長速率 μ。"
        ),
        "conditions": [
            "測定波長：600 nm",
            "稀釋倍數：全程填 1（未稀釋）",
            "儀器線性上限參考：OD600 ≈ 0.8 ~ 1.0",
        ],
        "data_columns": ["培養時間 (h)", "量測 OD600", "稀釋倍數", "ln(OD600)"],
        "data_rows": [
            ["1.0", "0.12", "1", "-2.12"],
            ["2.0", "0.28", "1", "-1.27"],
            ["3.0", "0.64", "1", "-0.45"],
            ["4.0", "1.35（高濁度警示）", "1", "+0.30"],
            ["5.0", "1.48（高濁度警示）", "1", "+0.39"],
        ],
        "question": "要正確估算比生長速率 μ 與倍增時間 Td，應依據哪些證據？（可複選）",
        "evidence_options": [
            {
                "id": "E1",
                "text": "OD600 > 1.0 易受多重散射偏離比爾定律，高濁度樣本應先以培養基稀釋至線性區（如 0.1~0.6）量測再乘回稀釋倍數。",
            },
            {
                "id": "E2",
                "text": "計算比生長速率 μ 時應選取對數生長期的線性區段（如 1~3 h），而非把偏離線性的高濁度點硬套進直線。",
            },
            {
                "id": "E3",
                "text": "將全部 1~5 h 一起做線性回歸得到的 μ 一定比較準，因為資料點越多越好。",
            },
            {
                "id": "E4",
                "text": "4~5 h 上升變慢代表菌液一定遭到噬菌體汙染。",
            },
        ],
        "correct_evidence_ids": ["E1", "E2"],
        "explanation": {
            "what_observed": "4~5 h 未稀釋 OD600 達 1.35~1.48，ln(OD600) 斜率明顯趨緩。",
            "based_on": "微生物濁度量測與指數生長動力學原則：高濁度會造成光散射非線性低估真實菌量，μ 須取指數期線性區段。",
            "what_cannot_claim": "未做稀釋驗證前，不能確定 4~5 h 是真的進入穩定期，還是單純因未稀釋超出分光光度計線性範圍。",
            "next_action": "高濁度時間點以空白培養基做 5× 或 10× 稀釋量測並確實記錄稀釋倍數，再以校正後 OD600 重算 μ 與 Td = ln(2)/μ。",
        },
        "reference_ids": ["REF-10", "REF-12"],
    },
]


def _load_reference_lookup() -> dict[str, dict[str, Any]]:
    """讀取 fixtures/reference_cards.json，建立 ref_id -> card 對照表。"""
    if not REFERENCE_CARDS_PATH.exists():
        return {}
    try:
        cards = json.loads(REFERENCE_CARDS_PATH.read_text(encoding="utf-8"))
        return {str(c.get("ref_id")): c for c in cards if isinstance(c, dict) and c.get("ref_id")}
    except Exception:
        return {}


def get_case_by_id(case_id: str | None) -> dict[str, Any]:
    if case_id:
        for item in SYNTHETIC_CASES:
            if item["case_id"] == case_id:
                return item
    return SYNTHETIC_CASES[0]


def evaluate_evidence_selection(
    case: dict[str, Any],
    selected_ids: list[str],
) -> dict[str, Any]:
    """比對學生選擇的證據選項，回傳結構化評語（需至少選 1 項才解鎖解析）。"""
    valid_option_ids = {opt["id"] for opt in case["evidence_options"]}
    cleaned = [sid for sid in selected_ids if sid in valid_option_ids]
    if not cleaned:
        return {
            "unlocked": False,
            "error": "請先至少勾選 1 項你認為關鍵的科學證據，再送出解鎖解析（解釋前先查證據）。",
            "selected_ids": [],
        }

    selected_set = set(cleaned)
    correct_set = set(case["correct_evidence_ids"])
    hits = sorted(selected_set & correct_set)
    missed = sorted(correct_set - selected_set)
    wrong = sorted(selected_set - correct_set)

    if selected_set == correct_set:
        verdict = "perfect"
        verdict_label = "完全命中關鍵科學證據！"
    elif hits and not wrong:
        verdict = "partial"
        verdict_label = "方向正確，還有 1 項關鍵證據可以補充。"
    elif hits and wrong:
        verdict = "mixed"
        verdict_label = "已抓到部分正確證據，但同時勾選了常見誤區，請對照下方解析。"
    else:
        verdict = "needs_review"
        verdict_label = "目前勾選的屬於常見誤區，請先核對下方「不能宣稱什麼」與權威文獻證據。"

    return {
        "unlocked": True,
        "error": None,
        "selected_ids": cleaned,
        "verdict": verdict,
        "verdict_label": verdict_label,
        "hits": hits,
        "missed": missed,
        "wrong": wrong,
    }


@bp_practice.route("/practice", methods=["GET", "POST"])
def practice_view():
    selected_case_id = (
        request.form.get("case_id") if request.method == "POST" else request.args.get("case")
    )
    active_case = get_case_by_id(selected_case_id)

    evaluation: dict[str, Any] | None = None
    if request.method == "POST":
        picked = request.form.getlist("selected_evidence")
        evaluation = evaluate_evidence_selection(active_case, picked)

    ref_lookup = _load_reference_lookup()
    linked_references = [
        ref_lookup[rid] for rid in active_case.get("reference_ids", []) if rid in ref_lookup
    ]

    return render_template(
        "practice.html",
        cases=SYNTHETIC_CASES,
        active_case=active_case,
        evaluation=evaluation,
        linked_references=linked_references,
    )
