import os
import tempfile
from pathlib import Path
from typing import Final, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ascend_python_common.settings import CsvTuple, RateLimit, ServiceSettings, require_http_url
from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator

from src.config.display import check_display_pair, parse_display_size
from src.config.proxy_url import require_proxy_url
from src.config.secret_files import read_secret_files, refuse_aws_key_variables
from src.download.families import DOWNLOAD_MODULE, FILE_FAMILIES
from src.session.profile_pattern import PROFILE_PATTERN, is_valid_profile
from src.storage.readable_redis_url import require_readable_redis_url

DOWNLOAD_TEMP_FOLDER: Final[str] = "ascend-web-hunter-downloads"


class Settings(ServiceSettings):
    API_PORT: int = Field(default=7021, ge=1, le=65535, description="Port for the FastAPI/MCP server")
    MCP_ALLOWED_HOST_HEADERS: CsvTuple = Field(
        default=("ascend-web-hunter", "localhost", "127.0.0.1"),
        description="Host names the /mcp endpoint accepts in the Host header",
    )

    # Default to localhost:9020 for local development (accessing host machine port).
    # Docker Compose overrides this to http://searxng:8080 (internal container communication).
    SEARXNG_BASE_URL: str = Field(
        default="http://localhost:9020",
        description="URL of the SearXNG instance.",
    )

    SEARXNG_USER_AGENT: str = Field(
        default="ascend-web-hunter/1.0",
        description="User-Agent header for SearXNG requests",
    )
    SEARXNG_X_REAL_IP: str = Field(
        default="127.0.0.1",
        description="X-Real-IP header for SearXNG requests",
    )
    SEARXNG_X_FORWARDED_FOR: str = Field(
        default="127.0.0.1",
        description="X-Forwarded-For header for SearXNG requests",
    )

    BLOCKLIST_URL: str = Field(
        default="https://secure.fanboy.co.nz/fanboy-annoyance.txt",
        description="URL the blocklist refresh endpoint downloads from. Never fetched at startup.",
    )
    BLOCKLIST_PATH: str = Field(
        default="src/assets/fanboy-annoyance.txt",
        description=(
            "Path to the vendored ad/annoyance blocklist file. Loaded from disk at startup and never "
            "downloaded automatically. A successful POST /api/v1/blocklist/refresh overwrites this same "
            "file in place, so the next load (and the next process restart) sees the refreshed list."
        ),
    )
    BLOCKLIST_REFRESH_MIN_INTERVAL_SECONDS: float = Field(
        default=60.0,
        description=(
            "Minimum seconds between accepted blocklist refresh attempts. A request inside the "
            "window is rejected with 429 rather than hitting the network again."
        ),
    )
    VALIDATION_MIN_WORDS: int = Field(
        default=10,
        description="Minimum word count for valid content",
    )

    RATE_LIMIT_DEFAULT: RateLimit = Field(
        default="1200/minute",
        description="Default rate limit for REST routes and MCP tools",
    )

    ALLOWED_PRIVATE_HOSTS: CsvTuple = Field(
        default=(),
        description=(
            "Hosts the URI fetch guard may reach even at a private address. "
            "Leave empty, only an e2e sweep sets it."
        ),
    )
    FETCH_MAX_REDIRECT_HOPS: int = Field(
        default=10,
        ge=0,
        description="Redirect hops the URI fetch guard follows.",
    )

    USER_AGENTS_PATH: str = Field(
        default="src/assets/user_agents.json",
        description="Path to the user agents JSON file",
    )
    FILE_ENCODING: str = Field(default="utf-8", description="Default file encoding")

    DEFAULT_TIMEOUT: float = Field(default=30.0, description="Default HTTP request timeout in seconds")
    SEARCH_TIMEOUT: float = Field(default=10.0, description="Timeout for search requests")
    EXTRACT_TIMEOUT: float = Field(default=30.0, description="Timeout for web extraction")
    CHALLENGE_CLEAR_WAIT_SECONDS: float = Field(
        default=12.0,
        description=(
            "How long the headful Playwright tier waits for a Cloudflare JS/managed challenge "
            "to auto-clear before escalating to NoVNC. JS challenges resolve in ~5-10s in a real "
            "browser; a true interactive Turnstile never auto-clears and escalates after this window. "
            "Bounded by EXTRACT_TIMEOUT."
        ),
    )
    READ_TOTAL_BUDGET: float = Field(
        default=90.0,
        description=(
            "Total wall-clock budget across the strategy chain (tiers 1-5). Once exceeded, "
            "the remaining tiers are skipped and the last partial error is returned. "
            "NoVNC is exempt because it returns 428 immediately."
        ),
    )
    NOVNC_TIMEOUT_SECONDS: int = Field(
        default=600,
        description="Timeout in seconds for NoVNC manual intervention (default 10 mins)",
    )
    NOVNC_COOKIE_SYNC_POLL_SECONDS: float = Field(
        default=5.0,
        description="Poll interval in seconds for the NoVNC cookie-sync background monitor",
    )
    NOVNC_MAX_CONCURRENT_FLOWS: int = Field(
        default=4,
        ge=1,
        description=(
            "Maximum concurrent human-intervention windows per container. A per container "
            "memory constraint as much as a display one: each flow runs its own headful "
            "Chromium. A request past the cap answers 409."
        ),
    )
    NOVNC_DISPLAY_SIZE: str = Field(
        default="1920x1080",
        description=(
            "Size of the screen the human sees as <width>x<height>. Xvfb and the service read "
            "the same variable. The Dockerfile also sets it for a container started without compose."
        ),
    )
    NOVNC_DISPLAY: str = Field(
        default="",
        description=(
            "X screen the intervention windows draw on and the remote viewer shows, a colon and a number. "
            "Empty keeps the display of the service process. Set together with AUTOMATIC_BROWSER_DISPLAY."
        ),
    )
    AUTOMATIC_BROWSER_DISPLAY: str = Field(
        default="",
        description=(
            "X screen every automatic browser tier draws on, which no viewer shows, a colon and a number. "
            "supervisord makes it the DISPLAY of the service process. Empty keeps the display of the "
            "service process. Set together with NOVNC_DISPLAY."
        ),
    )
    AUTOMATIC_BROWSER_DISPLAY_SIZE: str = Field(
        default="1920x1080",
        description=(
            "Size of the automatic browser screen as <width>x<height>. Xvfb and the startup banner read "
            "the same variable. The Dockerfile also sets it for a container started without compose."
        ),
    )
    NOVNC_WINDOW_WIDTH_PX: int = Field(
        default=1280,
        ge=1,
        description="Width in pixels of each intervention window. Wide enough for a reCAPTCHA image grid.",
    )
    NOVNC_WINDOW_HEIGHT_PX: int = Field(
        default=800,
        ge=1,
        description="Height in pixels of each intervention window.",
    )
    NOVNC_WINDOW_CASCADE_OFFSET_PX: int = Field(
        default=48,
        ge=1,
        description="Cascade step in pixels between intervention windows. Wider than a fluxbox title bar.",
    )
    NOVNC_FLOW_LEASE_GRACE_SECONDS: float = Field(
        default=30.0,
        gt=0,
        description="Teardown grace added on top of NOVNC_TIMEOUT_SECONDS before a held flow is reclaimed.",
    )
    NOVNC_FLOW_SWEEP_INTERVAL_SECONDS: float = Field(
        default=30.0,
        gt=0,
        description="Interval in seconds between lease-sweeper runs. One lease grace period.",
    )
    NOVNC_FLOW_CANCEL_GRACE_SECONDS: float = Field(
        default=10.0,
        gt=0,
        description=(
            "Bounds reclamation, shutdown and a window close. "
            "A browser that has not closed in this time will not."
        ),
    )
    NOVNC_BUSY_RETRY_AFTER_SECONDS: int = Field(
        default=30,
        ge=1,
        description=(
            "Short actionable poll interval answered in the 409 Retry-After header, not the flow timeout."
        ),
    )
    PLAYWRIGHT_HEADLESS: bool = Field(
        default=False,
        description=(
            "Run Chromium in headless mode. Default False keeps the stealth posture; "
            "set True in environments without an X server."
        ),
    )
    BROWSER_SANDBOX_ENABLED: bool = Field(
        default=True,
        description=(
            "Run every Chromium with its sandbox on. Set False only on a host that does not allow "
            "unprivileged user namespaces."
        ),
    )

    MAX_REQUESTS_PER_CRAWL: int = Field(default=5, description="Max requests for adaptive crawler")
    DYNAMIC_CONTENT_WAIT: int = Field(
        default=2000,
        description="Wait time in ms for dynamic content to load",
    )
    SCROLL_ITERATIONS: int = Field(
        default=5,
        description="Number of scroll steps to trigger infinite-scroll content loading",
    )
    SCROLL_STEP_PX: int = Field(
        default=1500,
        description="Pixels to scroll per step when loading dynamic content",
    )
    NETWORKIDLE_POLL_MS: int = Field(
        default=1000,
        description="Page-quiet poll interval in milliseconds for browser tiers.",
    )
    SCROLL_PAUSE_MS: int = Field(
        default=200,
        description="Pause in milliseconds between two scroll steps.",
    )

    MIN_FLESCH_SCORE: float = Field(default=20.0, description="Minimum Flesch reading ease score")
    MIN_TTR: float = Field(default=0.1, description="Minimum Type-Token Ratio for repetition check")
    ERROR_KEYWORDS: list[str] = Field(
        default=[
            "Access Denied",
            "403 Forbidden",
            "Captcha",
            "Security Check",
            "Enable JavaScript",
            "Additional Verification Required",
            "Ray ID",
        ],
        description="Keywords indicating extraction failure",
    )

    CAMOUFOX_ENABLED: bool = Field(
        default=True,
        description="Route reads through the 4b-camoufox tier. Disable on hosts with little memory.",
    )
    SELENIUM_BROWSER_CDP_URL: str = Field(
        default="ws://localhost:4444/playwright",
        description="CDP URL for remote browser",
    )
    SELENIUM_BROWSER_VNC_URL: str = Field(
        default="http://localhost:7900",
        description="VNC URL for manual captcha solve",
    )
    PUBLIC_VNC_URL: str = Field(
        default="http://localhost:7900",
        description="Public Internet-facing VNC URL (can be Ngrok api string)",
    )
    NOVNC_PUBLIC_URL: str | None = Field(
        default=None,
        description=(
            "One base address shared by every ascend-web-hunter container, the address of the "
            "web-hunter edge proxy, an absolute http or https URL with no user part, path, query or "
            "fragment. "
            "Unset keeps today's PUBLIC_VNC_URL resolution and the one Ngrok tunnel, which serve one "
            "container."
        ),
    )
    REDIS_URL: SecretStr = Field(
        default=SecretStr("redis://127.0.0.1:6379/0"),
        description="Redis connection URL for cookie storage",
    )
    REDIS_URL_FILE: str = Field(
        default="",
        description=(
            "Path of a file holding REDIS_URL, read once when the settings load. Set only one of the two."
        ),
    )

    # Session TTLs
    SESSION_AUTH_TTL_SECONDS: int = Field(
        default=1_209_600,
        ge=1,
        description="Sliding TTL for auth cookies (long-lived; default 14 days)",
    )
    SESSION_WAF_TTL_SECONDS: int = Field(
        default=1800,
        description="TTL for WAF-clearance cookies (short-lived; default 30 min)",
    )
    SESSION_DEFAULT_PROFILE: str = Field(
        default="default",
        description="Profile label used when no profile is specified per-request",
    )
    SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE: int = Field(
        default=8,
        ge=1,
        description=(
            "Most origins whose IndexedDB a Chromium replay restores one at a time after a restore fails "
            "on the stored data. A stored session with more such origins replays without IndexedDB for "
            "that read and keeps it"
        ),
    )
    SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS: int = Field(
        default=16,
        ge=1,
        description=(
            "Most origins of other sites whose localStorage and IndexedDB a replay restores, those that "
            "hold an IndexedDB database or a localStorage key of login state first, each group in stored "
            "order. The origins of the session's own site are always restored. The save of a NoVNC window "
            "that does not replace the login keeps at most this many of the origins left out"
        ),
    )
    TIER_MEMORY_TTL_SECONDS: int = Field(
        default=86400,
        ge=60,
        description="TTL in seconds for the per-domain tier memory.",
    )

    # Challenge detection
    CHALLENGE_DETECTION_MAX_BYTES: int = Field(
        default=50_000,
        ge=1,
        description=(
            "Prefix length scanned by the vendor, structure and phrase families. "
            "Only the first bytes of a page are read for those signals."
        ),
    )
    CHALLENGE_WALL_MAX_BYTES: int = Field(
        default=50_000,
        ge=1,
        description=(
            "Page size under which a 403, 429 or 503 body counts as small, and under "
            "which the word floor is computed. Larger pages pass the word floor automatically."
        ),
    )

    # Challenge scoring: tuning values
    CHALLENGE_SCORE_THRESHOLD: int = Field(
        default=100,
        ge=1,
        le=10_000,
        description="Score at or above which a page is a wall. No non-definitive signal reaches it alone.",
    )
    CHALLENGE_RICH_CONTENT_WORDS: int = Field(
        default=150,
        ge=1,
        description="Extracted words at or above which the rich-content guard fires.",
    )
    CHALLENGE_FORM_DOMINANCE_RATIO: float = Field(
        default=0.6,
        gt=0,
        le=1.0,
        description="Share of visible text inside forms at or above which form dominance fires.",
    )
    CHALLENGE_MIN_WORDS_PER_KB: float = Field(
        default=2.0,
        gt=0,
        description="Extracted words per kilobyte of HTML under which thin text fires.",
    )
    CHALLENGE_THIN_LINK_COUNT: int = Field(
        default=5,
        ge=0,
        description="Fewer anchors with href than this fires few links.",
    )
    CHALLENGE_RICH_LINK_COUNT: int = Field(
        default=20,
        ge=0,
        description="At least this many anchors with href fires the many-links guard.",
    )
    CHALLENGE_SHAPE_MAX_BYTES: int = Field(
        default=500_000,
        ge=1,
        description="Bounds the extraction the shape family uses. Larger pages contribute no shape signal.",
    )

    # Challenge scoring: per-signal weights
    CHALLENGE_WEIGHT_DEFINITIVE_HEADER: int = Field(
        default=200, ge=-1_000, le=1_000, description="Weight of the definitive_header signal."
    )
    CHALLENGE_WEIGHT_INTERSTITIAL_STRUCTURE: int = Field(
        default=80, ge=-1_000, le=1_000, description="Weight of the interstitial_structure signal."
    )
    CHALLENGE_WEIGHT_VENDOR_SCRIPT: int = Field(
        default=60, ge=-1_000, le=1_000, description="Weight of the vendor_script signal."
    )
    CHALLENGE_WEIGHT_VENDOR_PRESENCE: int = Field(
        default=30, ge=-1_000, le=1_000, description="Weight of the vendor_presence signal."
    )
    CHALLENGE_WEIGHT_STATUS_EMPTY_BODY: int = Field(
        default=200, ge=-1_000, le=1_000, description="Weight of the status_empty_body signal."
    )
    CHALLENGE_WEIGHT_STATUS_SMALL_BODY: int = Field(
        default=50, ge=-1_000, le=1_000, description="Weight of the status_small_body signal."
    )
    CHALLENGE_WEIGHT_STATUS_LARGE_BODY: int = Field(
        default=20, ge=-1_000, le=1_000, description="Weight of the status_large_body signal."
    )
    CHALLENGE_WEIGHT_CAPTCHA_INPUT: int = Field(
        default=50, ge=-1_000, le=1_000, description="Weight of the captcha_input signal."
    )
    CHALLENGE_WEIGHT_CAPTCHA_ELEMENT: int = Field(
        default=40, ge=-1_000, le=1_000, description="Weight of the captcha_element signal."
    )
    CHALLENGE_WEIGHT_FORM_DOMINANCE: int = Field(
        default=40, ge=-1_000, le=1_000, description="Weight of the form_dominance signal."
    )
    CHALLENGE_WEIGHT_SCRIPT_ONLY_BODY: int = Field(
        default=40, ge=-1_000, le=1_000, description="Weight of the script_only_body signal."
    )
    CHALLENGE_WEIGHT_THIN_TEXT: int = Field(
        default=20, ge=-1_000, le=1_000, description="Weight of the thin_text signal."
    )
    CHALLENGE_WEIGHT_FEW_LINKS: int = Field(
        default=20, ge=-1_000, le=1_000, description="Weight of the few_links signal."
    )
    CHALLENGE_WEIGHT_NO_ARTICLE: int = Field(
        default=20, ge=-1_000, le=1_000, description="Weight of the no_article signal."
    )
    CHALLENGE_WEIGHT_RICH_CONTENT: int = Field(
        default=-70, ge=-1_000, le=1_000, description="Weight of the rich_content guard signal."
    )
    CHALLENGE_WEIGHT_MANY_LINKS: int = Field(
        default=-20, ge=-1_000, le=1_000, description="Weight of the many_links guard signal."
    )
    CHALLENGE_WEIGHT_SERVED_PAGE: int = Field(
        default=-30, ge=-1_000, le=1_000, description="Weight of the served_page guard signal."
    )
    CHALLENGE_WEIGHT_PHRASE_TITLE: int = Field(
        default=60, ge=-1_000, le=1_000, description="Weight of the phrase_title signal."
    )
    CHALLENGE_WEIGHT_PHRASE_BODY: int = Field(
        default=30, ge=-1_000, le=1_000, description="Weight of the phrase_body signal."
    )

    # Crawlee storage root (outside src/ to avoid committing runtime state)
    CRAWLEE_STORAGE_DIR: str = Field(
        default=".crawlee_storage",
        description="Out-of-tree directory for Crawlee request queues and key-value stores",
    )
    CRAWLEE_MEMORY_MBYTES: int | None = Field(
        default=None,
        description=(
            "Explicit memory budget in MB for Crawlee's autoscaler, propagated to the "
            "CRAWLEE_MEMORY_MBYTES environment variable Crawlee itself reads. When unset, "
            "Crawlee infers a budget as a ratio of total system memory instead."
        ),
    )

    # Anti-bot evasion: proxy seam (off by default)
    PROXY_URL: SecretStr = Field(
        default=SecretStr(""),
        description=(
            "Optional outbound proxy URL for all fetch tiers, http:// or https:// with a host and a port "
            "(e.g. http://user:pass@host:port). Empty string (the default) disables proxy egress entirely."
        ),
    )
    PROXY_URL_FILE: str = Field(
        default="",
        description=(
            "Path of a file holding PROXY_URL, read once when the settings load. Set only one of the two."
        ),
    )

    # Caching: read-result cache TTL
    READ_CACHE_TTL_SECONDS: int = Field(
        default=300,
        description="TTL in seconds for the read-result cache-aside entries (default 5 min).",
    )
    READ_CACHE_PURGE_RECONNECT_SECONDS: float = Field(
        default=5.0,
        gt=0,
        description="Wait in seconds between two connection attempts of the read cache purge subscriber.",
    )

    # Schema extraction, recipes and document routing
    EXTRACTION_SCHEMA_MAX_BYTES: int = Field(
        default=16384,
        ge=1,
        description="Maximum size in bytes of the caller-supplied extraction schema.",
    )
    EXTRACTION_LLM_BASE_URL: str = Field(
        default="",
        description=(
            "Base URL of the OpenAI-compatible endpoint schema extraction calls. "
            "Empty turns the schema format off."
        ),
    )
    EXTRACTION_LLM_MODEL: str = Field(
        default="",
        description="Model name sent to the extraction endpoint.",
    )
    EXTRACTION_LLM_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        description="API key for the extraction endpoint. Empty when unset.",
    )
    EXTRACTION_LLM_API_KEY_FILE: str = Field(
        default="",
        description=(
            "Path of a file holding EXTRACTION_LLM_API_KEY, read once when the settings load. "
            "Set only one of the two."
        ),
    )
    EXTRACTION_LLM_MAX_INPUT_CHARS: int = Field(
        default=60000,
        ge=1,
        description=(
            "Characters of the cleaned page markup sent to the extraction endpoint before the cap cuts them."
        ),
    )
    EXTRACTION_LLM_TIMEOUT_SECONDS: float = Field(
        default=60.0,
        gt=0,
        description="Timeout in seconds for one extraction model call.",
    )
    RECIPE_TTL_SECONDS: int = Field(
        default=604800,
        ge=60,
        description="TTL in seconds for a stored extraction recipe.",
    )
    RECIPE_SELECTOR_MAX_CHARS: int = Field(
        default=512,
        ge=1,
        description="Maximum characters of one stored CSS selector.",
    )
    DOCUMENT_MAX_BYTES: int = Field(
        default=52428800,
        ge=1,
        description="Maximum bytes fetched for one routed PDF, image or audio file.",
    )
    DOCUMENT_FETCH_TIMEOUT_SECONDS: float = Field(
        default=300.0,
        gt=0,
        description="Longest time one routed PDF, image or audio download may take, redirects included.",
    )
    BROWSER_RESPONSE_MAX_BYTES: int = Field(
        default=52428800,
        ge=1,
        description=(
            "Maximum bytes the browser tunnel carries from a site on one connection. A connection that "
            "goes past it is closed."
        ),
    )
    BROWSER_TUNNEL_CONNECT_TIMEOUT_SECONDS: float = Field(
        default=10.0,
        gt=0,
        description="Longest wait for a browser request head and for one connection of the browser tunnel.",
    )
    BROWSER_TUNNEL_MAX_CONNECTIONS: int = Field(
        default=256,
        ge=1,
        description="Most connections the browser tunnel carries at once. A connection above it answers 503.",
    )
    BROWSER_TUNNEL_IDLE_TIMEOUT_SECONDS: float = Field(
        default=60.0,
        gt=0,
        description="Longest time a browser tunnel connection may carry no bytes in either direction.",
    )
    READ_RESPONSE_MAX_BYTES: int = Field(
        default=52428800,
        ge=1,
        description=(
            "Maximum bytes of one page answer the fast read tiers take, the compressed bytes and the "
            "inflated bytes alike. A larger answer ends that tier as a failure."
        ),
    )
    DOCLING_SERVE_URL: str = Field(
        default="http://docling-serve:5001",
        description=(
            "Base URL of the docling-serve document conversion service. Empty turns the PDF route off."
        ),
    )
    ASCEND_OCR_URL: str = Field(
        default="http://ascend-ocr:7022",
        description="Base URL of the ascend-ocr service. Empty turns the image route off.",
    )
    OCR_ROUTE_TIMEOUT_SECONDS: float = Field(
        default=300.0,
        gt=0,
        description="Timeout in seconds polling one ascend-ocr job.",
    )
    OCR_DELETE_DRAIN_SECONDS: float = Field(
        default=5.0,
        gt=0,
        description=(
            "Seconds shutdown waits for the background ascend-ocr job deletes before it cancels them."
        ),
    )
    AUDIO_SCRIBE_URL: str = Field(
        default="http://ascend-audio-scribe:7017",
        description="Base URL of the ascend-audio-scribe service. Empty turns the audio route off.",
    )

    # Crawl jobs
    CRAWL_MAX_SEEDS: int = Field(
        default=20,
        ge=1,
        description="Most seeds in one crawl request.",
    )
    CRAWL_MAX_PATTERNS: int = Field(
        default=50,
        ge=1,
        description="Most include patterns and most exclude patterns in one crawl request.",
    )
    CRAWL_MAX_DEPTH: int = Field(
        default=5,
        ge=0,
        description="Largest `max_depth` a crawl request may ask for.",
    )
    CRAWL_DEFAULT_DEPTH: int = Field(
        default=2,
        ge=0,
        description="`max_depth` when the request has none, refused at startup above `CRAWL_MAX_DEPTH`.",
    )
    CRAWL_MAX_PAGES: int = Field(
        default=10000,
        ge=1,
        description="Largest `page_budget` a crawl request may ask for.",
    )
    CRAWL_DEFAULT_PAGE_BUDGET: int = Field(
        default=100,
        ge=1,
        description="`page_budget` when the request has none, refused at startup above `CRAWL_MAX_PAGES`.",
    )
    CRAWL_RESULT_S3_BUCKET: str = Field(
        default="web-hunter-crawls",
        description="Bucket of the crawl results.",
    )
    CRAWL_RESULT_S3_PREFIX: str = Field(
        default="crawl-results/",
        description="Key prefix of the crawl results after the tenant prefix.",
    )
    CRAWL_JOB_RETENTION_SECONDS: int = Field(
        default=604800,
        ge=60,
        description="Lifetime of job records, results, frontier keys and recrawl state.",
    )
    CRAWL_DOMAIN_CONCURRENCY: int = Field(
        default=2,
        ge=1,
        description="Pages of one domain read at once, all instances together.",
    )
    CRAWL_DEFAULT_DELAY_SECONDS: float = Field(
        default=1.0,
        ge=0,
        description="Least time between two fetches of one domain.",
    )
    CRAWL_PROXY_URL: SecretStr = Field(
        default=SecretStr(""),
        description="Customer proxy for crawl fetches only. Empty turns it off.",
    )
    CRAWL_PROXY_URL_FILE: str = Field(
        default="",
        description=(
            "Path of a file holding CRAWL_PROXY_URL, read once when the settings load. "
            "Set only one of the two."
        ),
    )
    CRAWL_CLAIM_LEASE_SECONDS: int = Field(
        default=120,
        ge=1,
        description="Lifetime of a page claim.",
    )
    CRAWL_CLAIM_MAX_EXPIRIES: int = Field(
        default=2,
        ge=1,
        description="Claim expiries after which a URL counts as failed.",
    )
    CRAWL_WORKER_CONCURRENCY: int = Field(
        default=4,
        ge=1,
        description="Crawl worker tasks each instance starts.",
    )
    CRAWL_WORKER_IDLE_SECONDS: float = Field(
        default=1.0,
        gt=0,
        description="Wait of a worker that found nothing to claim.",
    )
    CRAWL_POLL_AFTER_SECONDS: int = Field(
        default=5,
        ge=1,
        description="The `poll_after_seconds` hint of a crawl submission.",
    )
    CRAWL_SITEMAP_MAX_DOCUMENTS: int = Field(
        default=50,
        ge=1,
        description="Most sitemap files one instance fetches per job, sitemap indexes included.",
    )
    CRAWL_SITEMAP_MAX_BYTES: int = Field(
        default=52428800,
        ge=1,
        description=(
            "Most bytes read from one sitemap file, before and after gzip inflation, "
            "a larger file is skipped."
        ),
    )
    CRAWL_ROBOTS_MAX_BYTES: int = Field(
        default=512000,
        ge=512000,
        description=(
            "Most bytes read from one robots.txt, at least the 500 KiB RFC 9309 requires, "
            "the rest of a larger file is ignored."
        ),
    )
    CRAWL_ROBOTS_MAX_RULES: int = Field(
        default=1000000,
        ge=1,
        description=(
            "Most rule objects one robots.txt may expand to, counted as the rule sets of its "
            "user-agent lines times the rules of its other lines. "
            "A file above it disallows every page of its origin."
        ),
    )
    CRAWL_ROBOTS_CACHE_MAX_ORIGINS: int = Field(
        default=256,
        ge=1,
        description="Most parsed robots.txt files one instance keeps. The least recently used is evicted.",
    )
    CRAWL_ROBOTS_CACHE_MAX_RULES: int = Field(
        default=2000000,
        ge=1,
        description=(
            "Most rule objects the parsed robots.txt files of one instance may hold together. "
            "The least recently used files are evicted until the total is back under it. "
            "A value below CRAWL_ROBOTS_MAX_RULES is refused at startup."
        ),
    )
    CRAWL_ROBOTS_SKIP_FACTOR: int = Field(
        default=10,
        ge=1,
        description=(
            "A job ends once its pages skipped for robots.txt reach page_budget times this number, "
            "so a page full of disallowed links cannot keep a job running for hours."
        ),
    )
    CRAWL_ROBOTS_TIMEOUT_SECONDS: float = Field(
        default=30.0,
        gt=0,
        description="Longest wait for one robots.txt. A file that takes longer counts as unreachable.",
    )
    CRAWL_SITEMAP_TIMEOUT_SECONDS: float = Field(
        default=60.0,
        gt=0,
        description=(
            "Longest sitemap work of one page, refused at startup at or above `CRAWL_CLAIM_LEASE_SECONDS`."
        ),
    )
    CRAWL_MAX_DELAY_SECONDS: float = Field(
        default=60.0,
        gt=0,
        description="Largest `Crawl-delay` a robots.txt can ask for. A larger value is cut to this.",
    )
    OBJECT_STORE_S3_ENDPOINT: str = Field(
        default="http://localhost:4566",
        description="Address of the S3-compatible store.",
    )
    OBJECT_STORE_S3_PUBLIC_ENDPOINT: str = Field(
        default="http://localhost:4566",
        description=(
            "The address ascend-ocr signs its result addresses with and download links are signed for. "
            "Required while the module web-download is on."
        ),
    )
    OBJECT_STORE_S3_ACCESS_KEY: SecretStr = Field(
        default=SecretStr(""),
        description="Access key of the store.",
    )
    OBJECT_STORE_S3_ACCESS_KEY_FILE: str = Field(
        default="",
        description=(
            "Path of a file holding OBJECT_STORE_S3_ACCESS_KEY, read once when the settings load. "
            "Set only one of the two."
        ),
    )
    OBJECT_STORE_S3_SECRET_KEY: SecretStr = Field(
        default=SecretStr(""),
        description="Secret key of the store.",
    )
    OBJECT_STORE_S3_SECRET_KEY_FILE: str = Field(
        default="",
        description=(
            "Path of a file holding OBJECT_STORE_S3_SECRET_KEY, read once when the settings load. "
            "Set only one of the two."
        ),
    )

    ASCEND_MODULES: CsvTuple = Field(
        default=(),
        description="Comma-separated list of the switched-on modules. web-download turns file downloads on.",
    )
    DOWNLOAD_MAX_BYTES: int = Field(
        default=104857600,
        ge=1,
        description="Largest downloaded file in bytes, on the direct fetch and on the browser route.",
    )
    DOWNLOAD_TIMEOUT_SECONDS: float = Field(
        default=300.0,
        gt=0,
        description="Wall clock of one download, all automated steps together.",
    )
    DOWNLOAD_MAX_CONCURRENT: int = Field(
        default=2,
        ge=1,
        description="Downloads running at once in one process. One more answers 503 too_many_downloads.",
    )
    DOWNLOAD_BUSY_RETRY_AFTER_SECONDS: int = Field(
        default=10,
        gt=0,
        description="The Retry-After of a too_many_downloads refusal.",
    )
    RATE_LIMIT_DOWNLOAD: RateLimit = Field(
        default="60/minute",
        description="Rate limit of web_download_file and POST /api/v2/web/downloads, one budget for both.",
    )
    DOWNLOAD_LIST_DEFAULT_LIMIT: int = Field(
        default=20,
        ge=1,
        description="Page size of the download and kept file lists when the call names no limit.",
    )
    DOWNLOAD_LIST_MAX_LIMIT: int = Field(
        default=100,
        ge=1,
        description="Largest limit of the download and kept file lists.",
    )
    DOWNLOAD_FILE_NAME_MAX_LENGTH: int = Field(
        default=200,
        ge=1,
        description="Longest file name in characters. A longer caller name is refused, a server name is cut.",
    )
    DOWNLOAD_ZIP_MAX_ENTRIES: int = Field(
        default=10000,
        ge=1,
        description="Most entries a downloaded zip may hold. A zip with more is refused unread.",
    )
    DOWNLOAD_ZIP_MAX_ENTRY_BYTES: int = Field(
        default=419430400,
        ge=1,
        description=(
            "Largest unpacked size one entry of a downloaded zip may declare, and while the scan is on "
            "may really unpack to. A zip with a larger entry is refused before the scan. The clamav service "
            "takes its clamd MaxFileSize from it."
        ),
    )
    DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES: int = Field(
        default=8388608,
        ge=1,
        description=(
            "Largest central directory of a downloaded zip in bytes. "
            "A zip with a larger one is refused unread."
        ),
    )
    DOWNLOAD_WATCHDOG_INTERVAL_SECONDS: float = Field(
        default=0.5,
        gt=0,
        description="How often the size watchdog of the browser download step reads the partial file.",
    )
    DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS: int = Field(
        default=40,
        ge=31,
        description="Days after the start of its month that a monthly budget counter expires.",
    )
    DOWNLOAD_LINK_TTL_SECONDS: int = Field(
        default=86400,
        ge=1,
        le=86400,
        description="Lifetime of a presigned download link, at most 24 hours.",
    )
    DOWNLOAD_TEMP_DIR: str = Field(
        default="",
        description=(
            "Folder under which the service owns the subfolder ascend-web-hunter-downloads, where the "
            "download streams land. Empty means the system temp path."
        ),
    )
    DOWNLOAD_ALLOWED_FAMILIES: CsvTuple = Field(
        default=FILE_FAMILIES,
        description="File families a download may store: pdf, image, archive, text, office.",
    )
    DOWNLOAD_S3_BUCKET: str = Field(
        default="web-hunter-downloads",
        min_length=1,
        description="Bucket of the temporary downloads and nothing else.",
    )
    DOWNLOAD_KEPT_S3_BUCKET: str = Field(
        default="web-hunter-files",
        min_length=1,
        description="Bucket of the kept files and nothing else. Must differ from DOWNLOAD_S3_BUCKET.",
    )
    DOWNLOAD_SCAN_MODE: Literal["off", "clamav"] = Field(
        default="off",
        description="Malware scan of new downloads: off, or clamav through clamd.",
    )
    CLAMAV_HOST: str = Field(
        default="clamav",
        description="Host of clamd, read only while DOWNLOAD_SCAN_MODE is clamav.",
    )
    CLAMAV_PORT: int = Field(
        default=3310,
        ge=1,
        le=65535,
        description="Port of clamd, read only while DOWNLOAD_SCAN_MODE is clamav.",
    )
    CLAMAV_TIMEOUT_SECONDS: float = Field(
        default=60.0,
        gt=0,
        description="Longest time one clamd scan may take.",
    )
    DOWNLOAD_MONTHLY_BUDGET_BYTES: int = Field(
        default=10000000000,
        gt=0,
        description="Bytes one tenant may store through downloads in one calendar month.",
    )
    DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES: int = Field(
        default=50000000000,
        gt=0,
        description="Bytes all tenants together may store through downloads in one calendar month.",
    )
    DOWNLOAD_KEPT_MAX_BYTES: int = Field(
        default=10000000000,
        gt=0,
        description="Most bytes one tenant may hold in the kept files bucket.",
    )
    DOWNLOAD_BUDGET_TIME_ZONE: str = Field(
        default="Europe/Warsaw",
        description="Time zone of the month boundary of the download budget.",
    )
    DOWNLOAD_RETENTION_SECONDS: int = Field(
        default=86400,
        gt=0,
        le=86400,
        description="How long after its last download a downloaded file is deleted.",
    )
    DOWNLOAD_RETENTION_SWEEP_SECONDS: int = Field(
        default=900,
        gt=0,
        description="Interval of the download retention sweep.",
    )
    DOWNLOAD_EXPIRY_RULE_DAYS: int = Field(
        default=2,
        ge=2,
        description=(
            "Days after its last write that the lifecycle rule deletes an object of DOWNLOAD_S3_BUCKET."
        ),
    )
    DOWNLOAD_STORE_LOCK_SECONDS: float = Field(
        default=300.0,
        gt=0,
        description=(
            "Lease of the Redis lock that lets one download at a time find and store one new file of a "
            "tenant, and the longest wait of a second download for it. Must exceed CLAMAV_TIMEOUT_SECONDS "
            "while DOWNLOAD_SCAN_MODE is clamav."
        ),
    )

    # Observability: per-domain metric label cardinality cap
    DOMAIN_METRIC_CARDINALITY_CAP: int = Field(
        default=50,
        description=(
            "Maximum number of distinct registrable-domain label values tracked in "
            "STRATEGY_ATTEMPTS_TOTAL.  Domains beyond this cap are bucketed under 'other'."
        ),
    )

    # Circuit breaker thresholds
    BREAKER_FAILURE_THRESHOLD: int = Field(
        default=3,
        description="Consecutive failures before a circuit breaker opens.",
    )
    BREAKER_RECOVERY_TIMEOUT_SECONDS: float = Field(
        default=60.0,
        description="Seconds after which an open breaker moves to half-open and allows one probe.",
    )

    @model_validator(mode="before")
    @classmethod
    def _read_secret_files(cls, data: dict[str, object]) -> dict[str, object]:
        refuse_aws_key_variables(os.environ)
        return read_secret_files(data)

    @model_validator(mode="after")
    def _validate_novnc_display_size(self) -> "Settings":
        width, height = _parsed_display_size("NOVNC_DISPLAY_SIZE", self.NOVNC_DISPLAY_SIZE)
        if width < self.NOVNC_WINDOW_WIDTH_PX:
            raise ValueError(
                "NOVNC_DISPLAY_SIZE is narrower than NOVNC_WINDOW_WIDTH_PX: it must read <width>x<height> "
                "with a width of at least NOVNC_WINDOW_WIDTH_PX"
            )
        if height < self.NOVNC_WINDOW_HEIGHT_PX:
            raise ValueError(
                "NOVNC_DISPLAY_SIZE is lower than NOVNC_WINDOW_HEIGHT_PX: it must read <width>x<height> "
                "with a height of at least NOVNC_WINDOW_HEIGHT_PX"
            )
        return self

    @model_validator(mode="after")
    def _validate_displays(self) -> "Settings":
        _parsed_display_size("AUTOMATIC_BROWSER_DISPLAY_SIZE", self.AUTOMATIC_BROWSER_DISPLAY_SIZE)
        check_display_pair(self.NOVNC_DISPLAY, self.AUTOMATIC_BROWSER_DISPLAY, allow_unset=True)
        return self

    @field_validator("NOVNC_PUBLIC_URL")
    @classmethod
    def _validate_novnc_public_url(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        require_http_url("NOVNC_PUBLIC_URL", value, base_only=True)
        return value

    @field_validator("REDIS_URL")
    @classmethod
    def _validate_redis_url(cls, value: SecretStr) -> SecretStr:
        require_readable_redis_url(value.get_secret_value())
        return value

    @field_validator("PROXY_URL", "CRAWL_PROXY_URL")
    @classmethod
    def _validate_proxy_url(cls, value: SecretStr, info: ValidationInfo) -> SecretStr:
        require_proxy_url(str(info.field_name), value.get_secret_value())
        return value

    @field_validator("SESSION_DEFAULT_PROFILE")
    @classmethod
    def _validate_session_default_profile(cls, value: str) -> str:
        if not is_valid_profile(value):
            raise ValueError(f"SESSION_DEFAULT_PROFILE must match {PROFILE_PATTERN}, got {value!r}")
        return value

    @model_validator(mode="after")
    def _validate_challenge_weights(self) -> "Settings":
        if self.CHALLENGE_WALL_MAX_BYTES > self.CHALLENGE_SHAPE_MAX_BYTES:
            raise ValueError("CHALLENGE_WALL_MAX_BYTES must not exceed CHALLENGE_SHAPE_MAX_BYTES")
        if self.CHALLENGE_THIN_LINK_COUNT > self.CHALLENGE_RICH_LINK_COUNT:
            raise ValueError("CHALLENGE_THIN_LINK_COUNT must not exceed CHALLENGE_RICH_LINK_COUNT")
        if self.CHALLENGE_WEIGHT_RICH_CONTENT > 0:
            raise ValueError("CHALLENGE_WEIGHT_RICH_CONTENT must not be positive")
        if self.CHALLENGE_WEIGHT_MANY_LINKS > 0:
            raise ValueError("CHALLENGE_WEIGHT_MANY_LINKS must not be positive")
        if self.CHALLENGE_WEIGHT_SERVED_PAGE > 0:
            raise ValueError("CHALLENGE_WEIGHT_SERVED_PAGE must not be positive")
        negative_guards = {
            "CHALLENGE_WEIGHT_RICH_CONTENT",
            "CHALLENGE_WEIGHT_MANY_LINKS",
            "CHALLENGE_WEIGHT_SERVED_PAGE",
        }
        allowed_single = {
            "CHALLENGE_WEIGHT_DEFINITIVE_HEADER",
            "CHALLENGE_WEIGHT_STATUS_EMPTY_BODY",
        }
        weight_names = (
            "CHALLENGE_WEIGHT_DEFINITIVE_HEADER",
            "CHALLENGE_WEIGHT_INTERSTITIAL_STRUCTURE",
            "CHALLENGE_WEIGHT_VENDOR_SCRIPT",
            "CHALLENGE_WEIGHT_VENDOR_PRESENCE",
            "CHALLENGE_WEIGHT_STATUS_EMPTY_BODY",
            "CHALLENGE_WEIGHT_STATUS_SMALL_BODY",
            "CHALLENGE_WEIGHT_STATUS_LARGE_BODY",
            "CHALLENGE_WEIGHT_CAPTCHA_INPUT",
            "CHALLENGE_WEIGHT_CAPTCHA_ELEMENT",
            "CHALLENGE_WEIGHT_FORM_DOMINANCE",
            "CHALLENGE_WEIGHT_SCRIPT_ONLY_BODY",
            "CHALLENGE_WEIGHT_THIN_TEXT",
            "CHALLENGE_WEIGHT_FEW_LINKS",
            "CHALLENGE_WEIGHT_NO_ARTICLE",
            "CHALLENGE_WEIGHT_RICH_CONTENT",
            "CHALLENGE_WEIGHT_MANY_LINKS",
            "CHALLENGE_WEIGHT_SERVED_PAGE",
            "CHALLENGE_WEIGHT_PHRASE_TITLE",
            "CHALLENGE_WEIGHT_PHRASE_BODY",
        )
        for name in weight_names:
            if name in negative_guards or name in allowed_single:
                continue
            value = getattr(self, name)
            if value < 0:
                raise ValueError(f"{name} must not be negative")
        for name in weight_names:
            if name in allowed_single:
                continue
            value = getattr(self, name)
            if value >= self.CHALLENGE_SCORE_THRESHOLD:
                raise ValueError(f"{name} must stay below CHALLENGE_SCORE_THRESHOLD")
        return self

    @model_validator(mode="after")
    def _validate_crawl_defaults(self) -> "Settings":
        if self.CRAWL_DEFAULT_DEPTH > self.CRAWL_MAX_DEPTH:
            raise ValueError("CRAWL_DEFAULT_DEPTH must not exceed CRAWL_MAX_DEPTH")
        if self.CRAWL_DEFAULT_PAGE_BUDGET > self.CRAWL_MAX_PAGES:
            raise ValueError("CRAWL_DEFAULT_PAGE_BUDGET must not exceed CRAWL_MAX_PAGES")
        if self.CRAWL_ROBOTS_CACHE_MAX_RULES < self.CRAWL_ROBOTS_MAX_RULES:
            raise ValueError("CRAWL_ROBOTS_CACHE_MAX_RULES must not be below CRAWL_ROBOTS_MAX_RULES")
        if self.CRAWL_SITEMAP_TIMEOUT_SECONDS >= self.CRAWL_CLAIM_LEASE_SECONDS:
            raise ValueError("CRAWL_SITEMAP_TIMEOUT_SECONDS must stay below CRAWL_CLAIM_LEASE_SECONDS")
        return self

    @field_validator("DOWNLOAD_TEMP_DIR")
    @classmethod
    def _derive_download_temp_dir(cls, value: str) -> str:
        if value.strip():
            return value
        return tempfile.gettempdir()

    @field_validator("DOWNLOAD_ALLOWED_FAMILIES")
    @classmethod
    def _validate_download_families(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = sorted(set(value) - set(FILE_FAMILIES))
        if unknown:
            raise ValueError(
                f"DOWNLOAD_ALLOWED_FAMILIES names unknown families {unknown}, "
                f"the known ones are {', '.join(FILE_FAMILIES)}"
            )
        return value

    @field_validator("DOWNLOAD_BUDGET_TIME_ZONE")
    @classmethod
    def _validate_download_budget_time_zone(cls, value: str) -> str:
        if not _is_time_zone(value):
            raise ValueError(f"DOWNLOAD_BUDGET_TIME_ZONE {value!r} is not a known time zone")
        return value

    @model_validator(mode="after")
    def _validate_downloads(self) -> "Settings":
        if self.DOWNLOAD_LIST_DEFAULT_LIMIT > self.DOWNLOAD_LIST_MAX_LIMIT:
            raise ValueError("DOWNLOAD_LIST_DEFAULT_LIMIT must not exceed DOWNLOAD_LIST_MAX_LIMIT")
        if self.DOWNLOAD_KEPT_S3_BUCKET == self.DOWNLOAD_S3_BUCKET:
            raise ValueError(
                "DOWNLOAD_KEPT_S3_BUCKET must differ from DOWNLOAD_S3_BUCKET, because the lifecycle rule "
                "of the download bucket would delete kept files"
            )
        if (
            self.DOWNLOAD_SCAN_MODE == "clamav"
            and self.DOWNLOAD_STORE_LOCK_SECONDS <= self.CLAMAV_TIMEOUT_SECONDS
        ):
            raise ValueError(
                "DOWNLOAD_STORE_LOCK_SECONDS must exceed CLAMAV_TIMEOUT_SECONDS while DOWNLOAD_SCAN_MODE is "
                "clamav, because a new file is scanned while its lock is held"
            )
        if self.downloads_enabled and not self.OBJECT_STORE_S3_PUBLIC_ENDPOINT.strip():
            raise ValueError(
                "OBJECT_STORE_S3_PUBLIC_ENDPOINT is empty while the module web-download is on: download "
                "links need the address of the object store that the owner's browser reaches"
            )
        return self

    @property
    def downloads_enabled(self) -> bool:
        return DOWNLOAD_MODULE in self.ASCEND_MODULES

    @property
    def download_work_dir(self) -> Path:
        """The subfolder of ``DOWNLOAD_TEMP_DIR`` the service owns and alone cleans."""
        return Path(self.DOWNLOAD_TEMP_DIR) / DOWNLOAD_TEMP_FOLDER


def _parsed_display_size(setting: str, value: str) -> tuple[int, int]:
    try:
        return parse_display_size(value)
    except ValueError as exc:
        refusal = f"{setting} {exc}"

    raise ValueError(refusal)


def _is_time_zone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False

    return True


settings = Settings()
