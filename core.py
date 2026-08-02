"""Core parsing and GitHub Actions log retrieval helpers.

The module intentionally uses only the Python standard library.  It can parse
individual log text (useful for tests and local files) and can download the
logs archive for a public GitHub Actions run when the GitHub API permits it.
"""

from __future__ import annotations

import io
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import asdict, dataclass
from typing import Iterable, Mapping, Sequence


class GitHubLogError(RuntimeError):
    """Raised when a run URL cannot be parsed or its logs cannot be fetched."""


@dataclass(frozen=True)
class FailureSummary:  # pylint: disable=too-many-instance-attributes
    """Structured result extracted from one or more Actions log files."""

    run_url: str
    repository: str
    run_id: int
    failing_step: str | None
    error_message: str | None
    stack_trace: list[str]
    failure_type: str
    suggested_fix_category: str
    source_log: str | None

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable dictionary."""

        return asdict(self)


_RUN_URL = re.compile(
    r"^https?://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/actions/"
    r"runs/(?P<run_id>[0-9]+)(?:/.*)?/?$",
    re.IGNORECASE,
)
_STEP_MARKERS = (
    re.compile(r"^##\[group\]Run\s+(?P<step>.+?)\s*$"),
    re.compile(r"^##\[section\](?P<step>.+?)\s*$"),
    re.compile(r"^##\[group\](?P<step>.+?)\s*$"),
)
_ERROR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "test",
        re.compile(
            r"(?:FAILED\s+|(?:Error|ERROR):\s+|AssertionError:|Test Suites?:|npm test)",
            re.IGNORECASE,
        ),
    ),
    (
        "build",
        re.compile(
            r"(?:TS\d{3,5}:|error TS\d+|\b(?:compile|compilation|build)\s+"
            r"(?:error|failed)|Module not found)",
            re.IGNORECASE,
        ),
    ),
    (
        "lint",
        re.compile(
            r"(?:eslint|pylint|flake8|ruff|stylelint|lint(?:ing)?\s+"
            r"(?:error|failed)|\d+\s+problems?\s+\(\d+\s+errors?)",
            re.IGNORECASE,
        ),
    ),
)
_TRACE_MARKERS = re.compile(
    r"(?:Traceback \(most recent call last\):|at\s+[^\s]+\s+\(|\s+File "
    r"\"[^\"]+\", line \d+|Caused by:|\bException:)",
    re.IGNORECASE,
)
_NOISE = re.compile(r"^##\[(?:debug|command|endgroup|endsection)\]", re.IGNORECASE)


def parse_run_url(run_url: str) -> tuple[str, str, int]:
    """Extract ``owner``, ``repo`` and numeric run ID from a GitHub URL.

    Args:
        run_url: URL in the form ``github.com/owner/repo/actions/runs/id``.

    Raises:
        GitHubLogError: if the URL is not a supported Actions run URL.
    """

    match = _RUN_URL.match(run_url.strip())
    if not match:
        raise GitHubLogError(
            "Expected a GitHub Actions run URL such as "
            "https://github.com/owner/repo/actions/runs/123"
        )
    return match.group("owner"), match.group("repo"), int(match.group("run_id"))


def fetch_run_logs(
    run_url: str,
    token: str | None = None,
    opener: urllib.request.OpenerDirector | None = None,
) -> dict[str, str]:
    """Download and decode the logs archive for an Actions run.

    A token is optional for public runs but can be supplied through the CLI for
    private repositories or installations where GitHub requires ``actions:read``.
    The token is sent only to ``api.github.com`` and is never included in errors.
    """

    owner, repo, run_id = parse_run_url(run_url)
    endpoint = (
        f"https://api.github.com/repos/{urllib.parse.quote(owner)}/"
        f"{urllib.parse.quote(repo)}/actions/runs/{run_id}/logs"
    )
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "github-actions-log-parser/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(endpoint, headers=headers, method="GET")
    client = opener or urllib.request.build_opener()
    try:
        with client.open(request, timeout=30) as response:
            archive = response.read()
    except urllib.error.HTTPError as error:
        if error.code in {401, 403}:
            raise GitHubLogError(
                "GitHub denied access to the logs; provide GITHUB_TOKEN for this run."
            ) from error
        if error.code == 404:
            raise GitHubLogError("Run not found or its logs are unavailable.") from error
        raise GitHubLogError(f"GitHub returned HTTP {error.code} while fetching logs.") from error
    except urllib.error.URLError as error:
        raise GitHubLogError("Could not reach GitHub to download the logs.") from error

    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
            return {
                name: zipped.read(name).decode("utf-8", errors="replace")
                for name in zipped.namelist()
                if not name.endswith("/")
            }
    except (zipfile.BadZipFile, OSError) as error:
        raise GitHubLogError("GitHub returned an invalid logs archive.") from error


def parse_log_text(log_text: str, source_log: str = "") -> dict[str, object]:
    """Extract a failure record from one Actions log text file.

    The parser recognizes common pytest/Jest failures, TypeScript/compiler
    errors and ESLint/Pylint/flake8-style failures.  Unknown failures are still
    returned as ``generic`` with the most useful nearby error lines.
    """

    lines = [line.rstrip() for line in log_text.splitlines()]
    failure_type, matches = _classify(lines)
    step = _find_failing_step(lines, matches)
    error_message = _select_error_message(lines, matches)
    trace = _select_stack_trace(lines, matches)
    return {
        "failing_step": step,
        "error_message": error_message,
        "stack_trace": trace,
        "failure_type": failure_type,
        "suggested_fix_category": _suggested_fix(failure_type),
        "source_log": source_log or None,
    }


def summarize_logs(run_url: str, logs: Mapping[str, str]) -> FailureSummary:
    """Choose the most informative failure across an Actions log archive."""

    owner, repo, run_id = parse_run_url(run_url)
    candidates = [
        parse_log_text(text, name)
        for name, text in logs.items()
        if text.strip()
    ]
    if not candidates:
        raise GitHubLogError("The Actions run contained no readable log files.")
    selected = max(candidates, key=_candidate_score)
    return FailureSummary(
        run_url=run_url,
        repository=f"{owner}/{repo}",
        run_id=run_id,
        failing_step=selected["failing_step"],
        error_message=selected["error_message"],
        stack_trace=selected["stack_trace"],
        failure_type=str(selected["failure_type"]),
        suggested_fix_category=str(selected["suggested_fix_category"]),
        source_log=selected["source_log"],
    )


def format_json(summary: FailureSummary) -> str:
    """Serialize a summary as stable, human-readable JSON."""

    return json.dumps(summary.to_dict(), indent=2, ensure_ascii=False)


def _classify(lines: Sequence[str]) -> tuple[str, list[int]]:
    scores: dict[str, list[int]] = {kind: [] for kind, _ in _ERROR_PATTERNS}
    for index, line in enumerate(lines):
        if _NOISE.match(line):
            continue
        for kind, pattern in _ERROR_PATTERNS:
            if pattern.search(line):
                scores[kind].append(index)
    kind, indices = max(scores.items(), key=lambda item: len(item[1]))
    return (kind, indices) if indices else ("generic", [])


def _find_failing_step(lines: Sequence[str], matches: Iterable[int]) -> str | None:
    match_set = set(matches)
    step: str | None = None
    best: str | None = None
    for index, line in enumerate(lines):
        for marker in _STEP_MARKERS:
            found = marker.match(line)
            if found:
                step = found.group("step").strip()
                if step.lower().startswith("run "):
                    step = step[4:].strip()
        if index in match_set and step:
            best = step
    return best or step


def _select_error_message(lines: Sequence[str], matches: Sequence[int]) -> str | None:
    for index in matches:
        candidate = lines[index].strip()
        if candidate and not candidate.startswith("##["):
            return candidate[:500]
    for line in reversed(lines):
        if re.search(r"\b(?:error|failed|failure|exception)\b", line, re.IGNORECASE):
            return line.strip()[:500]
    return None


def _select_stack_trace(lines: Sequence[str], matches: Sequence[int]) -> list[str]:
    if not matches:
        return []
    anchor = matches[0]
    start = max(0, anchor - 8)
    end = min(len(lines), anchor + 18)
    nearby = [line for line in lines[start:end] if line.strip() and not _NOISE.match(line)]
    trace = [line.strip() for line in nearby if _TRACE_MARKERS.search(line)]
    if trace:
        return trace[:20]
    return [line.strip() for line in nearby[-8:]][:20]


def _suggested_fix(failure_type: str) -> str:
    return {
        "test": "inspect failing assertions, fixtures, and regression coverage",
        "build": "inspect compiler diagnostics, imports, and type/configuration errors",
        "lint": "apply formatter/linter rules and fix reported source locations",
        "generic": "inspect the failing step and reproduce the reported error locally",
    }.get(failure_type, "inspect the failing step and reproduce the reported error locally")


def _candidate_score(candidate: Mapping[str, object]) -> int:
    score = 0
    if candidate.get("error_message"):
        score += 3
    if candidate.get("failing_step"):
        score += 2
    score += min(10, len(candidate.get("stack_trace", [])))
    if candidate.get("failure_type") != "generic":
        score += 5
    return score
