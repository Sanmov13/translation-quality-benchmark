import copy
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest
from unit_fixture import fixture_results


class FixtureRun:
    def __init__(self):
        self.dataset, self.state = fixture_results()

    def snapshot(self):
        return copy.deepcopy(self.state)


class UiTest(unittest.TestCase):
    def test_language_and_docx_controls(self):
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run(timeout=30)
        self.assertEqual(app.multiselect(key='qe_metrics').value, ['MetricX — меньше лучше'])
        app.multiselect(key='qe_metrics').select('CometKiwi — больше лучше').run()
        self.assertEqual(len(app.selectbox(key='source_language').options), 85)
        app.multiselect[0].set_value(['MetricX — меньше лучше']).run()
        self.assertEqual(len(app.selectbox(key='source_language').options), 101)
        app.selectbox(key='source_language').select('zu').run()
        self.assertFalse(app.exception)
        app.multiselect[0].set_value(['CometKiwi — больше лучше']).run()
        self.assertEqual(app.selectbox(key='source_language').value, 'ru')
        self.assertEqual(len(app.selectbox(key='source_language').options), 93)
        app.selectbox(key='target_language').select('ru').run()
        self.assertTrue(app.error)
        app.selectbox(key='target_language').select('en').run()
        for mode in ['DOCX: исходный файл и переводы', 'DOCX: общая таблица']:
            app.radio(key='input_format').set_value(mode).run()
            self.assertFalse(app.exception)

    def test_empty_and_fixture_results(self):
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run(timeout=30)
        self.assertFalse(app.exception)
        self.assertTrue(app.button[0].disabled)
        app.session_state['job'] = FixtureRun()
        app.run(timeout=30)
        self.assertFalse(app.exception)
        self.assertEqual(len(app.tabs), 3)
        self.assertEqual(len(app.metric), 4)
        app.multiselect(key='filters').select('Переводы отличаются').run()
        self.assertFalse(app.exception)
        app.selectbox(key='sort').select('Наибольшая разница: MetricX — меньше лучше').run()
        self.assertFalse(app.exception)
        app.selectbox(key='pair_a').select('B').run()
        self.assertFalse(app.exception)
        self.assertFalse(app.error)


if __name__ == '__main__':
    unittest.main()
