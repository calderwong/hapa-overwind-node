from __future__ import annotations

import os
from pathlib import Path

DEFAULT_AVATAR_DASHBOARD_INDEX = Path(
    os.environ.get(
        "HAPA_AVATAR_DASHBOARD_INDEX",
        "/Users/calderwong/Desktop/hapa-avatar-dashboard/data/avatar-index.json",
    )
)

DEFAULT_AVATAR_BUILDER_ROOT = Path(
    os.environ.get(
        "HAPA_AVATAR_BUILDER_ROOT",
        "/Users/calderwong/Documents/Codex/2026-06-10/files-mentioned-by-the-user-screenshot/outputs/hapa-avatar-builder",
    )
)

DEFAULT_AVATAR_BUILDER_STORE = Path(
    os.environ.get(
        "HAPA_AVATAR_BUILDER_STORE",
        str(DEFAULT_AVATAR_BUILDER_ROOT / "data/avatar-store.json"),
    )
)

DEFAULT_AVATAR_BUILDER_SCENE_STORE = Path(
    os.environ.get(
        "HAPA_AVATAR_BUILDER_SCENE_STORE",
        str(DEFAULT_AVATAR_BUILDER_ROOT / "data/scene-store.json"),
    )
)

DEFAULT_AVATAR_BUILDER_MEDIA_ROOT = Path(
    os.environ.get(
        "HAPA_AVATAR_BUILDER_MEDIA_ROOT",
        str(DEFAULT_AVATAR_BUILDER_ROOT / "data/media"),
    )
)

DEFAULT_AVATAR_AGENT_CONTRACT = Path(
    os.environ.get(
        "HAPA_AVATAR_AGENT_CONTRACT",
        "/Users/calderwong/Documents/Codex/2026-05-25/can-you-grab-my-1-amazon/hapa_second_brain/hapa_avatar_agents/avatar-agent-contract.json",
    )
)

DEFAULT_SECOND_BRAIN_DB = Path(
    os.environ.get(
        "HAPA_SECOND_BRAIN_DB",
        "/Users/calderwong/Documents/Codex/2026-05-25/can-you-grab-my-1-amazon/hapa_second_brain/hapa_second_brain.db",
    )
)

DEFAULT_PRODUCTIVITY_METRICS_CSV = Path(
    os.environ.get(
        "HAPA_PRODUCTIVITY_METRICS_CSV",
        "/Users/calderwong/Documents/Codex/2026-06-29/can/work/hapa-productivity-metrics-dashboard/public/data/consolidated_metrics.csv",
    )
)

DEFAULT_PRODUCTIVITY_DASHBOARD_ROOT = Path(
    os.environ.get(
        "HAPA_PRODUCTIVITY_DASHBOARD_ROOT",
        "/Users/calderwong/Documents/Codex/2026-06-29/can/work/hapa-productivity-metrics-dashboard",
    )
)

DEFAULT_AI_SPEND_DB = Path(
    os.environ.get(
        "HAPA_AI_SPEND_DB",
        "/Users/calderwong/Documents/Codex/2026-05-27/can-you-go-through-my-gmail/data/ai-spend.sqlite",
    )
)

DEFAULT_HAPA_SKILL_ROOTS = tuple(
    Path(value).expanduser()
    for value in os.environ.get(
        "HAPA_SKILL_ROOTS",
        "/Users/calderwong/.agents/skills:/Users/calderwong/.codex/skills",
    ).split(":")
    if value.strip()
)

DEFAULT_PRODUCTIVITY_METRIC_ROOT_CONFIG = Path(
    os.environ.get(
        "HAPA_PRODUCTIVITY_METRIC_ROOT_CONFIG",
        str(Path(__file__).resolve().parents[1] / "config/productivity-metric-roots.json"),
    )
)

POSTGRES_PSQL = Path(os.environ.get("HAPA_OVERWIND_PSQL", "/opt/homebrew/opt/postgresql@16/bin/psql"))
POSTGRES_HOST = os.environ.get("HAPA_OVERWIND_POSTGRES_HOST", "127.0.0.1")
POSTGRES_PORT = int(os.environ.get("HAPA_OVERWIND_POSTGRES_PORT", "5432"))
POSTGRES_USER = os.environ.get("HAPA_OVERWIND_POSTGRES_USER", os.environ.get("USER", "calderwong"))
POSTGRES_DB = os.environ.get("HAPA_OVERWIND_POSTGRES_DB", "hapa_overwind")

DATA_DIR = Path(os.environ.get("HAPA_OVERWIND_DATA_DIR", str(Path.home() / ".hapa-overwind")))
PROJECTION_PATH = DATA_DIR / "projection.json"
PRELOAD_PATH = DATA_DIR / "preload-jobs.json"
TOKEN_FILE = Path(os.environ.get("HAPA_OVERWIND_TOKEN_FILE", str(DATA_DIR / ".node_token")))
CARD_IDENTITY_REGISTRY = Path(os.environ.get("HAPA_OVERWIND_CARD_IDENTITY_REGISTRY", str(DATA_DIR / "card-identities.json")))
MAX_REQUEST_BYTES = max(1024, int(os.environ.get("HAPA_OVERWIND_MAX_REQUEST_BYTES", str(2 * 1024 * 1024))))
RATE_LIMIT_PER_MINUTE = max(10, int(os.environ.get("HAPA_OVERWIND_RATE_LIMIT_PER_MINUTE", "600")))


def _load_token() -> str:
    configured = os.environ.get("HAPA_OVERWIND_TOKEN", "").strip()
    if configured:
        return configured
    try:
        return TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


TOKEN = _load_token()
HOST = os.environ.get("HAPA_OVERWIND_HOST", "127.0.0.1")
ALLOW_REMOTE = os.environ.get("HAPA_OVERWIND_ALLOW_REMOTE", "").strip().lower() in {"1","true","yes","on"}
PORT = int(os.environ.get("HAPA_OVERWIND_PORT", "8788"))
ALLOWED_ORIGINS = tuple(
    value.strip()
    for value in os.environ.get(
        "HAPA_OVERWIND_ALLOWED_ORIGINS",
        "http://127.0.0.1:8897,http://localhost:8897",
    ).split(",")
    if value.strip()
)
