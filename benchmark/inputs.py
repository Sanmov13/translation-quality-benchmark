"""Lossless input parsing: no stripping, normalization or dropped rows."""
import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path

from openpyxl import load_workbook


class InputError(ValueError):
    pass


@dataclass
class Dataset:
    sources: list[str]
    translations: dict[str, list[str]]
    source_language: str = 'ru'
    target_language: str = 'en'
    references: list[str] | None = None
    segment_ids: tuple[str, ...] = ()

    @property
    def count(self):
        return len(self.sources)

    @property
    def warnings(self):
        result = []
        for i, source in enumerate(self.sources):
            if not source or source.isspace():
                result.append((i + 1, 'source', 'Пустой исходный сегмент'))
            for name, texts in self.translations.items():
                if not texts[i] or texts[i].isspace():
                    result.append((i + 1, name, 'Пустой перевод'))
        return result

    def validate(self):
        if not self.sources or not self.translations:
            raise InputError('Нужны исходные сегменты и хотя бы один перевод. Загрузите файлы с данными.')
        for name, texts in self.translations.items():
            if len(texts) != self.count:
                raise InputError(f'{name}: {len(texts)} строк, source: {self.count}. Проверьте строки {min(len(texts), self.count) + 1}–{max(len(texts), self.count)}; восстановите соответствие строк перед запуском.')
        if self.references is not None:
            from .corpus import validate_refs
            validate_refs(self.sources,self.references,self.segment_ids)
            for name,texts in self.translations.items():
                for i,text in enumerate(texts,1):
                    if not text.strip():
                        raise InputError(f'{name}, сегмент {i}. Пустой перевод в корпусе с эталонами.')
        return self


def txt_lines(data: bytes):
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise InputError('TXT должен быть в UTF-8. Пересохраните файл в UTF-8.') from exc
    if not text:
        return []
    lines = re.split(r'\r\n|\n|\r', text)
    if text.endswith(('\n', '\r')):
        lines.pop()  # Final line terminator is not an additional physical line.
    return lines


def from_txt(source: bytes, files: list[tuple[str, bytes]]):
    translations = {}
    for filename, content in files:
        name = Path(filename).stem
        if name in translations or name == 'source':
            raise InputError(f'Название модели «{name}» повторяется или зарезервировано. Переименуйте файл.')
        translations[name] = txt_lines(content)
    return Dataset(txt_lines(source), translations).validate()


def from_table(filename: str, data: bytes):
    return dataset_from_rows(table_rows(filename, data))


def table_rows(filename: str, data: bytes, source_only=False):
    if Path(filename).suffix.lower() == '.csv':
        try:
            text = data.decode('utf-8-sig')
            try:
                dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t')
            except csv.Error:
                dialect = csv.excel
            # Sniffer may infer skipinitialspace=True, which would alter texts.
            rows = list(csv.reader(io.StringIO(text, newline=''), dialect, strict=True, skipinitialspace=False))
        except (UnicodeDecodeError, csv.Error) as exc:
            raise InputError('CSV не читается. Проверьте UTF-8, разделители и кавычки.') from exc
    elif Path(filename).suffix.lower() == '.xlsx':
        try:
            workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
            sheet = workbook.worksheets[0]
            rows = []
            for row_number,row in enumerate(sheet.iter_rows(),1):
                values = []
                for column,cell in enumerate(row,1):
                    if source_only and row_number>1 and column>1:
                        values.append('')
                        continue
                    if cell.data_type == 'f' or (cell.value is not None and not isinstance(cell.value, str)):
                        raise InputError(f'Ячейка {cell.coordinate}: нужен текст, обнаружено число, дата или формула. Сохраните исходное значение как текст.')
                    values.append('' if cell.value is None else cell.value)
                rows.append(values)
            workbook.close()
        except InputError:
            raise
        except Exception as exc:
            raise InputError(f'XLSX не читается: {exc}. Проверьте файл; данные используются с первого листа.') from exc
    else:
        raise InputError('Поддерживаются CSV и XLSX.')
    return rows


def dataset_from_rows(rows):
    if not rows or len(rows[0]) < 2 or rows[0][0] != 'source':
        raise InputError('Первый столбец должен называться source, следующие — названия моделей.')
    headers = rows[0]
    if len(set(headers)) != len(headers) or any(not h or h.isspace() for h in headers):
        raise InputError('Пустые или повторяющиеся заголовки. Задайте уникальные названия моделей.')
    sources, translations = [], {h: [] for h in headers[1:]}
    for number, row in enumerate(rows[1:], 2):
        if not row:  # Preserve completely empty CSV physical records.
            row = [''] * len(headers)
        if len(row) != len(headers):
            raise InputError(f'Строка файла {number}: {len(row)} столбцов вместо {len(headers)}. Исправьте разделители или отсутствующие ячейки.')
        sources.append(row[0])
        for name, value in zip(headers[1:], row[1:]):
            translations[name].append(value)
    return Dataset(sources, translations).validate()


def load_sources(filename, data, docx_mode='paragraphs'):
    extension = Path(filename).suffix.lower()
    if extension == '.txt':
        sources = txt_lines(data)
    elif extension in ('.csv','.xlsx'):
        rows = table_rows(filename, data, source_only=True)
        if not rows or not rows[0] or rows[0][0] != 'source':
            raise InputError('В исходной таблице первый столбец должен называться source.')
        if len(set(rows[0])) != len(rows[0]):
            raise InputError('В исходной таблице повторяются заголовки.')
        sources = []
        for number, row in enumerate(rows[1:], 2):
            if not row:
                row = ['']*len(rows[0])
            if len(row) != len(rows[0]):
                raise InputError(f'Строка {number}: число столбцов не соответствует заголовку.')
            sources.append(row[0])
    elif extension == '.docx':
        from .docx import docx_paragraphs, docx_table_rows
        if docx_mode == 'table':
            rows = docx_table_rows(data)
            if not rows or not rows[0] or rows[0][0] != 'source':
                raise InputError('Первый столбец DOCX-таблицы должен называться source.')
            if any(len(row) != len(rows[0]) for row in rows):
                raise InputError('Число столбцов DOCX-таблицы не совпадает между строками.')
            sources = [row[0] for row in rows[1:]]
        else:
            sources = docx_paragraphs(data)
    else:
        raise InputError('Исходные файлы: TXT, CSV, XLSX или DOCX.')
    if not sources:
        raise InputError('В файле нет исходных сегментов.')
    return sources
