"""Configuration loader for Homebrew Deals Bot."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - fallback when running stdlib-only
    def load_dotenv(dotenv_path: Path | str | None = None, override: bool = False) -> bool:
        if not dotenv_path:
            return False
        p = Path(dotenv_path)
        if not p.exists():
            return False
        for line in p.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, val = stripped.split("=", 1)
            key, val = key.strip(), val.strip().strip('"').strip("'")
            if override or key not in os.environ:
                os.environ[key] = val
        return True

from .models import SourceConfig


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int) -> int:
    if value is None or value.strip() == "":
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


def _parse_json_dict(value: str | None) -> dict[str, Any]:
    if not value or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


@dataclass
class AffiliateConfig:
    amazon_tags: dict[str, str] = field(default_factory=dict)
    geniuslink_domain: str = ""
    ebay_campid: str = ""
    aliexpress_deeplink_template: str = ""
    merchant_templates: dict[str, str] = field(default_factory=dict)
    merchant_query_params: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass
class Settings:
    telegram_bot_token: str
    telegram_channel_id: str
    admin_user_ids: set[int]
    bot_brand_name: str
    channel_invite_url: str
    affiliate_disclosure: str
    scan_interval_minutes: int
    max_posts_per_run: int
    min_deal_score: int
    post_delay_seconds: int
    autopost_enabled: bool
    resolve_redirects: bool
    database_path: Path
    sources_config_path: Path
    log_level: str
    affiliate: AffiliateConfig
    discord_webhook_url: str = ""
    bluesky_handle: str = ""
    bluesky_app_password: str = ""
    sources: list[SourceConfig] = field(default_factory=list)


def load_sources(path: Path) -> list[SourceConfig]:
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("sources", []) if isinstance(raw, dict) else []
    sources: list[SourceConfig] = []
    for entry in items:
        sources.append(
            SourceConfig(
                id=str(entry["id"]),
                name=str(entry["name"]),
                type=str(entry["type"]).lower(),
                region=str(entry.get("region", "GLOBAL")).upper(),
                enabled=bool(entry.get("enabled", True)),
                url=entry.get("url"),
                subreddit=entry.get("subreddit"),
                trusted_deal_feed=bool(entry.get("trusted_deal_feed", True)),
                require_homebrew_keyword=bool(entry.get("require_homebrew_keyword", True)),
                require_deal_keyword=bool(entry.get("require_deal_keyword", False)),
                default_category=entry.get("default_category"),
                notes=str(entry.get("notes", "")),
            )
        )
    return sources


def load_settings(base_dir: Path | None = None, env_file: Path | None = None) -> Settings:
    root = base_dir or Path.cwd()
    dotenv_path = env_file or (root / ".env")
    if dotenv_path.exists():
        load_dotenv(dotenv_path=dotenv_path, override=False)

    admin_raw = os.getenv("ADMIN_USER_IDS", "")
    admin_ids: set[int] = set()
    for part in admin_raw.split(","):
        cleaned = part.strip()
        if cleaned.isdigit():
            admin_ids.add(int(cleaned))

    db_rel = os.getenv("DATABASE_PATH", "data/homebrew_deals.db")
    db_path = Path(db_rel)
    if not db_path.is_absolute():
        db_path = root / db_path

    sources_rel = os.getenv("SOURCES_CONFIG_PATH", "config/sources.json")
    sources_path = Path(sources_rel)
    if not sources_path.is_absolute():
        sources_path = root / sources_path

    amazon_tags = {
        "US": os.getenv("AMAZON_TAG_US", "").strip(),
        "UK": os.getenv("AMAZON_TAG_UK", "").strip(),
        "DE": os.getenv("AMAZON_TAG_DE", "").strip(),
        "IT": os.getenv("AMAZON_TAG_IT", "").strip(),
        "FR": os.getenv("AMAZON_TAG_FR", "").strip(),
        "ES": os.getenv("AMAZON_TAG_ES", "").strip(),
        "CA": os.getenv("AMAZON_TAG_CA", "").strip(),
        "AU": os.getenv("AMAZON_TAG_AU", "").strip(),
    }
    amazon_tags = {k: v for k, v in amazon_tags.items() if v}

    raw_templates = _parse_json_dict(os.getenv("MERCHANT_AFFILIATE_TEMPLATES"))
    merchant_templates = {
        str(k).lower().strip(): str(v).strip()
        for k, v in raw_templates.items()
        if isinstance(v, str) and "{url}" in v
    }

    raw_params = _parse_json_dict(os.getenv("MERCHANT_QUERY_PARAMS"))
    merchant_query_params: dict[str, dict[str, str]] = {}
    for domain, mapping in raw_params.items():
        if isinstance(mapping, dict):
            merchant_query_params[str(domain).lower().strip()] = {
                str(pk): str(pv) for pk, pv in mapping.items()
            }

    affiliate = AffiliateConfig(
        amazon_tags=amazon_tags,
        geniuslink_domain=os.getenv("GENIUSLINK_DOMAIN", "").strip(),
        ebay_campid=os.getenv("EBAY_CAMPID", "").strip(),
        aliexpress_deeplink_template=os.getenv("ALIEXPRESS_DEEPLINK_TEMPLATE", "").strip(),
        merchant_templates=merchant_templates,
        merchant_query_params=merchant_query_params,
    )

    return Settings(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_channel_id=os.getenv("TELEGRAM_CHANNEL_ID", "").strip(),
        admin_user_ids=admin_ids,
        bot_brand_name=os.getenv("BOT_BRAND_NAME", "Homebrew Deals Worldwide").strip(),
        channel_invite_url=os.getenv("CHANNEL_INVITE_URL", "").strip(),
        affiliate_disclosure=os.getenv(
            "AFFILIATE_DISCLOSURE",
            "Disclosure: Some links are affiliate links and may earn a small commission at no extra cost to you.",
        ).strip(),
        scan_interval_minutes=max(5, _parse_int(os.getenv("SCAN_INTERVAL_MINUTES"), 30)),
        max_posts_per_run=max(1, _parse_int(os.getenv("MAX_POSTS_PER_RUN"), 5)),
        min_deal_score=max(0, min(100, _parse_int(os.getenv("MIN_DEAL_SCORE"), 45))),
        post_delay_seconds=max(0, _parse_int(os.getenv("POST_DELAY_SECONDS"), 3)),
        autopost_enabled=_parse_bool(os.getenv("AUTOPOST_ENABLED"), True),
        resolve_redirects=_parse_bool(os.getenv("RESOLVE_REDIRECTS"), True),
        database_path=db_path,
        sources_config_path=sources_path,
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        affiliate=affiliate,
        discord_webhook_url=os.getenv("DISCORD_WEBHOOK_URL", "").strip(),
        bluesky_handle=os.getenv("BLUESKY_HANDLE", "").strip(),
        bluesky_app_password=os.getenv("BLUESKY_APP_PASSWORD", "").strip(),
        sources=load_sources(sources_path),
    )
