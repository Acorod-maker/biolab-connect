"""匯出已保存的分析快照；不重新計算科學結果。"""

from __future__ import annotations

import csv
import html
import io
import json
from typing import TYPE_CHECKING, Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from core.ingest.parser import REPORT_ESCAPE_COLUMN
from .presentation import (RESERVED_METRICS, analysis_presentation, display_context,
                           metric_labels, result_fields, result_labels, result_precision, saved_source_label)
from .versioning import compare_redo_runs

if TYPE_CHECKING:
    from web.db import StoredRun


_OBSERVATION_COLUMNS = [
    "run_id", "group_id", "sample_id", "sample_role", "biological_repeat_id",
    "technical_repeat_id", "value", "unit", "known_conc", "dilution_factor",
    "well_pos", "time_min", "lane_id", "extra",
]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    return str(value)


def _spreadsheet_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = _text(value)
    if isinstance(value, str):
        if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
    return value


def _excel_value(value: Any) -> Any:
    value = _spreadsheet_value(value)
    if isinstance(value, str) and len(value) > 32767:
        raise ValueError("資料超過 Excel 單一儲存格 32767 字元上限，無法完整匯出。")
    if isinstance(value, str) and ILLEGAL_CHARACTERS_RE.search(value):
        raise ValueError("資料包含 Excel 不支援的控制字元，無法完整匯出。")
    return value


def _comparison(run: StoredRun, parent: StoredRun | None) -> dict[str, Any] | None:
    if parent is None:
        return None
    if run.metadata.parent_run_id != parent.metadata.run_id:
        raise ValueError("報告父版本與選定版本不符。")
    return compare_redo_runs(parent.metadata, run.metadata, parent.observations, run.observations,
                             parent.summary, run.summary)


