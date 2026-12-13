import json
from pathlib import Path

import pytest

from src.prompt_diff_action import (check, compare, diff, equal, json_type, main, pointer,
                                    records, summary, truthy, validate)

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
SCHEMA = json.loads((EXAMPLES / 'schema.json').read_text())
EX = [str(EXAMPLES / n) for n in ('schema.json', 'baseline.jsonl', 'candidate.jsonl')]
OBJ = {'type': 'object', 'properties': {
    'label': {'type': 'string', 'enum': ['a', 'b']},
    'score': {'type': 'number'},
    'items': {'type': 'array', 'items': {'type': 'integer'}}},
    'required': ['label']}


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in ['GITHUB_OUTPUT', 'GITHUB_STEP_SUMMARY']:
        monkeypatch.setenv(key, str(tmp_path / key))


def outputs():
    lines = Path('GITHUB_OUTPUT').read_text().splitlines()
    return dict(line.split('=', 1) for line in lines)


def write(name, text):
    Path(name).write_text(text, encoding='utf-8')
    return name


# ---------------------------------------------------------------- loading

def test_jsonl_records():
    assert records(write('a.jsonl', '{"x":1}\n\n{"x":2}\n')) == [{'x': 1}, {'x': 2}]


def test_json_array_is_record_list():
    assert records(write('a.json', '[{"x":1},{"x":2}]')) == [{'x': 1}, {'x': 2}]


def test_json_object_is_single_record():
    assert records(write('a.json', '{"x":1}')) == [{'x': 1}]


def test_bom_accepted():
    assert records(write('a.json', '\ufeff{"x":1}')) == [{'x': 1}]


@pytest.mark.parametrize('text', ['{"x":1,"x":2}', '{"x":NaN}', '{"x":Infinity}', '{bad'])
def test_bad_json_rejected(text):
    with pytest.raises(ValueError):
        records(write('a.json', text))


def test_jsonl_error_has_line_number():
    with pytest.raises(ValueError, match='a.jsonl:2'):
        records(write('a.jsonl', '{"x":1}\n{oops\n'))


@pytest.mark.parametrize('name,text', [('a.jsonl', '\n \n'), ('a.json', '[]')])
def test_empty_rejected(name, text):
    with pytest.raises(ValueError, match='no records'):
        records(write(name, text))


# ---------------------------------------------------------------- contract

def test_example_schema_is_valid():
    check(SCHEMA)


@pytest.mark.parametrize('schema', [
    {}, {'type': 'date'}, {'type': 'string', 'format': 'email'},
    {'type': 'object', '$ref': '#'}, {'type': 'string', 'enum': []},
    {'type': 'string', 'enum': ['a', 'a']}, {'type': 'object', 'required': ['x']},
    {'type': 'object', 'additionalProperties': {}}, {'type': 'array'},
    {'type': 'string', 'pattern': '('}, {'type': 'string', 'minLength': -1},
    {'type': 'string', 'minLength': 1.5}, {'type': 'integer', 'minimum': 5, 'maximum': 1},
    {'type': 'number', 'minimum': True}, {'type': 'object', 'properties': {'x': {}}},
])
def test_invalid_contracts_rejected(schema):
    with pytest.raises(ValueError):
        check(schema)


@pytest.mark.parametrize('value,schema,expected', [
    (1, {'type': 'integer'}, []),
    (1.0, {'type': 'integer'}, []),
    (1.5, {'type': 'integer'}, ['$: expected integer']),
    (True, {'type': 'integer'}, ['$: expected integer']),
    (True, {'type': 'boolean'}, []),
    (None, {'type': 'null'}, []),
    ('x', {'type': 'string', 'minLength': 2}, ['$: below minLength']),
    ('xyz', {'type': 'string', 'maxLength': 2}, ['$: above maxLength']),
    ('b', {'type': 'string', 'pattern': '^a'}, ['$: pattern mismatch']),
    (0, {'type': 'integer', 'minimum': 1}, ['$: below minimum']),
    (1, {'type': 'number', 'enum': [True, 2]}, ['$: outside enum']),
    ([1, 'x'], {'type': 'array', 'items': {'type': 'integer'}}, ['$/1: expected integer']),
    ([1, 2], {'type': 'array', 'items': {'type': 'integer'}, 'maxItems': 1}, ['$: above maxItems']),
])
def test_validate(value, schema, expected):
    assert validate(value, schema) == expected


