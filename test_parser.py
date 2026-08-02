"""Unit tests for parser behavior and mocked API responses."""

from __future__ import annotations

import io
import json
import unittest
import urllib.request
import zipfile

from github_actions_parser.cli import main
from github_actions_parser.core import (
    GitHubLogError,
    fetch_run_logs,
    parse_log_text,
    parse_run_url,
    summarize_logs,
)


class FakeResponse:
    """Small context-manager-compatible response used by API tests."""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.payload


class FakeOpener:
    """Capture the request and return a deterministic ZIP archive."""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.request: urllib.request.Request | None = None

    def open(self, request: urllib.request.Request, timeout: int = 0) -> FakeResponse:
        self.request = request
        return FakeResponse(self.payload)


def make_archive() -> bytes:
    """Build a ZIP response matching GitHub's logs endpoint."""

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "1_Test/test.txt",
            "##[group]Run pytest\nFAILED tests/test_api.py::test_login\nAssertionError: expected 200\n",
        )
    return buffer.getvalue()


class ParserTests(unittest.TestCase):
    """Cover URL parsing, three failure families, archive retrieval, and CLI."""

    def test_parse_run_url(self) -> None:
        self.assertEqual(
            parse_run_url("https://github.com/acme/demo/actions/runs/12345"),
            ("acme", "demo", 12345),
        )

    def test_parse_run_url_rejects_other_urls(self) -> None:
        with self.assertRaises(GitHubLogError):
            parse_run_url("https://github.com/acme/demo/issues/123")

    def test_classifies_test_failure(self) -> None:
        result = parse_log_text(
            "##[group]Run pytest\nFAILED tests/test_api.py::test_login\n"
            "Traceback (most recent call last):\n  File \"app.py\", line 4\n",
            "test.log",
        )
        self.assertEqual(result["failure_type"], "test")
        self.assertEqual(result["failing_step"], "pytest")
        self.assertIn("FAILED", str(result["error_message"]))
        self.assertTrue(result["stack_trace"])

    def test_classifies_typescript_build_failure(self) -> None:
        result = parse_log_text(
            "##[group]Run npm run build\nerror TS2322: Type 'string' is not assignable\n",
            "build.log",
        )
        self.assertEqual(result["failure_type"], "build")
        self.assertEqual(result["failing_step"], "npm run build")

    def test_classifies_lint_failure(self) -> None:
        result = parse_log_text(
            "##[group]Run npm run lint\nESLint found 2 problems (2 errors, 0 warnings)\n",
            "lint.log",
        )
        self.assertEqual(result["failure_type"], "lint")
        self.assertEqual(result["suggested_fix_category"], "apply formatter/linter rules and fix reported source locations")

    def test_fetches_mocked_github_archive_and_summarizes(self) -> None:
        opener = FakeOpener(make_archive())
        logs = fetch_run_logs(
            "https://github.com/acme/demo/actions/runs/12345",
            token="secret-is-not-printed",
            opener=opener,  # type: ignore[arg-type]
        )
        summary = summarize_logs("https://github.com/acme/demo/actions/runs/12345", logs)
        self.assertEqual(summary.repository, "acme/demo")
        self.assertEqual(summary.failure_type, "test")
        self.assertEqual(summary.run_id, 12345)
        self.assertIsNotNone(opener.request)
        assert opener.request is not None
        self.assertEqual(opener.request.get_header("Authorization"), "Bearer secret-is-not-printed")

    def test_cli_reports_access_error_without_network(self) -> None:
        # Invalid URL fails before any network access and produces a stable exit code.
        self.assertEqual(main(["https://example.com/not-a-run"]), 2)


if __name__ == "__main__":
    unittest.main()
