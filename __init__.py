"""Parse GitHub Actions logs into structured failure summaries."""

from .core import FailureSummary, parse_log_text, parse_run_url

__all__ = ["FailureSummary", "parse_log_text", "parse_run_url"]
