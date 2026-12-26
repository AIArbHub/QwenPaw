# -*- coding: utf-8 -*-
import os
from pathlib import Path

from dotenv import load_dotenv

# --------------------------------------------------------------------------- #
#  Environment variable fallback helper
#
#  After the qwenpaw → aiarb rebrand every setting is read with an
#  AIARB_-prefixed key first.  If the new key is absent the legacy
#  QWENPAW_-prefixed key is tried, so existing user configurations
#  (.env files, system env vars, docker-compose files, …) keep working.
# --------------------------------------------------------------------------- #


def _env_get(new_key: str, legacy_key: str, default: str = "") -> str:
    """Return the first non-empty value among *new_key*, *legacy_key*."""
    val = os.getenv(new_key)
    if val:
        return val
    return os.getenv(legacy_key, default)


# Load .env file from project root before reading any env vars
_env_path = Path(__file__).resolve().parent.parent.parent / ".env"
if not os.environ.get("AIARB_RUNTIME_ID") and not os.environ.get(
    "QWENPAW_RUNTIME_ID"
) and _env_path.exists():
    load_dotenv(_env_path)


class EnvVarLoader:
    """Load and parse environment variables with type-safe defaults."""

    @staticmethod
    def get_bool(env_var: str, default: bool = False) -> bool:
        """Get a boolean environment variable,
        interpreting common truthy values."""
        val = os.getenv(env_var, str(default)).lower()
        return val in ("true", "1", "yes")

    @staticmethod
    def get_bool_fallback(
        new_key: str, legacy_key: str, default: bool = False
    ) -> bool:
        val = _env_get(new_key, legacy_key, str(default))
        return val.lower() in ("true", "1", "yes")

    @staticmethod
    def get_float(
        env_var: str,
        default: float = 0.0,
        min_value: float | None = None,
        max_value: float | None = None,
        allow_inf: bool = False,
    ) -> float:
        """Get a float environment variable with optional bounds
        and infinity handling."""
        try:
            value = float(os.getenv(env_var, str(default)))
            if min_value is not None and value < min_value:
                return min_value
            if max_value is not None and value > max_value:
                return max_value
            if not allow_inf and (
                value == float("inf") or value == float("-inf")
            ):
                return default
            return value
        except (TypeError, ValueError):
            return default

    @staticmethod
    def get_float_fallback(
        new_key: str,
        legacy_key: str,
        default: float = 0.0,
        min_value: float | None = None,
        max_value: float | None = None,
        allow_inf: bool = False,
    ) -> float:
        try:
            value = float(_env_get(new_key, legacy_key, str(default)))
            if min_value is not None and value < min_value:
                return min_value
            if max_value is not None and value > max_value:
                return max_value
            if not allow_inf and (
                value == float("inf") or value == float("-inf")
            ):
                return default
            return value
        except (TypeError, ValueError):
            return default

    @staticmethod
    def get_int(
        env_var: str,
        default: int = 0,
        min_value: int | None = None,
        max_value: int | None = None,
    ) -> int:
        """Get an integer environment variable with optional bounds."""
        try:
            value = int(os.getenv(env_var, str(default)))
            if min_value is not None and value < min_value:
                return min_value
            if max_value is not None and value > max_value:
                return max_value
            return value
        except (TypeError, ValueError):
            return default

    @staticmethod
    def get_int_fallback(
        new_key: str,
        legacy_key: str,
        default: int = 0,
        min_value: int | None = None,
        max_value: int | None = None,
    ) -> int:
        try:
            value = int(_env_get(new_key, legacy_key, str(default)))
            if min_value is not None and value < min_value:
                return min_value
            if max_value is not None and value > max_value:
                return max_value
            return value
        except (TypeError, ValueError):
            return default

    @staticmethod
    def get_str(env_var: str, default: str = "") -> str:
        """Get a string environment variable with a default fallback."""
        return os.getenv(env_var, default)

    @staticmethod
    def get_str_fallback(
        new_key: str, legacy_key: str, default: str = ""
    ) -> str:
        return _env_get(new_key, legacy_key, default)