def test_object_required_and_extra_keys():
    assert validate({'a/b': 1}, OBJ) == ['$/label: required', '$/a~1b: unexpected key']


def test_additional_properties_true_allows_extra():
    schema = {'type': 'object', 'additionalProperties': True}
    assert validate({'x': 1}, schema) == []


def test_pointer_escapes():
    assert pointer('$', 'a~/b') == '$/a~0~1b'


def test_equal_distinguishes_bool_and_number():
    assert not equal(True, 1)
    assert equal({'a': [1, 2]}, {'a': [1, 2]})
    assert not equal([1], [1, 2])


# ---------------------------------------------------------------- diff

@pytest.mark.parametrize('value,kind', [
    (None, 'null'), (True, 'boolean'), (1, 'number'), (1.5, 'number'),
    ('x', 'string'), ([], 'array'), ({}, 'object'),
])
def test_json_type(value, kind):
    assert json_type(value) == kind


def kinds(base, cand, schema=OBJ):
    return [(k, p) for k, p, _, _ in diff(base, cand, schema)]


def test_identical_has_no_diff():
    assert kinds({'label': 'a', 'score': 1}, {'label': 'a', 'score': 1}) == []


def test_value_change_without_enum_is_not_regression():
    assert kinds({'label': 'a', 'score': 1}, {'label': 'a', 'score': 2.5}) == []


def test_enum_flip():
    assert kinds({'label': 'a'}, {'label': 'b'}) == [('enum_flip', '$/label')]


def test_type_drift():
    assert kinds({'label': 'a', 'score': 1}, {'label': 'a', 'score': '1'}) == [
        ('type_drift', '$/score')]


def test_missing_key():
    assert kinds({'label': 'a', 'score': 1}, {'label': 'a'}) == [('missing_key', '$/score')]


def test_added_key_is_informational():
    assert kinds({'label': 'a'}, {'label': 'a', 'new': 1}) == [('added_key', '$/new')]


def test_nested_array_drift():
    assert kinds({'label': 'a', 'items': [1, 2]}, {'label': 'a', 'items': [1, 'x']}) == [
        ('type_drift', '$/items/1')]


def test_root_type_drift_stops_recursion():
    assert kinds({'label': 'a'}, ['label']) == [('type_drift', '$')]


def test_diff_without_schema():
    assert kinds({'a': {'b': 1}}, {'a': {'b': None}}, None) == [('type_drift', '$/a/b')]


# ---------------------------------------------------------------- compare

def test_compare_identical_passes():
    rows = records(EX[1])
    report = compare(SCHEMA, rows, rows)
    assert report['status'] == 'pass'
    assert report['regressions'] == [] and report['schema_errors'] == []


def test_compare_example_candidate():
    report = compare(SCHEMA, records(EX[1]), records(EX[2]))
    assert report['status'] == 'fail'
    assert report['regression_counts'] == dict(schema_break=2, missing_key=1, type_drift=1,
                                               enum_flip=1, record_count=0)
    assert len(report['schema_errors']) == 2
    assert [n['path'] for n in report['notes']] == ['$/reason']


def test_compare_record_count_mismatch():
    report = compare(OBJ, [{'label': 'a'}, {'label': 'b'}], [{'label': 'a'}])
    assert report['regression_counts']['record_count'] == 1
    assert report['status'] == 'fail'


def test_baseline_errors_not_counted_as_breaks():
    bad = {'label': 'z'}
    report = compare(OBJ, [bad], [bad])
    assert report['regression_counts']['schema_break'] == 0
    assert len(report['baseline_schema_errors']) == 1
    assert report['status'] == 'fail'  # candidate still violates the contract


