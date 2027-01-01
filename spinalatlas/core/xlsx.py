"""Минимальный генератор OOXML (.xlsx) на стандартной библиотеке Python (без openpyxl).

Поддерживает несколько листов, типизированные ячейки (строки, числа, булевы значения),
общую таблицу строк (sharedStrings), шапку с заливкой и закреплением верхней строки,
автоподбор ширины колонок и автофильтр.
"""
from __future__ import annotations

import io
import math
import numbers
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any, Sequence
from xml.sax.saxutils import escape

_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_SHEET_BAD = re.compile(r"[\\/?*\[\]:]+")

_CONTENT_TYPES_HEAD = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
    '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
)

_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
    "</Relationships>"
)

# Стили: 0 — обычный, 1 — заголовок (жирный + мягкая заливка + нижняя граница), 2 — жирный итог
_STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="2">'
    '<font><sz val="11"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font>'
    "</fonts>"
    '<fills count="3">'
    '<fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FFEAF2F4"/><bgColor indexed="64"/></patternFill></fill>'
    "</fills>"
    '<borders count="2">'
    "<border><left/><right/><top/><bottom/><diagonal/></border>"
    '<border><left/><right/><top/><bottom style="thin"><color rgb="FFB0C4CA"/></bottom><diagonal/></border>'
    "</borders>"
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="3">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    "</cellXfs>"
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>"
)


def _clean_text(text: str) -> str:
    return _XML_BAD.sub("", text)


def _col_letter(index_1based: int) -> str:
    n = index_1based
    chars: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(65 + rem))
    return "".join(reversed(chars))


def sanitize_sheet_name(name: str, used: set[str]) -> str:
    base = _SHEET_BAD.sub("_", _clean_text(name)).strip(" '") or "Лист"
    if base.casefold() == "history":
        base = f"{base}_"
    cand = base[:31].strip(" '") or "Лист"
    if cand.casefold() not in used and cand.casefold() != "history":
        used.add(cand.casefold())
        return cand
    for idx in range(2, 1000):
        suffix = f" ({idx})"
        cand = (base[: 31 - len(suffix)].rstrip(" '") or "Лист") + suffix
        if cand.casefold() not in used:
            used.add(cand.casefold())
            return cand
    raise ValueError("слишком много одноимённых листов")


@dataclass
class Sheet:
    name: str
    headers: Sequence[str]
    rows: Sequence[Sequence[Any]]
    freeze_header: bool = True
    autofilter: bool = True


@dataclass
class _SharedStrings:
    items: list[str] = field(default_factory=list)
    index: dict[str, int] = field(default_factory=dict)
    total: int = 0

    def add(self, text: str) -> int:
        clean = _clean_text(text)
        self.total += 1
        idx = self.index.get(clean)
        if idx is None:
            idx = len(self.items)
            self.items.append(clean)
            self.index[clean] = idx
        return idx

    def to_xml(self) -> str:
        n = len(self.items)
        parts = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{self.total}" uniqueCount="{n}">'
        ]
        for s in self.items:
            esc = escape(s)
            preserve = ' xml:space="preserve"' if (s.startswith(" ") or s.endswith(" ") or "\n" in s or "\t" in s) else ""
            parts.append(f"<si><t{preserve}>{esc}</t></si>")
        parts.append("</sst>")
        return "".join(parts)


def _cell_xml(ref: str, val: Any, sst: _SharedStrings, style: int = 0) -> str:
    if val is None:
        return ""
    s_attr = f' s="{style}"' if style else ""
    if isinstance(val, bool) or (
        getattr(getattr(val, "dtype", None), "kind", None) == "b" and getattr(val, "ndim", 0) == 0
    ):
        return f'<c r="{ref}" t="b"{s_attr}><v>{1 if bool(val) else 0}</v></c>'
    if isinstance(val, numbers.Integral):
        return f'<c r="{ref}"{s_attr}><v>{int(val)}</v></c>'
    if isinstance(val, numbers.Real):
        fv = float(val)
        if not math.isfinite(fv):
            return ""
        return f'<c r="{ref}"{s_attr}><v>{fv:.10g}</v></c>'
    text = str(val)
    if text == "":
        return ""
    idx = sst.add(text)
    return f'<c r="{ref}" t="s"{s_attr}><v>{idx}</v></c>'