CUSTOM_AGENT_STARTUP_CONCURRENCY_ENV = "AIARB_CUSTOM_AGENT_STARTUP_CONCURRENCY"
DEFAULT_CUSTOM_AGENT_STARTUP_CONCURRENCY = 5
CUSTOM_AGENT_STARTUP_CONCURRENCY = EnvVarLoader.get_int_fallback(
    "AIARB_CUSTOM_AGENT_STARTUP_CONCURRENCY",
    "QWENPAW_CUSTOM_AGENT_STARTUP_CONCURRENCY",
    default=DEFAULT_CUSTOM_AGENT_STARTUP_CONCURRENCY,
    min_value=1,
)


def _normalize_resolved_path(path: Path) -> Path:
    """Strip Windows verbatim prefixes so resolved paths stay standard."""
    if os.name != "nt":
        return path
    raw = str(path)
    if raw[:8].casefold() == "\\\\?\\unc\\":
        return Path(f"\\\\{raw[8:]}")
    if raw.startswith("\\\\?\\"):
        rest = raw[4:]
        if (
            len(rest) >= 3
            and rest[0].isalpha()
            and rest[1] == ":"
            and rest[2] in ("\\", "/")
        ):
            return Path(rest)
    return path


# WORKING_DIR priority:
# 1. AIARB_WORKING_DIR (or legacy QWENPAW_WORKING_DIR) env var is set → use it
# 2. ~/.aiarb exists → use it as-is
# 3. ~/.qwenpaw exists (legacy installation) → use it as-is
# 4. ~/.copaw exists (older legacy) → use it as-is
# 5. Default → ~/.aiarb
_explicit_working_dir = EnvVarLoader.get_str_fallback(
    "AIARB_WORKING_DIR", "QWENPAW_WORKING_DIR"
)
if _explicit_working_dir:
    WORKING_DIR = _normalize_resolved_path(
        Path(_explicit_working_dir).expanduser().resolve(),
    )
else:
    _aiarb_dir = Path("~/.aiarb").expanduser()
    _legacy_qwenpaw_dir = Path("~/.qwenpaw").expanduser()
    _legacy_copaw_dir = Path("~/.copaw").expanduser()
    if _aiarb_dir.exists():
        WORKING_DIR = _normalize_resolved_path(_aiarb_dir.resolve())
    elif _legacy_qwenpaw_dir.exists():
        WORKING_DIR = _normalize_resolved_path(_legacy_qwenpaw_dir.resolve())
    elif _legacy_copaw_dir.exists():
        WORKING_DIR = _normalize_resolved_path(_legacy_copaw_dir.resolve())
    else:
        WORKING_DIR = _normalize_resolved_path(
            Path("~/.aiarb").expanduser().resolve(),
        )
# Load user-level .env (e.g. ~/.aiarb/.env) after WORKING_DIR is resolved.
# Repo root .env was loaded at the top of this module; it takes precedence
# over the user-level file because load_dotenv(..., override=False) keeps
# existing values.
_user_env_path = WORKING_DIR / ".env"
if (
    not os.environ.get("AIARB_RUNTIME_ID")
    and not os.environ.get("QWENPAW_RUNTIME_ID")
    and _user_env_path.exists()
):
    load_dotenv(_user_env_path)

SECRET_DIR = (
    Path(
        EnvVarLoader.get_str_fallback(
            "AIARB_SECRET_DIR",
            "QWENPAW_SECRET_DIR",
            f"{WORKING_DIR}.secret",
        ),
    )
    .expanduser()
    .resolve()
)

# Env key for overriding the OS keychain account used for the master key.
KEYRING_ACCOUNT_ENV = "AIARB_KEYRING_ACCOUNT"

PROJECT_NAME = "AIArb"

