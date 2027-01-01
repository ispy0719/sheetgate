"""Luckysheet 快照模型：校验、从快照推导权限行、按权限导出带样式的 xlsx / CSV。"""
from __future__ import annotations

import csv
import io
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import from_excel

MAX_SHEETS = 30
MAX_CELLS = 400_000
MAX_ROWS = 100_000
MAX_COLS = 300
MAX_SNAPSHOT_BYTES = 45 * 1024 * 1024

HEAVY_KEYS = {"data", "visibledatarow", "visibledatacolumn", "ch_width", "rh_height"}
SHEET_EXTRA_KEYS = (
    "config",
    "status",
    "order",
    "zoomRatio",
    "showGridLines",
    "defaultColWidth",
    "defaultRowHeight",
    "frozen",
    "filter",
    "mergeData",
    "luckysheet_select_save",
    "images",
    "dataRules",
    "conditionalFormatting",
    "hyperlink",
    "comments",
    "sheetprotection",
    "calcChain",
    "luckysheet_selection_range",
    "jfgird_select_save",
    "hide",
)


class SnapshotError(ValueError):
    pass


# ============================================================
# 快照校验与清洗
# ============================================================
def normalize_snapshot(raw) -> dict:
    """把客户端提交的快照规整为 {version, sheets:[...]}，只保留必要字段并做规模上限校验。"""
    if isinstance(raw, dict):
        sheets = raw.get("sheets")
    elif isinstance(raw, list):
        sheets = raw
    else:
        raise SnapshotError("表格数据格式不正确")
    if not isinstance(sheets, list) or not sheets:
        raise SnapshotError("表格中没有任何工作表")
    if len(sheets) > MAX_SHEETS:
        raise SnapshotError(f"工作表数量超过上限（最多 {MAX_SHEETS} 个）")

    cleaned = []
    seen_ids: set[str] = set()
    total_cells = 0
    for idx, s in enumerate(sheets):
        if not isinstance(s, dict):
            raise SnapshotError("表格数据格式不正确")
        name = re.sub(r"\s+", " ", str(s.get("name") or "")).strip()[:60] or f"Sheet{idx + 1}"
        raw_id = s.get("index")
        sheet_id = str(raw_id).strip()[:32] if raw_id is not None and str(raw_id).strip() != "" else str(idx + 1)
        base_id = sheet_id
        k = 2
        while sheet_id in seen_ids:
            sheet_id = f"{base_id}_{k}"[:32]
            k += 1
        seen_ids.add(sheet_id)

        celldata = s.get("celldata")
        if not isinstance(celldata, list):
            # 兼容只提交了 data 二维矩阵的情况
            data = s.get("data")
            celldata = []
            if isinstance(data, list):
                for r, row in enumerate(data):
                    if not isinstance(row, list):
                        continue
                    for c, v in enumerate(row):
                        if isinstance(v, dict) and v:
                            celldata.append({"r": r, "c": c, "v": v})

        clean_cells = []
        for item in celldata:
            if not isinstance(item, dict):
                continue
            r, c, v = item.get("r"), item.get("c"), item.get("v")
            if not isinstance(r, int) or isinstance(r, bool) or not isinstance(c, int) or isinstance(c, bool):
                continue
            if r < 0 or c < 0 or r >= MAX_ROWS or c >= MAX_COLS:
                continue
            if not isinstance(v, dict) or not v:
                continue
            clean_cells.append({"r": r, "c": c, "v": v})
            total_cells += 1
            if total_cells > MAX_CELLS:
                raise SnapshotError(f"表格内容过大（超过 {MAX_CELLS // 10000} 万个单元格），请拆分后再编辑")

        out = {"name": name, "index": sheet_id, "celldata": clean_cells}
        for key in SHEET_EXTRA_KEYS:
            if key in s and s[key] is not None:
                out[key] = s[key]
        cleaned.append(out)

    return {"version": 1, "sheets": cleaned}


