"""Secret lookup helpers using environment variables and optional OS keyring."""

from __future__ import annotations

import os

_KEYRING_SERVICE = "qone-plugin"
_API_KEY_ENV = "QONE_MCP_API_KEY"


def get_qone_mcp_api_key() -> str | None:
    """Return the Q-One Desktop MCP Bearer token from env or OS keyring, if configured."""
    env_val = os.environ.get(_API_KEY_ENV, "").strip()
    if env_val:
        return env_val

    try:
        import keyring  # type: ignore[import-not-found]

        stored = keyring.get_password(_KEYRING_SERVICE, _API_KEY_ENV)
        if isinstance(stored, str) and stored.strip():
            return stored.strip()
    except Exception:
        return None

    return None


def redact_secret(value: str | None) -> str:
    """Return a safe status string without ever exposing the secret value."""
    return "[set]" if value and value.strip() else "[unset]"