# Message metadata tags shared across agent middleware and memory managers.
# The string values are kept as-is for backward compatibility with persisted
# data (chat transcripts, memory DB).  Only the Python identifiers changed.
AIARB_MESSAGE_TAG_KEY = "qwenpaw_tag"
AIARB_CLIENT_MESSAGE_ID_KEY = "qwenpaw_client_message_id"
AIARB_USER_CONTENT_KEY = "qwenpaw_original_user_content"
# Legacy aliases (code still importing QWENPAW_* names).
QWENPAW_MESSAGE_TAG_KEY = AIARB_MESSAGE_TAG_KEY
QWENPAW_CLIENT_MESSAGE_ID_KEY = AIARB_CLIENT_MESSAGE_ID_KEY
QWENPAW_USER_CONTENT_KEY = AIARB_USER_CONTENT_KEY
SCROLL_MEMORY_MESSAGE_TAG = "scroll_memory"
AUTO_MEMORY_SEARCH_BLOCK_IDS_KEY = "auto_memory_search_block_ids"
GOAL_COMPLETED_METADATA_KEY = f"qwenpaw_goal_completed"
EXTERNAL_USER_QUERY_MESSAGE_TAG = "external_user_query"
AUTO_CONTINUE_MESSAGE_TAG = "auto_continue"
LOOP_CONTINUATION_MESSAGE_TAG = "loop_continuation"
RUBRIC_EVALUATION_MESSAGE_TAG = "rubric_evaluation"
TASK_NOTIFICATION_MESSAGE_TAG = "task_notification"
# User-role messages the runtime injects to keep a turn going. They are NOT
# new requests: the scroll active-turn anchor (live scan + SQL floor) must
# skip them, or the anchor jumps to the stub and the REAL request becomes
# evictable/searchable again (the #5746 failure mode, loop-session flavor).
# Background-task completion notices are injected the same way: the model
# must act on them, but they are not user transcript.
SYNTHETIC_USER_MESSAGE_TAGS = frozenset(
    {
        AUTO_CONTINUE_MESSAGE_TAG,
        LOOP_CONTINUATION_MESSAGE_TAG,
        RUBRIC_EVALUATION_MESSAGE_TAG,
        TASK_NOTIFICATION_MESSAGE_TAG,
    },
)

# Subdirectory name inside each agent's workspace that holds cloned / imported
# coding projects.
# Full path = <workspace_dir> / CODING_PROJECT_SUBDIR / <name>
CODING_PROJECT_SUBDIR = "coding_projects"


def _resolve_docs_dir() -> Path | None:
    """Find AIArb documentation directory across all install methods."""
    _pkg_docs = Path(__file__).resolve().parent / "docs"
    if _pkg_docs.is_dir() and any(_pkg_docs.glob("*.md")):
        return _pkg_docs
    _src_docs = (
        Path(__file__).resolve().parents[2] / "website" / "public" / "docs"
    )
    if _src_docs.is_dir() and any(_src_docs.glob("*.md")):
        return _src_docs
    return None


DOCS_DIR: Path | None = _resolve_docs_dir()

# Default media directory for channels (cross-platform)
DEFAULT_MEDIA_DIR = WORKING_DIR / "media"

# Default local provider directory
DEFAULT_LOCAL_PROVIDER_DIR = WORKING_DIR / "local_models"

JOBS_FILE = EnvVarLoader.get_str_fallback(
    "AIARB_JOBS_FILE", "QWENPAW_JOBS_FILE", "jobs.json"
)

CHATS_FILE = EnvVarLoader.get_str_fallback(
    "AIARB_CHATS_FILE", "QWENPAW_CHATS_FILE", "chats.json"
)


# Builtin Q&A helper profile.  agent_id keeps "QwenPaw" prefix for existing
# workspaces and agent.json; do not rename.
def _discover_agent_languages() -> frozenset[str]:
    md_root = Path(__file__).resolve().parent / "agents" / "md_files"
    if md_root.is_dir():
        langs = {
            d.name
            for d in md_root.iterdir()
            if d.is_dir()
            and not d.name.startswith(".")
            and any(d.glob("*.md"))
        }
        if langs:
            return frozenset(langs)
    return frozenset({"en", "zh", "ru"})


SUPPORTED_AGENT_LANGUAGES: frozenset[str] = _discover_agent_languages()

