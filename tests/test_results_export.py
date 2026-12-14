import csv
import io
import unittest

from openpyxl import load_workbook
from unit_fixture import fixture_results
from benchmark.results import comparison, summary, segment_rows
from benchmark.export import csv_bytes, xlsx_bytes


class ResultsExportTest(unittest.TestCase):
    def test_results_and_exports(self):
        dataset, state = fixture_results()
        scores = state['scores']
        rows = segment_rows(dataset, scores)
        for metric in scores:
            counts, pair = comparison(dataset, scores, 'A', 'B', metric)
            self.assertEqual(counts, {'first': 1, 'second': 0, 'ties': 1})
            self.assertEqual(summary(dataset, scores)[0][('MetricX' if metric == 'metricx' else 'CometKiwi') + ': равных лучших'], 1)
        read_csv = list(csv.DictReader(io.StringIO(csv_bytes(rows).decode('utf-8-sig'))))
        self.assertEqual(read_csv[1]['Исходный текст'], dataset.sources[1])
        workbook = load_workbook(io.BytesIO(xlsx_bytes({'Сегменты': rows})))
        sheet = workbook.active
        self.assertEqual(sheet.cell(3, 2).value, dataset.sources[1])
        self.assertEqual(sheet.cell(3, 3).value, dataset.translations['A'][1])
        self.assertEqual(sheet.cell(3, 4).value, scores['metricx']['A'][1])
        with self.assertRaises(ValueError):
            xlsx_bytes({'Данные': [{'Текст': 'a'*32768}]})
        wb = load_workbook(io.BytesIO(xlsx_bytes({'Данные': [{'Текст': '=1+1'}]})))
        self.assertEqual(wb.active.cell(2, 1).data_type, 's')


if __name__ == '__main__':
    unittest.main()