def export_csv(run: StoredRun) -> bytes:
    """匯出 UTF-8 BOM CSV；含公式防護時以 restore_report_csv 還原原值。"""
    out = io.StringIO(newline="")
    records = []
    has_escapes = False
    for row in run.observations:
        original = row.to_dict()
        record = {key: _spreadsheet_value(value) for key, value in original.items()}
        escaped = [key for key, value in original.items()
                   if isinstance(value, str) and record[key] != value]
        has_escapes = has_escapes or bool(escaped)
        record[REPORT_ESCAPE_COLUMN] = json.dumps(escaped, ensure_ascii=False)
        records.append(record)
    fields = _OBSERVATION_COLUMNS + ([REPORT_ESCAPE_COLUMN] if has_escapes else [])
    writer = csv.DictWriter(out, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(records)
    return out.getvalue().encode("utf-8-sig")


def export_results_csv(run: StoredRun) -> bytes:
    """分析結果 CSV：保留原始欄位與數值，單位另存為每列的 JSON 對照。"""
    summary = run.summary
    if summary is None or not summary.result_table:
        raise ValueError("此版本沒有已保存的分析結果表，無法匯出分析結果 CSV。")
    keys, units = result_fields(summary)
    reserved = ["__biolab_run_id", "__biolab_exp_id", "__biolab_method_version", "__biolab_units"]
    if set(keys) & set(reserved):
        raise ValueError("結果欄位與匯出識別欄位衝突，無法安全匯出。")
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow([_spreadsheet_value(key) for key in reserved + keys])
    for row in summary.result_table:
        writer.writerow([_spreadsheet_value(value) for value in [
            run.metadata.run_id, run.metadata.exp_id, run.metadata.method_version, units,
            *(row.get(key) for key in keys),
        ]])
    return out.getvalue().encode("utf-8-sig")


def _flatten(value: Any, path: str = "") -> list[tuple[str, Any]]:
    if isinstance(value, dict) and value:
        return [entry for key, item in value.items() for entry in _flatten(item, f"{path}.{key}" if path else str(key))]
    if isinstance(value, (list, tuple)) and value:
        return [entry for index, item in enumerate(value) for entry in _flatten(item, f"{path}[{index}]")]
    if isinstance(value, (list, tuple, dict)):
        return [(path, "（空）")]
    return [(path, value)]


def _report_sections(run: StoredRun, parent: StoredRun | None) -> list[tuple[str, list[dict[str, Any]]]]:
    meta = run.metadata
    summary = run.summary
    presentation = analysis_presentation(meta.exp_id, summary)
    provenance = presentation["provenance"]
    info = {
        "實驗": meta.exp_id, "課程": meta.course_name, "組別": meta.group_id,
        "Run ID": meta.run_id, "建立時間": meta.created_at,
        "資料來源": saved_source_label(meta, run.source_file is not None),
        "來源檔案": run.source_file.filename if run.source_file else "未保存來源檔案",
        "父版本": meta.parent_run_id, "更動因子": meta.changed_factors, "方法": meta.method_version,
        "分析狀態": summary.status if summary else "沒有已保存的分析快照",
        "缺少欄位": summary.missing_fields if summary else [],
        "指標": "請參閱下方統計指標明細" if summary else "無資料",
        "三句結論": "請參閱下方三句科學結論" if summary else "無資料",
    }
    if provenance:
        info["分析程式版本"] = provenance["analysis_version"]
    if presentation["notice"]:
        info["科學限制"] = presentation["notice"]
    comparison = _comparison(run, parent)
    return [
        ("分析摘要", [info]),
        ("原始數據", [row.to_dict() for row in run.observations]),
        ("實驗條件", [{"欄位": key, "值": value} for key, value in meta.conditions.items()]),
        ("操作紀錄", list(meta.operation_events)),
        ("計算結果", summary.result_table if summary else []),
        ("品質警告", [{"旗標代碼": flag.code, "嚴重程度": flag.severity, "訊息": flag.message,
                   "樣本編號": flag.sample_id} for flag in summary.quality_flags] if summary else []),
        ("重做比較", [{"項目": key, "值": value} for key, value in _flatten(comparison)] if comparison else (
            [{"說明": "尚未提供父版本，無法產生比較。"}] if meta.parent_run_id else [])),
    ]


def export_xlsx(run: StoredRun, parent: StoredRun | None = None) -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)
    try:
        for title, records in _report_sections(run, parent):
            sheet = workbook.create_sheet(title)
            keys = (result_fields(run.summary)[0] if title == "計算結果" and run.summary
                    else list(dict.fromkeys(key for record in records for key in record)))
            if not keys:
                sheet.append(["無資料"])
                continue
            sheet.append([_excel_value(key) for key in keys])
            if title == "計算結果":
                for cell, label in zip(sheet[1], result_labels(run.summary, keys)):
                    if cell.value != label:
                        cell.comment = Comment(label, "BioLab Connect")
            for record in records:
                sheet.append([_excel_value(record.get(key)) for key in keys])
            end_row = sheet.max_row
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = f"A1:{get_column_letter(len(keys))}{end_row}"
            if title == "分析摘要" and run.summary:
                sheet.append([])
                sheet.append(["統計指標明細", "原始值"])
                for key, label in metric_labels(run.summary).items():
                    for path, leaf in _flatten(run.summary.metrics[key], label):
                        sheet.append([_excel_value(path), _excel_value(leaf)])
                sheet.append([])
                sheet.append(["三句科學結論", "內容"])
                for label, value in zip(("算到什麼", "根據什麼", "不能說什麼"),
                                        run.summary.three_sentences.to_dict().values()):
                    sheet.append([_excel_value(label), _excel_value(value)])
            if title == "分析摘要":
                sheet.append([])
                sheet.append(["數值原始精度（Python 表示；負數以單引號防公式）", "原始值"])
                sources = {
                    "metadata": run.metadata.to_dict(),
                    "observations": [row.to_dict() for row in run.observations],
                }
                if run.summary:
                    sources["metrics"] = {k: v for k, v in run.summary.metrics.items() if k not in RESERVED_METRICS}
                    sources["result_table"] = run.summary.result_table
                comparison = _comparison(run, parent)
                if comparison:
                    sources["comparison"] = comparison
                for path, value in _flatten(sources):
                    if isinstance(value, float) or (type(value) is int and abs(value) >= 10**15):
                        sheet.append([_excel_value(path), _excel_value(repr(value))])
            if title == "計算結果" and run.summary:
                sheet.append([])
                sheet.append(["欄位代碼", "中文名稱及單位"])
                for key, label in zip(keys, result_labels(run.summary, keys)):
                    sheet.append([_excel_value(key), _excel_value(label)])
            for cell in sheet[1]:
                cell.fill = PatternFill("solid", fgColor="173B50")
                cell.font = Font(color="FFFFFF", bold=True)
            for row in sheet.iter_rows():
                for cell in row:
                    cell.alignment = Alignment(vertical="top", wrap_text=True)
                    if isinstance(cell.value, float):
                        precision = (result_precision(run.summary, keys[cell.column - 1])
                                     if title == "計算結果" and run.summary and 2 <= cell.row <= end_row else 4)
                        if cell.value and (abs(cell.value) <= max(1e-4, 0.5 * 10 ** -precision)
                                           or abs(cell.value) >= 1e7):
                            cell.number_format = "0." + "0" * max(precision, 1) + "E+00"
                        else:
                            cell.number_format = "0" + ("." + "#" * precision if precision else "")
            for column in range(1, min(sheet.max_column, 80) + 1):
                length = max((len(str(sheet.cell(row, column).value or "")) for row in range(1, min(sheet.max_row, 200) + 1)), default=0)
                sheet.column_dimensions[get_column_letter(column)].width = min(45, max(12, length + 2))
        output = io.BytesIO()
        workbook.save(output)
        return output.getvalue()
    finally:
        workbook.close()


