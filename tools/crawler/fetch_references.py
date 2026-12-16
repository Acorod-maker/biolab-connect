"""
權威教材與公開參考來源爬蟲 (tools/crawler/fetch_references.py)
對應任務卡：TASKS.md -> 4-2

功能：
- 使用 `requests` + `BeautifulSoup4` 抓取計劃書第 19 節核准之 12 筆公開權威教材來源
  （涵蓋九大生化實驗與共用配液／移液規範）。
- 擷取網頁標題、摘要、分類、所屬實驗與取得時間，產出靜態證據卡
  `fixtures/reference_cards.json`，供各實驗原理頁與右側 AI 小助手引用。
- 面對 PDF 技術手冊、防爬蟲 HTTP 403/429 或離線環境時自動安全降級，確保證據卡永遠完整可用。

執行方式：
  python tools/crawler/fetch_references.py          # 連線抓取並更新 fixtures/reference_cards.json
  python tools/crawler/fetch_references.py --offline # 僅以內建核准清單產出離線證據卡
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parents[2]
OUTPUT_FILE = ROOT_DIR / "fixtures" / "reference_cards.json"

DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "BioLabConnect-ReferenceCrawler/1.0 (+Educational Biochemistry Project)"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,zh-TW;q=0.8",
}

# 計劃書第 19 節核准之 12 筆公開權威教材與技術指南清單
REFERENCE_SOURCES: list[dict[str, Any]] = [
    {
        "ref_id": "REF-01",
        "exp_id": "exp01_bradford",
        "fallback_title": "QIAGEN Bench Guide: Quantifying Proteins Using the Bradford Method",
        "url": "https://www.qiagen.com/us/knowledge-and-support/knowledge-hub/bench-guide/protein/protein-analysis/quantifying-proteins-using-the-bradford-method",
        "category": "蛋白質定量原理",
        "source_org": "QIAGEN",
        "key_points": [
            "Bradford 呈色依賴 Coomassie Brilliant Blue G-250 與蛋白質鹼性胺基酸結合，吸光峰由 465 nm 移至 595 nm。",
            "不同蛋白標準品（如 BSA 與 IgG）呈色靈敏度不同，跨組比較須核對標準品種類與波長。",
        ],
    },
    {
        "ref_id": "REF-02",
        "exp_id": "exp01_bradford",
        "fallback_title": "Thermo Fisher: Protein Assay Data Analysis",
        "url": "https://www.thermofisher.com/us/en/home/life-science/protein-biology/protein-biology-learning-center/protein-biology-resource-library/pierce-protein-methods/protein-assay-data-analysis.html",
        "category": "標準曲線與有效範圍",
        "source_org": "Thermo Fisher Scientific",
        "key_points": [
            "未知樣本吸光值應落在標準曲線有效線性或擬合範圍內，不可直接外插推算。",
            "檢視殘差與重複變異比單看 R² 更能判斷標準曲線品質，異常點需標記查因而非自動刪除。",
        ],
    },
    {
        "ref_id": "REF-03",
        "exp_id": "exp02_enzyme_kinetics",
        "fallback_title": "Chemistry LibreTexts: Michaelis-Menten Kinetics",
        "url": "https://chem.libretexts.org/Bookshelves/Biological_Chemistry/Supplemental_Modules_(Biological_Chemistry)/Enzymes/Enzymatic_Kinetics/Michaelis-Menten_Kinetics",
        "category": "酵素動力學與初速擬合",
        "source_org": "LibreTexts",
        "key_points": [
            "米氏動力學（Vmax、Km）必須以反應初期線性區段的初速 v0 計算，避免受質耗盡或產物抑制干擾。",
            "非線性回歸直接擬合雙曲線較雙倒數線性轉換（Lineweaver-Burk）不易放大低濃度誤差。",
        ],
    },
    {
        "ref_id": "REF-04",
        "exp_id": "exp03_ph_temp",
        "fallback_title": "Chemistry LibreTexts: Enzyme Activity (Temperature & pH Effects)",
        "url": "https://chem.libretexts.org/Bookshelves/Introductory_Chemistry/Basics_of_General_Organic_and_Biological_Chemistry_(Ball_et_al.)/18%3A_Amino_Acids_Proteins_and_Enzymes/18.07%3A_Enzyme_Activity",
        "category": "pH 與溫度對酵素活性影響",
        "source_org": "LibreTexts",
        "key_points": [
            "溫度升高初期可加速反應速率，但超過最適溫度會造成酵素不可逆熱變性。",
            "需明確區分「反應當下溫度之活性」與「預保溫後之剩餘活性（熱穩定性）」，兩者不可混為一談。",
        ],
    },
    {
        "ref_id": "REF-05",
        "exp_id": "exp04_elisa",
        "fallback_title": "Thermo Fisher: Overview of ELISA",
        "url": "https://www.thermofisher.com/us/en/home/life-science/protein-biology/protein-biology-learning-center/protein-biology-resource-library/pierce-protein-methods/overview-elisa.html",
        "category": "ELISA 原理與 4PL 曲線擬合",
        "source_org": "Thermo Fisher Scientific",
        "key_points": [
            "ELISA 標準曲線常呈 S 型，以四參數邏輯斯（4PL）非線性擬合最能涵蓋高低濃度轉折區。",
            "超出標準品上下限或接近飽和的訊號不可硬算濃度，應先稀釋重測並核對空白與陰性對照。",
        ],
    },
    {
        "ref_id": "REF-06",
        "exp_id": "exp05_pcr_gel",
        "fallback_title": "New England Biolabs (NEB): PCR Troubleshooting Guide",
        "url": "https://www.neb.com/en-us/tools-and-resources/troubleshooting-guides/pcr-troubleshooting-guide",
        "category": "PCR 配液與反應排錯",
        "source_org": "New England Biolabs",
        "key_points": [
            "配製共用 Master Mix 時應計入移液損耗（約 10%），模板 DNA 則於分裝後各管個別加入。",
            "無模板對照（NTC）出現條帶代表試劑或交叉污染；陽性對照失敗則需優先回查配液與熱循環條件。",
        ],
    },
    {
        "ref_id": "REF-07",
        "exp_id": "exp05_pcr_gel",
        "fallback_title": "Thermo Fisher: DNA Electrophoresis Guide",
        "url": "https://tools.thermofisher.com/content/sfs/manuals/MAN0012614_Gen_Recommend_DNA_Electrophoresis_UG.pdf",
        "category": "PCR 與電泳判讀",
        "source_org": "Thermo Fisher Scientific",
        "key_points": [
            "DNA 片段於瓊脂糖凝膠中的遷移距離約與 log10(bp) 呈線性關係，局部兩點內插可減少兩端彎曲誤差。",
            "片段大小估算僅限同一塊凝膠之 Ladder 涵蓋範圍內，禁止跨膠混用 Ladder 校正曲線。",
        ],
    },
    {
        "ref_id": "REF-08",
        "exp_id": "exp06_western_blot",
        "fallback_title": "Thermo Fisher: Overview of Western Blotting",
        "url": "https://www.thermofisher.com/us/en/home/life-science/protein-biology/protein-biology-learning-center/protein-biology-resource-library/pierce-protein-methods/overview-western-blotting.html",
        "category": "SDS-PAGE 與 Western Blot 正規化",
        "source_org": "Thermo Fisher Scientific",
        "key_points": [
            "半定量分析須扣除背景並以內參蛋白（如 GAPDH/β-actin）或總蛋白染色正規化，且須避開訊號過曝飽和區。",
            "同一張轉印膜上的多次曝光或技術重複不可偽充為獨立生物重複樣本數 n。",
        ],
    },
    {
        "ref_id": "REF-09",
        "exp_id": "exp07_qpcr",
        "fallback_title": "Livak & Schmittgen (2001): Analysis of Relative Gene Expression Data Using Real-Time Quantitative PCR and the 2^-ΔΔCT Method",
        "url": "https://pubmed.ncbi.nlm.nih.gov/11846609/",
        "category": "qPCR 相對表現量與 ΔΔCq",
        "source_org": "PubMed / Methods (Elsevier)",
        "key_points": [
            "2^-ΔΔCq 法前提為目標基因與參考基因之擴增效率接近且相近，計算前須核對參考基因穩定度與校準組。",
            "未檢出（Undetermined / No Ct）絕不可填為 Cq = 0，否則會造成表現量估算嚴重失真。",
        ],
    },
    {
        "ref_id": "REF-10",
        "exp_id": "exp08_growth_curve",
        "fallback_title": "OpenStax Microbiology (LibreTexts): How Microbes Grow",
        "url": "https://bio.libretexts.org/Bookshelves/Microbiology/Microbiology_(OpenStax)/09%3A_Microbial_Growth/9.01%3A_How_Microbes_Grow",
        "category": "微生物生長曲線與倍增時間",
        "source_org": "OpenStax / LibreTexts",
        "key_points": [
            "比生長速率 μ 取自對數生長期 ln(校正 OD600) 對時間之線性斜率，倍增時間 Td = ln(2) / μ。",
            "高濁度樣本（如 OD600 > 0.8~1.0）容易偏離比爾定律，須稀釋後量測並確實乘回稀釋倍數。",
        ],
    },
    {
        "ref_id": "REF-11",
        "exp_id": "exp09_purification",
        "fallback_title": "Thermo Fisher: Overview of Affinity Purification",
        "url": "https://www.thermofisher.com/us/en/home/life-science/protein-biology/protein-biology-learning-center/protein-biology-resource-library/pierce-protein-methods/overview-affinity-purification.html",
        "category": "蛋白質純化與回收率評估",
        "source_org": "Thermo Fisher Scientific",
        "key_points": [
            "純化表須完整追蹤各步驟體積、總蛋白、總活性、比活性（U/mg）、回收率（%）與純化倍數。",
            "若某步驟回收率超過 100%，應追問是否移除了粗萃液抑制劑、活化條件改變或體積／稀釋紀錄有誤。",
        ],
    },
    {
        "ref_id": "REF-12",
        "exp_id": "general",
        "fallback_title": "Thermo Fisher: Good Laboratory Pipetting Practices",
        "url": "https://www.thermofisher.com/us/en/home/life-science/lab-plasticware-supplies/lab-pipettes/pipetting-techniques.html",
        "category": "溶液配製與移液精度控制",
        "source_org": "Thermo Fisher Scientific",
        "key_points": [
            "移液體積低於 1 µL 時相對誤差顯著上升，建議先做 10× 或 100× 中間稀釋再配製工作液。",
            "所有實驗紀錄皆須區分獨立生物重複與同管技術重測，避免重複誤判造成統計偏差。",
        ],
    },
]


def _clean_text(text: str, max_len: int = 240) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _extract_html_title_and_summary(html: str, fallback_title: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "html.parser")

    title = ""
    og_title = soup.find("meta", attrs={"property": "og:title"})
    if og_title and og_title.get("content"):
        title = _clean_text(str(og_title["content"]), max_len=160)
    if not title and soup.title and soup.title.string:
        title = _clean_text(str(soup.title.string), max_len=160)
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = _clean_text(h1.get_text(" ", strip=True), max_len=160)

    # 過濾常見防爬蟲/錯誤/純網域頁面標題，避免覆蓋正確教材名稱
    lower_title = title.lower()
    blocked_markers = (
        "access denied",
        "just a moment",
        "attention required",
        "403 forbidden",
        "404 not found",
        "robot or human",
        "error",
    )
    is_bare_domain = bool(title) and (" " not in title) and ("." in title)
    if not title or is_bare_domain or any(marker in lower_title for marker in blocked_markers):
        title = fallback_title

    summary = ""
    for attrs in ({"name": "description"}, {"property": "og:description"}):
        meta_desc = soup.find("meta", attrs=attrs)
        if meta_desc and meta_desc.get("content"):
            summary = _clean_text(str(meta_desc["content"]), max_len=240)
            if summary:
                break

    return title, summary


def fetch_page_metadata(
    url: str,
    fallback_title: str | None = None,
    timeout: int = 12,
) -> dict[str, Any]:
    """
    使用 requests + BeautifulSoup4 抓取公開教材頁面標題、摘要與 HTTP 狀態。
    對 PDF 連結、防爬蟲狀態碼或網路例外皆做安全降級處理。
    """
    fallback = fallback_title or url
    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    timeout_pair = (min(4, timeout), timeout)

    try:
        is_pdf_url = url.lower().split("?")[0].endswith(".pdf")
        if is_pdf_url:
            resp = requests.head(url, headers=DEFAULT_HEADERS, timeout=timeout_pair, allow_redirects=True)
            if resp.status_code >= 400:
                resp = requests.get(
                    url,
                    headers=DEFAULT_HEADERS,
                    timeout=timeout_pair,
                    stream=True,
                    allow_redirects=True,
                )
            content_type = resp.headers.get("Content-Type", "")
            status_code = resp.status_code
            resp.close()
            if 200 <= status_code < 400:
                return {
                    "title": fallback,
                    "summary": f"官方公開 PDF 技術手冊（Content-Type: {content_type or 'application/pdf'}）。",
                    "http_status": status_code,
                    "fetch_status": "verified_pdf",
                    "fetched_at": now_iso,
                }
            return {
                "title": fallback,
                "summary": "",
                "http_status": status_code,
                "fetch_status": "fallback_http_error",
                "fetched_at": now_iso,
            }

        resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout_pair, allow_redirects=True)
        status_code = resp.status_code
        if status_code >= 400:
            return {
                "title": fallback,
                "summary": "",
                "http_status": status_code,
                "fetch_status": "fallback_http_error",
                "fetched_at": now_iso,
            }

        content_type = resp.headers.get("Content-Type", "").lower()
        if "pdf" in content_type:
            return {
                "title": fallback,
                "summary": "官方公開 PDF 技術手冊。",
                "http_status": status_code,
                "fetch_status": "verified_pdf",
                "fetched_at": now_iso,
            }

        resp.encoding = resp.apparent_encoding or resp.encoding or "utf-8"
        title, summary = _extract_html_title_and_summary(resp.text, fallback)
        fetch_status = "fetched_live" if title != fallback or summary else "verified_html"
        return {
            "title": title,
            "summary": summary,
            "http_status": status_code,
            "fetch_status": fetch_status,
            "fetched_at": now_iso,
        }
    except requests.RequestException as exc:
        return {
            "title": fallback,
            "summary": "",
            "http_status": None,
            "fetch_status": "fallback_offline",
            "fetched_at": now_iso,
            "error": str(exc),
        }


def fetch_page_title(url: str, timeout: int = 12) -> str:
    """抓取核准公開教材頁面的標題（相容既有函式介面）。"""
    meta = fetch_page_metadata(url, fallback_title=url, timeout=timeout)
    return str(meta["title"])


def crawl_references(
    sources: list[dict[str, Any]] | None = None,
    output_path: Path = OUTPUT_FILE,
    *,
    offline: bool = False,
    timeout: int = 12,
) -> list[dict[str, Any]]:
    """
    批次抓取核准教材清單並輸出成靜態 JSON 證據卡（fixtures/reference_cards.json）。
    """
    source_list = sources if sources is not None else REFERENCE_SOURCES
    today_str = datetime.now().strftime("%Y-%m-%d")
    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    cards: list[dict[str, Any]] = []

    def _build_card(src: dict[str, Any]) -> dict[str, Any]:
        fallback_title = str(src["fallback_title"])
        url = str(src["url"])

        if offline:
            meta: dict[str, Any] = {
                "title": fallback_title,
                "summary": "",
                "http_status": None,
                "fetch_status": "offline_seed",
                "fetched_at": now_iso,
            }
        else:
            meta = fetch_page_metadata(url, fallback_title=fallback_title, timeout=timeout)

        key_points = list(src.get("key_points", []))
        summary = meta.get("summary") or (key_points[0] if key_points else "")

        return {
            "ref_id": src["ref_id"],
            "exp_id": src["exp_id"],
            "title": meta["title"],
            "url": url,
            "category": src["category"],
            "source_org": src.get("source_org", ""),
            "verified_at": today_str,
            "fetched_at": meta["fetched_at"],
            "fetch_status": meta["fetch_status"],
            "http_status": meta["http_status"],
            "summary": summary,
            "key_points": key_points,
        }

    if offline or len(source_list) <= 1:
        cards = [_build_card(src) for src in source_list]
    else:
        with ThreadPoolExecutor(max_workers=min(6, len(source_list))) as pool:
            cards = list(pool.map(_build_card, source_list))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(cards, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return cards


def load_reference_cards(
    exp_id: str | None = None,
    path: Path = OUTPUT_FILE,
) -> list[dict[str, Any]]:
    """讀取靜態證據卡，供各實驗原理頁與 AI 小助手依 exp_id 篩選引用。"""
    if not path.exists():
        return []
    cards: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    if exp_id is None:
        return cards
    return [c for c in cards if c.get("exp_id") in (exp_id, "general")]


def main() -> None:
    parser = argparse.ArgumentParser(description="BioLab Connect 權威教材證據卡爬蟲")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="不連網，直接以核准教材清單產出靜態證據卡",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=12,
        help="單筆網址請求逾時秒數（預設 12 秒）",
    )
    args = parser.parse_args()

    mode_label = "離線模式" if args.offline else "連線抓取模式"
    print(f"[{datetime.now().isoformat(timespec='seconds')}] 啟動教材爬蟲（{mode_label}）...")
    cards = crawl_references(offline=args.offline, timeout=args.timeout)

    live_count = sum(1 for c in cards if c["fetch_status"] in ("fetched_live", "verified_html", "verified_pdf"))
    print(f"[OK] 已寫入 {len(cards)} 張核准參考文獻證據卡至：{OUTPUT_FILE}")
    print(f"     連線驗證成功：{live_count} 筆 ｜ 降級／離線補齊：{len(cards) - live_count} 筆")
    for card in cards:
        print(
            f"  - {card['ref_id']} [{card['exp_id']}] ({card['fetch_status']}, HTTP={card['http_status']}): "
            f"{card['title']}"
        )


if __name__ == "__main__":
    main()