def snapshot_size(snapshot: dict) -> int:
    import json

    return len(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def find_sheet(sheets: list, sheet_id) -> dict | None:
    target = str(sheet_id)
    for s in sheets:
        if str(s.get("index")) == target:
            return s
    return None


def ordered_sheets(sheets: list) -> list:
    def key(item):
        i, s = item
        try:
            return (int(str(s.get("order", i))), i)
        except (TypeError, ValueError):
            return (i, i)

    return [s for _, s in sorted(enumerate(sheets), key=key)]


def default_sheet(sheets: list) -> dict:
    for s in sheets:
        if str(s.get("status", "")).strip() == "1":
            return s
    return ordered_sheets(sheets)[0]


def sheet_meta(sheets: list) -> list[dict]:
    active = default_sheet(sheets)
    out = []
    for s in ordered_sheets(sheets):
        out.append({"id": str(s.get("index")), "name": s.get("name") or "Sheet", "active": s is active})
    return out


# ============================================================
# 单元格读取
# ============================================================
def cell_map(sheet: dict) -> dict[tuple[int, int], dict]:
    cmap: dict[tuple[int, int], dict] = {}
    for item in sheet.get("celldata") or []:
        if isinstance(item, dict):
            r, c, v = item.get("r"), item.get("c"), item.get("v")
            if isinstance(r, int) and isinstance(c, int) and isinstance(v, dict) and v:
                cmap[(r, c)] = v
    return cmap


def display_text(cell: dict | None) -> str:
    """单元格的显示文本（优先 m，其次按类型格式化 v）。"""
    if not cell:
        return ""
    m = cell.get("m")
    if m is not None and str(m) != "":
        return str(m)
    val = cell.get("v")
    if val is None:
        return ""
    if isinstance(val, bool):
        return "是" if val else "否"
    ct = cell.get("ct") or {}
    if ct.get("t") == "d" and isinstance(val, (int, float)):
        try:
            dt = from_excel(val)
            return dt.strftime("%Y-%m-%d") if dt.time() == datetime.min.time() else dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            return str(val)
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val)


def canon_from_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def value_label(value: str) -> str:
    return value if value != "" else "（空值）"


def _dims(cmap: dict) -> tuple[int, int]:
    if not cmap:
        return -1, -1
    max_r = max(r for r, _ in cmap)
    max_c = min(max(c for _, c in cmap), MAX_COLS - 1)
    return max_r, max_c


def detect_header_row(cmap: dict, max_row: int) -> int:
    for r in range(0, min(10, max_row + 1)):
        non_empty = sum(1 for c in range(0, MAX_COLS) if display_text(cmap.get((r, c))).strip() != "")
        if non_empty >= 2:
            return r
    for r in range(0, min(10, max_row + 1)):
        if any(display_text(cmap.get((r, c))).strip() != "" for c in range(0, MAX_COLS)):
            return r
    return 0


def build_columns(cmap: dict, header_row: int, max_col: int) -> list[str]:
    raw = []
    for c in range(max_col + 1):
        text = display_text(cmap.get((header_row, c))).strip()
        text = re.sub(r"\s+", " ", text)
        raw.append(text)
    seen: dict[str, int] = {}
    out = []
    for i, name in enumerate(raw):
        base = name if name else f"列{i + 1}"
        if base in seen:
            seen[base] += 1
            out.append(f"{base}（{seen[base]}）")
        else:
            seen[base] = 1
            out.append(base)
    return out


