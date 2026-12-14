"""Read main DOCX body without text normalization or external dependencies."""
import io
import zipfile
import xml.etree.ElementTree as ET

from .inputs import Dataset, InputError, dataset_from_rows

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def body_from_docx(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            member = archive.getinfo('word/document.xml')
            if member.file_size > 64 * 1024 * 1024:
                raise InputError('DOCX содержит слишком большой XML-документ (больше 64 МБ). Разделите файл.')
            xml = archive.read(member)
        if b'<!DOCTYPE' in xml or b'<!ENTITY' in xml:
            raise InputError('DOCX содержит неподдерживаемые объявления XML.')
        root = ET.fromstring(xml)
        body = root.find(W+'body')
        if body is None:
            raise InputError('В DOCX не найден основной текст документа.')
        unsupported = {'ins', 'del', 'moveFrom', 'moveTo', 'drawing', 'pict', 'object', 'footnoteReference', 'endnoteReference', 'altChunk'}
        if any(node.tag in {W+name for name in unsupported} for node in body.iter()):
            raise InputError('DOCX содержит исправления, изображения, объекты или сноски. Подготовьте текстовую копию и примите исправления, чтобы содержимое не потерялось при загрузке.')
        return body
    except InputError:
        raise
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError, RuntimeError) as exc:
        raise InputError('DOCX не читается. Проверьте, что это неповреждённый файл .docx без пароля.') from exc


def paragraph_text(paragraph):
    pieces = []
    for node in paragraph.iter():
        if node.tag == W+'t':
            pieces.append(node.text or '')
        elif node.tag == W+'tab':
            pieces.append('\t')
        elif node.tag in (W+'br', W+'cr'):
            pieces.append('\n')
        elif node.tag == W+'noBreakHyphen':
            pieces.append('\u2011')
        elif node.tag == W+'softHyphen':
            pieces.append('\u00ad')
        elif node.tag == W+'sym':
            raise InputError('DOCX содержит символы специального шрифта. Замените их явными текстовыми символами перед загрузкой.')
    return ''.join(pieces)


def docx_paragraphs(data):
    body = body_from_docx(data)
    result = []
    for node in body:
        if node.tag == W+'p':
            result.append(paragraph_text(node))
        elif node.tag == W+'tbl':
            raise InputError('В DOCX найдена таблица. Для таблицы source + модели выберите «DOCX: общая таблица»; для отдельных переводов подготовьте документы с абзацами.')
        elif node.tag != W+'sectPr':
            raise InputError('DOCX содержит неподдерживаемый блок основного текста. Сохраните текст как обычные абзацы.')
    return result


def from_docx(source, files):
    from pathlib import Path
    translations = {}
    for filename, data in files:
        name = Path(filename).stem
        if name in translations or name == 'source':
            raise InputError(f'Название модели «{name}» повторяется или зарезервировано. Переименуйте файл.')
        translations[name] = docx_paragraphs(data)
    return Dataset(docx_paragraphs(source), translations).validate()


def from_docx_table(data):
    return dataset_from_rows(docx_table_rows(data))


def docx_table_rows(data):
    body = body_from_docx(data)
    tables = [node for node in body if node.tag == W+'tbl']
    if len(tables) != 1 or any(node.tag == W+'p' and paragraph_text(node) for node in body):
        raise InputError('Для общего DOCX нужна одна таблица без текста вне неё: source, затем столбцы моделей.')
    if any(node.tag not in (W+'p', W+'tbl', W+'sectPr') for node in body):
        raise InputError('DOCX содержит неподдерживаемый блок вне таблицы.')
    rows = []
    for row in tables[0].findall(W+'tr'):
        if any(n.tag in (W+'gridBefore', W+'gridAfter') for n in row.iter()):
            raise InputError('В строке DOCX пропущены ячейки таблицы. Восстановите прямоугольную таблицу без смещения столбцов.')
        cells = []
        for cell in row.findall(W+'tc'):
            if any(n.tag in (W+'gridSpan', W+'vMerge', W+'hMerge') for n in cell.iter()):
                raise InputError('Объединённые ячейки DOCX не поддерживаются: восстановите обычную таблицу для точного соответствия строк.')
            if any(n.tag not in (W+'tcPr', W+'p') for n in cell):
                raise InputError('В ячейке DOCX найден вложенный блок. Используйте текстовые абзацы без вложенных таблиц.')
            cells.append('\n'.join(paragraph_text(p) for p in cell.findall(W+'p')))
        rows.append(cells)
    return rows
