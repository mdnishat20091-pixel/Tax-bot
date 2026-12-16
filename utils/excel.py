"""Read-only Excel helpers. The original file is never modified."""
from itertools import islice

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string


def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def inspect(path) -> list[tuple[str, int]]:
    """[(sheet_name, non-empty row count)] — raises on invalid files."""
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        out = []
        for ws in wb.worksheets:
            n = sum(1 for r in ws.iter_rows(values_only=True)
                    if any(c not in (None, "") for c in r))
            out.append((ws.title, n))
        return out
    finally:
        wb.close()


def read_rows(path, sheet: str, col_a: str = "A", col_b: str = "B",
              start_row: int = 1, limit: int | None = None):
    """
    Returns (rows, stats).
    rows  = [(row_number, value_a, value_b, error_or_None)]  (fully blank rows are not data)
    stats = {"blank": n, "numeric": n}  numeric cells cannot keep leading zeros.
    """
    ia = column_index_from_string(col_a.upper()) - 1
    ib = column_index_from_string(col_b.upper()) - 1
    wb = load_workbook(path, read_only=True, data_only=True)
    rows, stats = [], {"blank": 0, "numeric": 0}
    try:
        ws = wb[sheet]
        it = ws.iter_rows(min_row=start_row, values_only=True)
        for no, row in enumerate(it, start=start_row):
            ra = row[ia] if len(row) > ia else None
            rb = row[ib] if len(row) > ib else None
            a, b = _s(ra), _s(rb)
            if a.strip() == "" and b.strip() == "":
                stats["blank"] += 1
                continue
            if isinstance(ra, (int, float)) and not isinstance(ra, bool):
                stats["numeric"] += 1
            if isinstance(rb, (int, float)) and not isinstance(rb, bool):
                stats["numeric"] += 1
            err = None
            if a.strip() == "":
                err = f"Empty cell in column {col_a.upper()}"
            elif b.strip() == "":
                err = f"Empty cell in column {col_b.upper()}"
            rows.append((no, a, b, err))
            if limit and len(rows) >= limit:
                break
        return rows, stats
    finally:
        wb.close()


def read_rows3(path, sheet: str, col_a: str = "A", col_b: str = "B", col_c: str = "C",
               start_row: int = 1, limit: int | None = None):
    """Tax version of read_rows: three values per row.

    rows = [(row_number, value_a, value_b, value_c, error_or_None)]
    """
    cols = (col_a.upper(), col_b.upper(), col_c.upper())
    idx = [column_index_from_string(c) - 1 for c in cols]
    wb = load_workbook(path, read_only=True, data_only=True)
    rows, stats = [], {"blank": 0, "numeric": 0}
    try:
        ws = wb[sheet]
        for no, row in enumerate(ws.iter_rows(min_row=start_row, values_only=True), start=start_row):
            raw = [row[i] if len(row) > i else None for i in idx]
            vals = [_s(v) for v in raw]
            if all(v.strip() == "" for v in vals):
                stats["blank"] += 1
                continue
            stats["numeric"] += sum(1 for v in raw if isinstance(v, (int, float)) and not isinstance(v, bool))
            err = None
            for name, v in zip(cols, vals):
                if v.strip() == "":
                    err = f"Empty cell in column {name}"
                    break
            rows.append((no, vals[0], vals[1], vals[2], err))
            if limit and len(rows) >= limit:
                break
        return rows, stats
    finally:
        wb.close()