BUILTIN_QA_AGENT_ID = "QwenPaw_QA_Agent_0.2"
BUILTIN_QA_AGENT_NAME = "QA Agent"
# Default skills when the builtin QA workspace is first created only.
BUILTIN_QA_AGENT_SKILL_NAMES: tuple[str, ...] = (
    "guidance",
    "QA_source_index",
)

# CoPaw-era builtin QA; may remain in config.json — disabled when the current
# ``BUILTIN_QA_AGENT_ID`` profile is first created (see ``migration``), not
# every startup, so users can re-enable this id if they want.
LEGACY_QA_AGENT_ID = "CoPaw_QA_Agent_0.1beta1"

# Builtin KB Curator agent — auto-created on first install to curate the
# global shared knowledge base through the kb_curator pipeline. It is never
# deleted nor disabled and is kept isolated from ordinary chats.
BUILTIN_KB_CURATOR_AGENT_ID = "AIArb_KB_Curator_0.1"
BUILTIN_KB_CURATOR_AGENT_NAME = "知识库整理器"
# Skills seeded on first creation of the curator workspace only.
BUILTIN_KB_CURATOR_SKILL_NAMES: tuple[str, ...] = (
    "guidance",
    "kb_arbitration",
)

# Builtin arbitration role agents (single agents) seeded on first install.
# These are stable identifiers so the builtin mock-arbitration group chat can
# reference them as members.  They carry only persona/skill files, never a
# user's private memory or workspace files.
BUILTIN_ARBITRATOR_AGENT_ID = "builtin_arbitrator"
BUILTIN_CLAIMANT_AGENT_ID = "builtin_claimant"
BUILTIN_RESPONDENT_AGENT_ID = "builtin_respondent"
BUILTIN_SECRETARY_AGENT_ID = "builtin_secretary"
# Builtin group-chat (host) agent that orchestrates the arbitration roles.
BUILTIN_MOCK_ARBITRATION_AGENT_ID = "host_mock_arbitration"
# Default group label applied to the builtin arbitration agents.
BUILTIN_ARBITRATION_GROUP = "内置仲裁角色"

TOKEN_USAGE_FILE = EnvVarLoader.get_str_fallback(
    "AIARB_TOKEN_USAGE_FILE",
    "QWENPAW_TOKEN_USAGE_FILE",
    "token_usage.json",
)

CONFIG_FILE = EnvVarLoader.get_str_fallback(
    "AIARB_CONFIG_FILE", "QWENPAW_CONFIG_FILE", "config.json"
)

HEARTBEAT_FILE = EnvVarLoader.get_str_fallback(
    "AIARB_HEARTBEAT_FILE", "QWENPAW_HEARTBEAT_FILE", "HEARTBEAT.md"
)
HEARTBEAT_DEFAULT_EVERY = "6h"
HEARTBEAT_DEFAULT_TARGET = "main"
HEARTBEAT_DEFAULT_TIMEOUT_SECONDS = 300
HEARTBEAT_MAX_TIMEOUT_SECONDS = 3600

# Default execution budget for POST /console/chat/task when the request
# omits ``timeout``. Aligned with Xiaoyi channel task_timeout_ms (1 hour).
DEFAULT_STREAM_TASK_TIMEOUT_SECONDS = 3600
# Parent HTTP wait for spawn_subagent foreground (/console/chat).
DEFAULT_SPAWN_FOREGROUND_TIMEOUT_SECONDS = 600
HEARTBEAT_TARGET_LAST = "last"
HEARTBEAT_TARGET_INBOX = "inbox"

# Debug history file for /dump_history and /load_history commands
DEBUG_HISTORY_FILE = EnvVarLoader.get_str_fallback(
    "AIARB_DEBUG_HISTORY_FILE",
    "QWENPAW_DEBUG_HISTORY_FILE",
    "debug_history.jsonl",
)
MAX_LOAD_HISTORY_COUNT = 10000

# Env key for app log level (used by CLI and app load for reload child).
LOG_LEVEL_ENV = "AIARB_LOG_LEVEL"

