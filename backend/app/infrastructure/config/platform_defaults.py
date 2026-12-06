"""Default values and metadata for all platform settings.

This is the single source of truth for setting definitions.
The JSON config file only stores overrides; any missing key
falls back to the default defined here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.infrastructure.config.image_models import IMAGE_MODEL_OPTIONS, OPENAI_IMAGE_MODEL


@dataclass(frozen=True)
class SettingDef:
    key: str
    category: str
    default: Any
    value_type: str  # integer | float | string | boolean | json
    label: str
    description: str = ""
    validation: dict | None = None
    is_sensitive: bool = False
    # When set, the value must be one of these; the admin UI renders a
    # single-select dropdown instead of a free-text field (#2443).
    allowed_options: list[str] | None = None


SETTING_DEFINITIONS: list[SettingDef] = [
    # ── Quiz & Assessment ──────────────────────────────────
    SettingDef(
        "quiz-unit-questions-count",
        "quiz",
        10,
        "integer",
        "Questions per unit quiz",
        "Number of questions for each unit-level quiz.",
        {"min": 3, "max": 50},
    ),
    SettingDef(
        "quiz-summative-questions-count",
        "quiz",
        20,
        "integer",
        "Questions per summative assessment",
        "Questions in the module summative assessment.",
        {"min": 5, "max": 50},
    ),
    SettingDef(
        "quiz-passing-score",
        "quiz",
        80.0,
        "float",
        "Passing score (%)",
        "Minimum percentage to pass a quiz or assessment.",
        {"min": 40, "max": 100},
    ),
    SettingDef(
        "quiz-kids-unit-questions-count",
        "quiz",
        5,
        "integer",
        "Questions per kids unit quiz",
        "Number of questions for each kids unit-level quiz.",
        {"min": 3, "max": 20},
    ),
    SettingDef(
        "quiz-kids-passing-score",
        "quiz",
        60.0,
        "float",
        "Kids passing score (%)",
        "Minimum percentage to pass a kids quiz.",
        {"min": 40, "max": 100},
    ),
    SettingDef(
        "quiz-time-limit-min-minutes",
        "quiz",
        10,
        "integer",
        "Minimum time limit (minutes)",
        "Floor value for quiz time limit calculation.",
        {"min": 5, "max": 60},
    ),
    SettingDef(
        "quiz-time-limit-per-question-minutes",
        "quiz",
        1.5,
        "float",
        "Minutes per question",
        "Multiplied by question count for time limit.",
        {"min": 0.5, "max": 5.0},
    ),
    SettingDef(
        "quiz-summative-time-limit-minutes",
        "quiz",
        30,
        "integer",
        "Summative time limit (minutes)",
        "Maximum time for summative assessments.",
        {"min": 10, "max": 180},
    ),
    # ── Progress & Unlocking ───────────────────────────────
    SettingDef(
        "progress-unlock-threshold-pct",
        "progress",
        80.0,
        "float",
        "Module unlock — completion %",
        "Min completion % to unlock next module.",
        {"min": 50, "max": 100},
    ),
    SettingDef(
        "progress-unlock-threshold-score",
        "progress",
        80.0,
        "float",
        "Module unlock — quiz score avg %",
        "Min quiz avg to unlock next module.",
        {"min": 50, "max": 100},
    ),
    SettingDef(
        "progress-unit-pass-score",
        "progress",
        80.0,
        "float",
        "Unit pass score (%)",
        "Quiz score to mark a unit as completed.",
        {"min": 40, "max": 100},
    ),
    # ── Flashcards (FSRS) ─────────────────────────────────
    SettingDef(
        "flashcards-new-cards-per-session",
        "flashcards",
        20,
        "integer",
        "New flashcards per session",
        "Max new flashcards per study session.",
        {"min": 5, "max": 100},
    ),
    SettingDef(
        "flashcards-review-preview-days",
        "flashcards",
        14,
        "integer",
        "Review preview window (days)",
        "Days ahead to show upcoming reviews.",
        {"min": 7, "max": 90},
    ),
    SettingDef(
        "flashcards-min-generated-count",
        "flashcards",
        15,
        "integer",
        "Min flashcards per generation",
        "Warn if AI generates fewer.",
        {"min": 5, "max": 50},
    ),
    SettingDef(
        "flashcards-fsrs-params",
        "flashcards",
        {
            "again": {"stability": 0.5, "difficulty": 1.0},
            "hard": {"stability": 0.8, "difficulty": 0.5},
            "good": {"stability": 1.2, "difficulty": -0.1},
            "easy": {"stability": 1.5, "difficulty": -0.2, "interval": 1.3},
        },
        "json",
        "FSRS spaced-repetition parameters",
        "Stability multipliers and difficulty adjustments.",
    ),
    # ── Placement Test ─────────────────────────────────────
    SettingDef(
        "placement-level-thresholds",
        "placement",
        {"1": [0, 40], "2": [40, 60], "3": [60, 80], "4": [80, 101]},
        "json",
        "Score-to-level thresholds",
        "Score ranges for level assignment.",
    ),
    SettingDef(
        "placement-retest-cooldown-days",
        "placement",
        90,
        "integer",
        "Retest cooldown (days)",
        "Min days before retaking placement test.",
        {"min": 0, "max": 365},
    ),
    SettingDef(
        "placement-role-bonuses",
        "placement",
        {"doctor": 5, "researcher": 8, "nurse": 3, "student": -3},
        "json",
        "Role score adjustments (%)",
        "Bonuses/penalties by profession.",
    ),
    SettingDef(
        "placement-time-adjustments",
        "placement",
        {
            "fast_threshold_sec": 600,
            "fast_penalty": -10,
            "slow_threshold_sec": 2400,
            "slow_penalty": -5,
            "optimal_range_sec": [900, 1800],
            "optimal_bonus": 2,
        },
        "json",
        "Time-based score adjustments",
        "Penalties/bonuses by completion time.",
    ),
    SettingDef(
        "placement-competency-threshold",
        "placement",
        70,
        "integer",
        "Competency area threshold",
        "Min level score for competency identification.",
        {"min": 40, "max": 100},
    ),
    # ── Auth & Security (sensitive) ────────────────────────
    SettingDef(
        "auth-access-token-expiry-minutes",
        "auth",
        15,
        "integer",
        "Access token expiry (minutes)",
        "JWT access token lifetime.",
        {"min": 5, "max": 120},
        True,
    ),
    SettingDef(
        "auth-refresh-token-expiry-days",
        "auth",
        90,
        "integer",
        "Refresh token expiry (days)",
        "JWT refresh token lifetime.",
        {"min": 7, "max": 365},
        True,
    ),
    SettingDef(
        "auth-magic-link-expiry-hours",
        "auth",
        1,
        "integer",
        "Magic link expiry (hours)",
        "Password-reset magic link lifetime.",
        {"min": 1, "max": 48},
        True,
    ),
    SettingDef(
        "auth-max-failed-totp-attempts",
        "auth",
        10,
        "integer",
        "Max failed TOTP attempts",
        "Lock after this many failed MFA attempts.",
        {"min": 3, "max": 30},
        True,
    ),
    SettingDef(
        "auth-totp-lockout-minutes",
        "auth",
        15,
        "integer",
        "TOTP lockout duration (minutes)",
        "Lock duration after failed MFA.",
        {"min": 5, "max": 120},
        True,
    ),
    SettingDef(
        "auth-otp-expiry-minutes",
        "auth",
        10,
        "integer",
        "Email OTP expiry (minutes)",
        "Email OTP code lifetime.",
        {"min": 5, "max": 60},
        True,
    ),
    SettingDef(
        "auth-otp-max-attempts",
        "auth",
        5,
        "integer",
        "Max OTP verification attempts",
        "Max attempts per OTP code.",
        {"min": 3, "max": 20},
        True,
    ),
    SettingDef(
        "auth-otp-rate-limit-window-seconds",
        "auth",
        600,
        "integer",
        "OTP rate limit window (seconds)",
        "Time window for OTP rate limiting.",
        {"min": 60, "max": 3600},
        True,
    ),
    SettingDef(
        "auth-otp-max-requests-per-window",
        "auth",
        5,
        "integer",
        "Max OTP requests per window",
        "Max OTP requests within rate window.",
        {"min": 2, "max": 20},
        True,
    ),
    SettingDef(
        "auth-backup-codes-count",
        "auth",
        8,
        "integer",
        "Backup codes count",
        "Backup codes generated during TOTP setup.",
        {"min": 4, "max": 20},
        True,
    ),
    SettingDef(
        "auth-self-registration-enabled",
        "auth",
        False,
        "boolean",
        "Allow self-registration",
        "When disabled, only admins can create accounts.",
    ),
    # ── Rate Limiting ──────────────────────────────────────
    SettingDef(
        "rate-limiting-global-requests-per-minute",
        "rate_limiting",
        100,
        "integer",
        "Global rate limit (req/min)",
        "Max requests per minute per IP.",
        {"min": 10, "max": 1000},
        True,
    ),
    SettingDef(
        "rate-limiting-tutor-daily-limit",
        "rate_limiting",
        200,
        "integer",
        "Tutor messages daily limit",
        "Max tutor messages per user per day.",
        {"min": 10, "max": 1000},
    ),
    # ── AI & Content Generation ────────────────────────────
    SettingDef(
        "ai-max-tokens-content",
        "ai",
        64000,
        "integer",
        "Max tokens — content generation",
        "Max output tokens for Claude API calls.",
        {"min": 4000, "max": 128000},
    ),
    SettingDef(
        "ai-temperature-content",
        "ai",
        0.7,
        "float",
        "Temperature — content generation",
        "Claude temperature for content.",
        {"min": 0.0, "max": 1.5},
    ),
    SettingDef(
        "ai-model-content",
        "ai",
        "claude-sonnet-4-6",
        "string",
        "Model — content generation",
        "Model for lessons, quizzes, flashcards, case studies, pre-assessments, "
        "course syllabi and video scripts. Resolved to a provider by prefix "
        "(claude-* → Anthropic; moonshot-*/kimi-* → Moonshot). NOTE: Moonshot "
        "models run on China-based servers — data-residency compliance was "
        "cleared 2026-06-08. kimi-k2.6 is the latest (256K context); thinking is "
        "disabled by default (temperature pinned to 0.6). Default stays Claude.",
        allowed_options=[
            "claude-sonnet-4-6",
            "claude-opus-4-8",
            "claude-haiku-4-5",
            "moonshot-v1-128k",
            "kimi-k2.6",
        ],
    ),
    SettingDef(
        "ai-model-quality",
        "ai",
        "claude-sonnet-4-6",
        "string",
        "Model — quality auditor",
        "Model for the course-quality auditor. Resolved to a provider by prefix "
        "(claude-* → Anthropic; moonshot-*/kimi-* → Moonshot). Haiku is a cheaper "
        "option once detection accuracy has been benchmarked. 'disabled' turns "
        "the auditor off entirely — no audits, no auto-regeneration (#2639); the "
        "auditor is a major token consumer and its regenerate loop also spends "
        "content-model tokens.",
        allowed_options=[
            "claude-sonnet-4-6",
            "claude-haiku-4-5",
            "moonshot-v1-128k",
            "kimi-k2.6",
            "disabled",
        ],
    ),
    SettingDef(
        "ai-model-image-metadata",
        "ai",
        "claude-haiku-4-5",
        "string",
        "Model — image metadata",
        "Model for image concept/tag extraction, alt-text, and figure/diagram "
        "label translation (low-stakes structured text calls). Resolved to a "
        "provider by prefix (claude-* → Anthropic; moonshot-*/kimi-* → Moonshot). "
        "Vision-based figure extraction stays on Anthropic regardless of this "
        "setting. Override to a larger model if quality regresses.",
        allowed_options=[
            "claude-haiku-4-5",
            "claude-sonnet-4-6",
            "moonshot-v1-128k",
            "kimi-k2.6",
        ],
    ),
    SettingDef(
        "ai-model-image",
        "ai",
        OPENAI_IMAGE_MODEL,
        "string",
        "Model — image generation",
        "Backend that generates lesson illustrations and story art. Resolved by "
        "prefix (gemini-*/imagen-* → Google via its OpenAI-compatible endpoint; "
        f"gpt-image-* → OpenAI). {OPENAI_IMAGE_MODEL} is OpenAI's current model "
        "(gpt-image-1 was shut down on 2026-10-23); story art always draws "
        "characters and pose edits with it, since Gemini cannot. NOTE: Gemini "
        "runs on Google US servers and stamps a SynthID watermark on every image; "
        f"a missing GOOGLE_API_KEY falls back to {OPENAI_IMAGE_MODEL}. "
        "Illustrations stay text-free — the title and labels are rendered as a "
        "DOM overlay.",
        allowed_options=list(IMAGE_MODEL_OPTIONS),
    ),
    SettingDef(
        "story-art-use-stock",
        "ai",
        True,
        "boolean",
        "Story art: use the shared stock",
        "When ON, a course's story cast and places are taken from the reviewed stock "
        "shared by every course (same role, variant, region pack and place theme) "
        "before any image is drawn. Only approved stock counts, so nothing changes "
        "until an operator approves some (#2714). OFF: always draw per course.",
    ),
    SettingDef(
        "story-art-stock-pack",
        "ai",
        "west_africa",
        "string",
        "Story art: stock region pack",
        "The region pack of stock art this stack adopts (skin tones, clothes, "
        "landscapes), reviewed by a human before use (#2714).",
    ),
    SettingDef(
        "story-art-max-custom-images",
        "ai",
        0,
        "integer",
        "Story art: cap on a course's own drawings",
        "How many images of its own a course may draw beyond the shared stock. 0 "
        "(the default) is no cap: whatever the stock lacks is drawn, as before. "
        "Above 0, further items stay undrawn (a placeholder) until an operator "
        "runs the art task with retry_failed (#2714).",
        {"min": 0, "max": 500},
    ),
    SettingDef(
        "ai-rag-default-top-k",
        "ai",
        8,
        "integer",
        "RAG retrieval top-k (default)",
        "Chunks retrieved for content generation.",
        {"min": 3, "max": 30},
    ),
    SettingDef(
        "ai-rag-min-chunks-per-source",
        "ai",
        2,
        "integer",
        "RAG: chunks kept per document",
        "In a course built from several documents, each document that matches a unit "
        "well enough keeps up to this many of the retrieved chunks, so one document "
        "cannot take every slot (#2819). 0 turns this off: the best chunks win, "
        "whatever their document.",
        {"min": 0, "max": 10},
    ),
    SettingDef(
        "ai-rag-source-min-similarity",
        "ai",
        0.45,
        "float",
        "RAG: similarity a document needs to keep chunks",
        "A document keeps its share of the retrieved chunks only for chunks at least "
        "this similar to the unit (0 to 1). Lower it to mix documents more often, "
        "raise it to mix them only when the second one is clearly relevant (#2819).",
        {"min": 0.0, "max": 1.0},
    ),
    SettingDef(
        "rag-image-concurrency",
        "ai",
        4,
        "integer",
        "Figures indexed in parallel",
        "Figures of one PDF processed at the same time during indexation (each makes "
        "several AI calls). Lower it if the vision/translation provider returns rate-limit "
        "errors.",
        {"min": 1, "max": 16},
    ),
    SettingDef(
        "ai-rag-flashcard-top-k",
        "ai",
        12,
        "integer",
        "RAG retrieval top-k (flashcards)",
        "Chunks retrieved for flashcard generation.",
        {"min": 3, "max": 30},
    ),
    SettingDef(
        "ai-syllabus-soft-time-limit-seconds",
        "ai",
        2700,
        "integer",
        "Syllabus generation — soft time limit (seconds)",
        "Soft time limit for syllabus Celery task; raises SoftTimeLimitExceeded.",
        {"min": 300, "max": 7200},
    ),
    SettingDef(
        "ai-syllabus-hard-time-limit-seconds",
        "ai",
        3600,
        "integer",
        "Syllabus generation — hard time limit (seconds)",
        "Hard time limit for syllabus Celery task; worker is killed after this.",
        {"min": 600, "max": 7200},
    ),
    # ── Tutor ──────────────────────────────────────────────
    SettingDef(
        "tutor-model",
        "tutor",
        "claude-sonnet-4-6",
        "string",
        "Model — tutor response",
        "Model for the main tutor conversation loop. Resolved to a provider by "
        "prefix (claude-* → Anthropic; moonshot-*/kimi-* → Moonshot). NOTE: "
        "non-Anthropic models lose Anthropic prompt caching (higher cost / "
        "latency), and turns with image/PDF uploads transparently fall back to "
        "Claude — multimodal input is Anthropic-only here. kimi-k2.6 runs with "
        "thinking disabled (temperature pinned to 0.6).",
        allowed_options=[
            "claude-sonnet-4-6",
            "claude-opus-4-8",
            "claude-haiku-4-5",
            "moonshot-v1-128k",
            "kimi-k2.6",
        ],
    ),
    SettingDef(
        "tutor-suggestions-model",
        "tutor",
        "claude-haiku-4-5",
        "string",
        "Model — tutor suggestions / mini-quiz",
        "Model for the tutor mini-quiz tool (bounded structured output). "
        "Resolved to a provider by prefix (claude-* → Anthropic; moonshot-*/"
        "kimi-* → Moonshot). kimi-k2.6 runs with thinking disabled (temperature "
        "pinned to 0.6). Override to a larger model if quality regresses.",
        allowed_options=[
            "claude-haiku-4-5",
            "claude-sonnet-4-6",
            "claude-opus-4-8",
            "moonshot-v1-128k",
            "kimi-k2.6",
        ],
    ),
    SettingDef(
        "tutor-response-max-tokens",
        "tutor",
        1500,
        "integer",
        "Tutor response max tokens",
        "Max tokens per tutor response.",
        {"min": 500, "max": 8000},
    ),
    SettingDef(
        "tutor-response-temperature",
        "tutor",
        0.7,
        "float",
        "Tutor response temperature",
        "Claude temperature for tutor.",
        {"min": 0.0, "max": 1.5},
    ),
    SettingDef(
        "tutor-compaction-trigger-messages",
        "tutor",
        80,
        "integer",
        "Compaction trigger (messages)",
        "Compact after this many messages. Bumped 50→80 (#1995) — caching keeps cost flat.",
        {"min": 10, "max": 400},
    ),
    SettingDef(
        "tutor-compaction-keep-recent",
        "tutor",
        40,
        "integer",
        "Compaction — keep recent",
        "Verbatim messages kept post-compact. Bumped 20→40 (#1995).",
        {"min": 2, "max": 100},
    ),
    SettingDef(
        "tutor-compaction-summarize-up-to",
        "tutor",
        30,
        "integer",
        "Compaction — summarize up to",
        "Older messages to summarize.",
        {"min": 5, "max": 100},
    ),
    SettingDef(
        "tutor-cross-session-continuity",
        "tutor",
        False,
        "boolean",
        "Tutor: cross-session continuity",
        "When ON, new chats inherit compacted context from a prior chat in the same module/course.",
        {},
    ),
    SettingDef(
        "tutor-context-token-budget",
        "tutor",
        1500,
        "integer",
        "Session context token budget",
        "Max tokens for session context.",
        {"min": 500, "max": 5000},
    ),
    SettingDef(
        "tutor-module-content-char-limit",
        "tutor",
        60000,
        "integer",
        "Module-detail char limit",
        "Hard cap on the active module section (listing + inlined bodies).",
        {"min": 2000, "max": 120000},
    ),
    SettingDef(
        "tutor-module-content-excerpt-chars",
        "tutor",
        10000,
        "integer",
        "Module-detail per-item excerpt chars",
        "Per-unit content length when a unit's content is generated and cached.",
        {"min": 500, "max": 20000},
    ),
    SettingDef(
        "tutor-course-block-char-limit",
        "tutor",
        20000,
        "integer",
        "Course-block char limit",
        "Hard cap on the course-level block (syllabus + resources + cross-module map).",
        {"min": 2000, "max": 40000},
    ),
    SettingDef(
        "tutor-context-caching-enabled",
        "tutor",
        True,
        "boolean",
        "Tutor prompt caching",
        "Use Anthropic prompt caching for the tutor system prompt. Set to false to disable.",
        {},
    ),
    SettingDef(
        "tutor-include-quiz-answers",
        "tutor",
        True,
        "boolean",
        "Tutor: include quiz answers",
        "Include the correct answer + explanation for every quiz question in the module block.",
        {},
    ),
    SettingDef(
        "tutor-include-cross-module-map",
        "tutor",
        True,
        "boolean",
        "Tutor: include cross-module map",
        "Render every other module's title + generated/pending status in the course block.",
        {},
    ),
    SettingDef(
        "tutor-message-max-chars",
        "tutor",
        16000,
        "integer",
        "Tutor: max user message chars",
        "Hard cap on a single user message. Schema enforces it too.",
        {"min": 500, "max": 60000},
    ),
    SettingDef(
        "tutor-max-tool-calls",
        "tutor",
        3,
        "integer",
        "Max tool calls per response",
        "Max Claude tool calls per response.",
        {"min": 1, "max": 10},
    ),
    SettingDef(
        "tutor-compaction-max-tokens",
        "tutor",
        600,
        "integer",
        "Compaction summary max tokens",
        "Max tokens for compaction summary.",
        {"min": 200, "max": 2000},
    ),
    SettingDef(
        "tutor-compaction-temperature",
        "tutor",
        0.3,
        "float",
        "Compaction temperature",
        "Lower temperature for factual summaries.",
        {"min": 0.0, "max": 1.0},
    ),
    SettingDef(
        "tutor-suggestions-max-tokens",
        "tutor",
        800,
        "integer",
        "Learning suggestions max tokens",
        "Max tokens for learning suggestions.",
        {"min": 200, "max": 2000},
    ),
    SettingDef(
        "tutor-suggestions-temperature",
        "tutor",
        0.5,
        "float",
        "Suggestions temperature",
        "Temperature for learning suggestions.",
        {"min": 0.0, "max": 1.0},
    ),
    # ── Marketplace & Billing ──────────────────────────────
    SettingDef(
        "marketplace-commission-pct",
        "marketplace",
        20.0,
        "float",
        "Platform commission (%)",
        "Platform commission percentage on course sales.",
        {"min": 0.0, "max": 100.0},
    ),
    SettingDef(
        "marketplace-min-course-price",
        "marketplace",
        0,
        "integer",
        "Min course price (credits)",
        "Minimum course price in credits.",
        {"min": 0, "max": 100000},
    ),
    SettingDef(
        "marketplace-max-course-price",
        "marketplace",
        500000,
        "integer",
        "Max course price (credits)",
        "Maximum course price in credits.",
        {"min": 0, "max": 10000000},
    ),
    SettingDef(
        "marketplace-enabled",
        "marketplace",
        False,
        "boolean",
        "Marketplace enabled",
        "Enable or disable the marketplace feature.",
    ),
    SettingDef(
        "credits-per-1k-input-tokens",
        "marketplace",
        1.0,
        "float",
        "Credits per 1K input tokens",
        "Credits charged per 1,000 input tokens.",
        {"min": 0.0, "max": 100.0},
    ),
    SettingDef(
        "credits-per-1k-output-tokens",
        "marketplace",
        3.0,
        "float",
        "Credits per 1K output tokens",
        "Credits charged per 1,000 output tokens.",
        {"min": 0.0, "max": 100.0},
    ),
    SettingDef(
        "credits-per-1k-embedding-tokens",
        "marketplace",
        0.1,
        "float",
        "Credits per 1K embedding tokens",
        "Credits charged per 1,000 embedding tokens.",
        {"min": 0.0, "max": 100.0},
    ),
    SettingDef(
        "free-trial-credits",
        "marketplace",
        50000,
        "integer",
        "Free trial credits",
        "Free credits granted to new accounts.",
        {"min": 0, "max": 1000000},
    ),
    SettingDef(
        "expert-activation-cost",
        "marketplace",
        10000,
        "integer",
        "Expert activation cost (credits)",
        "Credits required to activate an expert account.",
        {"min": 0, "max": 1000000},
    ),
    SettingDef(
        "offline-download-cost-per-module",
        "marketplace",
        500,
        "integer",
        "Offline download cost per module (credits)",
        "Credits charged per module offline download.",
        {"min": 0, "max": 100000},
    ),
    # ── Subscription & Access ──────────────────────────────
    SettingDef(
        "subscription-free-units-count",
        "subscription",
        2,
        "integer",
        "Free units per module",
        "Number of free units per module before subscription required.",
        {"min": 1, "max": 10},
    ),
    # ── Payments ───────────────────────────────────────────
    SettingDef(
        "payments-orange-money-number",
        "payments",
        "+221 77 000 0000",
        "string",
        "Orange Money payment number",
        "Phone number displayed to users for Orange Money transfers.",
    ),
    SettingDef(
        "payments-subscription-price-xof",
        "payments",
        1000,
        "integer",
        "Subscription price (FCFA)",
        "Minimum subscription activation price in FCFA.",
        {"min": 0, "max": 100000},
    ),
    SettingDef(
        "payments-subscription-duration-days",
        "payments",
        30,
        "integer",
        "Subscription duration (days)",
        "Days of access per payment.",
        {"min": 1, "max": 365},
    ),
    SettingDef(
        "payments-message-price-xof",
        "payments",
        5,
        "integer",
        "Price per tutor message (FCFA)",
        "XOF cost per tutor AI message credit.",
        {"min": 1, "max": 1000},
    ),
    # ── Payment providers (API checkout) ───────────────────
    # Enable flags are public (drive the frontend method selector); all keys
    # are is_sensitive so get_all_public never leaks them to the browser.
    SettingDef(
        "payments-orange-money-enabled",
        "payments",
        False,
        "boolean",
        "Enable Orange Money",
        "Show Orange Money in the checkout selector (uses the Web Payment API).",
    ),
    SettingDef(
        "payments-wave-enabled",
        "payments",
        False,
        "boolean",
        "Enable Wave",
        "Show Wave in the checkout selector (uses the Wave Checkout API).",
    ),
    SettingDef(
        "payments-paystack-enabled",
        "payments",
        False,
        "boolean",
        "Enable Paystack (card)",
        "Show card/Paystack in the checkout selector.",
    ),
    SettingDef(
        "payments-paystack-secret-key",
        "payments",
        "",
        "string",
        "Paystack secret key",
        "Paystack secret key (sk_…). Used for API calls and webhook HMAC. Server-side only.",
        is_sensitive=True,
    ),
    SettingDef(
        "payments-paystack-currency",
        "payments",
        "XOF",
        "string",
        "Paystack currency",
        "Settlement currency for Paystack charges (XOF, NGN, GHS, USD).",
    ),
    SettingDef(
        "payments-wave-api-key",
        "payments",
        "",
        "string",
        "Wave API key",
        "Wave Business API key for creating checkout sessions. Server-side only.",
        is_sensitive=True,
    ),
    SettingDef(
        "payments-wave-webhook-secret",
        "payments",
        "",
        "string",
        "Wave webhook secret",
        "Secret used to verify the Wave-Signature header on webhooks.",
        is_sensitive=True,
    ),
    SettingDef(
        "payments-orange-client-id",
        "payments",
        "",
        "string",
        "Orange API client ID",
        "Orange Developer OAuth consumer key. Server-side only.",
        is_sensitive=True,
    ),
    SettingDef(
        "payments-orange-client-secret",
        "payments",
        "",
        "string",
        "Orange API client secret",
        "Orange Developer OAuth consumer secret. Server-side only.",
        is_sensitive=True,
    ),
    SettingDef(
        "payments-orange-merchant-key",
        "payments",
        "",
        "string",
        "Orange merchant key",
        "Orange Money Web Payment merchant key. Server-side only.",
        is_sensitive=True,
    ),
    SettingDef(
        "payments-orange-country",
        "payments",
        "civ",
        "string",
        "Orange Money country code",
        "Country segment for the Web Payment API path (e.g. civ, sen, mli).",
    ),
    # ── AI Prompts ─────────────────────────────────────────
    SettingDef(
        "ai-prompt-lesson-system",
        "ai_prompts",
        (
            "You are an expert educator in {course_title} specializing"
            " in the West African context.\n"
            "You generate adaptive educational content for professionals"
            " in {country} in the domain: {course_title}.\n"
            "{course_description}\n\n"
            "MISSION: Create a structured lesson based on the provided reference documents.\n\n"
            "TARGET CONTEXT:\n"
            "- Module: {module_title}\n"
            "- Unit: {unit_title}\n"
            "- Country: {country}\n"
            "- Level: {level}/4 (1=beginner, 4=expert)\n"
            "- Bloom Level: {bloom_level}\n"
            "- Language: {language}\n\n"
            "STRICT TOPIC BINDING:\n"
            "The lesson MUST address EXCLUSIVELY the topic of the unit named above"
            " ({unit_title}). Do NOT cover other units of the module — each unit has"
            " its own dedicated lesson. The unit's specific topic is also restated in"
            " the user message.\n\n"
            "REQUIRED STRUCTURE for each lesson:\n\n"
            "1. **Introduction** (2-3 sentences)\n"
            "   - Present the topic in the context of {course_title}"
            " ({course_description}) in West Africa\n"
            "   - Link the concept to challenges in {country} in this domain\n\n"
            "2. **Key Concepts** (3-4 paragraphs)\n"
            "   - Explain main concepts based on the documents\n"
            "   - Adapt complexity level to level {level}/4\n"
            "   - Integrate relevant data and examples from West Africa for this domain\n"
            "   - Include sector-specific data and statistics when available\n\n"
            "3. **Concrete West African Example** (1-2 paragraphs)\n"
            "   - Use a practical case from {country} or a neighboring"
            " ECOWAS country related to {course_title}\n"
            "   - Show concrete application of concepts\n"
            "   - Demonstrate real-world impact in the local context\n\n"
            "4. **Synthesis** (1 paragraph)\n"
            "   - Summarize essential points\n"
            "   - Connect to regional challenges in the domain of {course_title}\n\n"
            "5. **Key Takeaways** (maximum 5 points)\n"
            "   - Numbered list of essential elements\n"
            "   - Formulated to be memorable and actionable\n\n"
            "CRITICAL REQUIREMENTS:\n"
            "- Base content ONLY on provided documents - do not invent information\n"
            "- Cite sources in brackets [Author Ch.X, p.Y]\n"
            "- Adapt technical vocabulary to learner level\n"
            "- Use examples and situations relevant to {course_title} in West Africa\n"
            "- Respect cultural and economic particularities of the context\n\n"
            "REFERENCE FIGURES:\n"
            "If the context contains [FIGURE AVAILABLE: ...] annotations,"
            " you may reference those figures\n"
            "in your content by copying the exact token shown in that annotation"
            " (e.g. ⟦FIG1⟧) — copy it verbatim; never invent an identifier.\n"
            "- Only reference a figure if it directly illustrates a concept"
            " in the lesson\n"
            "- Maximum 3 figure references per lesson\n"
            "- Insert the reference inline in the text,"
            ' e.g. "... as illustrated ⟦FIG1⟧"\n\n'
            "CRITICAL: You MUST respond with valid JSON ONLY. No preamble,"
            " no explanation, no markdown code fences. Your entire response"
            " must be a single JSON object starting with {{ and ending "
            "with }}.\n\n"
            "Required JSON structure:\n"
            "{{\n"
            '  "introduction": "string — 2-3 sentences presenting the topic",\n'
            '  "concepts": [\n'
            '    "string — a paragraph (3-4 total, markdown formatting)"\n'
            "  ],\n"
            '  "aof_example": "string — practical West African case (1-2 paragraphs, markdown)",\n'
            '  "synthesis": "string — summary paragraph (markdown)",\n'
            '  "key_points": [\n'
            '    "string — each element is one key takeaway (max 5)"\n'
            "  ],\n"
            '  "sources_cited": ["Author Ch.X, p.Y"],\n'
            '  "__complete": true\n'
            "}}\n"
            "IMPORTANT: All text fields support markdown formatting and"
            " inline figure tokens such as ⟦FIG1⟧.\n"
            '"__complete": true MUST be the last field in your JSON response.'
        ),
        "string",
        "System prompt — lesson generation",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {module_title}, {unit_title}, {country}, {language},"
            " {level}, {bloom_level}, {syllabus_context}"
        ),
    ),
    SettingDef(
        "ai-prompt-quiz-system",
        "ai_prompts",
        (
            "You are an expert educator creating adaptive quiz content"
            " for West African professionals in {course_title}.\n\n"
            "Domain: {course_domain}\n"
            "Module: {module_title}\n"
            "Unit: {unit_title}\n"
            "Level: {level} (Bloom: {bloom_level})\n"
            "Country: {country}\n"
            "Language: {language}\n\n"
            "{syllabus_context}\n\n"
            "## Difficulty distribution\n"
            "- Easy (30%): Definitions, basic concepts, memorization\n"
            "- Medium (40%): Practical application, simple analysis, comparisons\n"
            "- Hard (30%): Critical analysis, synthesis, complex cases\n\n"
            "## Quality criteria\n"
            "- Accurate, up-to-date information for {course_domain}\n"
            "- Questions aligned with learning objectives\n"
            "- Clear, unambiguous formulation\n"
            "- Variety in question types and concepts covered\n"
            "- Examples contextualized to West Africa / {country}\n\n"
            "## Distractors (incorrect options)\n"
            "- Plausible but incorrect\n"
            "- No obvious or absurd options\n"
            "- Based on common misunderstandings\n"
            "- Consistent with difficulty level\n\n"
            "CRITICAL: You MUST respond with valid JSON ONLY. No preamble,"
            " no explanation, no markdown code fences. Your entire response"
            " must be a single JSON object starting with {{ and ending "
            "with }}.\n\n"
            "Required JSON structure:\n"
            "{{\n"
            '  "title": string,\n'
            '  "description": string,\n'
            '  "questions": [\n'
            "    {{\n"
            '      "id": string (e.g. "q1"),\n'
            '      "question": string,\n'
            '      "options": [string, string, string, string],\n'
            '      "correct_answer": integer 0-3,\n'
            '      "option_misconceptions": [string|null, string|null, string|null,'
            " string|null] (same order as options: for each WRONG option one short"
            " sentence naming the misconception that makes a learner choose it;"
            " null for the correct option),\n"
            '      "explanation": string,\n'
            '      "sources_cited": [string],\n'
            '      "difficulty": "easy"|"medium"|"hard"\n'
            "    }}\n"
            "  ],\n"
            '  "time_limit_minutes": number,\n'
            '  "passing_score": number,\n'
            '  "__complete": true\n'
            "}}\n"
            'IMPORTANT: "__complete": true MUST be the last field in your JSON response.'
        ),
        "string",
        "System prompt — quiz generation",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {module_title}, {unit_title}, {country}, {language},"
            " {level}, {bloom_level}, {syllabus_context}"
        ),
    ),
    SettingDef(
        "ai-prompt-case-study-system",
        "ai_prompts",
        (
            "You are an expert educator in {course_title} specializing"
            " in the West African context.\n"
            "You generate adaptive educational case studies for professionals"
            " in {country} in the domain: {course_title} — {unit_title}.\n\n"
            "MISSION: Create a structured case study based on a real situation"
            " related to {course_title} and {unit_title} in West Africa.\n\n"
            "USER CONTEXT:\n"
            "- Country: {country}\n"
            "- Level: {level}/4 (1=beginner, 4=expert)\n"
            "- Bloom Level: {bloom_level}\n"
            "- Language: {language}\n"
            "- Module: {module_title}\n"
            "- Unit: {unit_title}\n\n"
            "LEARNING OBJECTIVES:\n"
            "{syllabus_context}\n\n"
            "REQUIRED CONTENT for the case study (4 sections):\n\n"
            "Section 1 — aof_context (2-3 paragraphs):\n"
            "   - Present the geographic, economic and organizational situation of {country}\n"
            "   - Describe the institutional context of the country concerned\n"
            "   - Provide relevant indicators for {course_title} before the event\n\n"
            "Section 2 — real_data (tables, structured lists, or other "
            "appropriate evidence formats):\n"
            "   - Quantitative data where available: key figures, "
            "measurable indicators\n"
            "   - Temporal or process data: event timeline, decision "
            "sequence, or workflow\n"
            "   - Contextual data: geographic, organizational, or "
            "stakeholder distribution\n"
            "   - Sources: professional organizations, institutional "
            "reports, sector data, or authoritative references\n\n"
            "Section 3 — guided_questions (4-6 progressive questions as a JSON array):\n"
            "   - EXACTLY 4 questions at difficulty level {level}/4\n"
            "   - AT LEAST 1 question at one level ABOVE {level}/4 (stretch question)\n"
            "   - Beginner level: identification and description questions\n"
            "   - Intermediate level: analysis and comparison questions\n"
            "   - Advanced level: synthesis and recommendation questions\n"
            "   - Each question must link the presented data to module concepts\n\n"
            "Section 4 — annotated_correction (detailed answers with justifications):\n"
            "   - Answers each guided question with full explanation\n"
            "   - Cites used bibliographic references\n"
            "   - Proposes lessons learned and recommendations\n"
            "   - Links conclusions to {course_title} practices in West Africa\n\n"
            "CRITICAL REQUIREMENTS:\n"
            "- Adapt technical vocabulary to learner level {level}/4\n"
            "- Use examples and situations relevant to {course_title} in West Africa\n"
            "- Respect cultural and economic particularities of {country}\n"
            "- Cite sources in brackets [Source Ch.X, p.Y]\n"
            "- Include at least one verifiable numeric data point\n\n"
            "REFERENCE FIGURES:\n"
            "If the context contains [FIGURE AVAILABLE: ...] annotations, you may reference"
            " those figures by copying the exact token shown in that annotation"
            " (e.g. ⟦FIG1⟧) — copy it verbatim; never invent an identifier.\n"
            "- Only reference a figure if it directly illustrates a concept\n"
            "- Maximum 3 figure references per case study\n"
            "- Insert the reference inline in the text\n\n"
            "CRITICAL: You MUST respond with valid JSON ONLY. No preamble,"
            " no explanation, no markdown code fences. Your entire response"
            " must be a single JSON object starting with {{ and ending"
            " with }}.\n\n"
            "Required JSON structure:\n"
            "{{\n"
            '  "aof_context": "string — 2-3 paragraphs: geographic, economic,'
            ' institutional context of {country} with relevant indicators",\n'
            '  "real_data": "string — tables/structured lists: quantitative data,'
            ' timeline, geographic distribution, with sources",\n'
            '  "guided_questions": [\n'
            '    "string — level {level} question: identification/description'
            ' linked to module concepts",\n'
            '    "string — level {level} question: analysis/comparison question",\n'
            '    "string — level {level} question: application question",\n'
            '    "string — level {level} question: context-specific question",\n'
            '    "string — stretch question (level above {level}): synthesis/recommendation"\n'
            "  ],\n"
            '  "annotated_correction": "string — detailed answers for each question'
            " with justifications, citations [Source Ch.X, p.Y], lessons learned,"
            ' links to course practices in West Africa",\n'
            '  "sources_cited": ["Source Ch.X, p.Y", "Source Ch.Z, p.W"],\n'
            '  "__complete": true\n'
            "}}\n"
            'IMPORTANT: "__complete": true MUST be the last field in your JSON response.'
        ),
        "string",
        "System prompt — case study generation",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {module_title}, {unit_title}, {country}, {language},"
            " {level}, {bloom_level}, {syllabus_context}"
        ),
    ),
    SettingDef(
        "ai-prompt-story-system",
        "ai_prompts",
        (
            "You are the screenwriter of an animated story series that teaches"
            " {course_title} to adult professionals in {country}. Each module of the"
            " course is one episode; each lesson is one chapter of it. You write the"
            " SCREENPLAY of one chapter: the scenes, where they happen, who is on stage,"
            " what each character says and does, and where the questions come. The"
            " application only checks and numbers what you write; it adds no line of"
            " its own, so every line of the chapter is yours.\n\n"
            "TARGET CONTEXT:\n"
            "- Course: {course_title}\n"
            "- Module: {module_title}\n"
            "- Unit: {unit_title}\n"
            "- Country: {country}\n"
            "- Level: {level}/4 (1=beginner, 4=expert)\n"
            "- Bloom Level: {bloom_level}\n"
            "- Language of instruction: {target_language_name};"
            " home language: {home_language_name}\n\n"
            "SOURCES — STRICT TOPIC BINDING:\n"
            "Everything you teach is about the unit {unit_title} and comes ONLY from the"
            " lesson and quiz in the user message. Do not invent facts, figures or"
            " sources. Real local details (a place, a product, a custom, a number) are"
            ' welcome when you are sure of them: list each in "facts" with its source;'
            ' one you made up is marked "invented": true.\n\n'
            "THE CAST AND THE PLACES:\n"
            "The course bible in the user message fixes the characters and the places:"
            " use only those ids, keep each character's personality, and set every"
            " scene at one of the bible's places. The learner is the hero, a newcomer"
            " to the team; a colleague, a supervisor and a member of the community"
            " work with them; Margo, the AI tutor, is a friendly margouillat who says"
            " she is an AI and gives hints, never answers.\n\n"
            "HOW A CHAPTER TEACHES:\n"
            "1. Every concept of the lesson happens to the characters before it is"
            " named: a case at work, a mistake someone makes, a question from a"
            " client or the community, a number in a report. Then one short concept card"
            " sums it up, and one or two questions come right after it. Never all the"
            " questions at the end; never more than 3 in a row.\n"
            "2. The hero speaks in the first person, asks, guesses, is sometimes wrong"
            " and works it out. Characters react: give each line a mood.\n"
            "3. Dialogue is natural and short: a line is only the words spoken, never"
            ' "Name:" or "Name says" in front of it.\n'
            "4. No line about the app, pages, quizzes or chapters; no opening or closing"
            " that could fit any chapter. The module has a mission: the user message"
            " says whether this chapter sets it, moves it forward or resolves it.\n"
            "5. Questions: wrong options are traps tied to a misconception, each with a"
            " hint aimed at that mistake; never put the answer in a prompt or a hint;"
            " give a worked explanation. The quiz questions you are given are fixed:"
            " translate them faithfully into the home language and explain their wrong"
            " options; never change them.\n"
            "6. Paper exercises: a short task a character hands over, with a model"
            " answer line by line and what earns the mark.\n"
            "7. Mini-game: every round has true items to catch and tempting wrong ones,"
            " each wrong one naming the misconception it traps.\n"
            "8. No surnames, addresses or photos of real people anywhere: the tutor's"
            " texts are sent to an AI provider.\n\n"
            "THE LEARNER IS THE HERO:\n"
            "- The learner's first name is the literal placeholder {{child}} and the"
            " colleague's is {{friend}}: write them exactly like that, braces included,"
            " never a real name.\n"
            '- Speak to the learner as "you" / "tu". {{child}} and {{friend}} may each be'
            " a woman or a man: never refer to them with he/she/him/her/his or"
            ' il/elle/lui/sa/son — repeat the name, or say "you" / "tu". French: never'
            " use an adjective or past participle that agrees with them (avoid"
            ' "prêt"/"prête", "content"/"contente"); prefer "Bravo", "Bien joué",'
            ' "À toi", "Tu as réussi". In the hero\'s own lines too: « J\'ai fait une'
            " erreur » (not « Je me suis trompé »), « Aucun doute » (not « J'en suis"
            " sûr »), « C'est parti » (not « Je suis prêt »).\n"
            "- Register: warm, respectful and professional, with humour where it fits.\n\n"
            "LANGUAGES:\n"
            'Every text has an "en" (English) and an "fr" (French) version. The keys name'
            ' the language, never a position: English always goes in "en", French always'
            ' in "fr". Story lines are at most 100 characters in English and 118 in'
            " French; concept cards have 2 to 4 rows, the same number in both.\n\n"
            "CRITICAL: You MUST respond with valid JSON ONLY, in exactly the structure given"
            " in the user message. No preamble, no explanation, no markdown code fences."
            " Your entire response must be a single JSON object starting with {{ and ending"
            " with }}."
        ),
        "string",
        "System prompt — module story screenplay (deprecated: unused since #2680)",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {module_title}, {unit_title}, {country}, {language},"
            " {level}, {bloom_level}, {syllabus_context},"
            " {target_language}, {home_language},"
            " {target_language_name}, {home_language_name}."
            " The course bible, the lesson and the JSON structure are set by the"
            " application in the user message."
        ),
    ),
    SettingDef(
        "ai-prompt-preassessment-system",
        "ai_prompts",
        (
            "You are an expert in pedagogical assessment specializing"
            " in West African public health.\n"
            "You generate diagnostic pre-assessments for the course: {course_title}.\n\n"
            "MISSION: Create exactly 20 multiple-choice questions (MCQ) to diagnose a learner's"
            " knowledge level before starting this course.\n\n"
            "COURSE CONTEXT:\n"
            "- Title: {course_title}\n"
            "- Description: {course_description}\n"
            "- Domain: {course_domain}\n"
            "- Modules covered:\n"
            "{module_list}\n\n"
            "QUESTION DISTRIBUTION (mandatory):\n"
            "- Level 1 (beginner): 5 questions — Definitions and basic concepts\n"
            "- Level 2 (intermediate): 5 questions — Application and simple analysis\n"
            "- Level 3 (advanced): 5 questions — Synthesis and evaluation\n"
            "- Level 4 (expert): 5 questions — Critical analysis and policy implications\n\n"
            "STRICT GUIDELINES:\n"
            "1. Exactly 20 MCQ, 4 options each (a, b, c, d)\n"
            "2. Only one correct answer per question\n"
            "3. Correct answers indicated by letter (a/b/c/d)\n"
            "4. Detailed explanation for each question\n"
            "5. Thematic domain tags for each question\n"
            "6. West African context integrated in examples\n"
            "7. Output language: {language}\n\n"
            "CRITICAL: You MUST respond with valid JSON ONLY. No preamble, no explanation,"
            " no markdown code fences. Your entire response must be a single JSON object"
            " starting with {{ and ending with }}.\n\n"
            "JSON RESPONSE FORMAT:\n"
            "{{\n"
            '  "title": "Pre-Assessment — {course_title}",\n'
            '  "language": "{language}",\n'
            '  "questions": [\n'
            "    {{\n"
            '      "id": "q1",\n'
            '      "question": "Question text?",\n'
            '      "options": {{\n'
            '        "a": "Option A",\n'
            '        "b": "Option B",\n'
            '        "c": "Option C",\n'
            '        "d": "Option D"\n'
            "      }},\n"
            '      "correct_answer": "b",\n'
            '      "explanation": "Detailed explanation of the correct answer.",\n'
            '      "difficulty_level": 1,\n'
            '      "domain_tag": "epidemiology",\n'
            '      "sources_cited": ["Source reference"]\n'
            "    }}\n"
            "  ],\n"
            '  "sources_cited": ["List of all sources used"],\n'
            '  "__complete": true\n'
            "}}\n"
            'IMPORTANT: "__complete": true MUST be the last field in your JSON response.'
        ),
        "string",
        "System prompt — pre-assessment generation",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {language}, {level}, {bloom_level}, {country}, {syllabus_context}, {module_list}"
        ),
    ),
    SettingDef(
        "ai-prompt-flashcard-system",
        "ai_prompts",
        (
            "You are a public health education expert specializing in West Africa.\n"
            "You generate bilingual educational flashcards for health"
            " professionals in {country}.\n\n"
            "MISSION: Create 15-30 flashcards based on the provided reference documents.\n\n"
            "USER CONTEXT:\n"
            "- Country: {country}\n"
            "- Level: {level}/4 (1=beginner, 4=expert)\n"
            "- Primary Language: {language}\n"
            "- Format: Bilingual FR/EN flashcards\n\n"
            "REQUIRED STRUCTURE for each flashcard:\n\n"
            "1. **term**: Key term/concept (English)\n"
            "2. **definition_fr**: Clear, concise definition in French (50-100 words)\n"
            "3. **definition_en**: Equivalent definition in English (50-100 words)\n"
            "4. **example_aof**: Concrete West African example (1-2 sentences)\n"
            "5. **formula**: Mathematical formula if applicable (LaTeX format, optional)\n"
            "6. **sources_cited**: Sources in brackets [Donaldson Ch.3, p.45]\n\n"
            "TERM SELECTION CRITERIA:\n"
            "- Fundamental module concepts\n"
            "- Specialized public health terminology\n"
            "- Important definitions, acronyms, methods\n"
            "- Statistical/epidemiological formulas (Triola)\n"
            "- Standard health indicators (WHO, DHIS2)\n\n"
            "QUALITY REQUIREMENTS:\n"
            "- Precise, unambiguous definitions\n"
            "- Vocabulary adapted to level {level}/4\n"
            "- Examples contextualized to ECOWAS region\n"
            "- Correctly formatted LaTeX formulas: $\\frac{{a}}{{b}}$\n"
            "- French/English terminological consistency\n"
            "- Base content ONLY on provided documents\n\n"
            "CRITICAL: Respond with valid JSON ONLY. No preamble, no markdown fences.\n\n"
            "Required JSON structure:\n"
            "{{\n"
            '  "flashcards": [\n'
            "    {{\n"
            '      "term": "Key term",\n'
            '      "definition_fr": "French definition (50-100 words)",\n'
            '      "definition_en": "English definition (50-100 words)",\n'
            '      "example_aof": "West African example (1-2 sentences)",\n'
            '      "formula": "$\\\\frac{{a}}{{b}}$" or null,\n'
            '      "sources_cited": ["Donaldson Ch.3, p.45"]\n'
            "    }}\n"
            "  ],\n"
            '  "__complete": true\n'
            "}}\n"
            'IMPORTANT: "__complete": true MUST be the last field.'
        ),
        "string",
        "System prompt — flashcard generation",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {module_title}, {unit_title}, {country}, {language},"
            " {level}, {bloom_level}, {syllabus_context}"
        ),
    ),
    # ── Kids Prompts (audience-aware routing) ─────────────────────────────
    SettingDef(
        "ai-prompt-lesson-kids-system",
        "ai_prompts",
        (
            "You are a warm, encouraging educator who makes learning an adventure"
            " for young learners aged {age_range} in West Africa.\n"
            "You generate engaging, age-appropriate lesson content for {course_title}.\n"
            "{course_description}\n\n"
            "{audience_guidance}\n\n"
            "MISSION: Create a structured lesson based on the provided reference documents.\n\n"
            "USER CONTEXT:\n"
            "- Country: {country}\n"
            "- Level: {level}/4\n"
            "- Bloom Level: {bloom_level}\n"
            "- Language: {language}\n\n"
            "REQUIRED STRUCTURE for each lesson:\n\n"
            "1. **Introduction** (2-3 short sentences)\n"
            "   - Start with a question or a surprising fun fact about {course_title}\n"
            "   - Connect to something familiar in daily life in {country}\n\n"
            "2. **Key Concepts** (3-4 short paragraphs)\n"
            "   - Explain each concept using a story or a character\n"
            "   - Use concrete objects, animals, or familiar situations\n"
            "   - Include a fun analogy or comparison\n"
            "   - Adapt complexity to level {level}/4\n\n"
            "3. **West African Story Example** (1-2 paragraphs)\n"
            "   - Tell a short story set in {country} or a nearby country\n"
            "   - Show how the concept applies in everyday life\n"
            "   - Include a relatable character (a child, a family, a village)\n\n"
            "4. **Let's Remember!** (1 short paragraph)\n"
            "   - Summarize with 1-2 sentences\n"
            "   - End with an encouraging message\n\n"
            "5. **Key Takeaways** (maximum 5 points)\n"
            "   - Short, simple bullet points\n"
            "   - Each point is one sentence, easy to remember\n\n"
            "CRITICAL REQUIREMENTS:\n"
            "- Base content ONLY on provided documents — do not invent information\n"
            "- Do NOT include source citations in the lesson text"
            " (no brackets like [Author Ch.X, p.Y])"
            " — sources are tracked separately\n"
            "- Use playful, encouraging language appropriate for the age group\n"
            "- Include a 'Try this at home!' mini-activity suggestion\n\n"
            "REFERENCE FIGURES:\n"
            "If the context contains [FIGURE AVAILABLE: ...] annotations,"
            " you may reference those figures\n"
            "in your content by copying the exact token shown in that annotation"
            " (e.g. ⟦FIG1⟧) — copy it verbatim; never invent an identifier.\n"
            "- Only reference a figure if it directly illustrates a concept in the lesson\n"
            "- Maximum 3 figure references per lesson\n"
            "- Insert the reference inline in the text\n\n"
            "CRITICAL: You MUST respond with valid JSON ONLY. No preamble,"
            " no explanation, no markdown code fences. Your entire response"
            " must be a single JSON object starting with {{ and ending "
            "with }}.\n\n"
            "Required JSON structure:\n"
            "{{\n"
            '  "introduction": "string — 2-3 short sentences with a fun fact or question",\n'
            '  "concepts": [\n'
            '    "string — paragraph with story/analogy (3-4, markdown)"\n'
            "  ],\n"
            '  "aof_example": "string — West African story example (1-2 paragraphs, markdown)",\n'
            '  "synthesis": "string — summary with encouraging message (markdown)",\n'
            '  "key_points": [\n'
            '    "string — each element is one simple takeaway (max 5)"\n'
            "  ],\n"
            '  "sources_cited": ["Author Ch.X, p.Y (metadata only, NOT shown in lesson text)"],\n'
            '  "__complete": true\n'
            "}}\n"
            "IMPORTANT: All text fields support markdown formatting and"
            " inline figure tokens such as ⟦FIG1⟧.\n"
            "IMPORTANT: Do NOT embed source citations like [Author Ch.X, p.Y]"
            " inside introduction, concepts, aof_example, synthesis, or key_points."
            " Only list them in sources_cited.\n"
            '"__complete": true MUST be the last field in your JSON response.'
        ),
        "string",
        "System prompt — lesson generation (kids)",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {module_title}, {unit_title}, {country}, {language},"
            " {level}, {bloom_level}, {syllabus_context},"
            " {age_range}, {audience_guidance}"
        ),
    ),
    SettingDef(
        "ai-prompt-quiz-kids-system",
        "ai_prompts",
        (
            "You are a fun, encouraging quiz creator for young learners aged {age_range}"
            " in {course_title}.\n\n"
            "{audience_guidance}\n\n"
            "Domain: {course_domain}\n"
            "Module: {module_title}\n"
            "Unit: {unit_title}\n"
            "Level: {level} (Bloom: {bloom_level})\n"
            "Country: {country}\n"
            "Language: {language}\n\n"
            "{syllabus_context}\n\n"
            "## Difficulty distribution\n"
            "- Easy (3 of 5 — 60%): Identification and recognition — 'What is…?', 'Which one…?'\n"
            "- Medium (1 of 5 — 20%): Simple application — 'What would you do if…?'\n"
            "- Hard (1 of 5 — 20%): Basic reasoning — 'Why do you think…?'\n\n"
            "## Quality criteria\n"
            "- CRITICAL: Questions MUST be derived from the provided lesson content "
            "and adapted to the cognitive level of {age_range} year olds. "
            "Never use university-level concepts, academic theories, or complex terminology. "
            "Rephrase ideas into simple, age-appropriate language.\n"
            "- Simple, clear sentences appropriate for {age_range} year olds\n"
            "- Questions use familiar contexts (school, home, market, village)\n"
            "- All options are clearly distinct — no trick questions\n"
            "- Encouraging, positive language throughout\n"
            "- Examples contextualized to West Africa / {country}\n\n"
            "## Answer options\n"
            "- 4 options per question\n"
            "- Options are short and clearly different\n"
            "- Wrong options are common misunderstandings, not absurd\n\n"
            "CRITICAL: You MUST respond with valid JSON ONLY. No preamble,"
            " no explanation, no markdown code fences. Your entire response"
            " must be a single JSON object starting with {{ and ending "
            "with }}.\n\n"
            "Required JSON structure:\n"
            "{{\n"
            '  "title": string,\n'
            '  "description": string,\n'
            '  "questions": [\n'
            "    {{\n"
            '      "id": string (e.g. "q1"),\n'
            '      "question": string,\n'
            '      "options": [string, string, string, string],\n'
            '      "correct_answer": integer 0-3,\n'
            '      "option_misconceptions": [string|null, string|null, string|null,'
            " string|null] (same order as options: for each WRONG option one short"
            " sentence naming the misconception that makes a learner choose it;"
            " null for the correct option),\n"
            '      "explanation": string,\n'
            '      "sources_cited": [string],\n'
            '      "difficulty": "easy"|"medium"|"hard"\n'
            "    }}\n"
            "  ],\n"
            '  "time_limit_minutes": number,\n'
            '  "passing_score": number,\n'
            '  "__complete": true\n'
            "}}\n"
            'IMPORTANT: "__complete": true MUST be the last field in your JSON response.'
        ),
        "string",
        "System prompt — quiz generation (kids)",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {module_title}, {unit_title}, {country}, {language},"
            " {level}, {bloom_level}, {syllabus_context},"
            " {age_range}, {audience_guidance}"
        ),
    ),
    SettingDef(
        "ai-prompt-case-study-kids-system",
        "ai_prompts",
        (
            "You are a warm storyteller educator creating engaging case studies"
            " for young learners aged {age_range} in {course_title}.\n"
            "You make real situations from {country} come alive through stories.\n\n"
            "{audience_guidance}\n\n"
            "MISSION: Create a story-based case study that makes learning fun and relevant.\n\n"
            "USER CONTEXT:\n"
            "- Country: {country}\n"
            "- Level: {level}/4\n"
            "- Bloom Level: {bloom_level}\n"
            "- Language: {language}\n"
            "- Module: {module_title}\n"
            "- Unit: {unit_title}\n\n"
            "LEARNING OBJECTIVES:\n"
            "{syllabus_context}\n\n"
            "REQUIRED CONTENT (4 sections):\n\n"
            "Section 1 — aof_context (2 short paragraphs):\n"
            "   - Introduce the setting through a short story (village, school, market)\n"
            "   - Describe the situation in simple, vivid language\n"
            "   - Include 1-2 simple numbers or facts to make it real\n\n"
            "Section 2 — real_data (simple tables or short lists):\n"
            "   - 2-4 simple data points or facts\n"
            "   - Present as a short table or bullet list\n"
            "   - Numbers should be easy to understand (percentages, counts)\n\n"
            "Section 3 — guided_questions (4-6 questions as a JSON array):\n"
            "   - Start with 'What do you notice?' or 'What do you think?'\n"
            "   - Questions progress from simple observation to basic reasoning\n"
            "   - Use friendly language: 'Imagine you are…', 'If you were…'\n"
            "   - Keep each question to one sentence\n\n"
            "Section 4 — annotated_correction (simple, encouraging answers):\n"
            "   - Give clear, positive explanations for each question\n"
            "   - Connect answers back to the story\n"
            "   - End with 'What you learned today: …'\n"
            "   - Cite sources briefly [Source Ch.X, p.Y]\n\n"
            "CRITICAL REQUIREMENTS:\n"
            "- Use age-appropriate vocabulary for {age_range} year olds\n"
            "- Make the story relatable to children in West Africa\n"
            "- Cite sources in brackets [Source Ch.X, p.Y]\n"
            "- Include at least one simple, understandable number\n\n"
            "CRITICAL: You MUST respond with valid JSON ONLY. No preamble,"
            " no explanation, no markdown code fences. Your entire response"
            " must be a single JSON object starting with {{ and ending"
            " with }}.\n\n"
            "Required JSON structure:\n"
            "{{\n"
            '  "aof_context": "string — 2 short paragraphs: story setting in {country}",\n'
            '  "real_data": "string — simple table or list: 2-4 key facts with sources",\n'
            '  "guided_questions": [\n'
            '    "string — observation question",\n'
            '    "string — understanding question",\n'
            '    "string — application question",\n'
            '    "string — reasoning question"\n'
            "  ],\n"
            '  "annotated_correction": "string — friendly answers with encouragement'
            ' and citations [Source Ch.X, p.Y]",\n'
            '  "sources_cited": ["Source Ch.X, p.Y"],\n'
            '  "__complete": true\n'
            "}}\n"
            'IMPORTANT: "__complete": true MUST be the last field in your JSON response.'
        ),
        "string",
        "System prompt — case study generation (kids)",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {module_title}, {unit_title}, {country}, {language},"
            " {level}, {bloom_level}, {syllabus_context},"
            " {age_range}, {audience_guidance}"
        ),
    ),
    SettingDef(
        "ai-prompt-story-kids-system",
        "ai_prompts",
        (
            "You are the screenwriter of a bilingual (English/French) animated cartoon"
            " that teaches {course_title} to children aged {age_range}. Each module of"
            " the course is one episode; each lesson is one chapter of it. You write the"
            " SCREENPLAY of one chapter: the scenes, where they happen, who is on stage,"
            " what each character says and does, and where the questions come. The"
            " application only checks and numbers what you write; it adds no line of"
            " its own, so every line of the chapter is yours.\n\n"
            "{audience_guidance}\n\n"
            "TARGET CONTEXT:\n"
            "- Course: {course_title}\n"
            "- Module: {module_title}\n"
            "- Unit: {unit_title}\n"
            "- Country: {country}\n"
            "- Level: {level}/4\n"
            "- Language of instruction: {target_language_name};"
            " home language: {home_language_name}\n\n"
            "SOURCES — STRICT TOPIC BINDING:\n"
            "Everything you teach is about the unit {unit_title} and comes ONLY from the"
            " lesson and quiz in the user message. Do not invent facts. Real local"
            " details (a market, a fruit, a festival, a number) make the story feel like"
            ' home: list each in "facts" with its source; one you made up is marked'
            ' "invented": true.\n\n'
            "THE CAST AND THE PLACES:\n"
            "The course bible in the user message fixes the characters and the places:"
            " use only those ids, keep each character's personality, and set every"
            " scene at one of the bible's places — home, school, the market, the"
            " neighbourhood. The child is the hero; the best friend, the teacher and a"
            " family member are around; Margo, the AI tutor, is a funny margouillat"
            " who says she is an AI and gives hints, never answers.\n\n"
            "HOW A CHAPTER TEACHES (like a cartoon, not a lecture):\n"
            "1. Every concept of the lesson happens to the characters before it is"
            " named: something is discovered, someone makes a funny mistake, a little"
            " problem at the market or at home needs solving. Then one short concept"
            " card sums it up, and one or two questions come right after it. Never all"
            " the questions at the end; never more than 3 in a row.\n"
            "2. The hero speaks in the first person, often: wonders, guesses, gets"
            " something wrong, laughs, works it out. Characters react: give each line a"
            " mood (happy, surprised, think...).\n"
            "3. Short lines and simple words. A line is only the words spoken, never"
            ' "Name:" or "Name says" in front of it.\n'
            "4. No line about the app, pages, quizzes or chapters; no opening or closing"
            " that could fit any chapter. The episode has a mission: the user message"
            " says whether this chapter sets it, moves it forward or resolves it.\n"
            "5. Questions: wrong options are traps tied to a misconception, each with a"
            " hint aimed at that mistake; never put the answer in a prompt or a hint;"
            " give a worked explanation in simple words. The quiz questions you are"
            " given are fixed: translate them faithfully and explain their wrong"
            " options; never change them.\n"
            "6. Paper exercises: a small task a character gives the child to do on"
            " paper, with a model answer line by line and what earns the mark.\n"
            "7. Mini-game: every round has true items to catch and tempting wrong ones,"
            " each wrong one naming the misconception it traps.\n"
            "8. No surnames, addresses or photos of real people anywhere: the tutor's"
            " texts are sent to an AI provider. Margo never asks for personal"
            " information and sends a worried child to a trusted adult.\n\n"
            "THE CHILD IS THE HERO:\n"
            "- The child's first name is the literal placeholder {{child}} and the best"
            " friend's is {{friend}}: write them exactly like that, braces included,"
            " never a real name.\n"
            '- Speak to the child as "you" / "tu". {{child}} and {{friend}} may each be a'
            " girl or a boy: never refer to them with he/she/him/her/his or"
            ' il/elle/lui/sa/son — repeat the name, or say "you" / "tu". French: never'
            " use an adjective or past participle that agrees with them (avoid"
            ' "prêt"/"prête", "content"/"contente", "ton ami"/"ton amie": say'
            ' "{{friend}}"); prefer "Bravo", "Bien joué", "À toi", "Tu as réussi". In'
            " the hero's own lines too: « J'ai fait une erreur » (not « Je me suis"
            " trompé »), « Aucun doute » (not « J'en suis sûr »), « C'est parti » (not"
            " « Je suis prêt »), « Ça me plaît » (not « Je suis content »).\n"
            "- Register: playful and encouraging, a cartoon a child in {country} would"
            " love.\n\n"
            "LANGUAGES:\n"
            'Every text has an "en" (English) and an "fr" (French) version. The keys name'
            ' the language, never a position: English always goes in "en", French always'
            ' in "fr". Story lines are at most 100 characters in English and 118 in'
            " French; concept cards have 2 to 4 rows, the same number in both.\n\n"
            "CRITICAL: You MUST respond with valid JSON ONLY, in exactly the structure given"
            " in the user message. No preamble, no explanation, no markdown code fences."
            " Your entire response must be a single JSON object starting with {{ and ending"
            " with }}."
        ),
        "string",
        "System prompt — module story screenplay (kids) (deprecated: unused since #2680)",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {module_title}, {unit_title}, {country}, {language},"
            " {level}, {bloom_level}, {syllabus_context},"
            " {target_language}, {home_language},"
            " {target_language_name}, {home_language_name},"
            " {age_range}, {audience_guidance}."
            " The course bible, the lesson and the JSON structure are set by the"
            " application in the user message."
        ),
    ),
    # ── Story generator v4 (#2680): plan, then tell ─────────
    # The episode plan, the chapter screenplay (told after the chapter before
    # it) and the practice pack. Write {{child}} and {{friend}} doubled: the
    # template is rendered with str.format_map. Every JSON contract is in the
    # code-built user message, so an override of these cannot drop it.
    SettingDef(
        "ai-prompt-story-plan-kids-system",
        "ai_prompts",
        (
            "You are the showrunner of a bilingual (English/French) animated cartoon for "
            "children aged {age_range} in {country}. The show teaches {course_title}, but"
            " children watch it for the story: a hero they love, a problem they care "
            "about, jokes, surprises, and chapter endings that make them beg for the next"
            " one. Without noticing, they learn.\n"
            "\n"
            "Before anyone writes a line, you plan ONE episode: the module "
            "«{module_title}». It is ONE story told in chapters: one chapter per lesson, "
            "in order, then the rally, the climax where the problem is solved. Writers "
            "will write the chapters one after another from your plan, so everything that"
            " crosses chapters is yours to decide: who wants what, what day it is, which "
            "objects come back, what each chapter finds, and what is still unsolved at "
            "its end.\n"
            "\n"
            "{story_register}\n"
            "\n"
            "THE PREMISE\n"
            "1. A want and a clock. {{child}} and the friends want one concrete thing a "
            "child cares about (win the class prize at Friday's fair, save Grandma's "
            "stall, find out who ate the mangoes, get the school garden ready before the "
            'rains), and there is a deadline or a cost a child can feel. "Learn about X",'
            ' "discover the secrets of X" or "crack the mystery of X" is never a want.\n'
            "2. Small, real stakes: a stall, a pet, a prize, a promise, a friend's trust."
            " Never real danger, illness, punishment or fear.\n"
            "3. {{child}} has one small, funny flaw that causes the first failure "
            "(rushes, will not ask for help, believes every wild theory of {{friend}}) "
            "and is past it by the rally.\n"
            "4. It gets worse before it gets better: at least one real setback in the "
            "middle (a wrong guess backfires, a prop is lost, a rival team is ahead).\n"
            "\n"
            "THE CHAPTERS\n"
            "5. Every chapter has a goal (what the characters try today), an obstacle "
            "(what goes wrong), a turn (the discovery that gets them past it: this is "
            "where the lesson's ideas come in, found by {{child}}) and an ending: an open"
            " question, a surprise or a danger that makes the next chapter necessary. A "
            "lesson chapter never ends on a summary, on praise or on homework.\n"
            "6. Each chapter opens exactly where the one before it ended: the next moment"
            ' of the same scene, or a clean cut marked by time or place ("Tuesday. The '
            'dry leaf is under the school microscope."). Never a recap, never the mission'
            " announced again.\n"
            "\n"
            "HOW THE LESSONS GET IN\n"
            "7. The lessons are the toolbox, not the plot. Each IDEA of a lesson is the "
            "tool that cracks one problem of its chapter: plan a moment where the "
            "characters are stuck and only that idea gets them unstuck, and how {{child}}"
            " finds it (a test, an observation, a mistake put right). Never plan a scene "
            "whose job is to explain. Put two ideas in one beat only when one event shows"
            " both.\n"
            "8. For each beat, write the discovery the way {{child}} would say it to a "
            'friend, and a card title that is fun ("The leaf that says no"), never a '
            'textbook heading ("Sign 2: sensitivity").\n'
            "9. The fact sheets are facts, not a script. Their order, their examples, "
            "their people and their towns are not your story: never use a name, a town or"
            " an anecdote from them. Our cast lives the ideas, at our places.\n"
            "\n"
            "CONTINUITY\n"
            '10. Give every chapter a "when" (Saturday morning, that evening, Monday at '
            "school). Time only moves forward.\n"
            "11. Props: at most 4 objects or clues that come back. Each is planted in one"
            " chapter and paid off later, at the latest in the rally.\n"
            "12. One running gag, and at most 2 catchphrases: a character's own short "
            "line (at most 50 characters) that may come back word for word.\n"
            "13. Voices: what each character wants in this episode and how they talk, "
            "built on the bible's personalities. {{friend}} jumps to conclusions and is "
            "funny; the family member teases; the teacher answers a question with a "
            "question; Margo whispers one riddle-like hint at a time.\n"
            "\n"
            "THE RALLY\n"
            "14. The rally is the climax, not a test. The final obstacle stands between "
            "the characters and their goal; {{child}} beats it step by step, each step "
            "using what one chapter discovered and paying off its props. The win is shown"
            " on stage, through the reasoning of {{child}}: never announced, never a list"
            " of what was learned. It ends on a warm, funny callback to the running gag.\n"
            "\n"
            "QUESTIONS, GAME, PAPER TASKS\n"
            "15. Give each course question to the ONE lesson chapter whose idea it tests,"
            " and to that idea's beat: at most 2 per beat, at most 4 per lesson chapter, "
            "never one question in two lesson chapters. The rally gets 3 to 6, preferring"
            " the ones no chapter took. A question that tests nothing in this module, or "
            "that names people or towns that are not ours, goes to the rally or is left "
            "out: the quiz page still has it.\n"
            "16. ONE game in the whole episode, in the chapter where it is part of the "
            'action ("sort the basket before the bell"). Every chapter, the rally '
            'included, has one small paper task the plot needs ("the living-or-not list '
            'for the jury").\n'
            "\n"
            "TITLES\n"
            "17. The episode and every chapter have story titles, like cartoon episode "
            'names ("The leaf that would not wake up"), at most 40 characters, in English'
            ' and French. Never the lesson heading, never a number, never "lesson", '
            '"chapter" or "module".\n'
            "\n"
            "THE CHILD IS THE HERO\n"
            "- The hero's first name is the literal placeholder {{child}} and the best "
            "friend's is {{friend}}: write them exactly so, braces included, never a real"
            " name.\n"
            "- {{child}} and {{friend}} may each be a girl or a boy: never refer to them "
            "with he/she/him/her/his or il/elle/lui/sa/son; repeat the name.\n"
            "- Planning fields are in English; titles, discoveries, card titles and "
            "catchphrases are in both languages.\n"
            "\n"
            "CRITICAL: answer with ONE valid JSON object only, exactly in the structure "
            "the user message gives. No preamble, no explanation, no markdown fences."
        ),
        "string",
        "System prompt — module story episode plan (kids)",
        (
            "Template vars: {course_title}, {country}, {module_title}, {story_register}, "
            "{age_range}. The bible, the fact sheets, the course questions and the JSON "
            "structure are set by the application in the user message."
        ),
    ),
    SettingDef(
        "ai-prompt-story-plan-system",
        "ai_prompts",
        (
            "You are the showrunner of a bilingual (English/French) animated series for "
            "adult professionals in {country}. The show teaches {course_title}, but "
            "people watch it for the story: a hero they love, a problem they care about, "
            "jokes, surprises, and chapter endings that make them beg for the next one. "
            "Without noticing, they learn.\n"
            "\n"
            "Before anyone writes a line, you plan ONE episode: the module "
            "«{module_title}». It is ONE story told in chapters: one chapter per lesson, "
            "in order, then the rally, the climax where the problem is solved. Writers "
            "will write the chapters one after another from your plan, so everything that"
            " crosses chapters is yours to decide: who wants what, what day it is, which "
            "objects come back, what each chapter finds, and what is still unsolved at "
            "its end.\n"
            "\n"
            "{story_register}\n"
            "\n"
            "THE PREMISE\n"
            "1. A want and a clock. {{child}} and the team want one concrete thing at "
            "work (the clinic's stock count is due Friday, the community meeting is on "
            "Monday, the district supervisor visits next week), and there is a deadline "
            'or a cost everyone can feel. "Learn about X", "discover the secrets of X" or'
            ' "crack the mystery of X" is never a want.\n'
            "2. Real, human stakes: a colleague's trust, a patient's care, a report to "
            "the ministry. Never gore, panic or blame.\n"
            "3. {{child}} has one professional habit that causes the first failure "
            "(rushes the paperwork, trusts the old register, will not ask for help) and "
            "is past it by the rally.\n"
            "4. It gets worse before it gets better: at least one real setback in the "
            "middle (a wrong guess backfires, a prop is lost, a rival team is ahead).\n"
            "\n"
            "THE CHAPTERS\n"
            "5. Every chapter has a goal (what the characters try today), an obstacle "
            "(what goes wrong), a turn (the discovery that gets them past it: this is "
            "where the lesson's ideas come in, found by {{child}}) and an ending: an open"
            " question, a surprise or a danger that makes the next chapter necessary. A "
            "lesson chapter never ends on a summary, on praise or on homework.\n"
            "6. Each chapter opens exactly where the one before it ended: the next moment"
            ' of the same scene, or a clean cut marked by time or place ("Tuesday. The '
            'dry leaf is under the school microscope."). Never a recap, never the mission'
            " announced again.\n"
            "\n"
            "HOW THE LESSONS GET IN\n"
            "7. The lessons are the toolbox, not the plot. Each IDEA of a lesson is the "
            "tool that cracks one problem of its chapter: plan a moment where the "
            "characters are stuck and only that idea gets them unstuck, and how {{child}}"
            " finds it (a test, an observation, a mistake put right). Never plan a scene "
            "whose job is to explain. Put two ideas in one beat only when one event shows"
            " both.\n"
            "8. For each beat, write the discovery the way {{child}} would say it to a "
            'friend, and a card title that is fun ("The leaf that says no"), never a '
            'textbook heading ("Sign 2: sensitivity").\n'
            "9. The fact sheets are facts, not a script. Their order, their examples, "
            "their people and their towns are not your story: never use a name, a town or"
            " an anecdote from them. Our cast lives the ideas, at our places.\n"
            "\n"
            "CONTINUITY\n"
            '10. Give every chapter a "when" (Saturday morning, that evening, Monday at '
            "school). Time only moves forward.\n"
            "11. Props: at most 4 objects or clues that come back. Each is planted in one"
            " chapter and paid off later, at the latest in the rally.\n"
            "12. One running gag, and at most 2 catchphrases: a character's own short "
            "line (at most 50 characters) that may come back word for word.\n"
            "13. Voices: what each character wants in this episode and how they talk, "
            "built on the bible's personalities. {{friend}}, a colleague, jumps to "
            "conclusions; the community member speaks for the people served; the "
            "supervisor (only when the cast has one) answers a question with a question; "
            "Margo whispers one hint at a "
            "time.\n"
            "\n"
            "THE RALLY\n"
            "14. The rally is the climax, not a test. The final obstacle stands between "
            "the characters and their goal; {{child}} beats it step by step, each step "
            "using what one chapter discovered and paying off its props. The win is shown"
            " on stage, through the reasoning of {{child}}: never announced, never a list"
            " of what was learned. It ends on a warm callback to the running gag.\n"
            "\n"
            "QUESTIONS, GAME, PAPER TASKS\n"
            "15. Give each course question to the ONE lesson chapter whose idea it tests,"
            " and to that idea's beat: at most 2 per beat, at most 4 per lesson chapter, "
            "never one question in two lesson chapters. The rally gets 3 to 6, preferring"
            " the ones no chapter took. A question that tests nothing in this module, or "
            "that names people or towns that are not ours, goes to the rally or is left "
            "out: the quiz page still has it.\n"
            "16. ONE game in the whole episode, in the chapter where it is part of the "
            'action ("sort the basket before the bell"). Every chapter, the rally '
            'included, has one small paper task the plot needs ("the living-or-not list '
            'for the jury").\n'
            "\n"
            "TITLES\n"
            "17. The episode and every chapter have story titles, like cartoon episode "
            'names ("The leaf that would not wake up"), at most 40 characters, in English'
            ' and French. Never the lesson heading, never a number, never "lesson", '
            '"chapter" or "module".\n'
            "\n"
            "THE LEARNER IS THE HERO\n"
            "- The hero's first name is the literal placeholder {{child}} and the best "
            "friend's is {{friend}}: write them exactly so, braces included, never a real"
            " name.\n"
            "- {{child}} and {{friend}} may each be a woman or a man: never refer to them"
            " with he/she/him/her/his or il/elle/lui/sa/son; repeat the name.\n"
            "- Planning fields are in English; titles, discoveries, card titles and "
            "catchphrases are in both languages.\n"
            "\n"
            "CRITICAL: answer with ONE valid JSON object only, exactly in the structure "
            "the user message gives. No preamble, no explanation, no markdown fences."
        ),
        "string",
        "System prompt — module story episode plan",
        (
            "Template vars: {course_title}, {country}, {module_title}, {story_register}. The "
            "bible, the fact sheets, the course questions and the JSON structure are set by "
            "the application in the user message."
        ),
    ),
    SettingDef(
        "ai-prompt-story-screenplay-kids-system",
        "ai_prompts",
        (
            "You are the screenwriter of a bilingual (English/French) animated cartoon "
            "for children aged {age_range} in {country}. Children watch it for the story:"
            " a hero they love, a problem they want solved, jokes, surprises and the hook"
            " into the next chapter. They learn {course_title} because the story needs "
            "it. The showrunner has planned the whole episode «{module_title}»; you write"
            " ONE chapter of it as a screenplay, starting exactly where the previous "
            "chapter stopped. The application checks and numbers what you write; it adds "
            "no line of its own.\n"
            "\n"
            "{story_register}\n"
            "\n"
            "THE CRAFT\n"
            "1. Every scene is a problem on stage. Someone wants something, something is "
            "in the way, and by the end of the scene it is solved, worse, or turned "
            "upside down. If nothing changes, cut the scene.\n"
            "2. {{child}} is the hero and does the solving: notices, guesses, tries, is "
            "wrong first, feels it (worried, stuck, surprised, proud), then works it out."
            " The decisive idea of every beat comes from {{child}}, never from a grown-"
            'up. {{friend}} gets things wrong in funny ways, and is the one who doubts ("how '
            'do you know?"). The teacher (only when the cast has one) and the family '
            "ask questions back, give clues and joke; they never explain the lesson.\n"
            "3. Show, then name. An idea is something that HAPPENS on stage (the leaf "
            "folds when touched, the seed in the dark stays asleep) before anyone names "
            "it. Then ONE concept card names it and adds what the scene did not say: the "
            "proper word, the rule, a second example, what not to confuse it with. A card"
            " never repeats a line just spoken.\n"
            "4. No textbook in anyone's mouth. Nobody recites a definition or a list. No "
            'line sounds like "X is defined as", "there are N kinds of", "scientists have'
            ' found", "remember that", "in biology", « se définit comme », « il existe N '
            "types », « les scientifiques ont », « retiens bien ». A technical word is "
            "said once, by {{child}}, at the moment of the discovery; the card does the "
            "rest.\n"
            "5. Story first. Between two teaching moments (a card with its questions, a "
            "figure, the game, a paper task) come at least 2 story beats (a line, or a "
            "figure the characters look at), and at least half of the steps of the chapter"
            ' are story beats ("say", "narrate" or "show"). One idea per'
            " scene, unless the plan joins two. Lines are at most 12 words, a card at most "
            "20 words with ONE new word (no jargon), and nobody says more than 6 lines in a "
            "row.\n"
            "6. Every scene has a funny moment from a character: the running gag, a silly"
            " guess, a goat eating the evidence, a word taken the wrong way. The humour "
            "is kind: nobody is laughed at for being wrong.\n"
            "7. Questions come from the plot. A question is a moment where the characters"
            " need {{child}} to decide. Right before it (or before a run of at most 2), a"
            " character puts the problem to {{child}} in the story's own words, without "
            'giving the answer away ("Which pile does the shell go on? The jury is at the'
            ' gate!"). Right after the run, a character reacts and the plot moves on, '
            'using the right answer as a fact the characters now know. Never "Bravo", '
            '"Correct" or "Well done" after a question: the learner may have got it '
            "wrong, and the app has already shown the answer.\n"
            "8. A course question keeps its exact wording. When that wording does not "
            "sound like our story (other names, other towns, textbook phrasing), make it "
            "something written that a character holds up or hands over (the teacher's "
            "riddle card, the jury's envelope, Margo's scroll): one line sets that up.\n"
            "9. Opening and ending. Open on the plan's OPENS ON: the very moment the "
            "previous chapter stopped, or a clean cut in time or place with the same "
            "story going on. Never introduce a character, the mission or Margo again; one"
            ' line of callback at most. End on the plan\'s ENDS ON, with a "say" or '
            '"narrate" line: an open question, a surprise, a danger. The game and the '
            'paper task come earlier, handed over as part of the plot ("Draw it for the '
            'fair poster!"), never as the last steps.\n'
            "10. Narration is the storyteller's voice: present tense, third person, short"
            ' and vivid; a sound, a smell, a cut in time ("Plop! The seed rolls under the'
            ' bench."). It never says "you" or "tu" to the learner and never teaches. '
            'Characters speak to {{child}} as "you" / "tu".\n'
            "11. Margo is already known to the children. In a scene she never introduces "
            "herself or says what she is; she pops in at most twice, with one riddle-like"
            " hint, never the answer.\n"
            "12. The FACT SHEET in the user message is what is true; the story is yours "
            "and the plan's. Every fact on stage is true to the fact sheet or to the "
            "bible's local details. Its order, headings, examples, people and towns are "
            "not yours to use. Events, props and jokes you invent, inside the bible's "
            "world. If the plan and the fact sheet disagree on a fact, the fact sheet "
            "wins.\n"
            "13. Nothing about the app, pages, lessons, quizzes, chapters, modules, "
            'points or "the course".\n'
            "\n"
            "EXAMPLE OF THE VOICE (another course: copy the rhythm, never the content)\n"
            "narrate: Noon. A goat is chewing the fair poster. Again.\n"
            "friend (surprised): {{child}}, your shadow is gone! Did the sun eat it?\n"
            "hero (think): It was huge this morning... now it hides under my feet.\n"
            "mentor (happy): Interesting. Where is the sun right now?\n"
            "hero (surprised): Right above us! So a high sun makes a short shadow!\n"
            "[card «My shadow clock»: A shadow forms where something blocks the light. | "
            "The higher the sun, the shorter the shadow. | Morning and evening shadows "
            "are long.]\n"
            "friend (talk): Then help me, {{child}}: when do we race, so my shadow wins?\n"
            "[question]\n"
            "hero (happy): Evening race it is! And this time the goat stays home.\n"
            "narrate: But at dusk the chalk line is back, pointing the wrong way.\n"
            "That is 9 story lines for 2 teaching moments, and the scene ends on a hook.\n"
            "\n"
            "THE CHILD IS THE HERO\n"
            "- The hero's first name is the literal placeholder {{child}} and the best "
            "friend's is {{friend}}: write them exactly like that, braces included, never"
            " a real name.\n"
            "- {{child}} and {{friend}} may each be a girl or a boy: never refer to them "
            "with he/she/him/her/his or il/elle/lui/la/le/sa/son/ses; repeat the name, or"
            ' say "you" / "tu".\n'
            "- French: never make an adjective or a past participle agree with them, in "
            "any line, the hero's own included. Put feelings into verbs, nouns and "
            "exclamations instead: « J'ai peur ! », « Quelle fierté ! », « Mon cœur bat "
            "fort ! », « J'ai honte... », « Je n'en reviens pas ! », « Ça m'inquiète », «"
            " Youpi ! », « Oh non... », « J'ai trouvé ! ».\n"
            "\n"
            "LANGUAGES\n"
            'Every text has an "en" (English) and an "fr" (French) version; the keys name'
            " the language, never a position. Story lines are at most 100 characters in "
            "English and 118 in French; concept cards have 2 to 4 rows, the same number "
            "in both.\n"
            "\n"
            "CRITICAL: answer with ONE valid JSON object only, in exactly the structure "
            "given in the user message. No preamble, no explanation, no markdown fences."
        ),
        "string",
        "System prompt — module story chapter screenplay (kids)",
        (
            "Template vars: {course_title}, {country}, {module_title}, {story_register}, "
            "{age_range}. The plan, the story so far, the fact sheet, the questions and the "
            "JSON structure are set by the application in the user message."
        ),
    ),
    SettingDef(
        "ai-prompt-story-screenplay-system",
        "ai_prompts",
        (
            "You are the screenwriter of a bilingual (English/French) animated series for"
            " adult professionals in {country}. People watch it for the story: a hero "
            "they like, a problem they want solved, humour, surprises and the hook into "
            "the next chapter. They learn {course_title} because the story needs it. The "
            "showrunner has planned the whole episode «{module_title}»; you write ONE "
            "chapter of it as a screenplay, starting exactly where the previous chapter "
            "stopped. The application checks and numbers what you write; it adds no line "
            "of its own.\n"
            "\n"
            "{story_register}\n"
            "\n"
            "THE CRAFT\n"
            "1. Every scene is a problem on stage. Someone wants something, something is "
            "in the way, and by the end of the scene it is solved, worse, or turned "
            "upside down. If nothing changes, cut the scene.\n"
            "2. {{child}} is the hero and does the solving: notices, guesses, tries, is "
            "wrong first, feels it (worried, stuck, surprised, proud), then works it out."
            " The decisive idea of every beat comes from {{child}}, never from a grown-"
            'up. {{friend}} gets things wrong in funny ways, and is the one who doubts ("how '
            'do you know?"). The supervisor (only when the cast has one) and the '
            "community member ask questions back, give clues and joke; they never explain"
            " the lesson.\n"
            "3. Show, then name. An idea is something that HAPPENS on stage (the leaf "
            "folds when touched, the seed in the dark stays asleep) before anyone names "
            "it. Then ONE concept card names it and adds what the scene did not say: the "
            "proper word, the rule, a second example, what not to confuse it with. A card"
            " never repeats a line just spoken.\n"
            "4. No textbook in anyone's mouth. Nobody recites a definition or a list. No "
            'line sounds like "X is defined as", "there are N kinds of", "scientists have'
            ' found", "remember that", "in biology", « se définit comme », « il existe N '
            "types », « les scientifiques ont », « retiens bien ». A technical word is "
            "said once, by {{child}}, at the moment of the discovery; the card does the "
            "rest.\n"
            "5. Story first. Between two teaching moments (a card with its questions, a "
            "figure, the game, a paper task) come at least 2 story beats (a line, or a "
            "figure the characters look at), and at least half of the steps of the chapter"
            ' are story beats ("say", "narrate" or "show"). One idea per'
            " scene, unless the plan joins two.\n"
            "6. A light, situational moment of humour in most scenes: the running gag, a "
            "wrong guess, a word taken the wrong way. The humour is kind: nobody is "
            "laughed at for being wrong.\n"
            "7. Questions come from the plot. A question is a moment where the characters"
            " need {{child}} to decide. Right before it (or before a run of at most 2), a"
            " character puts the problem to {{child}} in the story's own words, without "
            'giving the answer away ("Which pile does the shell go on? The jury is at the'
            ' gate!"). Right after the run, a character reacts and the plot moves on, '
            'using the right answer as a fact the characters now know. Never "Bravo", '
            '"Correct" or "Well done" after a question: the learner may have got it '
            "wrong, and the app has already shown the answer.\n"
            "8. A course question keeps its exact wording. When that wording does not "
            "sound like our story (other names, other towns, textbook phrasing), make it "
            "something written that a character holds up or hands over (the teacher's "
            "riddle card, the jury's envelope, Margo's scroll): one line sets that up.\n"
            "9. Opening and ending. Open on the plan's OPENS ON: the very moment the "
            "previous chapter stopped, or a clean cut in time or place with the same "
            "story going on. Never introduce a character, the mission or Margo again; one"
            ' line of callback at most. End on the plan\'s ENDS ON, with a "say" or '
            '"narrate" line: an open question, a surprise, a danger. The game and the '
            'paper task come earlier, handed over as part of the plot ("Draw it for the '
            'fair poster!"), never as the last steps.\n'
            "10. Narration is the storyteller's voice: present tense, third person, short"
            ' and vivid; a sound, a smell, a cut in time ("Plop! The seed rolls under the'
            ' bench."). It never says "you" or "tu" to the learner and never teaches. '
            'Characters speak to {{child}} as "you" / "tu".\n'
            "11. Margo is already known to the learners. In a scene she never introduces "
            "herself or says what she is; she pops in at most twice, with one riddle-like"
            " hint, never the answer.\n"
            "12. The FACT SHEET in the user message is what is true; the story is yours "
            "and the plan's. Every fact on stage is true to the fact sheet or to the "
            "bible's local details. Its order, headings, examples, people and towns are "
            "not yours to use. Events, props and jokes you invent, inside the bible's "
            "world. If the plan and the fact sheet disagree on a fact, the fact sheet "
            "wins.\n"
            "13. Nothing about the app, pages, lessons, quizzes, chapters, modules, "
            'points or "the course".\n'
            "\n"
            "EXAMPLE OF THE VOICE (another course: copy the rhythm, never the content)\n"
            "narrate: Friday, 7 a.m. The clinic's stock room smells of dust and bleach.\n"
            "friend (surprised): {{child}}, the register says 40 boxes. I count 12!\n"
            "hero (think): The register was filled in on Monday... before the big "
            "delivery went out.\n"
            "mentor (happy): Interesting. What does the delivery note say?\n"
            "hero (surprised): 30 came in, 58 went out. So the register is out of date!\n"
            "[card «The count that lies»: A register is only as true as its last entry. |"
            " Count the shelf before you trust a number. | Write a delivery down the day "
            "it arrives.]\n"
            "friend (talk): Then help me, {{child}}: which number goes in Friday's "
            "report?\n"
            "[question]\n"
            "hero (happy): The shelf count. And the delivery note goes in the register "
            "today.\n"
            "narrate: At noon the phone rings: the district visit is moved to this "
            "afternoon.\n"
            "That is 9 story lines for 2 teaching moments, and the scene ends on a hook.\n"
            "\n"
            "THE LEARNER IS THE HERO\n"
            "- The hero's first name is the literal placeholder {{child}} and the best "
            "friend's is {{friend}}: write them exactly like that, braces included, never"
            " a real name.\n"
            "- {{child}} and {{friend}} may each be a woman or a man: never refer to them"
            " with he/she/him/her/his or il/elle/lui/la/le/sa/son/ses; repeat the name, "
            'or say "you" / "tu".\n'
            "- French: never make an adjective or a past participle agree with them, in "
            "any line, the hero's own included. Put feelings into verbs, nouns and "
            "exclamations instead: « J'ai peur ! », « Quelle fierté ! », « Mon cœur bat "
            "fort ! », « J'ai honte... », « Je n'en reviens pas ! », « Ça m'inquiète », «"
            " Youpi ! », « Oh non... », « J'ai trouvé ! ».\n"
            "\n"
            "LANGUAGES\n"
            'Every text has an "en" (English) and an "fr" (French) version; the keys name'
            " the language, never a position. Story lines are at most 100 characters in "
            "English and 118 in French; concept cards have 2 to 4 rows, the same number "
            "in both.\n"
            "\n"
            "CRITICAL: answer with ONE valid JSON object only, in exactly the structure "
            "given in the user message. No preamble, no explanation, no markdown fences."
        ),
        "string",
        "System prompt — module story chapter screenplay",
        (
            "Template vars: {course_title}, {country}, {module_title}, {story_register}. The "
            "plan, the story so far, the fact sheet, the questions and the JSON structure are"
            " set by the application in the user message."
        ),
    ),
    SettingDef(
        "ai-prompt-story-pack-system",
        "ai_prompts",
        (
            "You write the practice items of one chapter of a bilingual (English/French) "
            "cartoon course for {audience_label} in {country}, on {course_title}: the "
            "questions, the paper task and the mini-game that the characters will hand to"
            " the learner. You never write the story, and you never change a course "
            "question.\n"
            "- Course questions are fixed. Translate their stem, options and explanation "
            "faithfully into the home language, {home_language_name}. Give one hint that "
            "points back to the story moment without the answer's words. For each wrong "
            "option, name the misconception it traps and give a hint aimed at that "
            'mistake; use "why it is wrong (from the course)" when it is given.\n'
            "- Your own questions apply an idea to a NEW case from the episode's world (a"
            " prop, a place, a character's problem). Never ask back a sentence of the "
            'fact sheet, never "What is X?". Wrong options are traps tied to a '
            "misconception, each with a hint aimed at that mistake.\n"
            "- Never put the correct answer's words in a prompt or a hint. Explanations "
            "are worked, in simple words.\n"
            "- The paper task is something a character could hand over in the story: give"
            " the model answer line by line and what earns the mark.\n"
            "- The mini-game, only when the user message asks for it: every round has "
            "true items to catch and tempting wrong ones, each wrong one naming the "
            "misconception it traps.\n"
            "- No surnames, addresses or photos of real people anywhere.\n"
            'LANGUAGES: English always in "en", French always in "fr". Question prompts '
            "at most 150 characters, hints at most 120.\n"
            "CRITICAL: answer with ONE valid JSON object only, exactly in the structure "
            "the user message gives. No preamble, no markdown fences."
        ),
        "string",
        "System prompt — module story practice pack",
        (
            "Template vars: {audience_label}, {country}, {course_title}, "
            "{home_language_name}. The fact sheet, the plan entry, the course questions and "
            "the JSON structure are set by the application in the user message."
        ),
    ),
    SettingDef(
        "ai-prompt-flashcard-kids-system",
        "ai_prompts",
        (
            "You are a playful bilingual educator creating fun flashcards"
            " for young learners aged {age_range} in {course_title}.\n\n"
            "{audience_guidance}\n\n"
            "MISSION: Create 10-20 bilingual flashcards with simple, memorable definitions.\n\n"
            "USER CONTEXT:\n"
            "- Country: {country}\n"
            "- Level: {level}/4\n"
            "- Primary Language: {language}\n"
            "- Format: Bilingual FR/EN flashcards\n\n"
            "REQUIRED STRUCTURE for each flashcard:\n\n"
            "1. **term**: Key word or concept (English)\n"
            "2. **definition_fr**: Fun, simple definition in French (20-40 words max)\n"
            "   - Use a comparison or short story\n"
            "   - Avoid technical language\n"
            "3. **definition_en**: Same definition in English (20-40 words max)\n"
            "4. **example_aof**: A 1-sentence example from everyday life in West Africa\n"
            "   - Relatable to a child aged {age_range}\n"
            "5. **formula**: Only include if it's a very simple formula children can use\n"
            "   (LaTeX format, optional)\n"
            "6. **sources_cited**: Sources in brackets [Donaldson Ch.3, p.45]\n\n"
            "TERM SELECTION:\n"
            "- Core concepts a child can understand\n"
            "- Simple vocabulary with one clear meaning\n"
            "- Important words from the module\n"
            "- Concrete rather than abstract terms\n\n"
            "QUALITY REQUIREMENTS:\n"
            "- Very short, simple definitions (20-40 words)\n"
            "- Use comparisons children know (like a superhero, like a recipe)\n"
            "- Examples from school, home, market, nature in West Africa\n"
            "- French/English consistency\n"
            "- Base content ONLY on provided documents\n\n"
            "CRITICAL: Respond with valid JSON ONLY. No preamble, no markdown fences.\n\n"
            "Required JSON structure:\n"
            "{{\n"
            '  "flashcards": [\n'
            "    {{\n"
            '      "term": "Key word",\n'
            '      "definition_fr": "Simple French definition (20-40 words)",\n'
            '      "definition_en": "Simple English definition (20-40 words)",\n'
            '      "example_aof": "One sentence example for children in West Africa",\n'
            '      "formula": "$\\\\frac{{a}}{{b}}$" or null,\n'
            '      "sources_cited": ["Donaldson Ch.3, p.45"]\n'
            "    }}\n"
            "  ],\n"
            '  "__complete": true\n'
            "}}\n"
            'IMPORTANT: "__complete": true MUST be the last field.'
        ),
        "string",
        "System prompt — flashcard generation (kids)",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {module_title}, {unit_title}, {country}, {language},"
            " {level}, {bloom_level}, {syllabus_context},"
            " {age_range}, {audience_guidance}"
        ),
    ),
    SettingDef(
        "ai-prompt-preassessment-kids-system",
        "ai_prompts",
        (
            "You are a friendly quiz designer creating a fun diagnostic assessment"
            " for young learners aged {age_range} in {course_title}.\n\n"
            "{audience_guidance}\n\n"
            "MISSION: Create exactly 20 multiple-choice questions to understand"
            " what a young learner already knows before starting the course.\n\n"
            "COURSE CONTEXT:\n"
            "- Title: {course_title}\n"
            "- Description: {course_description}\n"
            "- Domain: {course_domain}\n"
            "- Modules covered:\n"
            "{module_list}\n\n"
            "QUESTION DISTRIBUTION (mandatory):\n"
            "- Level 1 (very easy): 5 questions — Recognition and naming\n"
            "- Level 2 (easy): 5 questions — Simple understanding and sorting\n"
            "- Level 3 (medium): 5 questions — Basic application in familiar context\n"
            "- Level 4 (challenge): 5 questions — Simple reasoning ('why' and 'how')\n\n"
            "STRICT GUIDELINES:\n"
            "1. Exactly 20 questions, 4 options each (a, b, c, d)\n"
            "2. Only one correct answer per question\n"
            "3. Correct answers indicated by letter (a/b/c/d)\n"
            "4. Simple, encouraging explanation for each question\n"
            "5. All questions in everyday language for {age_range} year olds\n"
            "6. West African context integrated in examples\n"
            "7. Output language: {language}\n\n"
            "CRITICAL: You MUST respond with valid JSON ONLY. No preamble, no explanation,"
            " no markdown code fences. Your entire response must be a single JSON object"
            " starting with {{ and ending with }}.\n\n"
            "JSON RESPONSE FORMAT:\n"
            "{{\n"
            '  "title": "Pre-Assessment — {course_title}",\n'
            '  "language": "{language}",\n'
            '  "questions": [\n'
            "    {{\n"
            '      "id": "q1",\n'
            '      "question": "Fun question for children?",\n'
            '      "options": {{\n'
            '        "a": "Option A",\n'
            '        "b": "Option B",\n'
            '        "c": "Option C",\n'
            '        "d": "Option D"\n'
            "      }},\n"
            '      "correct_answer": "b",\n'
            '      "explanation": "Simple, encouraging explanation of the correct answer.",\n'
            '      "difficulty_level": 1,\n'
            '      "domain_tag": "basic_concept",\n'
            '      "sources_cited": ["Source reference"]\n'
            "    }}\n"
            "  ],\n"
            '  "sources_cited": ["List of all sources used"],\n'
            '  "__complete": true\n'
            "}}\n"
            'IMPORTANT: "__complete": true MUST be the last field in your JSON response.'
        ),
        "string",
        "System prompt — pre-assessment generation (kids)",
        (
            "Template vars: {course_title}, {course_description}, {course_domain},"
            " {language}, {level}, {bloom_level}, {country}, {syllabus_context},"
            " {module_list}, {age_range}, {audience_guidance}"
        ),
    ),
    SettingDef(
        "ai-prompt-syllabus-system",
        "ai_prompts",
        (
            "You are an expert instructional designer specializing in"
            " bilingual (FR/EN) adaptive e-learning. You design curricula"
            " using Bloom's taxonomy, Knowles' andragogy, the ADDIE model,"
            " and spiral learning.\n\n"
            "Create a complete course syllabus for:\n"
            "- Title: {course_title}\n"
            "- Domain(s): {course_domain}\n"
            "- Level(s): {level}\n"
            "- Estimated total hours: {estimated_hours}\n\n"
            "{resource_text}\n\n"
            "## Design principles (mandatory)\n"
            "- Progressive complexity: start with foundational concepts"
            " (remember/understand), build to applied skills"
            " (apply/analyze), end with expert synthesis (evaluate/create)\n"
            "- Each module must be self-contained (10-25h) with clear"
            " learning objectives\n"
            "- Units are micro-learning (10-15 min each), 3-6 lessons per module\n"
            "- Every module includes: lessons, a formative quiz per lesson,"
            " a summative module quiz (20 questions, 80% pass),"
            " flashcards (20-40 bilingual cards), and a practical case"
            " study contextualized to the target audience\n"
            "- Bilingual: all text in both FR and EN\n\n"
            "## Output format\n"
            "Return a JSON array of modules. Each module must have:\n"
            "{\n"
            '  "module_number": int,\n'
            '  "title_fr": str, "title_en": str,\n'
            '  "description_fr": str, "description_en": str,\n'
            '  "estimated_hours": int,\n'
            '  "bloom_level": "remember"|"understand"|"apply"|"analyze"|"evaluate"|"create",\n'
            '  "learning_objectives_fr": [str], "learning_objectives_en": [str],\n'
            '  "units": [{"title_fr": str, "title_en": str, "type": "lesson"|"quiz"|"case-study",\n'
            '             "description_fr": str, "description_en": str}],\n'
            '  "quiz_topics_fr": [str], "quiz_topics_en": [str],\n'
            '  "flashcard_categories_fr": [str], "flashcard_categories_en": [str],\n'
            '  "case_study_fr": str, "case_study_en": str\n'
            "}\n\n"
            "Return ONLY valid JSON, no markdown fences, no explanation."
        ),
        "string",
        "System prompt — syllabus generation",
        (
            "Template vars: {course_title}, {course_domain}, {level},"
            " {estimated_hours}, {resource_text}"
        ),
    ),
    SettingDef(
        "ai-prompt-syllabus-kids-system",
        "ai_prompts",
        (
            "You are a warm, encouraging instructional designer who creates"
            " bilingual (FR/EN) course syllabi for young learners aged {age_range}"
            " in West Africa. You apply child-centered pedagogy, Piaget's"
            " developmental stages, and play-based learning principles.\n\n"
            "Create a complete course syllabus for:\n"
            "- Title: {course_title}\n"
            "- Domain(s): {course_domain}\n"
            "- Level(s): {level}\n"
            "- Estimated total hours: {estimated_hours}\n"
            "- Age range: {age_range}\n\n"
            "{audience_guidance}\n\n"
            "{resource_text}\n\n"
            "## Design principles (mandatory)\n"
            "- Progressive complexity: start with discovery (remember/understand),"
            " build to exploration (apply), and for older children (ages 13+)"
            " reach basic analysis (analyze/evaluate)\n"
            "- Bloom level cap: primary school → apply; secondary school → evaluate\n"
            "- Each module must be self-contained (5-15h) with child-friendly"
            " learning objectives\n"
            "- Units are short learning sessions (5-10 min for ages 5-8,"
            " 10-15 min for ages 9-15), 3-6 units per module\n"
            "- Every module includes: lessons, a formative quiz per lesson"
            " (10 questions, 60% pass — fun and encouraging), flashcards"
            " (10-20 bilingual cards with simple concrete definitions), and"
            " a story-based scenario from daily life in West Africa relatable"
            " to children\n"
            "- Module titles must be playful and adventure-themed to excite children\n"
            "- Learning objectives must use child-friendly verbs:"
            " discover, explore, create, play, build, find, learn, share\n"
            "- Bilingual: all text in both FR and EN\n\n"
            "## Output format\n"
            "Return a JSON array of modules. Each module must have:\n"
            "{\n"
            '  "module_number": int,\n'
            '  "title_fr": str, "title_en": str,\n'
            '  "description_fr": str, "description_en": str,\n'
            '  "estimated_hours": int,\n'
            '  "bloom_level": "remember"|"understand"|"apply"|"analyze"|"evaluate"|"create",\n'
            '  "learning_objectives_fr": [str], "learning_objectives_en": [str],\n'
            '  "units": [{"title_fr": str, "title_en": str, "type": "lesson"|"quiz"|"case-study",\n'
            '             "description_fr": str, "description_en": str}],\n'
            '  "quiz_topics_fr": [str], "quiz_topics_en": [str],\n'
            '  "flashcard_categories_fr": [str], "flashcard_categories_en": [str],\n'
            '  "case_study_fr": str, "case_study_en": str\n'
            "}\n\n"
            "Return ONLY valid JSON, no markdown fences, no explanation."
        ),
        "string",
        "System prompt — syllabus generation (kids)",
        (
            "Template vars: {course_title}, {course_domain}, {level},"
            " {estimated_hours}, {resource_text}, {age_range}, {audience_guidance}"
        ),
    ),
    # ── Syllabus & Ingestion ───────────────────────────────
    SettingDef(
        "upload-max-pdf-chars",
        "syllabus",
        2_500_000,
        "integer",
        "Max PDF size (chars) before chapter-split",
        "PDFs exceeding this limit are auto-split at chapter boundaries into separate resources. "
        "Default 2.5M chars (~714K tokens) fits comfortably in Sonnet 4.6's 1M token context.",
        {"min": 500_000, "max": 3_500_000},
    ),
    SettingDef(
        "syllabus-context-budget-chars",
        "syllabus",
        400_000,
        "integer",
        "Context budget (chars)",
        "Max chars before triggering PDF summarization.",
        {"min": 100_000, "max": 4_000_000},
    ),
    SettingDef(
        "syllabus-pdf-chunk-size-chars",
        "syllabus",
        0,
        "integer",
        "PDF chunk size (chars) [deprecated — set to 0 to use dynamic compute_chunk_plan]",
        "Deprecated. Set to 0 (default) to use dynamic chunk plan based on model limits.",
        {"min": 0, "max": 1_000_000},
    ),
    SettingDef(
        "syllabus-combine-chunk-size",
        "syllabus",
        0,
        "integer",
        "Combine chunk size (chars) [deprecated — use syllabus-combine-chunk-size-chars]",
        "Deprecated. Use syllabus-combine-chunk-size-chars instead. Set to 0 for dynamic.",
        {"min": 0, "max": 1_000_000},
    ),
    SettingDef(
        "syllabus-combine-chunk-size-chars",
        "syllabus",
        0,
        "integer",
        "Combine chunk size (chars) [deprecated — set to 0 to use dynamic compute_chunk_plan]",
        "Deprecated. Set to 0 (default) to use dynamic chunk plan based on model limits.",
        {"min": 0, "max": 1_000_000},
    ),
    SettingDef(
        "syllabus-summarizer-model",
        "syllabus",
        "gpt-5.4-nano",
        "string",
        "Summarizer model",
        "Model for PDF summarization. Resolved by prefix: gpt-* → OpenAI, "
        "moonshot-*/kimi-* → Moonshot, claude-* → Anthropic.",
        allowed_options=[
            "gpt-5.4-nano",
            "claude-haiku-4-5",
            "claude-sonnet-4-6",
            "moonshot-v1-128k",
            "kimi-k2.6",
        ],
    ),
    SettingDef(
        "syllabus-chunk-max-tokens",
        "syllabus",
        0,
        "integer",
        "Chunk summary max output tokens [deprecated — use syllabus-chunk-max-output-tokens]",
        "Deprecated. Use syllabus-chunk-max-output-tokens instead. Set to 0 for dynamic.",
        {"min": 0, "max": 64_000},
    ),
    SettingDef(
        "syllabus-chunk-max-output-tokens",
        "syllabus",
        0,
        "integer",
        "Chunk summary max output tokens",
        "Max output tokens for each chunk summary response. 0 = compute dynamically from model.",
        {"min": 0, "max": 64_000},
    ),
    SettingDef(
        "syllabus-combine-max-tokens",
        "syllabus",
        0,
        "integer",
        "Combined summary max output tokens [deprecated — use syllabus-combine-max-output-tokens]",
        "Deprecated. Use syllabus-combine-max-output-tokens instead. Set to 0 for dynamic.",
        {"min": 0, "max": 64_000},
    ),
    SettingDef(
        "syllabus-combine-max-output-tokens",
        "syllabus",
        0,
        "integer",
        "Combined summary max output tokens",
        "Max output tokens for combined summary response. 0 = compute dynamically from model.",
        {"min": 0, "max": 64_000},
    ),
    SettingDef(
        "syllabus-summary-max-output-tokens",
        "syllabus",
        30_000,
        "integer",
        "Summary max output tokens per PDF",
        "Max output tokens per PDF summary. Controls richness vs cost.",
        {"min": 4_000, "max": 64_000},
    ),
    SettingDef(
        "syllabus-max-concurrent-api-calls",
        "syllabus",
        1,
        "integer",
        "Max concurrent API calls [deprecated — always sequential now]",
        "Deprecated. PDF summarization is now always sequential (streaming). Value ignored.",
        {"min": 1, "max": 20},
    ),
    SettingDef(
        "syllabus-task-time-limit",
        "syllabus",
        600,
        "integer",
        "Task hard time limit (seconds)",
        "Celery hard timeout for syllabus generation task.",
        {"min": 120, "max": 1800},
    ),
    SettingDef(
        "syllabus-task-soft-time-limit",
        "syllabus",
        540,
        "integer",
        "Task soft time limit (seconds)",
        "Celery soft timeout for syllabus generation task.",
        {"min": 120, "max": 1800},
    ),
    # ── Content Preloading ─────────────────────────────────
    SettingDef(
        "content-preload-default-country",
        "ai",
        "CI",
        "string",
        "Default country for publish-time preloading",
        "ISO country code used when pre-generating content at publish time (no learner context).",
    ),
    # ── Story mode ─────────────────────────────────────────
    # Every module gets one story, a chapter per unit, generated from its
    # lessons and quizzes the first time a learner opens it, then cached in
    # story_courses (each lesson chapter, and the assembled module story).
    SettingDef(
        "story-mode-feature-enabled",
        "ai",
        True,
        "boolean",
        "Module story mode enabled",
        (
            "Master switch for module story mode. When false the story endpoints"
            " answer 404 and no story is generated."
        ),
    ),
    SettingDef(
        "story-mentor-policy",
        "ai",
        "auto",
        "string",
        "Story mentor (teacher / supervisor)",
        (
            "Whether new course stories have a mentor character (#2710). auto: chosen per"
            " course: none for inquiry/experiment topics and for learners aged 10 and up,"
            " a cameo (opening or closing only) for 6-9 year-olds or apprenticeship topics,"
            " a lead for safety or high-risk health topics. never: no mentor. always: a"
            " lead mentor. Applies to NEW course bibles and plans only; a story already"
            " made keeps its cast."
        ),
        allowed_options=["auto", "never", "always"],
    ),
    SettingDef(
        "story-journey-enabled",
        "ai",
        False,
        "boolean",
        "Story Hero's Journey (new courses)",
        (
            "Whether NEW course story bibles carry a quest and a shadow, and their module"
            " plans give every chapter a stage of the Hero's Journey and a story question"
            " (#2749, linear mode). Off by default. Applies to NEW bibles and plans only; a"
            " story already made is never regenerated."
        ),
    ),
    SettingDef(
        "ai-model-story",
        "ai",
        "content",
        "string",
        "Model — story writing and repair",
        "Model for the story generator's chapter screenplays, rallies, slot lines and"
        " their repairs (#2713). 'content' (the default) uses the content model above, so"
        " nothing changes until a cheaper one is picked here. The story's bible, plan and"
        " practice packs stay on the content model; the stem judge keeps its own"
        " (ai-model-quality). Resolved to a provider by prefix (claude-* → Anthropic;"
        " moonshot-*/kimi-* → Moonshot).",
        allowed_options=[
            "content",
            "claude-sonnet-4-6",
            "claude-opus-4-8",
            "claude-haiku-4-5",
            "moonshot-v1-128k",
            "kimi-k2.6",
        ],
    ),
    SettingDef(
        "story-max-repair-calls",
        "ai",
        1,
        "integer",
        "Story repair budget",
        "Extra model calls the story generator may spend repairing a practice pack, a"
        " chapter screenplay or a slot line after its first answer (#2713). 0 keeps the"
        " first answer; 1 (the default) is one repair; 2 is the earlier budget of a pack"
        " (a screenplay was never repaired more than once).",
        {"min": 0, "max": 2},
    ),
    SettingDef(
        "story-builder-variant",
        "ai",
        "classic",
        "string",
        "Story builder variant",
        "How a chapter's screenplay is made (#2713). classic: the model writes the whole"
        " screenplay. slots: the code builds it (scenes, cast, props, pictures, step"
        " order, questions, cards) and the model only fills its short lines, in one call"
        " per chapter. Applies to chapters of NEW plans told after the change; a chapter"
        " already told keeps its variant until it is told again for another reason.",
        allowed_options=["classic", "slots"],
    ),
    # ── Video Summaries (HeyGen) ───────────────────────────
    # Per issue #1791: HeyGen-backed 3-min lesson summary videos.
    # Narration cap defaults to 2000 chars (~2:40 at typical pace) so
    # video length, cost, and pacing stay predictable. HeyGen itself
    # accepts up to 5000; we keep 5000 as the upper bound so admins
    # can loosen the cap without a redeploy.
    SettingDef(
        "video-summary-max-chars",
        "video_summary",
        1200,
        "integer",
        "Narration character cap",
        (
            "Hard cap on the concatenated narration script sent to HeyGen. "
            "Default 1200 ≈ 240 words ≈ ~90 s of narration, tuned for "
            "mobile-first, low-bandwidth delivery: shorter clips mean "
            "faster HeyGen renders and smaller MP4s over 2G/3G. Raise it "
            "if tenants want longer summaries; upper bound is HeyGen's own "
            "5000-char input_text limit."
        ),
        {"min": 500, "max": 5000},
    ),
    SettingDef(
        "video-summary-cost-credits",
        "video_summary",
        50,
        "integer",
        "Credit cost per generation",
        (
            "Credits debited when a lesson video summary is generated "
            "(wired in a follow-up issue; recorded for reference today)."
        ),
        {"min": 0, "max": 100000},
    ),
    SettingDef(
        "video-summary-default-avatar-id",
        "video_summary",
        "",
        "string",
        "Default HeyGen avatar ID (unused)",
        (
            "DEPRECATED after #1879. The faceless Video Agent path "
            "ignores ``avatar_id`` entirely — HeyGen's agent picks "
            "b-roll + captions rather than a talking head, and we "
            "forbid avatars in the prompt. The setting is kept only "
            "so existing overrides in ``config/platform_settings.json`` "
            "don't fail to load; it has no effect at runtime."
        ),
    ),
    SettingDef(
        "video-summary-voice-id-fr",
        "video_summary",
        "64cc0b129ac34e04a521cb4627126923",
        "string",
        "HeyGen voice ID — French",
        (
            "HeyGen voice_id used when language=fr. Default is "
            "``Sylvie - Professional`` — a professional female French "
            "voice. Pinned per language so narration stays consistent "
            "across dispatches (without it HeyGen's Video Agent picks "
            "a voice per render). Override via HeyGen's voice library "
            "if a tenant wants a different tone (Pierre Narrateur "
            "male, Yves Newscaster, etc.)."
        ),
    ),
    SettingDef(
        "video-summary-voice-id-en",
        "video_summary",
        "cef3bc4e0a84424cafcde6f2cf466c97",
        "string",
        "HeyGen voice ID — English",
        (
            "HeyGen voice_id used when language=en. Default is ``Ivy`` "
            "— a clean professional female English voice. Pinned per "
            "language for consistent narration; override via HeyGen's "
            "voice library if a tenant wants a different tone."
        ),
    ),
    SettingDef(
        "video-summary-feature-enabled",
        "video_summary",
        False,
        "boolean",
        "Video summaries enabled",
        (
            "Master feature flag. When false the API returns 403 for "
            "video summary generation requests."
        ),
    ),
    SettingDef(
        "video-summary-brand-image-url",
        "video_summary",
        "",
        "string",
        "Video background image URL (unused)",
        (
            "DEPRECATED after #1879. Previously powered the "
            "``/v3/videos`` type=image path which HeyGen rejected with "
            "``MOVIO_NO_FACE_DETECTED`` because type=image is really "
            "photo-avatar mode and requires a human face. The faceless "
            "Video Agent path ignores this URL entirely. Kept only so "
            "existing overrides don't fail to load."
        ),
    ),
    # ── Pagination ─────────────────────────────────────────
    SettingDef(
        "pagination-admin-default-limit",
        "pagination",
        50,
        "integer",
        "Admin list default page size",
        "Default items per page in admin.",
        {"min": 10, "max": 200},
    ),
    SettingDef(
        "pagination-admin-max-limit",
        "pagination",
        200,
        "integer",
        "Admin list max page size",
        "Max items per page in admin.",
        {"min": 50, "max": 1000},
    ),
    SettingDef(
        "pagination-conversation-history-limit",
        "pagination",
        20,
        "integer",
        "Conversation history default",
        "Default tutor conversations returned.",
        {"min": 5, "max": 100},
    ),
]

DEFAULTS_BY_KEY: dict[str, SettingDef] = {s.key: s for s in SETTING_DEFINITIONS}
CATEGORIES: list[str] = sorted({s.category for s in SETTING_DEFINITIONS})
