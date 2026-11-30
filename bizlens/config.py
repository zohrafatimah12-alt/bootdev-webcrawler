"""Settings from the environment or `.env`. Secrets are never printed or stored."""

import os
from dataclasses import dataclass, field
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
KEYS = ("GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_FREE_TIER_CONFIRMED")


def read_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = field(default="", repr=False)
    gemini_model: str = ""
    free_tier_confirmed: bool = False


def load_settings(env_file: Path = ENV_FILE, environ=None) -> Settings:
    """Real environment variables take precedence over `.env`.

    Values are not copied into os.environ, so child processes don't inherit them.
    """
    environ = os.environ if environ is None else environ
    values = read_env_file(env_file)
    values.update({key: environ[key] for key in KEYS if environ.get(key)})
    return Settings(
        gemini_api_key=values.get("GEMINI_API_KEY", "").strip(),
        gemini_model=values.get("GEMINI_MODEL", "").strip(),
        free_tier_confirmed=values.get("GEMINI_FREE_TIER_CONFIRMED", "").strip().lower() == "yes",
    )