def derive_table(snapshot: dict, sheet_id, header_row: int | None = None, key_col: int | None = None, key_column_name: str | None = None) -> dict:
    """
    从快照推导权限数据表：
    返回 {sheet_id, sheet_name, header_row, max_row, max_col, columns, key_col, key_column_name, rows:[{row,key,display}]}
    """
    sheets = snapshot.get("sheets") or []
    sheet = find_sheet(sheets, sheet_id)
    if sheet is None:
        raise LookupError("sheet_missing")
    cmap = cell_map(sheet)
    max_row, max_col = _dims(cmap)
    if max_col < 0:
        raise SnapshotError("该工作表中没有任何数据")
    if header_row is None or header_row < 0 or header_row > max_row:
        header_row = detect_header_row(cmap, max_row)
    columns = build_columns(cmap, header_row, max_col)

    # 权限列定位：优先按列名在新表头中查找（自动跟随插列/重命名前的位置），找不到则沿用原下标
    resolved_col = None
    if key_column_name:
        for i, name in enumerate(columns):
            if name == key_column_name:
                resolved_col = i
                break
    if resolved_col is None:
        if isinstance(key_col, int) and 0 <= key_col < len(columns):
            resolved_col = key_col
        else:
            resolved_col = 0
    key_col = resolved_col
    key_name = columns[key_col]

    rows_by_r: dict[int, dict[int, str]] = defaultdict(dict)
    for (r, c), cell in cmap.items():
        if r > header_row and c <= max_col:
            t = display_text(cell)
            if t != "":
                rows_by_r[r][c] = t
    rows = []
    for r in sorted(rows_by_r.keys()):
        row_cells = rows_by_r[r]
        display = [row_cells.get(c, "") for c in range(max_col + 1)]
        rows.append({"row": r, "key": canon_from_text(display[key_col]), "display": display})

    return {
        "sheet_id": str(sheet.get("index")),
        "sheet_name": sheet.get("name") or "",
        "header_row": header_row,
        "max_row": max_row,
        "max_col": max_col,
        "columns": columns,
        "key_col": key_col,
        "key_column_name": key_name,
        "rows": rows,
    }


def key_value_stats(rows: list[dict], top: int | None = None) -> list[dict]:
    counter: Counter[str] = Counter(r["key"] for r in rows)
    items = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    if top is not None:
        items = items[:top]
    return [{"value": v, "label": value_label(v), "count": c} for v, c in items]


def column_stats(columns: list[str], rows: list[dict], top: int = 40) -> list[dict]:
    n = len(columns)
    stats = []
    for ci in range(n):
        counter: Counter[str] = Counter(canon_from_text(r["display"][ci]) if ci < len(r["display"]) else "" for r in rows)
        top_items = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
        stats.append(
            {
                "index": ci,
                "name": columns[ci],
                "distinct_total": len(counter),
                "distinct": [{"value": v, "label": value_label(v), "count": c} for v, c in top_items],
            }
        )
    return stats


def analyze_snapshot(snapshot: dict, sheet_id=None) -> dict:
    sheets = snapshot.get("sheets") or []
    if sheet_id is None or str(sheet_id).strip() == "":
        sheet = default_sheet(sheets)
    else:
        sheet = find_sheet(sheets, sheet_id)
        if sheet is None:
            raise LookupError("sheet_missing")
    table = derive_table(snapshot, sheet.get("index"))
    preview = [r["display"] for r in table["rows"][:8]]
    return {
        "sheet_id": table["sheet_id"],
        "sheet_name": table["sheet_name"],
        "sheets": sheet_meta(sheets),
        "header_row": table["header_row"],
        "columns": table["columns"],
        "row_count": len(table["rows"]),
        "column_stats": column_stats(table["columns"], table["rows"], top=40),
        "preview": preview,
    }


# ============================================================
# CSV
# ============================================================
def build_csv_rows(columns: list[str], rows: list[list[str]]) -> bytes:
    def guard(s: str) -> str:
        if s and s[0] in "=+-@\t\r":
            return "'" + s
        return s

    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow([guard(str(c)) for c in columns])
    for r in rows:
        writer.writerow([guard(str(r[i]) if i < len(r) else "") for i in range(len(columns))])
    return b"\xef\xbb\xbf" + text.getvalue().encode("utf-8")


# ============================================================
# xlsx 导出（Luckysheet 快照 → openpyxl 工作簿）
# ============================================================
_LUCKYSHEET_BORDER = {
    1: "thin",
    2: "hair",
    3: "dotted",
    4: "dashed",
    5: "dashDot",
    6: "dashDotDot",
    7: "double",
    8: "medium",
    9: "mediumDashed",
    10: "mediumDashDot",
    11: "mediumDashDotDot",
    12: "slantDashDot",
    13: "thick",
}
_ALIGN_H = {0: "center", 1: "left", 2: "right"}
_ALIGN_V = {0: "center", 1: "top", 2: "bottom"}


