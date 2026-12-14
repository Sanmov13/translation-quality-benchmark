import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from benchmark.cache import Cache
from benchmark.docx import from_docx, from_docx_table, docx_paragraphs
from benchmark.inputs import InputError
from benchmark.languages import COMET_LANGUAGES, MT5_LANGUAGES, LANGUAGES, available_languages, validate_pair
from docx_factory import W, package, paragraph, paragraphs_docx, table_docx


class DocxLanguagesTest(unittest.TestCase):
    def test_docx_lossless(self):
        source = ['  Сохранить  ', 'Ошибка %1.\\nПовторите попытку.', '', 'Строка\nЕщё строка\t%1', 'Последний абзац', '']
        translation = ['  Save  ', 'Error %1.\\nTry again.', '', 'Line\nAnother line\t%1', 'Last paragraph', '']
        data = from_docx(paragraphs_docx(source), [('Model.docx', paragraphs_docx(translation))])
        self.assertEqual(data.sources, source)
        self.assertEqual(data.translations['Model'], translation)
        self.assertEqual(len(data.warnings), 4)
        with self.assertRaises(InputError):
            from_docx(paragraphs_docx(source), [('Model.docx', paragraphs_docx(translation[:-1]))])
        rows = [('source', 'Model'), *zip(source, translation)]
        table = table_docx(rows)
        self.assertEqual(from_docx_table(table), data)
        with self.assertRaises(InputError):
            docx_paragraphs(table)

    def test_docx_invalid_or_lossy(self):
        with self.assertRaises(InputError):
            docx_paragraphs(b'not a docx')
        p = paragraph('text')
        ET.SubElement(p, W+'ins')
        with self.assertRaises(InputError):
            docx_paragraphs(package([p]))
        table = ET.Element(W+'tbl')
        row = ET.SubElement(table, W+'tr')
        cell = ET.SubElement(row, W+'tc')
        props = ET.SubElement(cell, W+'tcPr')
        ET.SubElement(props, W+'gridSpan', {W+'val': '2'})
        cell.append(paragraph('source'))
        with self.assertRaises(InputError):
            from_docx_table(package([table]))
        props.remove(props[0])
        row_props = ET.SubElement(row, W+'trPr')
        ET.SubElement(row_props, W+'gridBefore', {W+'val': '1'})
        with self.assertRaises(InputError):
            from_docx_table(package([table]))

    def test_documented_language_sets(self):
        root = Path(__file__).resolve().parents[1]
        card = (root/'language_sources/comet_model_card.md').read_text(encoding='utf-8')
        tags = set(re.findall(r"^- ['\"]?([a-z]{2,3})['\"]?\s*$", card.split('license:')[0], re.MULTILINE))
        self.assertEqual(tags, set(COMET_LANGUAGES))
        self.assertEqual(len(MT5_LANGUAGES), 101)
        self.assertEqual(len(available_languages(['comet','metricx'])), 85)
        self.assertFalse((COMET_LANGUAGES|MT5_LANGUAGES)-LANGUAGES.keys())
        self.assertIn('as', available_languages(['comet']))
        self.assertNotIn('as', available_languages(['metricx']))
        self.assertIn('zu', available_languages(['metricx']))
        with self.assertRaises(ValueError):
            validate_pair('as','en',['comet','metricx'])
        with self.assertRaises(ValueError):
            validate_pair('en','en',['comet'])
        cache = Cache(root/'cache')
        self.assertNotEqual(cache.key({}, ['source'], ['translation'], ('ru','en')), cache.key({}, ['source'], ['translation'], ('de','en')))
