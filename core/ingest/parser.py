"""CSV / Excel 匯入與結構化驗證；不修改來源檔案。"""

from __future__ import annotations

import csv
import io
import json
import math
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Literal, cast, get_args
from xml.etree.ElementTree import ParseError

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from contracts.schemas import ObservationRow, SampleRole

REQUIRED_COLUMNS = {
    "run_id", "group_id", "sample_id", "sample_role",
    "biological_repeat_id", "technical_repeat_id", "value", "unit",
}
OPTIONAL_COLUMNS = {"known_conc", "dilution_factor", "well_pos", "time_min", "lane_id", "extra"}
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_EXPANDED_BYTES = 100 * 1024 * 1024
MAX_ROWS = 50_000
MAX_COLUMNS = 256
REPORT_ESCAPE_COLUMN = "__biolab_csv_escaped_fields_v1"
_TEXT_FIELDS = REQUIRED_COLUMNS - {"value"} | {"well_pos", "lane_id"}
_NUMERIC_FIELDS = {"value", "known_conc", "dilution_factor", "time_min"}

SAMPLE_ROLE_ALIASES: dict[str, SampleRole] = {
    "blank": "blank",
    "空白": "blank",
    "空白組": "blank",
    "空白對照": "blank",
    "standard": "standard",
    "std": "standard",
    "標準": "standard",
    "標準品": "standard",
    "標準曲線": "standard",
    "unknown": "unknown",
    "sample": "unknown",
    "未知": "unknown",
    "未知樣本": "unknown",
    "樣本": "unknown",
    "待測": "unknown",
    "待測樣本": "unknown",
    "positive_ctrl": "positive_ctrl",
    "positive_control": "positive_ctrl",
    "positive": "positive_ctrl",
    "pos": "positive_ctrl",
    "陽性對照": "positive_ctrl",
    "正對照": "positive_ctrl",
    "negative_ctrl": "negative_ctrl",
    "negative_control": "negative_ctrl",
    "negative": "negative_ctrl",
    "neg": "negative_ctrl",
    "ntc": "negative_ctrl",
    "陰性對照": "negative_ctrl",
    "負對照": "negative_ctrl",
    "無模板": "negative_ctrl",
    "無模板對照": "negative_ctrl",
    "marker": "marker",
    "ladder": "marker",
    "分子量標準": "marker",
    "分子量標記": "marker",
    "電泳標準": "marker",
    "reference": "reference",
    "ref": "reference",
    "參考": "reference",
    "參考樣本": "reference",
    "參考基因": "reference",
    "內參": "reference",
    "內參蛋白": "reference",
    "校正組": "reference",
}

FRIENDLY_HEADER_ALIASES: dict[str, str] = {
    "組別": "group_id",
    "組別編號": "group_id",
    "樣本編號": "sample_id",
    "樣本名稱": "sample_id",
    "樣本id": "sample_id",
    "樣本": "sample_id",
    "sample": "sample_id",
    "樣本類型": "sample_role",
    "樣本角色": "sample_role",
    "角色": "sample_role",
    "類型": "sample_role",
    "role": "sample_role",
    "生物重複": "biological_repeat_id",
    "生物重複編號": "biological_repeat_id",
    "獨立生物重複": "biological_repeat_id",
    "獨立樣本": "biological_repeat_id",
    "bio_repeat": "biological_repeat_id",
    "技術重複": "technical_repeat_id",
    "技術重複編號": "technical_repeat_id",
    "技術重測": "technical_repeat_id",
    "重測編號": "technical_repeat_id",
    "tech_repeat": "technical_repeat_id",
    "量測值": "value",
    "吸光值": "value",
    "數值": "value",
    "讀值": "value",
    "訊號值": "value",
    "od": "value",
    "遷移距離": "value",
    "距離": "value",
    "距離(mm)": "value",
    "距離（mm）": "value",
    "migration": "value",
    "rf": "value",
    "單位": "unit",
    "訊號單位": "unit",
    "量測單位": "unit",
    "距離單位": "unit",
    "已知濃度": "known_conc",
    "標準濃度": "known_conc",
    "濃度": "known_conc",
    "conc": "known_conc",
    "bp": "known_conc",
    "片段大小": "known_conc",
    "片段大小(bp)": "known_conc",
    "片段長度": "known_conc",
    "ladder大小": "known_conc",
    "ladder(bp)": "known_conc",
    "ladder_bp": "known_conc",
    "條帶編號": "sample_id",
    "稀釋倍數": "dilution_factor",
    "稀釋倍率": "dilution_factor",
    "dilution": "dilution_factor",
    "孔位": "well_pos",
    "well": "well_pos",
    "時間": "time_min",
    "時間(分)": "time_min",
    "時間（分）": "time_min",
    "time": "time_min",
    "泳道": "lane_id",
    "泳道編號": "lane_id",
    "lane": "lane_id",
    "其他註記": "extra",
    "備註json": "extra",
}


