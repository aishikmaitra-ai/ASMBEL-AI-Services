from __future__ import annotations

import os

from dotenv import load_dotenv

# Walk from src/config/ up two levels to reach the ai-service project root,
# where the .env file lives alongside pyproject.toml and Dockerfile.
_HERE = os.path.dirname(os.path.abspath(__file__))
_ENV_PATH = os.path.normpath(os.path.join(_HERE, "..", "..", ".env"))
load_dotenv(dotenv_path=_ENV_PATH)


def _require(key: str) -> str:
    value = os.getenv(key)
    if not value:
        raise RuntimeError(
            f"Required environment variable '{key}' is not set. "
            f"Add it to .env or pass it as a container env var."
        )
    return value


def _int_env(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(
            f"Environment variable '{key}' must be an integer, got '{raw}'."
        ) from exc


# ── LLM ─────────────────────────────────────────────────────────────────────
GROQ_API_KEY: str = _require("GROQ_API_KEY")

# ── Database ─────────────────────────────────────────────────────────────────
# Full postgres DSN — e.g. postgresql://asmbel:asmbel@localhost:5432/asmbel
DATABASE_URL: str = _require("DATABASE_URL")

# Tenant Postgres schema to set as search_path for every DB query.
# Defaults to "public" for local dev before real tenants are provisioned.
# TODO: When tenant_id is threaded through the gRPC proto, derive this
#       from the per-request tenant identifier instead of a static env var.
TENANT_SCHEMA: str = os.getenv("TENANT_SCHEMA", "public")

# ── gRPC service ports ────────────────────────────────────────────────────────
# Each service reads its own port env var; defaults match the legacy hardcoded values
# so existing callers need no changes unless they want to relocate a service.
GATEWAY_PORT: int = _int_env("GATEWAY_PORT", 50050)
EXTRACT_PORT: int = _int_env("EXTRACT_PORT", 50051)
SUMMARIZE_PORT: int = _int_env("SUMMARIZE_PORT", 50052)
ANALYZE_PORT: int = _int_env("ANALYZE_PORT", 50053)

# ── Notification service ──────────────────────────────────────────────────────
# gRPC address of the ASMBEL notification-service.
# GatewayService calls this fire-and-forget after every completed analysis.
# Leave as the default until the notification-service gRPC endpoint is live.
NOTIFICATION_SERVICE_ADDR: str = os.getenv("NOTIFICATION_SERVICE_ADDR", "localhost:50054")

# ── gRPC inter-service addresses (used by GatewayService) ────────────────────
# Override these when the services are spread across hosts (e.g. k8s pod IPs).
# In single-host / single-container mode the defaults are correct automatically.
EXTRACT_ADDR: str = os.getenv("EXTRACT_ADDR", f"localhost:{EXTRACT_PORT}")
SUMMARIZE_ADDR: str = os.getenv("SUMMARIZE_ADDR", f"localhost:{SUMMARIZE_PORT}")
ANALYZE_ADDR: str = os.getenv("ANALYZE_ADDR", f"localhost:{ANALYZE_PORT}")