def _rgb(color) -> str | None:
    if not isinstance(color, str):
        return None
    s = color.strip()
    if not s:
        return None
    m = re.match(r"^#([0-9a-fA-F]{6})$", s)
    if m:
        return m.group(1).upper()
    m = re.match(r"^#([0-9a-fA-F]{3})$", s)
    if m:
        h = m.group(1)
        return (h[0] * 2 + h[1] * 2 + h[2] * 2).upper()
    m = re.match(r"^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", s, re.I)
    if m:
        try:
            r, g, b = (min(255, int(m.group(i))) for i in (1, 2, 3))
            return f"{r:02X}{g:02X}{b:02X}"
        except ValueError:
            return None
    if s.lower() in ("white", "#fff"):
        return "FFFFFF"
    if s.lower() == "black":
        return "000000"
    return None


def _truthy(v) -> bool:
    return v in (1, "1", True, "true", "TRUE")


def _num(v, default=None):
    if isinstance(v, bool):
        return default
    if isinstance(v, (int, float)):
        return v
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _sanitize_sheet_title(title: str, fallback: str = "Sheet") -> str:
    t = re.sub(r"[\[\]:*?/\\]", " ", title or "").strip()
    return (t or fallback)[:31]


def _collect_borders(config: dict, max_row: int, max_col: int) -> dict[tuple[int, int], dict]:
    borders: dict[tuple[int, int], dict] = defaultdict(dict)
    info = config.get("borderInfo")
    if not isinstance(info, list):
        return borders

    def apply(r, c, sides, style_id, color):
        if not (0 <= r <= max_row and 0 <= c <= max_col):
            return
        if len(borders) > 200_000:
            return
        for side in sides:
            borders[(r, c)][side] = (style_id, color)

    for item in info:
        if not isinstance(item, dict):
            continue
        rt = item.get("rangeType")
        if rt == "cell":
            value = item.get("value") or {}
            r, c = value.get("row_index"), value.get("col_index")
            if not isinstance(r, int) or not isinstance(c, int):
                continue
            for side in ("l", "r", "t", "b"):
                spec = value.get(side)
                if isinstance(spec, dict):
                    borders[(r, c)][side] = (spec.get("style"), spec.get("color"))
        elif rt == "range":
            style_id = item.get("style")
            color = item.get("color")
            btype = item.get("borderType") or "border-all"
            for rg in item.get("range") or []:
                if not isinstance(rg, dict):
                    continue
                rows, cols = rg.get("row"), rg.get("column")
                if not (isinstance(rows, list) and len(rows) == 2 and isinstance(cols, list) and len(cols) == 2):
                    continue
                try:
                    r1, r2 = int(rows[0]), int(rows[1])
                    c1, c2 = int(cols[0]), int(cols[1])
                except (TypeError, ValueError):
                    continue
                r1, r2 = max(0, min(r1, r2)), min(r2, max_row)
                c1, c2 = max(0, min(c1, c2)), min(c2, max_col)
                if r2 < r1 or c2 < c1 or (r2 - r1 + 1) * (c2 - c1 + 1) > 60_000:
                    continue
                for r in range(r1, r2 + 1):
                    for c in range(c1, c2 + 1):
                        if btype == "border-all":
                            apply(r, c, ("l", "r", "t", "b"), style_id, color)
                        elif btype == "border-outside":
                            sides = []
                            if r == r1:
                                sides.append("t")
                            if r == r2:
                                sides.append("b")
                            if c == c1:
                                sides.append("l")
                            if c == c2:
                                sides.append("r")
                            if sides:
                                apply(r, c, tuple(sides), style_id, color)
                        elif btype == "border-inside":
                            sides = []
                            if r > r1:
                                sides.append("t")
                            if r < r2:
                                sides.append("b")
                            if c > c1:
                                sides.append("l")
                            if c < c2:
                                sides.append("r")
                            if sides:
                                apply(r, c, tuple(sides), style_id, color)
                        elif btype == "border-horizontal":
                            sides = []
                            if r > r1:
                                sides.append("t")
                            if r < r2:
                                sides.append("b")
                            if sides:
                                apply(r, c, tuple(sides), style_id, color)
                        elif btype == "border-vertical":
                            sides = []
                            if c > c1:
                                sides.append("l")
                            if c < c2:
                                sides.append("r")
                            if sides:
                                apply(r, c, tuple(sides), style_id, color)
                        elif btype == "border-top" and r == r1:
                            apply(r, c, ("t",), style_id, color)
                        elif btype == "border-bottom" and r == r2:
                            apply(r, c, ("b",), style_id, color)
                        elif btype == "border-left" and c == c1:
                            apply(r, c, ("l",), style_id, color)
                        elif btype == "border-right" and c == c2:
                            apply(r, c, ("r",), style_id, color)
    return borders