def infer_column_mapping(
    headers: list[str],
    explicit_mapping: dict[str, str] | None = None,
) -> dict[str, str]:
    """將常見中文／友善欄名自動對應至標準欄位，並保留使用者明確指定的對應。"""
    cleaned_headers = [str(h).strip() for h in headers if str(h).strip()]
    existing = set(cleaned_headers)
    merged: dict[str, str] = {}
    used_targets = set(cleaned_headers) & (REQUIRED_COLUMNS | OPTIONAL_COLUMNS)
    for src, dst in (explicit_mapping or {}).items():
        s, d = str(src).strip(), str(dst).strip()
        if s and d and s in existing and s != d:
            merged[s] = d
            used_targets.add(d)
    for h in cleaned_headers:
        if h in merged or h in REQUIRED_COLUMNS or h in OPTIONAL_COLUMNS:
            continue
        target = FRIENDLY_HEADER_ALIASES.get(h.lower().replace(" ", ""))
        if target and target not in used_targets:
            merged[h] = target
            used_targets.add(target)
    return merged


@dataclass(frozen=True)
class ValidationIssue:
    row: int | None
    field: str | None
    message: str
    severity: Literal["error", "warning"]
    suggestion: str


@dataclass
class ImportResult:
    rows: list[ObservationRow] = field(default_factory=list)
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)


class _ExcelCellError(ValueError):
    def __init__(self, row: int, column: str, message: str):
        super().__init__(message)
        self.row = row
        self.column = column


def _issue(result: ImportResult, row: int | None, name: str | None,
           message: str, suggestion: str, severity: Literal["error", "warning"] = "error") -> None:
    result.issues.append(ValidationIssue(row, name, message, severity, suggestion))


def _blank(value: Any) -> bool:
    return value is None or isinstance(value, str) and not value.strip()


def _read_file(source: Path | BinaryIO) -> bytes:
    if isinstance(source, Path):
        with source.open("rb") as stream:
            return stream.read(MAX_FILE_BYTES + 1)
    return source.read(MAX_FILE_BYTES + 1)


def _excel_rows(data: bytes):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_EXPANDED_BYTES:
            raise ValueError("Excel 解壓後大小超過限制。")
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        sheet = workbook.active
        if sheet is None:
            raise ValueError("Excel 沒有可讀取的工作表。")
        for cells in sheet.iter_rows():
            if len(cells) > MAX_COLUMNS:
                raise ValueError(f"欄位數超過 {MAX_COLUMNS} 欄。")
            values = []
            for cell in cells:
                if cell.data_type == "f":
                    raise _ExcelCellError(cell.row, cell.column_letter, f"第 {cell.row} 列包含公式，請先提供已確認的實際值。")
                if cell.data_type == "e":
                    raise _ExcelCellError(cell.row, cell.column_letter, f"第 {cell.row} 列包含 Excel 錯誤儲存格，請先修正。")
                value = cell.value
                # Excel numeric identifiers may use an explicit zero-padding format.
                if isinstance(value, int) and not isinstance(value, bool):
                    fmt = cell.number_format
                    if fmt and set(fmt) == {"0"} and len(fmt) > 1:
                        value = str(value).zfill(len(fmt))
                values.append(value)
            yield values
    finally:
        workbook.close()


