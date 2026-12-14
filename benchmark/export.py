import csv
import io
import re

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE


def csv_bytes(rows):
    output = io.StringIO(newline='')
    if rows:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return output.getvalue().encode('utf-8-sig')


def xlsx_bytes(tables):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in tables.items():
        sheet = workbook.create_sheet(title)
        sheet.freeze_panes = 'A2'
        if not rows:
            continue
        all_rows = [list(rows[0]), *[list(r.values()) for r in rows]]
        for row_number, row in enumerate(all_rows, 1):
            for column, value in enumerate(row, 1):
                if isinstance(value, str) and (len(value) > 32767 or ILLEGAL_CHARACTERS_RE.search(value)):
                    raise ValueError(f'XLSX: {title}, строка {row_number}, столбец {column}: текст превышает ограничения Excel. Используйте CSV; текст не будет обрезан или изменён.')
                cell = sheet.cell(row_number, column, value)
                if isinstance(value, str):
                    cell.data_type = 's'  # Preserve text beginning with = as text, not a formula.
                if isinstance(value, float):
                    cell.number_format = '0.000'
                from openpyxl.styles import Alignment, Font
                cell.alignment = Alignment(vertical='top', wrap_text=True)
                if row_number == 1:
                    cell.font = Font(bold=True)
        sheet.auto_filter.ref = sheet.dimensions
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
