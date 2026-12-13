"""Compare baseline and candidate LLM structured outputs against a strict contract.

Python 3.12, standard library only. SPDX-License-Identifier: MIT
"""
import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

REPORT = 'prompt-diff-report.json'


# ---------------------------------------------------------------- parsing

def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate JSON key')
    return result


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('non-finite JSON number')
    return number


def parse(text):
    return json.loads(text, object_pairs_hook=_unique,
                      parse_constant=_finite, parse_float=_finite)


def load(path):
    return parse(Path(path).read_text(encoding='utf-8-sig'))


def records(path):
    """A .jsonl file holds one value per nonblank line; a JSON array is a list of records."""
    file = Path(path)
    text = file.read_text(encoding='utf-8-sig')
    if file.suffix.lower() == '.jsonl':
        rows = []
        for i, line in enumerate(text.split('\n'), 1):
            if line.strip():
                try:
                    rows.append(parse(line))
                except ValueError as exc:
                    raise ValueError(f'{file.name}:{i}: {exc}') from exc
    else:
        value = parse(text)
        rows = value if isinstance(value, list) else [value]
    if not rows:
        raise ValueError(f'{file.name}: no records')
    return rows


# ---------------------------------------------------------------- contract

def equal(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    return isinstance(a, bool) == isinstance(b, bool) and a == b


def _number(v):
    return type(v) is int or (type(v) is float and math.isfinite(v))


TYPES = {
    'number': _number,
    'integer': lambda v: _number(v) and int(v) == v,
    'string': lambda v: isinstance(v, str),
    'object': lambda v: isinstance(v, dict),
    'array': lambda v: isinstance(v, list),
    'boolean': lambda v: isinstance(v, bool),
    'null': lambda v: v is None,
}
LIMITS = {
    'string': ('minLength', 'maxLength'),
    'array': ('minItems', 'maxItems'),
    'integer': ('minimum', 'maximum'),
    'number': ('minimum', 'maximum'),
}


def check(s):
    """Raise ValueError unless s uses only the supported strict subset."""
    if not isinstance(s, dict) or s.get('type') not in TYPES:
        raise ValueError('each schema needs one supported type')
    kind = s['type']
    allowed = {'type', 'title', 'description', 'enum'} | set(LIMITS.get(kind, ()))
    if 'enum' in s:
        values = s['enum']
        if (not isinstance(values, list) or not values
                or any(any(equal(v, w) for w in values[:i]) for i, v in enumerate(values))):
            raise ValueError('expected nonempty unique enum')
    if kind == 'object':
        allowed |= {'properties', 'required', 'additionalProperties'}
        props, req = s.get('properties', {}), s.get('required', [])
        if not isinstance(props, dict) or not isinstance(s.get('additionalProperties', False), bool):
            raise ValueError('invalid object schema')
        if (not isinstance(req, list) or len(set(map(str, req))) != len(req)
                or not all(isinstance(k, str) and k in props for k in req)):
            raise ValueError('required must list unique declared keys')
        for child in props.values():
            check(child)
    if kind == 'array':
        allowed.add('items')
        check(s.get('items'))
    if kind == 'string':
        allowed.add('pattern')
        if not isinstance(s.get('pattern', ''), str):
            raise ValueError('pattern must be a string')
        try:
            re.compile(s.get('pattern', ''))
        except (re.error, OverflowError) as exc:
            raise ValueError('invalid pattern') from exc
    if kind in LIMITS:
        low, high = LIMITS[kind]
        for key in (low, high):
            if key in s and (not _number(s[key]) or isinstance(s[key], bool) or (
                    kind in ('array', 'string') and (type(s[key]) is not int or s[key] < 0))):
                raise ValueError(f'invalid {key}')
        if low in s and high in s and s[low] > s[high]:
            raise ValueError('inverted bounds')
    if extra := s.keys() - allowed:
        raise ValueError(f'unsupported keywords: {sorted(extra)}')


def pointer(path, key):
    return path + '/' + str(key).replace('~', '~0').replace('/', '~1')


def errors(v, s, path='$'):
    kind = s['type']
    if not TYPES[kind](v):
        yield f'{path}: expected {kind}'
        return
    if 'enum' in s and not any(equal(v, x) for x in s['enum']):
        yield f'{path}: outside enum'
    if kind in LIMITS:
        low, high = LIMITS[kind]
        size = len(v) if kind in ('string', 'array') else v
        if low in s and size < s[low]:
            yield f'{path}: below {low}'
        if high in s and size > s[high]:
            yield f'{path}: above {high}'
    if 'pattern' in s and not re.search(s['pattern'], v):
        yield f'{path}: pattern mismatch'
    if kind == 'array':
        for i, item in enumerate(v):
            yield from errors(item, s['items'], pointer(path, i))
    if kind == 'object':
        props = s.get('properties', {})
        for k in s.get('required', []):
            if k not in v:
                yield f'{pointer(path, k)}: required'
        for k in sorted(v):
            if k in props:
                yield from errors(v[k], props[k], pointer(path, k))
            elif not s.get('additionalProperties', False):
                yield f'{pointer(path, k)}: unexpected key'


def validate(value, schema):
    check(schema)
    return list(errors(value, schema))


# ---------------------------------------------------------------- diff

def json_type(v):
    """JSON kind; int and float are both 'number' so 3 vs 3.5 is not drift."""
    if v is None:
        return 'null'
    if isinstance(v, bool):
        return 'boolean'
    if isinstance(v, (int, float)):
        return 'number'
    if isinstance(v, str):
        return 'string'
    if isinstance(v, list):
        return 'array'
    return 'object'


def diff(base, cand, schema, path='$'):
    """Yield (kind, path, baseline, candidate) for field-level drift.

    kinds: missing_key, type_drift, enum_flip (regressions) and added_key (informational).
    """
    bt, ct = json_type(base), json_type(cand)
    if bt != ct:
        yield ('type_drift', path, bt, ct)
        return
    schema = schema if isinstance(schema, dict) else {}
    if 'enum' in schema and not equal(base, cand):
        yield ('enum_flip', path, base, cand)
        return
    if bt == 'object':
        props = schema.get('properties', {}) if schema.get('type') == 'object' else {}
        for k in sorted(base):
            sub = pointer(path, k)
            if k not in cand:
                yield ('missing_key', sub, base[k], None)
            else:
                yield from diff(base[k], cand[k], props.get(k), sub)
        for k in sorted(cand.keys() - base.keys()):
            yield ('added_key', pointer(path, k), None, cand[k])
    elif bt == 'array':
        items = schema.get('items') if schema.get('type') == 'array' else None
        for i, (x, y) in enumerate(zip(base, cand)):
            yield from diff(x, y, items, pointer(path, i))


REGRESSION_KINDS = ('schema_break', 'missing_key', 'type_drift', 'enum_flip', 'record_count')


def compare(schema, baseline, candidate):
    check(schema)
    base_errors = [list(errors(v, schema)) for v in baseline]
    cand_errors = [list(errors(v, schema)) for v in candidate]
    regressions, notes = [], []
    if len(baseline) != len(candidate):
        regressions.append(dict(kind='record_count', record=None, path='$',
                                baseline=len(baseline), candidate=len(candidate)))
    for i, (b, c) in enumerate(zip(baseline, candidate), 1):
        if cand_errors[i - 1] and not base_errors[i - 1]:
            regressions.append(dict(kind='schema_break', record=i, path='$', baseline='valid',
                                    candidate=cand_errors[i - 1]))
        for kind, path, old, new in diff(b, c, schema):
            item = dict(kind=kind, record=i, path=path, baseline=old, candidate=new)
            (notes if kind == 'added_key' else regressions).append(item)
    schema_errors = [dict(record=i, error=e) for i, errs in enumerate(cand_errors, 1) for e in errs]
    baseline_schema_errors = [dict(record=i, error=e)
                              for i, errs in enumerate(base_errors, 1) for e in errs]
    counts = {k: sum(r['kind'] == k for r in regressions) for k in REGRESSION_KINDS}
    status = 'fail' if regressions or schema_errors else 'pass'
    return dict(status=status, records=dict(baseline=len(baseline), candidate=len(candidate)),
                schema_errors=schema_errors, baseline_schema_errors=baseline_schema_errors,
                regressions=regressions, regression_counts=counts, notes=notes)


# ---------------------------------------------------------------- output

def cell(value, limit=80):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if len(text) > limit:
        text = text[:limit - 1] + '…'
    text = text.replace('\\', '\\\\').replace('|', '\\|').replace('`', "'")
    text = text.replace('<', '&lt;').replace('>', '&gt;')
    return ' '.join(text.split())


LABELS = dict(schema_break='Schema break', missing_key='Missing key', type_drift='Type drift',
              enum_flip='Enum flip', record_count='Record count')


def summary(report, limit=50):
    r = report
    lines = [f"### Prompt Diff — {r['status'].upper()}", '',
             '| Check | Count |', '|:---|---:|',
             f"| Records (baseline → candidate) | {r['records']['baseline']} → {r['records']['candidate']} |",
             f"| Candidate schema errors | {len(r['schema_errors'])} |",
             f"| Baseline schema errors | {len(r['baseline_schema_errors'])} |"]
    lines += [f'| {LABELS[k]} | {n} |' for k, n in r['regression_counts'].items()]
    lines.append(f"| Added keys (info) | {len(r['notes'])} |")
    if r['regressions']:
        lines += ['', f"**Regressions ({len(r['regressions'])})**", '',
                  '| # | Kind | Path | Baseline | Candidate |', '|---:|:---|:---|:---|:---|']
        for item in r['regressions'][:limit]:
            rec = '' if item['record'] is None else item['record']
            new = '(missing)' if item['kind'] == 'missing_key' else cell(item['candidate'])
            lines.append(f"| {rec} | {LABELS[item['kind']]} | `{cell(item['path'])}` "
                         f"| {cell(item['baseline'])} | {new} |")
        if len(r['regressions']) > limit:
            lines.append(f"\n…and {len(r['regressions']) - limit} more in the JSON report.")
    if r['schema_errors']:
        lines += ['', f"**Candidate schema errors ({len(r['schema_errors'])})**", '']
        lines += [f"- record {e['record']}: `{cell(e['error'])}`" for e in r['schema_errors'][:limit]]
    lines += ['', '<sub>[prompt-diff-action](https://github.com/rxlee123/prompt-diff-action) · '
              '[RannyX tools](https://rxlee123.github.io/)</sub>', '']
    return '\n'.join(lines)


def _append(env, text):
    target = os.environ.get(env)
    if target:
        with open(target, 'a', encoding='utf-8') as fh:
            fh.write(text)


def truthy(value):
    v = str(value).strip().lower()
    if v in ('true', '1', 'yes', 'on'):
        return True
    if v in ('false', '0', 'no', 'off'):
        return False
    raise argparse.ArgumentTypeError(f'expected true or false, got {value!r}')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('schema')
    p.add_argument('baseline')
    p.add_argument('candidate')
    p.add_argument('--fail-on-regression', type=truthy, default=True)
    p.add_argument('--report', default=REPORT)
    args = p.parse_args(argv)
    try:
        schema = load(args.schema)
        report = compare(schema, records(args.baseline), records(args.candidate))
    except (OSError, ValueError, RecursionError) as exc:
        print(f'::error title=prompt-diff::{exc}', file=sys.stderr)
        _append('GITHUB_OUTPUT', 'status=fail\n')
        return 2
    Path(args.report).write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n',
                                 encoding='utf-8')
    text = summary(report)
    print(text)
    _append('GITHUB_STEP_SUMMARY', text)
    _append('GITHUB_OUTPUT', f"status={report['status']}\n"
            f"schema-errors={len(report['schema_errors'])}\n"
            f"regressions-count={len(report['regressions'])}\n"
            f"report-path={args.report}\n")
    if report['status'] == 'fail':
        print(f"::warning title=prompt-diff::{len(report['regressions'])} regressions, "
              f"{len(report['schema_errors'])} candidate schema errors", file=sys.stderr)
        return 1 if args.fail_on_regression else 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
