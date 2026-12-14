# Prompt Diff Action

[![CI](https://github.com/rxlee123/prompt-diff-action/actions/workflows/ci.yml/badge.svg)](https://github.com/rxlee123/prompt-diff-action/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/rxlee123/prompt-diff-action)](https://github.com/rxlee123/prompt-diff-action/releases/tag/v1.0.0) [![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Catch structured-output regressions before you merge a prompt or model change. The action checks saved LLM outputs against a strict JSON Schema contract, then compares a candidate run with a baseline field by field. It reports schema breaks, missing keys, enum flips and type drift. It uses Python 3.12 and the standard library only, never calls a model, and needs no API keys or write permissions.

## Try it locally

```sh
python3 src/prompt_diff_action.py examples/schema.json examples/baseline.jsonl examples/candidate.jsonl
```

The example candidate flips one ticket from `bug` to `other`, returns `"high"` for an integer `priority`, drops `confidence` and adds an undeclared `reason` key. The command prints a Markdown report, writes `prompt-diff-report.json` and exits 1. Add `--fail-on-regression=false` for advisory mode.

Before running CI, compare prompt versions and copy a Markdown PR summary with the free offline [LLM Prompt Diff & Regression Checker](https://rxlee123.github.io/tools/prompt-diff-checker.html).

Check your schema before generating candidate outputs with the [Structured Output Schema Checker](https://rxlee123.github.io/tools/structured-output-schema-checker.html) or the Python CLI [`json_schema_compat_lint.py`](https://gist.github.com/rxlee123/b2b9a0dd19c0bb231c006f6e4efb915e).

## GitHub Actions

Save as `.github/workflows/prompt-diff.yml`. Commit the files at these paths, or generate the candidate in an earlier step.

```yaml
name: Prompt diff
on: [pull_request, push]
permissions:
  contents: read
jobs:
  diff:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
      - uses: rxlee123/prompt-diff-action@v1
        id: diff
        with:
          schema-file: contracts/ticket.schema.json
          baseline-file: outputs/baseline.jsonl
          candidate-file: outputs/candidate.jsonl
          fail-on-regression: 'true'
      - uses: actions/upload-artifact@v4
        if: ${{ always() && steps.diff.outputs.report-path != '' }}
        with:
          name: prompt-diff-report
          path: ${{ steps.diff.outputs.report-path }}
```

| Input | Default | Meaning |
|:---|:---|:---|
| `schema-file` | required | Contract every candidate record must satisfy |
| `baseline-file` | required | Known-good outputs |
| `candidate-file` | required | New outputs, in the same order as the baseline |
| `fail-on-regression` | `true` | Fail the step on any regression or candidate schema error |

| Output | Meaning |
|:---|:---|
| `status` | `pass` or `fail`, set even in advisory mode |
| `schema-errors` | Number of candidate contract violations |
| `regressions-count` | Number of regressions versus the baseline |
| `report-path` | `prompt-diff-report.json` in the workspace |

Exit codes: 0 pass or advisory, 1 blocked, 2 invalid input, contract or I/O error. Invalid input always fails.

## What counts as a regression

Records are paired by position. Keep both runs in the same order over the same inputs.

- **Schema break**: a record that was valid in the baseline violates the contract in the candidate.
- **Missing key**: a key present in the baseline record is absent from the candidate.
- **Type drift**: the JSON type changed (for example number to string). Integers and floats are both `number`.
- **Enum flip**: a field whose schema has an `enum` changed value.
- **Record count**: the two runs have different lengths.

New keys are listed as informational notes. Value changes in non-enum fields, such as a new free-text summary or a different confidence score, are not regressions. Candidate contract violations make `status` fail even when the baseline had the same violation; baseline violations are reported separately.

## File format and contract subset

`.jsonl` files hold one JSON value per nonblank line. Other files hold one JSON value; a top-level array is treated as a list of records. Duplicate keys, `NaN` and `Infinity` are errors.

The contract is the same strict subset as [prompt-diff-core](https://github.com/rxlee123/prompt-diff-core). Every node needs one `type`: object, array, string, number, integer, boolean or null. Supported keywords are `enum`, `properties`, `required`, boolean `additionalProperties` (**defaults to false**), `items`, `minItems`, `maxItems`, `pattern`, `minLength`, `maxLength`, `minimum` and `maximum`. `title` and `description` are ignored. Unknown keywords such as `$ref`, `format` or `oneOf` are errors, not silent passes. Use trusted contracts, because Python regexes have no time limit.

## Example job summary

### Prompt Diff — FAIL

| Check | Count |
|:---|---:|
| Records (baseline → candidate) | 3 → 3 |
| Candidate schema errors | 2 |
| Schema break | 2 |
| Missing key | 1 |
| Type drift | 1 |
| Enum flip | 1 |

| # | Kind | Path | Baseline | Candidate |
|---:|:---|:---|:---|:---|
| 2 | Enum flip | `$/category` | bug | other |
| 2 | Type drift | `$/priority` | number | string |
| 3 | Missing key | `$/confidence` | 0.77 | (missing) |

Record values appear in the summary, so avoid committing sensitive outputs.

## Development and license

Install `pytest` in a virtual environment and run `python -m pytest -q`. CI also runs the action against itself with `uses: ./`. The action and examples are [MIT licensed](LICENSE).

## Related

- [prompt-diff-core](https://github.com/rxlee123/prompt-diff-core): the same contract validator as a Python library and CLI.
- [RannyX tools](https://rxlee123.github.io/): other MIT GitHub Actions and engineering guides.
- This action is free. To compare saved outputs by case ID and share an offline HTML scorecard, get the [PromptDiff Pro Kit — $19](https://rxlee3.gumroad.com/l/xeobr).
- The [7-in-1 All-Access Suite — $49](https://rxlee3.gumroad.com/l/memccg) includes PromptDiff and AgentTrace alongside the five kits in the [$39 5-in-1 Pro Suite](https://rxlee3.gumroad.com/l/qklfjg).

## RannyX tools, servers & services

Try the interactive [Prompt Diff Sandbox](https://rxlee123.github.io/tools/prompt-diff-sandbox.html) or browse the [full tool directory](https://rxlee123.github.io/tools/) — free browser tools with no CDN dependencies.

Paired MCP server: [prompt-diff-mcp-server](https://github.com/rxlee123/prompt-diff-mcp-server) · Official MCP Registry ID: `io.github.rxlee123/prompt-diff-mcp-server`.

Related live Official MCP Registry / GHCR Docker servers: [agent-ci-mcp-server](https://github.com/rxlee123/agent-ci-mcp-server) (`io.github.rxlee123/agent-ci-mcp-server`, `ghcr.io/rxlee123/agent-ci-mcp-server`), [mcp-guard-mcp-server](https://github.com/rxlee123/mcp-guard-mcp-server) (`io.github.rxlee123/mcp-guard-mcp-server`, `ghcr.io/rxlee123/mcp-guard-mcp-server`), and [rag-eval-mcp-server](https://github.com/rxlee123/rag-eval-mcp-server) (`io.github.rxlee123/rag-eval-mcp-server`, `ghcr.io/rxlee123/rag-eval-mcp-server`).

[RannyX Engineering Studio fixed-scope services](https://rxlee123.github.io/#services).

<!-- RannyX ecosystem links -->