def _make_border(spec: dict) -> Border | None:
    kwargs = {}
    for side in ("l", "r", "t", "b"):
        if side in spec:
            style_id, color = spec[side]
            style = _LUCKYSHEET_BORDER.get(style_id, "thin")
            rgb = _rgb(color) or "000000"
            kwargs[{"l": "left", "r": "right", "t": "top", "b": "bottom"}[side]] = Side(style=style, color=rgb)
    return Border(**kwargs) if kwargs else None


def _write_cell(cell, v: dict, include_formulas: bool):
    """把 Luckysheet 单元格写入 openpyxl 单元格：值 + 数字格式 + 样式。"""
    ct = v.get("ct") if isinstance(v.get("ct"), dict) else {}
    t = ct.get("t")
    fa = ct.get("fa") if isinstance(ct.get("fa"), str) else "General"
    raw = v.get("v")
    m = v.get("m")
    f = v.get("f") if isinstance(v.get("f"), str) and v.get("f") else None
    num_format = None

    if include_formulas and f:
        formula = f if f.startswith("=") else "=" + f
        cell.value = formula
    elif t == "d":
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            try:
                cell.value = from_excel(raw)
                num_format = fa if re.search(r"[ymdhs]", fa, re.I) else "yyyy-mm-dd"
            except Exception:
                cell.value = m if m is not None else raw
        elif isinstance(raw, str) and raw.strip():
            cell.value = raw.strip()
            num_format = fa
        elif m is not None and str(m) != "":
            cell.value = str(m)
            num_format = fa if re.search(r"[ymdhs]", fa, re.I) else "yyyy-mm-dd"
    elif t == "n":
        if isinstance(raw, bool):
            cell.value = raw
        elif isinstance(raw, (int, float)):
            cell.value = raw
            num_format = fa if fa and fa != "General" else None
        elif raw is not None:
            try:
                cell.value = int(raw) if float(raw).is_integer() else float(raw)
                num_format = fa if fa and fa != "General" else None
            except (TypeError, ValueError):
                cell.value = str(raw)
        elif m is not None:
            cell.value = str(m)
    elif t == "b":
        if isinstance(raw, bool):
            cell.value = raw
        elif raw is not None:
            cell.value = bool(raw)
        elif m is not None:
            cell.value = str(m)
    else:  # s / g / 未知：按文本或原始值
        val = raw if raw is not None else (None if (f and not include_formulas) else m)
        if val is None and f and not include_formulas:
            val = m
        if isinstance(val, bool):
            cell.value = val
        elif isinstance(val, (int, float)):
            cell.value = val
            if fa and fa not in ("General", "@"):
                num_format = fa
        elif val is not None:
            s = str(val)
            if s.startswith("="):
                cell.value = s
                cell.data_type = "s"
            else:
                cell.value = s
            if fa and fa not in ("General", "@", "text"):
                # 文本单元格上的数字/日期格式交由 Excel 判断，仅保留 @ 之外有意义的格式
                if re.search(r"[0#?%]", fa) and t == "s" and re.match(r"^-?\d+(\.\d+)?$", s):
                    num_format = fa
        elif fa and fa not in ("General",):
            num_format = fa

    if num_format and num_format != "General":
        cell.number_format = num_format

    # ---- 样式 ----
    font_kwargs: dict = {}
    ff = v.get("ff")
    if isinstance(ff, str) and ff.strip():
        font_kwargs["name"] = ff.strip()[:60]
    fs = _num(v.get("fs"))
    if fs and 1 <= fs <= 409:
        font_kwargs["size"] = float(fs)
    if _truthy(v.get("bl")):
        font_kwargs["bold"] = True
    if _truthy(v.get("it")):
        font_kwargs["italic"] = True
    if _truthy(v.get("cl")):
        font_kwargs["strike"] = True
    if _truthy(v.get("un")):
        font_kwargs["underline"] = "single"
    fc = _rgb(v.get("fc"))
    if fc and fc != "000000":
        font_kwargs["color"] = fc
    if font_kwargs:
        cell.font = Font(**font_kwargs)

    bg = _rgb(v.get("bg"))
    if bg and bg != "FFFFFF":
        cell.fill = PatternFill("solid", fgColor=bg)

    ht = v.get("ht")
    vt = v.get("vt")
    tb = v.get("tb")
    wrap = str(tb) == "2"
    if ht in _ALIGN_H or vt in _ALIGN_V or wrap or tb is not None:
        cell.alignment = Alignment(
            horizontal=_ALIGN_H.get(ht),
            vertical=_ALIGN_V.get(vt),
            wrap_text=wrap if tb is not None else False,
        )


