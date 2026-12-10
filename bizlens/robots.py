"""robots.txt matching following RFC 9309.

The standard library parser in Python 3.13 ignores `*` and `$` in paths, which
would let the collector fetch pages that sites have disallowed.
"""

from urllib.parse import unquote

MAX_DELAY_SECONDS = 30.0


def _matches(pattern: str, path: str) -> bool:
    """Linear-time wildcard prefix match (no regex backtracking)."""
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    first, *rest = pattern.split("*")
    if not path.startswith(first):
        return False
    position = len(first)
    if not rest:
        return not anchored or position == len(path)
    for index, part in enumerate(rest):
        if anchored and index == len(rest) - 1:
            return path.endswith(part) and len(path) - len(part) >= position
        found = path.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    return True


class RobotsRules:
    def __init__(
        self,
        rules: list[tuple[bool, str]] | None = None,
        crawl_delay: float | None = None,
        sitemaps: list[str] | None = None,
    ):
        self.sitemaps = sitemaps or []
        self.rules = rules or []
        self.crawl_delay = crawl_delay

    @classmethod
    def disallow_all(cls) -> "RobotsRules":
        return cls([(False, "/")])

    @classmethod
    def parse(cls, text: str, agent: str) -> "RobotsRules":
        groups: list[tuple[list[str], list[tuple[str, str]]]] = []
        agents: list[str] = []
        lines: list[tuple[str, str]] = []
        for raw in text.lstrip("﻿").splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (part.strip() for part in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if lines:
                    groups.append((agents, lines))
                    agents, lines = [], []
                agents.append(value.lower())
            elif key in ("allow", "disallow", "crawl-delay") and agents:
                lines.append((key, value))
        if agents:
            groups.append((agents, lines))

        agent = agent.lower()
        chosen = [body for names, body in groups if agent in names]
        if not chosen:
            chosen = [body for names, body in groups if "*" in names]

        rules: list[tuple[bool, str]] = []
        delay = None
        for key, value in (line for body in chosen for line in body):
            if key == "crawl-delay":
                try:
                    seconds = float(value)
                except ValueError:
                    continue
                if seconds >= 0:
                    delay = min(seconds, MAX_DELAY_SECONDS)
            elif value:
                rules.append((key == "allow", unquote(value)))
        sitemaps = [
            line.split(":", 1)[1].strip() for line in text.splitlines()
            if line.lower().startswith("sitemap:")]
        return cls(rules, delay, sitemaps)

    def allowed(self, path_and_query: str) -> bool:
        path = unquote(path_and_query) or "/"
        # Longest matching rule wins; Allow wins a tie.
        best = (-1, True)
        for allow, pattern in self.rules:
            if _matches(pattern, path):
                best = max(best, (len(pattern), allow))
        return best[1]