# Fixed desktop backend port. When set, get_stable_port() uses this port
# instead of auto-assigning.
AIARB_DESKTOP_PORT = EnvVarLoader.get_str_fallback(
    "AIARB_DESKTOP_PORT", "QWENPAW_DESKTOP_PORT"
)
# Legacy alias.
QWENPAW_DESKTOP_PORT = AIARB_DESKTOP_PORT

# Env to indicate running inside a container (e.g. Docker). Set to 1/true/yes.
RUNNING_IN_CONTAINER = EnvVarLoader.get_bool_fallback(
    "AIARB_RUNNING_IN_CONTAINER",
    "QWENPAW_RUNNING_IN_CONTAINER",
    False,
)

# Timeout in seconds for checking if a provider is reachable.
MODEL_PROVIDER_CHECK_TIMEOUT = EnvVarLoader.get_float_fallback(
    "AIARB_MODEL_PROVIDER_CHECK_TIMEOUT",
    "QWENPAW_MODEL_PROVIDER_CHECK_TIMEOUT",
    5.0,
    min_value=0,
    allow_inf=False,
)

# Playwright: use system Chromium when set (e.g. in Docker).
PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH_ENV = "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"

# When True, expose /docs, /redoc, /openapi.json
# (dev only; keep False in prod).
DOCS_ENABLED = EnvVarLoader.get_bool_fallback(
    "AIARB_OPENAPI_DOCS", "QWENPAW_OPENAPI_DOCS", False
)

# Memory directory
MEMORY_DIR = WORKING_DIR / "memory"

# Backup directory
BACKUP_DIR = (
    Path(
        EnvVarLoader.get_str_fallback(
            "AIARB_BACKUP_DIR",
            "QWENPAW_BACKUP_DIR",
            f"{WORKING_DIR}.backups",
        ),
    )
    .expanduser()
    .resolve()
)


# Plugin directory (installed via `aiarb plugin install`)
PLUGINS_DIR = WORKING_DIR / "plugins"

# Local models directory
MODELS_DIR = WORKING_DIR / "models"

MEMORY_COMPACT_KEEP_RECENT = EnvVarLoader.get_int_fallback(
    "AIARB_MEMORY_COMPACT_KEEP_RECENT",
    "QWENPAW_MEMORY_COMPACT_KEEP_RECENT",
    3,
    min_value=0,
)

# Memory compaction configuration
MEMORY_COMPACT_RATIO = EnvVarLoader.get_float_fallback(
    "AIARB_MEMORY_COMPACT_RATIO",
    "QWENPAW_MEMORY_COMPACT_RATIO",
    0.7,
    min_value=0,
    allow_inf=False,
)

# CORS configuration — comma-separated list of allowed origins for dev mode.
# Example: AIARB_CORS_ORIGINS="http://localhost:5173,http://127.0.0.1:5173"
# When unset, CORS middleware is not applied.
CORS_ORIGINS = EnvVarLoader.get_str_fallback(
    "AIARB_CORS_ORIGINS", "QWENPAW_CORS_ORIGINS", ""
).strip()

# Upload size limit (MB).  None = no limit.
_upload_max_str = EnvVarLoader.get_str_fallback(
    "AIARB_UPLOAD_MAX_SIZE_MB", "QWENPAW_UPLOAD_MAX_SIZE_MB", ""
)
UPLOAD_MAX_SIZE_MB: int | None = (
    int(v) if v.strip().isdigit() else None
) if (v := _upload_max_str) else None

# LLM API retry configuration
LLM_MAX_RETRIES = EnvVarLoader.get_int_fallback(
    "AIARB_LLM_MAX_RETRIES",
    "QWENPAW_LLM_MAX_RETRIES",
    3,
    min_value=0,
)

LLM_BACKOFF_BASE = EnvVarLoader.get_float_fallback(
    "AIARB_LLM_BACKOFF_BASE",
    "QWENPAW_LLM_BACKOFF_BASE",
    1.0,
    min_value=0.1,
)