def _safe_plot(value: Any) -> Any:
    if isinstance(value, str):
        if value.lstrip().lower().startswith(("javascript:", "vbscript:", "data:")):
            raise ValueError("圖表包含不安全的網址。")
        return html.escape(value, quote=True)
    if isinstance(value, list):
        return [_safe_plot(item) for item in value]
    if isinstance(value, dict):
        if {"__proto__", "constructor", "prototype"} & value.keys():
            raise ValueError("圖表包含不安全的欄位。")
        return {key: _safe_plot(item) for key, item in value.items()}
    return value


def _html_node(node: dict[str, Any]) -> str:
    if node["kind"] == "scalar":
        raw = node.get("raw")
        title = f' title="原始值：{html.escape(raw, quote=True)}"' if raw is not None else ""
        return f"<span{title}>{html.escape(node['text'])}</span>"
    if node["kind"] == "mapping":
        return "<dl>" + "".join(
            f"<dt>{html.escape(entry['label'])}</dt><dd>{_html_node(entry['node'])}</dd>"
            for entry in node["entries"]
        ) + "</dl>"
    if node["kind"] == "table":
        return _html_table(node["columns"], node["rows"], nodes=True)
    return "<ul>" + "".join(f"<li>{_html_node(item)}</li>" for item in node["items"]) + "</ul>"


def _html_value(value: Any) -> str:
    if isinstance(value, dict):
        return "<dl>" + "".join(f"<dt>{html.escape(str(key))}</dt><dd>{_html_value(item)}</dd>"
                               for key, item in value.items()) + "</dl>"
    if isinstance(value, (list, tuple)):
        return "<ul>" + "".join(f"<li>{_html_value(item)}</li>" for item in value) + "</ul>"
    return html.escape(_text(value)) if value is not None else "—"


