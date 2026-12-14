import csv
import io
import unittest

from openpyxl import Workbook
from benchmark.inputs import InputError, from_table, from_txt, load_sources
from docx_factory import paragraphs_docx, table_docx


class InputsTest(unittest.TestCase):
    def test_source_only_files_for_generation(self):
        source = ['  Сохранить  ','Ошибка %1.\\nПовторите попытку.','','Строка\nЕщё строка']
        rows = [('source',),*[(text,) for text in source]]
        buffer=io.StringIO(newline='')
        csv.writer(buffer).writerows(rows)
        workbook=Workbook()
        for row in rows:
            workbook.active.append(row)
        output=io.BytesIO()
        workbook.save(output)
        for filename,raw in [('source.csv',buffer.getvalue().encode()),('source.xlsx',output.getvalue()),('source.docx',paragraphs_docx(source))]:
            self.assertEqual(load_sources(filename,raw),source)
        self.assertEqual(load_sources('source.docx',table_docx(rows),'table'),source)
        self.assertEqual(load_sources('source.txt',b' a \n\nb\n'),[' a ','','b'])

    def setUp(self):
        self.source = ['  Сохранить  ', 'Ошибка %1.\\nПовторите попытку.', '', 'Platform', 'Введите число 42.']
        self.a = ['  Save  ', 'Error %1.\\nTry again.', '', 'Platform', 'Enter number 42.']
        self.b = ['Save', 'Error %1.\\nRetry.', '', 'Platform', 'Enter 42.']

    def test_txt(self):
        data = from_txt(('\n'.join(self.source)+'\n').encode(), [('A.txt', ('\n'.join(self.a)+'\n').encode()), ('B.txt', ('\n'.join(self.b)+'\n').encode())])
        self.assertEqual(data.sources, self.source)
        self.assertEqual(data.translations, {'A': self.a, 'B': self.b})
        self.assertEqual(len(data.warnings), 3)
        with self.assertRaises(InputError):
            from_txt(b'a\n\nb\n', [('a.txt', b'a\nb\n')])

    def test_csv_xlsx(self):
        # Quoted real newline and literal backslash-n must both survive.
        sources = self.source + ['Первая строка\nВторая строка']
        a, b = self.a + ['First\nSecond'], self.b + ['One\nTwo']
        rows = [('source', 'A', 'B'), *zip(sources, a, b)]
        buffer = io.StringIO(newline='')
        csv.writer(buffer).writerows(rows)
        workbook = Workbook()
        for row in rows:
            workbook.active.append(row)
        output = io.BytesIO()
        workbook.save(output)
        for filename, raw in [('data.csv', buffer.getvalue().encode()), ('data.xlsx', output.getvalue())]:
            data = from_table(filename, raw)
            self.assertEqual(data.sources, sources)
            self.assertEqual(data.translations, {'A': a, 'B': b})

    def test_csv_spaces_after_delimiter(self):
        data = from_table('data.csv', 'source,A,B\n текст,  translation,  second\n другой,  other,  next\n'.encode())
        self.assertEqual(data.sources, [' текст', ' другой'])
        self.assertEqual(data.translations['A'], ['  translation', '  other'])


if __name__ == '__main__':
    unittest.main()