LLM_BACKOFF_CAP = EnvVarLoader.get_float_fallback(
    "AIARB_LLM_BACKOFF_CAP",
    "QWENPAW_LLM_BACKOFF_CAP",
    10.0,
    min_value=0.5,
)

# LLM concurrency control
# Maximum number of concurrent in-flight LLM calls; excess requests wait on
# the semaphore.  Tune to your API quota: start conservatively at 3-5 and
# increase (e.g. OpenAI Tier 1 ~500 QPM allows ~25 at 3 s/call average).
LLM_MAX_CONCURRENT = EnvVarLoader.get_int_fallback(
    "AIARB_LLM_MAX_CONCURRENT",
    "QWENPAW_LLM_MAX_CONCURRENT",
    10,
    min_value=1,
)

# Maximum queries per minute (QPM), enforced via a 60-second sliding window.
# New requests that would exceed this limit will wait before being dispatched
# to the API — proactively preventing 429s rather than reacting to them.
# 0 = unlimited (disabled).
# Examples: Anthropic Tier-1 ≈ 50 QPM; OpenAI Tier-1 ≈ 500 QPM.
LLM_MAX_QPM = EnvVarLoader.get_int_fallback(
    "AIARB_LLM_MAX_QPM",
    "QWENPAW_LLM_MAX_QPM",
    600,
    min_value=0,
)

# Default global pause duration (seconds) applied to all waiters when a 429
# is received.  Overridden by the API's Retry-After header when present.
LLM_RATE_LIMIT_PAUSE = EnvVarLoader.get_float_fallback(
    "AIARB_LLM_RATE_LIMIT_PAUSE",
    "QWENPAW_LLM_RATE_LIMIT_PAUSE",
    5.0,
    min_value=1.0,
)

# Random jitter range (seconds) added on top of the pause remaining time so
# concurrent waiters stagger their wake-up and avoid a new burst.
LLM_RATE_LIMIT_JITTER = EnvVarLoader.get_float_fallback(
    "AIARB_LLM_RATE_LIMIT_JITTER",
    "QWENPAW_LLM_RATE_LIMIT_JITTER",
    1.0,
    min_value=0.0,
)

# Maximum time (seconds) a caller will wait for a semaphore slot before
# giving up with a RuntimeError rather than blocking indefinitely.
LLM_ACQUIRE_TIMEOUT = EnvVarLoader.get_float_fallback(
    "AIARB_LLM_ACQUIRE_TIMEOUT",
    "QWENPAW_LLM_ACQUIRE_TIMEOUT",
    300.0,
    min_value=10.0,
)

# Maximum upstream wait (seconds) for startup and the first content chunk.
# Queueing for a rate-limit slot uses LLM_ACQUIRE_TIMEOUT separately.
# Set to 0 to disable the first-content timeout.
LLM_STREAM_FIRST_CONTENT_TIMEOUT = EnvVarLoader.get_float_fallback(
    "AIARB_LLM_STREAM_FIRST_CONTENT_TIMEOUT",
    "QWENPAW_LLM_STREAM_FIRST_CONTENT_TIMEOUT",
    30.0,
    min_value=0.0,
)

# Maximum upstream wait (seconds) between later content-bearing stream chunks.
# Set to 0 to disable the steady-state idle timeout.
LLM_STREAM_IDLE_TIMEOUT = EnvVarLoader.get_float_fallback(
    "AIARB_LLM_STREAM_IDLE_TIMEOUT",
    "QWENPAW_LLM_STREAM_IDLE_TIMEOUT",
    30.0,
    min_value=0.0,
)

# Tool guard approval timeout (seconds).
try:
    TOOL_GUARD_APPROVAL_TIMEOUT_SECONDS = max(
        float(
            EnvVarLoader.get_str_fallback(
                "AIARB_TOOL_GUARD_APPROVAL_TIMEOUT_SECONDS",
                "QWENPAW_TOOL_GUARD_APPROVAL_TIMEOUT_SECONDS",
                "300",
            ),
        ),
        1.0,
    )
except (TypeError, ValueError):
    TOOL_GUARD_APPROVAL_TIMEOUT_SECONDS = 300.0


