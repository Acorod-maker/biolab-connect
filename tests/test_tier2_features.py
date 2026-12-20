"""Tier 2 功能整合測試：/compare 四態介面、Excel 貼上匯入、科學狀態條與前端元件。"""

from __future__ import annotations

import re

from scripts.seed_db import seed_database
from web.app import create_app


def _make_client(tmp_path, monkeypatch):
    db_path = tmp_path / "tier2_test.db"
    seed_database(db_path)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


def _extract_csrf(html: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert m, "找不到 CSRF token"
    return m.group(1)


class TestCompareWebPage:
    def test_compare_get_renders_presets_and_legend(self, tmp_path, monkeypatch):
        client = _make_client(tmp_path, monkeypatch)
        resp = client.get("/compare")
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert "跨組四態可比較性檢查" in body
        assert "Bradford BSA vs IgG" in body
        assert "Bradford vs BCA" in body
        assert "可直接比較" in body

    def test_compare_stratified_and_deidentified(self, tmp_path, monkeypatch):
        client = _make_client(tmp_path, monkeypatch)
        resp = client.post(
            "/compare",
            data={"run_a": "DEMO-GROUP-A", "run_b": "DEMO-GROUP-B", "deidentify": "yes"},
        )
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert "需分層比較" in body
        assert "已去識別化" in body
        assert "匿名組別 A" in body
        assert "standard_protein" in body

    def test_compare_incomparable_blocks_merge(self, tmp_path, monkeypatch):
        client = _make_client(tmp_path, monkeypatch)
        resp = client.get("/compare?run_a=DEMO-GROUP-A&run_b=DEMO-GROUP-C&deidentify=no")
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert "不適合比較" in body
        assert "強制阻擋合併擬合" in body
        assert "開啟此版本工作區" in body

    def test_compare_comparable_allows_merge(self, tmp_path, monkeypatch):
        client = _make_client(tmp_path, monkeypatch)
        resp = client.get("/compare?run_a=DEMO-BRAD-01&run_b=DEMO-BRAD-OUTLIER&deidentify=yes")
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert "可直接比較" in body
        assert "允許合併擬合" in body

    def test_compare_same_run_rejected(self, tmp_path, monkeypatch):
        client = _make_client(tmp_path, monkeypatch)
        resp = client.post("/compare", data={"run_a": "DEMO-GROUP-A", "run_b": "DEMO-GROUP-A"})
        assert resp.status_code == 200
        assert "請選擇兩個不同的實驗版本" in resp.get_data(as_text=True)


class TestExcelTsvPasteImport:
    def test_direct_tsv_paste_import_with_chinese_headers(self, tmp_path, monkeypatch):
        client = _make_client(tmp_path, monkeypatch)
        page = client.get("/experiment/exp01_bradford")
        csrf = _extract_csrf(page.get_data(as_text=True))

        tsv = "\n".join(
            [
                "樣本編號\t樣本類型\t生物重複\t技術重複\t已知濃度\t稀釋倍數\t吸光值\t單位",
                "BLK1\t空白\tB1\tT1\t0\t1\t0.045\tOD595",
                "STD1\t標準品\tB1\tT1\t200\t1\t0.245\tOD595",
                "STD2\t標準品\tB1\tT1\t400\t1\t0.445\tOD595",
                "STD3\t標準品\tB1\tT1\t800\t1\t0.845\tOD595",
                "UNK1\t未知樣本\tB1\tT1\t\t2\t0.545\tOD595",
            ]
        )
        resp = client.post(
            "/experiment/exp01_bradford/import",
            data={
                "csrf_token": csrf,
                "pasted_table": tsv,
                "group_id": "Group_Paste",
            },
            follow_redirects=True,
        )
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert "貼上批次匯入完成，已讀取 5 筆資料" in body
        assert "Group_Paste" in body
        assert "UNK1" in body

    def test_redo_draft_paste_blocks_deleting_parent_rows(self, tmp_path, monkeypatch):
        client = _make_client(tmp_path, monkeypatch)
        saved_page = client.get("/experiment/exp01_bradford/run/DEMO-BRAD-01")
        csrf = _extract_csrf(saved_page.get_data(as_text=True))

        redo_resp = client.post(
            "/experiment/exp01_bradford/run/DEMO-BRAD-01/redo",
            data={"csrf_token": csrf, "reason": "測試批次貼上重做保護"},
            follow_redirects=True,
        )
        assert redo_resp.status_code == 200
        redo_html = redo_resp.get_data(as_text=True)
        csrf2 = _extract_csrf(redo_html)
        rev_m = re.search(r'name="revision"\s+value="([^"]+)"', redo_html)
        draft_m = re.search(r'/draft/([0-9a-f]{32})/import', redo_html)
        assert rev_m and draft_m

        short_tsv = "\n".join(
            [
                "sample_id\tsample_role\tbiological_repeat_id\ttechnical_repeat_id\tknown_conc\tdilution_factor\tvalue\tunit",
                "BLK1\tblank\tB1\tT1\t0\t1\t0.045\tOD595",
            ]
        )
        resp = client.post(
            f"/experiment/exp01_bradford/draft/{draft_m.group(1)}/import",
            data={
                "csrf_token": csrf2,
                "revision": rev_m.group(1),
                "pasted_table": short_tsv,
                "group_id": "Group_03",
            },
        )
        assert resp.status_code == 200
        assert "重做草稿不可直接刪除或改寫前一版本的原始量測列" in resp.get_data(as_text=True)


class TestWorkspaceTier2UiElements:
    def test_status_strip_dual_plot_and_biomni_fold(self, tmp_path, monkeypatch):
        client = _make_client(tmp_path, monkeypatch)
        page = client.get("/experiment/exp04_elisa")
        csrf = _extract_csrf(page.get_data(as_text=True))
        demo = client.post(
            "/experiment/exp04_elisa/demo",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        assert demo.status_code == 200
        body = demo.get_data(as_text=True)
        # Item 11: 科學狀態條（方法版本、生物重複 n、QC 膠囊）
        assert 'aria-label="本次實驗科學狀態摘要"' in body
        assert "生物重複" in body
        assert 'class="qc-pill' in body
        # Item 12: 雙圖並排切換鈕
        assert 'id="plot-layout-toggle"' in body
        # Item 13: Excel 貼上頁籤
        assert 'data-input-mode="paste"' in body
        # Item 15: 預設收合的 Biomni 面板
        assert '<details class="ai-fold biomni-fold" id="biomni-fold">' in body
