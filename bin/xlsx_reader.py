"""Pure Python standard-library OpenXML (.xlsx) workbook reader.

Reads sheet names, cell values (shared strings, inline strings, numbers, booleans, cached
formula strings), and optional cell fill colors without external dependencies such as openpyxl
or pandas. This allows all pipeline processes to run in standard Python BioContainers.
"""

import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

_CELL_REF_RE = re.compile(r"^([A-Za-z]+)(\d+)$")


class XlsxError(Exception):
    pass


def _col_to_index(letters):
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _local_name(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _parse_number(raw):
    if raw is None or raw == "":
        return None
    try:
        if "." not in raw and "e" not in raw and "E" not in raw:
            return int(raw)
        return float(raw)
    except ValueError:
        return raw


class XlsxWorkbook:
    def __init__(self, path):
        self.path = str(path)
        self._sheet_targets = {}
        self.sheet_names = []
        self._shared_strings = []
        self._style_fills = []
        self._load_metadata()

    def _load_metadata(self):
        try:
            zf = zipfile.ZipFile(self.path, "r")
        except (OSError, zipfile.BadZipFile) as exc:
            raise XlsxError(f"{self.path}: cannot open .xlsx ({exc})") from exc

        with zf:
            names = set(zf.namelist())
            if "xl/workbook.xml" not in names or "xl/_rels/workbook.xml.rels" not in names:
                raise XlsxError(f"{self.path}: missing xl/workbook.xml or relationships")

            rel_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            rels = {}
            for elem in rel_root:
                if _local_name(elem.tag) == "Relationship":
                    rid = elem.attrib.get("Id")
                    target = elem.attrib.get("Target", "")
                    if rid:
                        if target.startswith("/"):
                            target = target.lstrip("/")
                        else:
                            target = posixpath.normpath(posixpath.join("xl", target))
                        rels[rid] = target

            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            for elem in wb_root.iter():
                if _local_name(elem.tag) == "sheet":
                    name = elem.attrib.get("name")
                    rid = elem.attrib.get(f"{{{NS_REL}}}id")
                    if name and rid and rid in rels:
                        self.sheet_names.append(name)
                        self._sheet_targets[name] = rels[rid]

            if "xl/sharedStrings.xml" in names:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root:
                    if _local_name(si.tag) != "si":
                        continue
                    parts = []
                    for node in si.iter():
                        if _local_name(node.tag) == "t" and node.text is not None:
                            parts.append(node.text)
                    self._shared_strings.append("".join(parts))

            if "xl/styles.xml" in names:
                self._parse_styles(zf.read("xl/styles.xml"))

    def _parse_styles(self, xml_bytes):
        root = ET.fromstring(xml_bytes)
        fills = []
        fills_el = next((c for c in root if _local_name(c.tag) == "fills"), None)
        if fills_el is not None:
            for fill in fills_el:
                if _local_name(fill.tag) != "fill":
                    continue
                rgb = None
                for child in fill:
                    if _local_name(child.tag) == "patternFill":
                        fg = next((p for p in child if _local_name(p.tag) == "fgColor"), None)
                        if fg is not None:
                            rgb = fg.attrib.get("rgb")
                fills.append(rgb)

        xfs_el = next((c for c in root if _local_name(c.tag) == "cellXfs"), None)
        if xfs_el is not None:
            for xf in xfs_el:
                if _local_name(xf.tag) != "xf":
                    continue
                fill_id = xf.attrib.get("fillId")
                rgb = None
                if fill_id is not None and fill_id.isdigit():
                    idx = int(fill_id)
                    if 0 <= idx < len(fills):
                        rgb = fills[idx]
                self._style_fills.append(rgb)

    def read_sheet(self, sheet_name, include_colors=False):
        """Return list of rows (0-indexed matching Excel row 1..N) with dense column lists.
        Trailing completely empty rows are trimmed.
        If include_colors=True, returns (rows, colors) with parallel fgColor RGB matrices.
        """
        if sheet_name not in self._sheet_targets:
            raise XlsxError(f"{self.path}: sheet {sheet_name!r} not found")
        target = self._sheet_targets[sheet_name]

        with zipfile.ZipFile(self.path, "r") as zf:
            if target not in zf.namelist():
                raise XlsxError(f"{self.path}: worksheet XML {target!r} missing")
            xml_bytes = zf.read(target)

        root = ET.fromstring(xml_bytes)
        sheet_data = next((c for c in root if _local_name(c.tag) == "sheetData"), None)
        if sheet_data is None:
            return ([], []) if include_colors else []

        sparse_rows = {}
        sparse_colors = {}
        max_col = 0
        max_row = 0
        implicit_row = 0

        for row_el in sheet_data:
            if _local_name(row_el.tag) != "row":
                continue
            r_attr = row_el.attrib.get("r")
            row_num = int(r_attr) if (r_attr and r_attr.isdigit()) else implicit_row + 1
            implicit_row = row_num

            row_vals = {}
            row_cols = {}
            implicit_col = 0
            for cell in row_el:
                if _local_name(cell.tag) != "c":
                    continue
                ref = cell.attrib.get("r", "")
                match = _CELL_REF_RE.match(ref)
                if match:
                    col_idx = _col_to_index(match.group(1))
                    implicit_col = col_idx + 1
                else:
                    col_idx = implicit_col
                    implicit_col += 1

                cell_type = cell.attrib.get("t", "")
                style_attr = cell.attrib.get("s")
                val = None
                if cell_type == "inlineStr":
                    parts = []
                    for node in cell.iter():
                        if _local_name(node.tag) == "t" and node.text is not None:
                            parts.append(node.text)
                    text_val = "".join(parts)
                    val = text_val if text_val != "" else None
                else:
                    v_el = next((ch for ch in cell if _local_name(ch.tag) == "v"), None)
                    raw = v_el.text if v_el is not None else None
                    if raw is not None:
                        if cell_type == "s":
                            idx = int(raw)
                            val = self._shared_strings[idx] if 0 <= idx < len(self._shared_strings) else ""
                        elif cell_type == "b":
                            val = raw == "1"
                        elif cell_type in ("str", "e"):
                            val = raw
                        else:
                            val = _parse_number(raw)

                if val is not None:
                    row_vals[col_idx] = val
                    if col_idx + 1 > max_col:
                        max_col = col_idx + 1
                if include_colors and style_attr and style_attr.isdigit():
                    s_idx = int(style_attr)
                    if 0 <= s_idx < len(self._style_fills) and self._style_fills[s_idx]:
                        row_cols[col_idx] = self._style_fills[s_idx]
                        if col_idx + 1 > max_col:
                            max_col = col_idx + 1

            if row_vals or row_cols:
                sparse_rows[row_num] = row_vals
                if include_colors:
                    sparse_colors[row_num] = row_cols
                if row_num > max_row:
                    max_row = row_num

        # Trim trailing rows with no non-None values
        while max_row > 0 and not any(v is not None for v in sparse_rows.get(max_row, {}).values()):
            max_row -= 1

        rows = []
        colors = []
        for r in range(1, max_row + 1):
            rvals = sparse_rows.get(r, {})
            rows.append([rvals.get(c) for c in range(max_col)])
            if include_colors:
                rcols = sparse_colors.get(r, {})
                colors.append([rcols.get(c) for c in range(max_col)])

        return (rows, colors) if include_colors else rows


def open_xlsx(path):
    return XlsxWorkbook(path)