def test_compare_rejects_bad_schema():
    with pytest.raises(ValueError):
        compare({'type': 'object', 'oneOf': []}, [{}], [{}])


# ---------------------------------------------------------------- summary

def test_summary_pass():
    rows = records(EX[1])
    text = summary(compare(SCHEMA, rows, rows))
    assert text.startswith('### Prompt Diff — PASS')
    assert '**Regressions' not in text


def test_summary_fail_lists_regressions():
    text = summary(compare(SCHEMA, records(EX[1]), records(EX[2])))
    assert '### Prompt Diff — FAIL' in text
    assert '| 2 | Enum flip | `$/category` | bug | other |' in text
    assert '| 3 | Missing key | `$/confidence` | 0.77 | (missing) |' in text


def test_summary_escapes_markdown_and_html():
    report = compare({'type': 'object', 'properties': {'k': {'type': 'string', 'enum': ['a|b', '<x>']}}},
                     [{'k': 'a|b'}], [{'k': '<x>'}])
    text = summary(report)
    assert 'a\\|b' in text and '&lt;x&gt;' in text and '<x>' not in text


def test_summary_truncates():
    base = [{'label': 'a'}] * 60
    cand = [{'label': 'b'}] * 60
    text = summary(compare(OBJ, base, cand), limit=5)
    assert '…and 55 more' in text


# ---------------------------------------------------------------- CLI

@pytest.mark.parametrize('value,expected', [('true', True), ('False', False), ('1', True),
                                            ('off', False)])
def test_truthy(value, expected):
    assert truthy(value) is expected


def test_truthy_rejects_garbage():
    import argparse
    with pytest.raises(argparse.ArgumentTypeError):
        truthy('maybe')


def test_main_pass(capsys):
    assert main([EX[0], EX[1], EX[1]]) == 0
    out = outputs()
    assert out == {'status': 'pass', 'schema-errors': '0', 'regressions-count': '0',
                   'report-path': 'prompt-diff-report.json'}
    assert json.loads(Path('prompt-diff-report.json').read_text())['status'] == 'pass'
    assert 'PASS' in Path('GITHUB_STEP_SUMMARY').read_text()


def test_main_blocking_fail():
    assert main([EX[0], EX[1], EX[2]]) == 1
    out = outputs()
    assert out['status'] == 'fail' and out['regressions-count'] == '5'
    assert out['schema-errors'] == '2'


def test_main_advisory():
    assert main(['--fail-on-regression=false', EX[0], EX[1], EX[2]]) == 0
    assert outputs()['status'] == 'fail'


def test_main_custom_report():
    assert main(['--report', 'out.json', EX[0], EX[1], EX[1]]) == 0
    assert Path('out.json').exists() and outputs()['report-path'] == 'out.json'


def test_main_missing_file(capsys):
    assert main([EX[0], 'nope.jsonl', EX[1]]) == 2
    assert outputs()['status'] == 'fail'
    assert '::error' in capsys.readouterr().err


def test_main_invalid_schema():
    write('s.json', '{"type":"object","$schema":"x"}')
    assert main(['s.json', EX[1], EX[1]]) == 2


def test_main_without_github_env(monkeypatch):
    monkeypatch.delenv('GITHUB_OUTPUT')
    monkeypatch.delenv('GITHUB_STEP_SUMMARY')
    assert main([EX[0], EX[1], EX[1]]) == 0
    assert not Path('GITHUB_OUTPUT').exists()


def test_action_yml_contract():
    text = (EXAMPLES.parent / 'action.yml').read_text()
    for key in ['schema-file:', 'baseline-file:', 'candidate-file:', 'fail-on-regression:',
                'status:', 'schema-errors:', 'regressions-count:', 'report-path:',
                'icon: git-compare', 'color: indigo', "python-version: '3.12'"]:
        assert key in text
