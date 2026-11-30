"""The interface every AI provider implements.

To change providers, add a module with a class that satisfies
`AnalysisProvider` and construct it in `bizlens/analyze.py`. Nothing else
depends on a particular vendor.
"""

from dataclasses import dataclass, field
from typing import Protocol


class ProviderError(Exception):
    """The provider could not return a usable answer. The message is user-facing."""

    def __init__(self, message: str, *, raw_text: str | None = None,
                 usage: dict | None = None):
        super().__init__(message)
        self.raw_text = raw_text      # kept for the audit history
        self.usage = usage


class ProviderConfigError(ProviderError):
    """Missing key, disallowed model or rejected credentials."""


class QuotaExceededError(ProviderError):
    """A rate or quota limit was reached. Callers must stop, not retry."""


@dataclass
class ProviderResult:
    data: dict
    raw_text: str
    usage: dict = field(default_factory=dict)


class AnalysisProvider(Protocol):
    name: str
    model: str

    def generate_json(self, system: str, prompt: str, schema: dict) -> ProviderResult:
        """Make exactly one request."""
        ...
