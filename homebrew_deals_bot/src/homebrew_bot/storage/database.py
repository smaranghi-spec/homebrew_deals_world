"""SQLite storage layer with deduplication, user preferences, keyword watches, and analytics."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional

from ..models import CATEGORIES, Deal, UserProfile, utc_now_iso


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS deals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    original_url TEXT NOT NULL,
    affiliate_url TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    merchant TEXT NOT NULL,
    category TEXT NOT NULL,
    region TEXT NOT NULL,
    score INTEGER NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    price_text TEXT,
    original_price_text TEXT,
    discount_percent INTEGER,
    coupon_code TEXT,
    currency TEXT,
    image_url TEXT,
    asin TEXT,
    published_at TEXT,
    created_at TEXT NOT NULL,
    posted_to_channel INTEGER NOT NULL DEFAULT 0,
    channel_message_id INTEGER
);

CREATE INDEX IF NOT EXISTS idx_deals_created_at ON deals(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_deals_region_cat ON deals(region, category);
CREATE INDEX IF NOT EXISTS idx_deals_asin ON deals(asin);
CREATE INDEX IF NOT EXISTS idx_deals_posted ON deals(posted_to_channel, score DESC);

CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    region TEXT NOT NULL DEFAULT 'GLOBAL',
    categories_json TEXT NOT NULL,
    alerts_enabled INTEGER NOT NULL DEFAULT 1,
    min_score INTEGER NOT NULL DEFAULT 45,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_keywords (
    user_id INTEGER NOT NULL,
    keyword TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, keyword),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bot_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    status TEXT NOT NULL,
    items_fetched INTEGER NOT NULL DEFAULT 0,
    new_deals INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    ran_at TEXT NOT NULL
);
"""