def _fill_worksheet(ws, sheet: dict, header_row: int | None = None, allowed_rows: set[int] | None = None, include_formulas: bool = True):
    cmap = cell_map(sheet)
    max_row, max_col = _dims(cmap)
    config = sheet.get("config") if isinstance(sheet.get("config"), dict) else {}

    if allowed_rows is None:
        olds = list(range(0, max_row + 1))
        row_map = {r: r for r in olds}
    else:
        hr = header_row if isinstance(header_row, int) and header_row >= 0 else 0
        kept = [r for r in sorted(allowed_rows) if r > hr]
        olds = list(range(0, hr + 1)) + kept
        row_map = {old: i for i, old in enumerate(olds)}

    by_row: dict[int, dict[int, dict]] = defaultdict(dict)
    for (r, c), cell in cmap.items():
        if r in row_map and c <= max_col:
            by_row[r][c] = cell

    borders = _collect_borders(config, max_row, max_col)

    for old in olds:
        new_row = row_map[old] + 1
        row_cells = by_row.get(old)
        if not row_cells:
            continue
        for c in sorted(row_cells.keys()):
            cell = ws.cell(row=new_row, column=c + 1)
            _write_cell(cell, row_cells[c], include_formulas)
            b = borders.get((old, c))
            if b:
                border = _make_border(b)
                if border is not None:
                    cell.border = border

    # 行高（Luckysheet 为像素，Excel 为磅：1px = 0.75pt）
    rowlen = config.get("rowlen") if isinstance(config.get("rowlen"), dict) else {}
    default_h = _num(sheet.get("defaultRowHeight")) or 20
    for old in olds:
        px = _num(rowlen.get(str(old)), _num(rowlen.get(old)))
        if px is None:
            px = default_h
        if px and px > 0:
            ws.row_dimensions[row_map[old] + 1].height = round(min(409, px * 0.75), 2)
    rowhidden = config.get("rowhidden") if isinstance(config.get("rowhidden"), dict) else {}
    for old, flag in rowhidden.items():
        try:
            old_i = int(old)
            if old_i in row_map and str(flag) == "0":
                ws.row_dimensions[row_map[old_i] + 1].hidden = True
        except (TypeError, ValueError):
            pass

    # 列宽
    columnlen = config.get("columnlen") if isinstance(config.get("columnlen"), dict) else {}
    default_w = _num(sheet.get("defaultColWidth")) or 73
    for c in range(max_col + 1):
        px = _num(columnlen.get(str(c)), _num(columnlen.get(c)))
        if px is None:
            px = default_w
        width = max(3.0, min(120.0, (px - 2) / 7.0))
        ws.column_dimensions[get_column_letter(c + 1)].width = round(width, 1)
    colhidden = config.get("colhidden") if isinstance(config.get("colhidden"), dict) else {}
    for col, flag in colhidden.items():
        try:
            ci = int(col)
            if 0 <= ci <= max_col and str(flag) == "0":
                ws.column_dimensions[get_column_letter(ci + 1)].hidden = True
        except (TypeError, ValueError):
            pass

    # 合并单元格（仅保留所有行都还在且连续的行区间）
    merges: list[dict] = []
    conf_merge = config.get("merge")
    if isinstance(conf_merge, dict):
        merges.extend(v for v in conf_merge.values() if isinstance(v, dict))
    for extra in (sheet.get("mergeData"), config.get("mergeData")):
        if isinstance(extra, list):
            merges.extend(v for v in extra if isinstance(v, dict))
    seen_merge = set()
    for mg in merges:
        r, c, rs, cs = mg.get("r"), mg.get("c"), mg.get("rs"), mg.get("cs")
        if not all(isinstance(x, int) and not isinstance(x, bool) for x in (r, c, rs, cs)):
            continue
        if rs < 1 or cs < 1 or (rs == 1 and cs == 1) or c < 0 or r < 0:
            continue
        key = (r, c, rs, cs)
        if key in seen_merge:
            continue
        seen_merge.add(key)
        if (r + rs - 1) not in row_map or r not in row_map:
            continue
        if row_map[r + rs - 1] - row_map[r] != rs - 1:
            continue  # 行被过滤后不再连续，放弃合并
        c2 = min(c + cs - 1, max_col)
        if c2 < c:
            continue
        try:
            ws.merge_cells(start_row=row_map[r] + 1, start_column=c + 1, end_row=row_map[r] + rs, end_column=c2 + 1)
        except Exception:
            pass

    # 冻结窗格
    frozen = sheet.get("frozen") if isinstance(sheet.get("frozen"), dict) else None
    if frozen:
        ftype = frozen.get("type")
        rng = frozen.get("range") if isinstance(frozen.get("range"), dict) else {}
        row_focus = rng.get("row_focus")
        col_focus = rng.get("column_focus")
        fcell = None
        if ftype in ("row", "both") and isinstance(row_focus, int):
            rf = row_focus
            if rf not in row_map:
                rf = min(max(k for k in row_map), header_row if isinstance(header_row, int) and header_row >= 0 else 0)
                rf = max(r for r in row_map if r <= rf) if any(r <= rf for r in row_map) else min(row_map)
            fcell = f"A{row_map[rf] + 2}"
        if ftype in ("column", "both") and isinstance(col_focus, int) and col_focus >= 0:
            letter = get_column_letter(min(col_focus + 2, MAX_COLS))
            fcell = f"{letter}{row_map.get(row_focus, 0) + 2 if (ftype == 'both' and isinstance(row_focus, int) and row_focus in row_map) else 1}"
        if fcell:
            ws.freeze_panes = fcell