def _html_table(columns: list[str], rows: list[list[Any]], *, nodes: bool = False) -> str:
    if not rows:
        return "<p>無資料。</p>"
    headings = "".join(f"<th>{html.escape(str(column))}</th>" for column in columns)
    body = "".join("<tr>" + "".join(
        f"<td>{_html_node(value) if nodes else _html_value(value)}</td>" for value in row
    ) + "</tr>" for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></div>'


def _html_figures(payload: dict[str, Any]) -> str:
    figures = []
    if isinstance(payload.get("traces"), list) and payload["traces"]:
        figures.append({"traces": payload["traces"], "layout": payload.get("layout", {})})
    if isinstance(payload.get("figures"), list):
        figures.extend(payload["figures"])
    if not figures:
        return "<p>此版本沒有已保存的圖表資料。</p>"
    pieces = ['<p>互動圖表需要網路載入 Plotly；離線時仍可閱讀表格與摘要。</p>']
    valid = []
    for index, figure in enumerate(figures, 1):
        try:
            if not isinstance(figure, dict) or not isinstance(figure.get("traces"), list) or not figure["traces"]:
                raise ValueError("圖表格式無效")
            safe = _safe_plot({"traces": figure["traces"], "layout": figure.get("layout", {})})
            json.dumps(safe, ensure_ascii=False, allow_nan=False)
        except ValueError as exc:
            pieces.append(f"<p>圖表未顯示：{html.escape(str(exc))}。</p>")
            continue
        layout = figure.get("layout")
        layout_title = layout.get("title") if isinstance(layout, dict) else None
        if isinstance(layout_title, dict):
            layout_title = layout_title.get("text")
        title = figure.get("title") or layout_title or f"圖表 {index}"
        if not isinstance(title, str):
            title = f"圖表 {index}"
        pieces.append(f'<section class="figure"><h3>{html.escape(title)}</h3>'
                      f'<div id="plot-{index}" class="plot">圖表無法顯示；請檢查網路或參閱數值表格。</div></section>')
        valid.append({"id": f"plot-{index}", **safe})
    if valid:
        encoded = json.dumps(valid, ensure_ascii=False, allow_nan=False)
        encoded = encoded.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        encoded = encoded.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        pieces.extend([
            '<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>',
            f'<script type="application/json" id="plot-data">{encoded}</script>',
            '<script>if(typeof Plotly!=="undefined"){'
            'JSON.parse(document.getElementById("plot-data").textContent).forEach(p=>{'
            'const e=document.getElementById(p.id);e.textContent="";'
            'Promise.resolve().then(()=>Plotly.newPlot(e,p.traces,p.layout||{}, {responsive:true,displaylogo:false}))'
            '.catch(()=>{e.textContent="圖表無法顯示；請參閱數值表格與摘要。";});});}</script>',
        ])
    return "".join(pieces)


def export_html(run: StoredRun, parent: StoredRun | None = None, *, experiment_title: str | None = None) -> str:
    """產生自包含資料的可列印 HTML；離線仍顯示表格及摘要。"""
    sections = dict(_report_sections(run, parent))
    title = html.escape(experiment_title or run.metadata.exp_id)
    display = display_context(run.summary)
    pieces = [
        '<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">',
        f"<title>{title} 分析報告</title>",
        '<style>body{font-family:system-ui,sans-serif;color:#173b50;background:#f3f8f8;margin:0}'
        'main{max-width:1200px;margin:auto;padding:2rem}header{border-bottom:3px solid #298b86}'
        'h2{margin-top:2rem;border-bottom:1px solid #bed3d5}h2,h3{break-after:avoid}'
        '.table-wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;background:white}'
        'th,td{border:1px solid #c8d8db;padding:.45rem;text-align:left;overflow-wrap:anywhere;vertical-align:top}'
        'th{background:#e8f3f2}dl{margin:.5em 0}dt{font-weight:bold}dd{margin:0 0 .4em 1em}'
        '.cards{display:flex;flex-wrap:wrap;gap:.6rem}.card,.notice{background:white;padding:.8rem;border:1px solid #bed3d5}'
        '.notice{border-left:4px solid #298b86}.plot{min-height:320px}.figure{break-inside:avoid}'
        '@media print{body{background:white}main{padding:0}table{font-size:8pt;table-layout:fixed}'
        '.table-wrap{overflow:visible}.figure{page-break-inside:avoid}.plot{min-height:250px}tr{break-inside:avoid}}'
        '</style></head><body><main>',
        f"<header><p>BioLab Connect｜分析快照報告</p><h1>{title}</h1></header>",
    ]
    info = sections["分析摘要"][0]
    pieces.append("<h2>基本分析資訊</h2>")
    pieces.append(_html_table(["項目", "內容"], [[k, v] for k, v in info.items()
                                                 if k not in {"指標", "三句結論", "科學限制"}]))
    if info.get("科學限制"):
        pieces.append(f'<p class="notice">{html.escape(info["科學限制"])}</p>')
    pieces.append("<h2>核心分析摘要</h2><div class=\"cards\">")
    for item in display["summary"]:
        pieces.append(f'<div class="card"><strong>{html.escape(item["label"])}</strong><br>{_html_node(item["node"])}</div>')
    pieces.append("</div><h2>互動式圖表</h2>")
    pieces.append(_html_figures(run.summary.plotly_payload if run.summary else {}))
    pieces.append("<h2>樣本計算結果</h2>")
    pieces.append(_html_table(display["columns"], display["rows"], nodes=True))
    pieces.append("<h2>品質警告</h2>")
    quality = sections["品質警告"]
    pieces.append(_html_table(list(quality[0]) if quality else [], [list(row.values()) for row in quality]))
    pieces.append("<h2>三句科學結論</h2>")
    if run.summary:
        pieces.append(_html_table(["項目", "內容"], list(zip(
            ("算到什麼", "根據什麼", "不能說什麼"), run.summary.three_sentences.to_dict().values()))))
    else:
        pieces.append("<p>無已保存的分析快照。</p>")
    for name in ("實驗條件", "操作紀錄", "重做比較"):
        records = sections[name]
        keys = list(dict.fromkeys(key for row in records for key in row))
        pieces.append(f"<h2>{html.escape(name)}</h2>")
        pieces.append(_html_table(keys, [[row.get(key) for key in keys] for row in records]))
    pieces.append("<h2>詳細分析資訊</h2>")
    for item in display["details"]:
        pieces.append(f'<h3>{html.escape(item["label"])}</h3>{_html_node(item["node"])}')
    records = sections["原始數據"]
    keys = list(dict.fromkeys(key for row in records for key in row))
    pieces.append("<h2>原始觀測附錄</h2>")
    pieces.append(_html_table(keys, [[row.get(key) for key in keys] for row in records]))
    pieces.append("</main></body></html>")
    return "".join(pieces)
