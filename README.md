# GitHub Actions log parser CLI

Small, dependency-free Python CLI that turns a GitHub Actions run URL into a
structured JSON failure summary. It identifies the failing step, a useful error
line, nearby stack-trace lines, a failure family, and a suggested fix category.

## Requirements

- Python 3.10 or newer
- Network access to `api.github.com`
- A `GITHUB_TOKEN` with `actions:read` when the run is private or GitHub denies
  anonymous log downloads. Public runs may work without a token.

## Usage

From this directory:

```bash
python -m github_actions_parser https://github.com/owner/repo/actions/runs/123456789
```

Write the same JSON to a file:

```bash
python -m github_actions_parser \
  https://github.com/owner/repo/actions/runs/123456789 \
  --output summary.json
```

Example output:

```json
{
  "run_url": "https://github.com/acme/demo/actions/runs/12345",
  "repository": "acme/demo",
  "run_id": 12345,
  "failing_step": "npm run build",
  "error_message": "error TS2322: Type 'string' is not assignable to type 'number'.",
  "stack_trace": [],
  "failure_type": "build",
  "suggested_fix_category": "inspect compiler diagnostics, imports, and type/configuration errors",
  "source_log": "2_Build/build.txt"
}
```

The parser supports common pytest/Jest test failures, TypeScript/compiler
errors, and ESLint/Pylint/flake8-style lint failures. Unknown failures are
returned as `generic` rather than causing the CLI to crash.

## Tests and lint

```bash
python -m unittest discover -s tests -v
python -m pylint github_actions_parser
```

The tests mock the GitHub logs response with an in-memory ZIP archive, so they
are deterministic and do not require a token or network access.
