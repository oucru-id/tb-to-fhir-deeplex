"""Verify pure-stdlib xlsx_reader matches openpyxl cell-for-cell."""

import openpyxl
import pytest

from conftest import SYNTHETIC_XLSX
from xlsx_reader import XlsxError, open_xlsx


def test_stdlib_reader_matches_openpyxl_values():
    wb_std = open_xlsx(SYNTHETIC_XLSX)
    wb_oxl = openpyxl.load_workbook(SYNTHETIC_XLSX, data_only=True)
    assert wb_std.sheet_names == wb_oxl.sheetnames

    for name in wb_oxl.sheetnames:
        std_rows = wb_std.read_sheet(name)
        ws = wb_oxl[name]
        oxl_rows = [list(r) for r in ws.iter_rows(values_only=True)]
        while oxl_rows and not any(v is not None for v in oxl_rows[-1]):
            oxl_rows.pop()
        assert len(std_rows) == len(oxl_rows), f"row count mismatch in {name}"
        for r_idx, (s_row, o_row) in enumerate(zip(std_rows, oxl_rows), 1):
            for c_idx in range(max(len(s_row), len(o_row))):
                s_val = s_row[c_idx] if c_idx < len(s_row) else None
                o_val = o_row[c_idx] if c_idx < len(o_row) else None
                if isinstance(s_val, float) and isinstance(o_val, (int, float)):
                    assert s_val == pytest.approx(float(o_val))
                else:
                    assert s_val == o_val, f"{name} R{r_idx}C{c_idx+1}: {s_val!r} != {o_val!r}"


def test_invalid_xlsx_raises_xlsx_error(tmp_path):
    bad = tmp_path / "not_an_xlsx.xlsx"
    bad.write_text("hello", encoding="utf-8")
    with pytest.raises(XlsxError):
        open_xlsx(bad)