# Tool guard approval heartbeat interval (seconds).
# Sends periodic heartbeat messages during approval wait to keep SSE
# connection alive. Should be less than browser/proxy timeout (30-60s).
try:
    TOOL_GUARD_APPROVAL_HEARTBEAT_INTERVAL = max(
        float(
            EnvVarLoader.get_str_fallback(
                "AIARB_TOOL_GUARD_APPROVAL_HEARTBEAT_INTERVAL",
                "QWENPAW_TOOL_GUARD_APPROVAL_HEARTBEAT_INTERVAL",
                "15",
            ),
        ),
        5.0,
    )
except (TypeError, ValueError):
    TOOL_GUARD_APPROVAL_HEARTBEAT_INTERVAL = 15.0

# Tool result snapshot emission gate (geometric byte interval).
# Each TOOL_RESULT_*_DELTA snapshot re-serializes everything the tool has
# produced so far, so emitting one per delta makes the bytes retained for
# reconnect replay quadratic in the delta count. A snapshot is emitted once
# the accumulated output reaches max(MIN_BYTES, last_emitted * GROWTH),
# which pins the amplification near GROWTH regardless of output size or of
# how long the tool runs. Raising GROWTH trades refresh cadence for bytes.
TOOL_RESULT_SNAPSHOT_MIN_BYTES_ENV = "AIARB_TOOL_RESULT_SNAPSHOT_MIN_BYTES"
DEFAULT_TOOL_RESULT_SNAPSHOT_MIN_BYTES = 1024
TOOL_RESULT_SNAPSHOT_MIN_BYTES = EnvVarLoader.get_int_fallback(
    "AIARB_TOOL_RESULT_SNAPSHOT_MIN_BYTES",
    "QWENPAW_TOOL_RESULT_SNAPSHOT_MIN_BYTES",
    default=DEFAULT_TOOL_RESULT_SNAPSHOT_MIN_BYTES,
    min_value=1,
)

TOOL_RESULT_SNAPSHOT_GROWTH_ENV = "AIARB_TOOL_RESULT_SNAPSHOT_GROWTH"
DEFAULT_TOOL_RESULT_SNAPSHOT_GROWTH = 2
TOOL_RESULT_SNAPSHOT_GROWTH = EnvVarLoader.get_int_fallback(
    "AIARB_TOOL_RESULT_SNAPSHOT_GROWTH",
    "QWENPAW_TOOL_RESULT_SNAPSHOT_GROWTH",
    default=DEFAULT_TOOL_RESULT_SNAPSHOT_GROWTH,
    min_value=1,
)

# TTL for learned model capability cache entries (seconds).
# 0 disables expiry. Stale entries from transient upstream failures
# (e.g. a gateway routing a multimodal model to a text-only backend)
# are discarded after this duration.
try:
    CAPABILITY_CACHE_TTL_SECONDS = max(
        float(
            EnvVarLoader.get_str_fallback(
                "AIARB_CAPABILITY_CACHE_TTL_SECONDS",
                "QWENPAW_CAPABILITY_CACHE_TTL_SECONDS",
                "1800",
            ),
        ),
        0.0,
    )
except (TypeError, ValueError):
    CAPABILITY_CACHE_TTL_SECONDS = 1800.0

# Marker prepended to every truncation notice.
# Format:
#   <<<TRUNCATED>>>
#   The output above was truncated.
#   The full content is saved to the file and contains Z lines in total.
#   This excerpt starts at line X and covers the next N bytes.
#   If the current content is not enough, call `read_file` with
#   file_path=<path> start_line=Y to read more.
#
# Split output on this marker to recover the original (untruncated) portion:
#   original = output.split(TRUNCATION_NOTICE_MARKER)[0]
TRUNCATION_NOTICE_MARKER = "<<<TRUNCATED>>>"

# Placeholder text used when media blocks are stripped from messages
# because the model does not support multimodal content.
MEDIA_UNSUPPORTED_PLACEHOLDER = (
    "[Media content removed - model does not support this media type]"
)