def import_observations(
    source: Path | BinaryIO,
    *,
    filename: str | None = None,
    run_id: str | None = None,
    group_id: str | None = None,
    column_mapping: dict[str, str] | None = None,
    template_columns: list[dict[str, str]] | None = None,
    restore_report_csv: bool = False,
) -> ImportResult:
    """讀取檔案或二進位串流；mapping 為來源欄名到契約／實驗欄名。

    run_id 可由工作區提供；檔案與工作區皆未指定時產生暫用 ID。
    group_id 可由工作區提供；其餘必要資料必須由來源提供。
    restore_report_csv 僅用於還原本平台匯出 CSV 的公式防護標記。
    有錯誤時 rows 為空，呼叫者不應替換既有工作資料。
    """
    result = ImportResult()
    name = filename if filename is not None else (source.name if isinstance(source, Path) else "")
    suffix = Path(name).suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        _issue(result, None, None, "不支援此檔案格式。", "請提供 UTF-8 CSV 或 .xlsx 檔案。")
        return result
    try:
        data = _read_file(source)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"檔案超過 {MAX_FILE_BYTES // 1024 // 1024} MB 上限。")
        if suffix == ".csv":
            text = data.decode("utf-8-sig")
            reader = csv.reader(io.StringIO(text, newline=""), strict=True)
            raw_rows = list(_bounded_rows(reader))
        else:
            raw_rows = list(_bounded_rows(_excel_rows(data)))
    except _ExcelCellError as exc:
        _issue(result, exc.row, exc.column, str(exc), "請檢查該 Excel 儲存格。")
        return result
    except (OSError, UnicodeError, csv.Error, ValueError, zipfile.BadZipFile,
            InvalidFileException, EOFError, KeyError, ParseError) as exc:
        _issue(result, None, None, f"無法讀取檔案：{exc}", "請檢查編碼、檔案內容及大小後重試。")
        return result
    if not raw_rows or not any(not _blank(x) for x in raw_rows[0][1]):
        _issue(result, None, None, "檔案沒有欄位或有效資料。", "請加入欄位名稱與至少一筆資料。")
        return result

    mapping = {str(k).strip(): str(v).strip() for k, v in (column_mapping or {}).items()}
    header = [str(x).strip() if x is not None else "" for x in raw_rows[0][1]]
    names = [mapping.get(x, x) for x in header]
    if len(names) > MAX_COLUMNS:
        _issue(result, 1, None, "欄位數超過上限。", f"請減少至 {MAX_COLUMNS} 欄以下。")
        return result
    if any(not x for x in names) or len(set(names)) != len(names):
        _issue(result, 1, None, "欄位名稱空白或重複（含映射後重複）。", "請修正欄名或欄位映射。")
        return result
    for key in mapping:
        if key not in header:
            _issue(result, 1, key, "映射的來源欄位不存在。", "請確認檔案欄名與映射。")

    context = {"run_id": run_id, "group_id": group_id}
    for key in REQUIRED_COLUMNS - set(names) - {"run_id"}:
        if not context.get(key):
            _issue(result, 1, key, f"缺少必要欄位 {key}。", "請提供此欄位或由工作區提供組別。")
    specs = template_columns or []
    for spec in specs:
        key = spec.get("name", "").strip()
        if key and key not in names and key not in REQUIRED_COLUMNS:
            if spec.get("required", "").strip() == "必填":
                _issue(result, 1, key, f"缺少實驗必要欄位 {key}。", "請依實驗範本提供此欄位。")
            elif "必填" in spec.get("required", ""):
                _issue(result, 1, key, f"缺少條件性欄位 {key}。", "請依實驗條件核對是否需要補充。", "warning")

    generated_run_id = f"DRAFT-{uuid.uuid4().hex}"
    parsed: list[ObservationRow] = []
    seen: set[str] = set()
    seen_measurements: set[tuple[Any, ...]] = set()
    run_ids: set[str] = set()
    groups: set[str] = set()
    for row_number, values in raw_rows[1:]:
        if not any(not _blank(x) for x in values):
            _issue(result, row_number, None, f"第 {row_number} 列為空白列。", "請確認沒有遺漏資料。", "warning")
            continue
        if len(values) > len(names):
            _issue(result, row_number, None, "資料列超出欄位數。", "請檢查多餘的儲存格或分隔符號。")
            continue
        cells = dict(zip(names, values + [None] * (len(names) - len(values))))
        row_issue_start = len(result.issues)
        if restore_report_csv and REPORT_ESCAPE_COLUMN in cells:
            marker = cells.pop(REPORT_ESCAPE_COLUMN)
            try:
                escaped_fields = json.loads(marker)
                if (not isinstance(escaped_fields, list)
                        or any(not isinstance(key, str) or key not in _TEXT_FIELDS for key in escaped_fields)
                        or len(set(escaped_fields)) != len(escaped_fields)):
                    raise ValueError
                for key in escaped_fields:
                    value = cells.get(key)
                    if not isinstance(value, str) or not value.startswith("'"):
                        raise ValueError
                    original = value[1:]
                    if not (original.startswith(("\t", "\r", "\n"))
                            or original.lstrip().startswith(("=", "+", "-", "@"))):
                        raise ValueError
                    cells[key] = original
            except (TypeError, ValueError):
                _issue(result, row_number, REPORT_ESCAPE_COLUMN,
                       f"第 {row_number} 列的 CSV 公式防護標記無效。", "請使用未修改的匯出檔案。")
        for key in REQUIRED_COLUMNS:
            if _blank(cells.get(key)) and context.get(key):
                cells[key] = context[key]
            if key == "run_id" and _blank(cells.get(key)):
                cells[key] = generated_run_id
            if _blank(cells.get(key)):
                _issue(result, row_number, key, f"第 {row_number} 列缺少必要欄位 {key}。", "請核對資料來源並補填。")
        for key in ("run_id", "group_id"):
            if context.get(key) and not _blank(cells.get(key)) and str(cells[key]).strip() != str(context[key]).strip():
                _issue(result, row_number, key, f"第 {row_number} 列的 {key} 與工作區不一致。", "請確認檔案和工作區屬於同一版本與組別。")
        for key in _TEXT_FIELDS:
            value = cells.get(key)
            if not _blank(value):
                if not isinstance(value, str) and key in {"run_id", "group_id", "sample_id", "biological_repeat_id", "technical_repeat_id", "well_pos", "lane_id"}:
                    _issue(result, row_number, key, f"第 {row_number} 列的識別碼為數值格式，可能已遺失前導零。", "請確認識別碼，必要時將 Excel 儲存格設為文字。", "warning")
                cells[key] = str(value).strip()
            else:
                cells[key] = None
        for key in _NUMERIC_FIELDS:
            value = cells.get(key)
            if _blank(value):
                cells[key] = None
                continue
            try:
                number = float(value)
                if isinstance(value, bool) or not math.isfinite(number):
                    raise ValueError
                cells[key] = number
            except (TypeError, ValueError, OverflowError):
                _issue(result, row_number, key, f"第 {row_number} 列的 {key} 無法辨識為有效數值。", "請檢查該儲存格，勿使用 NaN 或 Infinity。")
        if cells.get("sample_role"):
            raw_role = str(cells["sample_role"]).strip()
            normalized_role = SAMPLE_ROLE_ALIASES.get(raw_role) or SAMPLE_ROLE_ALIASES.get(raw_role.lower())
            if normalized_role is not None:
                cells["sample_role"] = normalized_role
            elif raw_role not in get_args(SampleRole):
                _issue(
                    result,
                    row_number,
                    "sample_role",
                    f"第 {row_number} 列的樣本類型「{raw_role}」無法辨識。",
                    "請填寫 blank(空白)、standard(標準品)、unknown(未知樣本)、positive_ctrl(陽性對照)、negative_ctrl(陰性對照)、marker(分子量標準) 或 reference(參考/內參)。",
                )
        for spec in specs:
            key = spec.get("name", "").strip()
            if key and spec.get("required", "").strip() == "必填" and _blank(cells.get(key)):
                if key not in REQUIRED_COLUMNS:
                    _issue(result, row_number, key, f"第 {row_number} 列缺少實驗必要欄位 {key}。", "請核對實驗範本並補填。")
            elif key and "必填" in spec.get("required", "") and _blank(cells.get(key)):
                _issue(result, row_number, key, f"第 {row_number} 列的條件性欄位 {key} 未填。", "請依樣本角色及實驗條件確認是否需要補充。", "warning")
        extra: dict[str, Any] = {}
        if not _blank(cells.get("extra")):
            try:
                extra_value = json.loads(cells["extra"]) if isinstance(cells["extra"], str) else cells["extra"]
                if not isinstance(extra_value, dict):
                    raise ValueError
                json.dumps(extra_value, allow_nan=False)
                extra = extra_value
            except (ValueError, TypeError):
                _issue(result, row_number, "extra", f"第 {row_number} 列的 extra 不是 JSON 物件。", "請提供 JSON 物件或留空。")
        extra_columns = set(names) - REQUIRED_COLUMNS - OPTIONAL_COLUMNS
        if restore_report_csv:
            extra_columns.discard(REPORT_ESCAPE_COLUMN)
        for key in extra_columns:
            if key in extra:
                _issue(result, row_number, key, f"第 {row_number} 列的額外欄位與 extra 重複。", "請只保留一份資料，避免覆寫。")
            else:
                value = cells.get(key)
                extra[key] = None if _blank(value) else str(value).strip()
        if any(issue.severity == "error" for issue in result.issues[row_issue_start:]):
            continue
        row = ObservationRow(
            run_id=cells["run_id"], group_id=cells["group_id"], sample_id=cells["sample_id"],
            sample_role=cast(SampleRole, cells["sample_role"]),
            biological_repeat_id=cells["biological_repeat_id"], technical_repeat_id=cells["technical_repeat_id"],
            value=cells["value"], unit=cells["unit"], known_conc=cells["known_conc"],
            dilution_factor=cells["dilution_factor"], well_pos=cells["well_pos"],
            time_min=cells["time_min"], lane_id=cells["lane_id"], extra=extra,
        )
        identity = json.dumps(row.to_dict(), sort_keys=True, ensure_ascii=False)
        if identity in seen:
            _issue(result, row_number, None, f"第 {row_number} 列與先前資料完全相同。", "請確認是否重複輸入；系統保留原始資料。", "warning")
        else:
            measurement = (row.run_id, row.group_id, row.sample_id, row.sample_role,
                           row.biological_repeat_id, row.technical_repeat_id,
                           row.time_min, row.well_pos, row.lane_id)
            if measurement in seen_measurements:
                _issue(result, row_number, None, f"第 {row_number} 列的測量識別資訊重複。", "請核對是否為重複輸入或其他測量條件；系統保留資料。", "warning")
            seen_measurements.add(measurement)
        seen.add(identity)
        parsed.append(row)
        run_ids.add(row.run_id)
        groups.add(row.group_id)
    if not parsed and not any(i.severity == "error" for i in result.issues):
        _issue(result, None, None, "檔案沒有有效資料列。", "請至少提供一筆觀測資料。")
    if len(run_ids) > 1 or len(groups) > 1:
        _issue(result, None, None, "檔案混合不同 Run 或組別。", "請分開匯入各 Run 與組別。")
    if result.ok:
        result.rows = parsed
    return result


def _bounded_rows(rows):
    for index, values in enumerate(rows, start=1):
        if index > MAX_ROWS + 1:
            raise ValueError(f"資料列超過 {MAX_ROWS} 列。")
        if len(values) > MAX_COLUMNS:
            raise ValueError(f"欄位數超過 {MAX_COLUMNS} 欄。")
        yield index, list(values)


def load_observations_from_csv(csv_path: Path) -> list[ObservationRow]:
    """保留既有呼叫介面；驗證失敗時以 ValueError 回報。"""
    result = import_observations(csv_path)
    if not result.ok:
        raise ValueError("；".join(issue.message for issue in result.issues if issue.severity == "error"))
    return result.rows
