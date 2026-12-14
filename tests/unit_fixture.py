"""Neutral unit-test data only: no user texts, model outputs or experiments."""
from benchmark.inputs import Dataset


def fixture_results():
    dataset = Dataset(
        ['source-1', 'source-2 %1\\n'],
        {'A': ['translation-1', 'translation-2 %1\\n'],
         'B': ['translation-1', 'alternative-2 %1\\n']},
    )
    # These numbers exercise ranking/tie/export logic; they are not model scores.
    scores = {
        'comet': {'A': [0.5, 0.75], 'B': [0.5, 0.25]},
        'metricx': {'A': [1.0, 2.0], 'B': [1.0, 3.0]},
    }
    state = {
        'id': 'unit_fixture', 'status': 'Unit fixture', 'finished': True,
        'active': None, 'done': 4, 'total': 4, 'eta': 0,
        'scores': scores,
        'origins': {metric: {name: 'Unit fixture' for name in models}
                    for metric, models in scores.items()},
        'errors': {}, 'events': [],
    }
    return dataset, state