def _sheet_xml(sheet: Sheet, sst: _SharedStrings) -> str:
    ncols = max(len(sheet.headers), max((len(r) for r in sheet.rows), default=0))
    widths = [10.0] * max(ncols, 1)

    all_rows: list[tuple[int, Sequence[Any], int]] = []
    if sheet.headers:
        all_rows.append((1, sheet.headers, 1))
        offset = 2
    else:
        offset = 1
    for i, row in enumerate(sheet.rows):
        all_rows.append((offset + i, row, 0))

    row_xmls: list[str] = []
    for r_idx, row, style in all_rows:
        cells: list[str] = []
        for c_idx, val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            cell = _cell_xml(ref, val, sst, style=style)
            if cell:
                cells.append(cell)
            if val is not None:
                s_len = len(f"{val:.4g}") if isinstance(val, float) and math.isfinite(val) else len(str(val))
                widths[c_idx - 1] = min(48.0, max(widths[c_idx - 1], float(s_len) + 3.0))
        if cells:
            row_xmls.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    last_row = max(len(all_rows), 1)
    last_col = _col_letter(max(ncols, 1))
    dim = f"A1:{last_col}{last_row}"

    views = (
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView></sheetViews>"
        if (sheet.freeze_header and sheet.headers)
        else '<sheetViews><sheetView workbookViewId="0"/></sheetViews>'
    )
    cols = "<cols>" + "".join(
        f'<col min="{i}" max="{i}" width="{w:.1f}" customWidth="1"/>' for i, w in enumerate(widths, start=1)
    ) + "</cols>"
    af = f'<autoFilter ref="{dim}"/>' if (sheet.autofilter and sheet.headers and ncols > 0) else ""

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<dimension ref="{dim}"/>'
        f"{views}"
        f"{cols}"
        f'<sheetData>{"".join(row_xmls)}</sheetData>'
        f"{af}"
        "</worksheet>"
    )


def build_workbook(sheets: Sequence[Sheet]) -> bytes:
    """Собирает валидный OOXML-файл .xlsx в байтах."""
    if not sheets:
        raise ValueError("нужен хотя бы один лист")

    used_names: set[str] = set()
    clean_names = [sanitize_sheet_name(sh.name, used_names) for sh in sheets]
    sst = _SharedStrings()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        ct_parts = [_CONTENT_TYPES_HEAD]
        wb_sheets: list[str] = []
        wb_rels = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rIdStyle" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '<Relationship Id="rIdSst" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        ]

        for idx, (sh, title) in enumerate(zip(sheets, clean_names), start=1):
            xml = _sheet_xml(sh, sst)
            z.writestr(f"xl/worksheets/sheet{idx}.xml", xml.encode("utf-8"))
            ct_parts.append(
                f'<Override PartName="/xl/worksheets/sheet{idx}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            wb_sheets.append(f'<sheet name="{escape(title, {chr(34): "&quot;"})}" sheetId="{idx}" r:id="rId{idx}"/>')
            wb_rels.append(
                f'<Relationship Id="rId{idx}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{idx}.xml"/>'
            )

        ct_parts.append("</Types>")
        wb_rels.append("</Relationships>")
        wb_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(wb_sheets)}</sheets>'
            "</workbook>"
        )

        z.writestr("[Content_Types].xml", "".join(ct_parts).encode("utf-8"))
        z.writestr("_rels/.rels", _ROOT_RELS.encode("utf-8"))
        z.writestr("xl/workbook.xml", wb_xml.encode("utf-8"))
        z.writestr("xl/_rels/workbook.xml.rels", "".join(wb_rels).encode("utf-8"))
        z.writestr("xl/styles.xml", _STYLES_XML.encode("utf-8"))
        z.writestr("xl/sharedStrings.xml", sst.to_xml().encode("utf-8"))

    return buf.getvalue()