def export_workbook(snapshot: dict, sheet_id=None, header_row: int | None = None, allowed_rows: set[int] | None = None, include_formulas: bool = True) -> bytes:
    """把快照导出为 xlsx。sheet_id 为 None 时导出全部工作表（管理员整表导出）；
    指定 sheet_id 且 allowed_rows 给定时，只导出表头区域 + 允许的数据行（成员按权限下载）。"""
    sheets = snapshot.get("sheets") or []
    if not sheets:
        raise SnapshotError("没有可导出的内容")

    if sheet_id is None:
        wb = Workbook()
        wb.remove(wb.active)
        used_titles: set[str] = set()
        active_idx = 0
        for i, s in enumerate(ordered_sheets(sheets)):
            title = _sanitize_sheet_title(s.get("name") or f"Sheet{i + 1}", f"Sheet{i + 1}")
            base = title
            n = 2
            while title in used_titles:
                title = f"{base[:28]}_{n}"
                n += 1
            used_titles.add(title)
            ws = wb.create_sheet(title)
            _fill_worksheet(ws, s, None, None, include_formulas)
            if str(s.get("status", "")).strip() == "1":
                active_idx = i
        if wb.sheetnames:
            wb.active = min(active_idx, len(wb.sheetnames) - 1)
    else:
        sheet = find_sheet(sheets, sheet_id)
        if sheet is None:
            raise SnapshotError("权限工作表不存在")
        wb = Workbook()
        ws = wb.active
        ws.title = _sanitize_sheet_title(sheet.get("name") or "数据")
        _fill_worksheet(ws, sheet, header_row, allowed_rows, include_formulas)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