class Database:
    """Thread-safe SQLite repository for deals, users, alerts, and source health."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._conn.execute("PRAGMA journal_mode = WAL;")
        self._conn.executescript(SCHEMA_SQL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------------
    # Deals & Deduplication
    # ------------------------------------------------------------------
    def is_duplicate_deal(
        self,
        fingerprint: str,
        title: str,
        asin: Optional[str] = None,
        lookback_days: int = 7,
    ) -> bool:
        """Check exact fingerprint, recent ASIN reuse, or high title similarity."""
        row = self._conn.execute(
            "SELECT 1 FROM deals WHERE fingerprint = ? LIMIT 1",
            (fingerprint,),
        ).fetchone()
        if row:
            return True

        cutoff = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).isoformat()

        if asin:
            asin_row = self._conn.execute(
                "SELECT 1 FROM deals WHERE asin = ? AND created_at >= ? LIMIT 1",
                (asin, cutoff),
            ).fetchone()
            if asin_row:
                return True

        recent_titles = self._conn.execute(
            "SELECT title FROM deals WHERE created_at >= ? ORDER BY id DESC LIMIT 150",
            (cutoff,),
        ).fetchall()
        norm_title = title.lower().strip()
        for existing in recent_titles:
            ratio = SequenceMatcher(None, norm_title, existing["title"].lower().strip()).ratio()
            if ratio >= 0.88:
                return True

        return False

    def save_deal(self, deal: Deal) -> Optional[Deal]:
        """Insert a deal if unique; returns persisted Deal with id or None if duplicate."""
        if self.is_duplicate_deal(deal.fingerprint, deal.title, deal.asin):
            return None

        cur = self._conn.execute(
            """
            INSERT INTO deals (
                fingerprint, title, original_url, affiliate_url,
                source_id, source_name, merchant, category, region, score,
                summary, price_text, original_price_text, discount_percent,
                coupon_code, currency, image_url, asin, published_at,
                created_at, posted_to_channel, channel_message_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                deal.fingerprint,
                deal.title,
                deal.original_url,
                deal.affiliate_url,
                deal.source_id,
                deal.source_name,
                deal.merchant,
                deal.category,
                deal.region,
                deal.score,
                deal.summary,
                deal.price_text,
                deal.original_price_text,
                deal.discount_percent,
                deal.coupon_code,
                deal.currency,
                deal.image_url,
                deal.asin,
                deal.published_at,
                deal.created_at,
                1 if deal.posted_to_channel else 0,
                deal.channel_message_id,
            ),
        )
        self._conn.commit()
        deal.id = int(cur.lastrowid)
        return deal

    def mark_deal_posted(self, deal_id: int, channel_message_id: Optional[int] = None) -> None:
        self._conn.execute(
            "UPDATE deals SET posted_to_channel = 1, channel_message_id = ? WHERE id = ?",
            (channel_message_id, deal_id),
        )
        self._conn.commit()

    def get_unposted_deals(self, min_score: int, limit: int = 5) -> list[Deal]:
        """Select top unposted deals while interleaving sources for worldwide variety."""
        rows = self._conn.execute(
            """
            SELECT * FROM deals
            WHERE posted_to_channel = 0 AND score >= ?
            ORDER BY score DESC, id DESC
            LIMIT ?
            """,
            (min_score, max(limit * 6, 30)),
        ).fetchall()
        candidates = [self._row_to_deal(r) for r in rows]
        if len(candidates) <= limit:
            return candidates

        by_source: dict[str, list[Deal]] = {}
        for deal in candidates:
            by_source.setdefault(deal.source_id, []).append(deal)

        selected: list[Deal] = []
        source_keys = list(by_source.keys())
        while len(selected) < limit and source_keys:
            next_keys: list[str] = []
            for key in source_keys:
                bucket = by_source[key]
                if bucket and len(selected) < limit:
                    selected.append(bucket.pop(0))
                if bucket:
                    next_keys.append(key)
            source_keys = next_keys
        return selected

    def get_top_deals_since(self, days: int = 7, limit: int = 5) -> list[Deal]:
        """Return top-scoring deals from the last N days, interleaved across regions."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        rows = self._conn.execute(
            """
            SELECT * FROM deals
            WHERE created_at >= ?
            ORDER BY score DESC, discount_percent DESC, id DESC
            LIMIT ?
            """,
            (cutoff, max(limit * 5, 25)),
        ).fetchall()
        candidates = [self._row_to_deal(r) for r in rows]
        if len(candidates) <= limit:
            return candidates

        by_region: dict[str, list[Deal]] = {}
        for deal in candidates:
            by_region.setdefault(deal.region, []).append(deal)

        selected: list[Deal] = []
        keys = list(by_region.keys())
        while len(selected) < limit and keys:
            next_keys: list[str] = []
            for key in keys:
                bucket = by_region[key]
                if bucket and len(selected) < limit:
                    selected.append(bucket.pop(0))
                if bucket:
                    next_keys.append(key)
            keys = next_keys
        return selected

    def get_recent_deals(
        self,
        region: str = "GLOBAL",
        categories: Optional[list[str]] = None,
        limit: int = 5,
        offset: int = 0,
    ) -> list[Deal]:
        clauses: list[str] = []
        params: list[object] = []

        if region and region != "GLOBAL":
            if region == "EU":
                clauses.append("(region IN ('EU', 'IT') OR region = 'GLOBAL')")
            else:
                clauses.append("(region = ? OR region = 'GLOBAL')")
                params.append(region)

        if categories:
            placeholders = ",".join("?" for _ in categories)
            clauses.append(f"category IN ({placeholders})")
            params.extend(categories)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])

        rows = self._conn.execute(
            f"SELECT * FROM deals {where_sql} ORDER BY id DESC LIMIT ? OFFSET ?",
            params,
        ).fetchall()
        return [self._row_to_deal(r) for r in rows]

    def count_deals(
        self,
        region: str = "GLOBAL",
        categories: Optional[list[str]] = None,
    ) -> int:
        clauses: list[str] = []
        params: list[object] = []

        if region and region != "GLOBAL":
            if region == "EU":
                clauses.append("(region IN ('EU', 'IT') OR region = 'GLOBAL')")
            else:
                clauses.append("(region = ? OR region = 'GLOBAL')")
                params.append(region)

        if categories:
            placeholders = ",".join("?" for _ in categories)
            clauses.append(f"category IN ({placeholders})")
            params.extend(categories)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        row = self._conn.execute(
            f"SELECT COUNT(*) AS cnt FROM deals {where_sql}",
            params,
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def search_deals(self, query: str, region: str = "GLOBAL", limit: int = 8) -> list[Deal]:
        like = f"%{query.strip()}%"
        params: list[object] = [like, like, like]
        region_sql = ""
        if region and region != "GLOBAL":
            if region == "EU":
                region_sql = "AND (region IN ('EU', 'IT') OR region = 'GLOBAL')"
            else:
                region_sql = "AND (region = ? OR region = 'GLOBAL')"
                params.append(region)
        params.append(limit)
        rows = self._conn.execute(
            f"""
            SELECT * FROM deals
            WHERE (title LIKE ? OR summary LIKE ? OR merchant LIKE ?)
            {region_sql}
            ORDER BY id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [self._row_to_deal(r) for r in rows]

    def _row_to_deal(self, row: sqlite3.Row) -> Deal:
        return Deal(
            id=int(row["id"]),
            fingerprint=row["fingerprint"],
            title=row["title"],
            original_url=row["original_url"],
            affiliate_url=row["affiliate_url"],
            source_id=row["source_id"],
            source_name=row["source_name"],
            merchant=row["merchant"],
            category=row["category"],
            region=row["region"],
            score=int(row["score"]),
            summary=row["summary"],
            price_text=row["price_text"],
            original_price_text=row["original_price_text"],
            discount_percent=row["discount_percent"],
            coupon_code=row["coupon_code"],
            currency=row["currency"],
            image_url=row["image_url"],
            asin=row["asin"],
            published_at=row["published_at"],
            created_at=row["created_at"],
            posted_to_channel=bool(row["posted_to_channel"]),
            channel_message_id=row["channel_message_id"],
        )

    # ------------------------------------------------------------------
    # Users & Alert Subscriptions
    # ------------------------------------------------------------------
    def get_or_create_user(
        self,
        user_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
    ) -> UserProfile:
        row = self._conn.execute(
            "SELECT * FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if row:
            if username != row["username"] or first_name != row["first_name"]:
                self._conn.execute(
                    "UPDATE users SET username = ?, first_name = ?, updated_at = ? WHERE user_id = ?",
                    (username, first_name, utc_now_iso(), user_id),
                )
                self._conn.commit()
            return self._row_to_user(row)

        now = utc_now_iso()
        default_cats = list(CATEGORIES.keys())
        self._conn.execute(
            """
            INSERT INTO users (
                user_id, username, first_name, region, categories_json,
                alerts_enabled, min_score, created_at, updated_at
            ) VALUES (?, ?, ?, 'GLOBAL', ?, 1, 45, ?, ?)
            """,
            (user_id, username, first_name, json.dumps(default_cats), now, now),
        )
        self._conn.commit()
        return UserProfile(
            user_id=user_id,
            username=username,
            first_name=first_name,
            region="GLOBAL",
            categories=default_cats,
            alerts_enabled=True,
            min_score=45,
            created_at=now,
            updated_at=now,
        )

    def update_user_region(self, user_id: int, region: str) -> None:
        self._conn.execute(
            "UPDATE users SET region = ?, updated_at = ? WHERE user_id = ?",
            (region, utc_now_iso(), user_id),
        )
        self._conn.commit()

    def update_user_categories(self, user_id: int, categories: list[str]) -> None:
        self._conn.execute(
            "UPDATE users SET categories_json = ?, updated_at = ? WHERE user_id = ?",
            (json.dumps(categories), utc_now_iso(), user_id),
        )
        self._conn.commit()

    def set_user_alerts(self, user_id: int, enabled: bool) -> None:
        self._conn.execute(
            "UPDATE users SET alerts_enabled = ?, updated_at = ? WHERE user_id = ?",
            (1 if enabled else 0, utc_now_iso(), user_id),
        )
        self._conn.commit()

    def add_keyword_watch(self, user_id: int, keyword: str) -> bool:
        cleaned = keyword.strip().lower()
        if not cleaned or len(cleaned) < 2:
            return False
        cur = self._conn.execute(
            "INSERT OR IGNORE INTO user_keywords (user_id, keyword, created_at) VALUES (?, ?, ?)",
            (user_id, cleaned, utc_now_iso()),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def remove_keyword_watch(self, user_id: int, keyword: str) -> bool:
        cleaned = keyword.strip().lower()
        cur = self._conn.execute(
            "DELETE FROM user_keywords WHERE user_id = ? AND keyword = ?",
            (user_id, cleaned),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def get_user_keywords(self, user_id: int) -> list[str]:
        rows = self._conn.execute(
            "SELECT keyword FROM user_keywords WHERE user_id = ? ORDER BY keyword ASC",
            (user_id,),
        ).fetchall()
        return [r["keyword"] for r in rows]

    def find_matching_alert_users(self, deal: Deal) -> list[tuple[UserProfile, Optional[str]]]:
        """Return users who should receive a DM alert for this deal + matched keyword if any."""
        rows = self._conn.execute(
            "SELECT * FROM users WHERE alerts_enabled = 1"
        ).fetchall()

        kw_rows = self._conn.execute("SELECT user_id, keyword FROM user_keywords").fetchall()
        kw_by_user: dict[int, list[str]] = {}
        for kr in kw_rows:
            kw_by_user.setdefault(int(kr["user_id"]), []).append(kr["keyword"])

        searchable = f"{deal.title} {deal.summary} {deal.merchant}".lower()
        matched: list[tuple[UserProfile, Optional[str]]] = []

        for row in rows:
            user = self._row_to_user(row)
            region_ok = (
                user.region == "GLOBAL"
                or deal.region == "GLOBAL"
                or user.region == deal.region
                or (user.region == "EU" and deal.region == "IT")
            )
            if not region_ok:
                continue

            # Explicit keyword watch always triggers (regardless of score threshold)
            user_kws = kw_by_user.get(user.user_id, [])
            hit_kw = next((kw for kw in user_kws if kw in searchable), None)
            if hit_kw:
                matched.append((user, hit_kw))
                continue

            # Otherwise trigger if user watches this category and deal meets score
            if deal.category in user.categories and deal.score >= user.min_score:
                matched.append((user, None))

        return matched

    def _row_to_user(self, row: sqlite3.Row) -> UserProfile:
        try:
            cats = json.loads(row["categories_json"])
            if not isinstance(cats, list):
                cats = list(CATEGORIES.keys())
        except json.JSONDecodeError:
            cats = list(CATEGORIES.keys())
        return UserProfile(
            user_id=int(row["user_id"]),
            username=row["username"],
            first_name=row["first_name"],
            region=row["region"],
            categories=cats,
            alerts_enabled=bool(row["alerts_enabled"]),
            min_score=int(row["min_score"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------
    # Settings & Source Telemetry
    # ------------------------------------------------------------------
    def get_setting(self, key: str, default: str = "") -> str:
        row = self._conn.execute(
            "SELECT value FROM bot_settings WHERE key = ?",
            (key,),
        ).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self._conn.execute(
            """
            INSERT INTO bot_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, value, utc_now_iso()),
        )
        self._conn.commit()

    def record_source_run(
        self,
        source_id: str,
        status: str,
        items_fetched: int = 0,
        new_deals: int = 0,
        error_message: Optional[str] = None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO source_runs (source_id, status, items_fetched, new_deals, error_message, ran_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (source_id, status, items_fetched, new_deals, error_message, utc_now_iso()),
        )
        self._conn.commit()

    def get_stats(self) -> dict[str, object]:
        total_deals = self._conn.execute("SELECT COUNT(*) AS c FROM deals").fetchone()["c"]
        posted_deals = self._conn.execute(
            "SELECT COUNT(*) AS c FROM deals WHERE posted_to_channel = 1"
        ).fetchone()["c"]
        total_users = self._conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        alert_users = self._conn.execute(
            "SELECT COUNT(*) AS c FROM users WHERE alerts_enabled = 1"
        ).fetchone()["c"]
        keyword_watches = self._conn.execute(
            "SELECT COUNT(*) AS c FROM user_keywords"
        ).fetchone()["c"]

        by_region = {
            r["region"]: int(r["c"])
            for r in self._conn.execute(
                "SELECT region, COUNT(*) AS c FROM deals GROUP BY region ORDER BY c DESC"
            ).fetchall()
        }
        by_category = {
            r["category"]: int(r["c"])
            for r in self._conn.execute(
                "SELECT category, COUNT(*) AS c FROM deals GROUP BY category ORDER BY c DESC"
            ).fetchall()
        }
        last_run = self._conn.execute(
            "SELECT ran_at FROM source_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()

        return {
            "total_deals": int(total_deals),
            "posted_deals": int(posted_deals),
            "total_users": int(total_users),
            "alert_users": int(alert_users),
            "keyword_watches": int(keyword_watches),
            "by_region": by_region,
            "by_category": by_category,
            "last_scan_at": last_run["ran_at"] if last_run else None,
        }
