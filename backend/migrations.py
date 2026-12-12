"""Tiny additive schema migration.

`Base.metadata.create_all` creates new tables but never alters existing ones.
Databases created by earlier versions (v3) therefore lack the columns that v4
added to `users` and `ads`. This adds them if missing; it never drops or
rewrites anything, and is safe to run on every start-up.
"""

import logging

from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

# table -> [(column, {dialect: DDL type + default})]
_ADDED_COLUMNS = {
    "user_ad_preferences": [
        ("preferred_language", "VARCHAR DEFAULT ''"),
        ("content_types", "VARCHAR DEFAULT ''"),
    ],
    "users": [
        ("is_active", "BOOLEAN DEFAULT {true}"),
    ],
    "ads": [
        ("call_to_action", "VARCHAR DEFAULT ''"),
        ("media_url", "VARCHAR DEFAULT \'\'"),
        ("media_type", "VARCHAR DEFAULT \'image\'"),
        ("advertiser", "VARCHAR DEFAULT ''"),
        ("destination_url", "VARCHAR DEFAULT ''"),
        ("placement", "VARCHAR DEFAULT 'any'"),
        ("status", "VARCHAR DEFAULT 'active'"),
        ("start_date", "{timestamp}"),
        ("end_date", "{timestamp}"),
        ("campaign_id", "INTEGER"),
    ],
    # Live news (RSS / API) support.
    "articles": [
        ("is_external", "BOOLEAN DEFAULT {false}"),
        ("source_name", "VARCHAR DEFAULT ''"),
        ("source_url", "VARCHAR DEFAULT ''"),
        ("fetched_at", "{timestamp}"),
        ("ingest_method", "VARCHAR DEFAULT ''"),
        ("ingest_provider", "VARCHAR DEFAULT ''"),
        # Additive, nullable video metadata (no backfill: old rows are image/text articles).
        ("video_url", "VARCHAR"),
        ("video_thumbnail_url", "VARCHAR"),
        ("video_mime_type", "VARCHAR"),
    ],
    "news_provider_state": [
        ("next_eligible_fetch_at", "{timestamp}"),
        ("last_request_at", "{timestamp}"),
        ("last_status_code", "INTEGER"),
        ("consecutive_failures", "INTEGER DEFAULT 0"),
    ],
    "interactions": [
        ("impression_id", "VARCHAR(36)"),
        ("anonymous_session_id", "VARCHAR(255)"),
        ("placement", "VARCHAR"),
        ("attribution_source", "VARCHAR(20)"),
    ],
    "ad_impressions": [
        # Older attribution deployments did not persist the impression event
        # time. Existing rows receive a migration-time value; new rows use
        # the model's server default.
        ("timestamp", "{timestamp} DEFAULT CURRENT_TIMESTAMP"),
    ],
    "recommendation_decisions": [
        ("experiment_variant", "VARCHAR(100)"),
        ("candidate_set_snapshot", "JSON"),
        ("context_snapshot", "JSON"),
        ("feature_schema_version", "VARCHAR(50)"),
        ("model_diagnostic", "JSON"),
    ],
}

_ANONYMOUS_SESSION_COLUMNS = (
    ("interactions", "anonymous_session_id"),
    ("recommendation_decisions", "anonymous_session_id"),
    ("ad_impressions", "anonymous_session_id"),
)
_ANONYMOUS_SESSION_LENGTH = 255

_ADDED_INDEXES = {
    "articles": [
        ("ix_articles_status_published", "CREATE INDEX IF NOT EXISTS ix_articles_status_published ON articles (status, published_at)"),
        ("ix_articles_status_category_published", "CREATE INDEX IF NOT EXISTS ix_articles_status_category_published ON articles (status, category, published_at)"),
    ],
    "interactions": [
        (
            "ix_interactions_ad_type",
            "CREATE INDEX IF NOT EXISTS ix_interactions_ad_type "
            "ON interactions (ad_id, interaction_type)",
        ),
        (
            "ix_interactions_impression",
            "CREATE INDEX IF NOT EXISTS ix_interactions_impression "
            "ON interactions (impression_id, interaction_type)",
        ),
        (
            "uq_interactions_impression_type_legacy",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_interactions_impression_type_legacy "
            "ON interactions (impression_id, interaction_type) "
            "WHERE impression_id IS NOT NULL",
        ),
    ],
    "recommendation_experiments": [
        (
            "uq_recommendation_experiments_one_active",
            "CREATE UNIQUE INDEX IF NOT EXISTS "
            "uq_recommendation_experiments_one_active "
            "ON recommendation_experiments (status) WHERE status = 'active'",
        ),
    ],
}


def _limit_lock_wait(conn) -> None:
    """Fail after a few seconds, not forever, if another session holds the table."""
    if conn.dialect.name == "postgresql":
        conn.execute(text("SET LOCAL lock_timeout = '10s'"))


def _add_indexes(engine) -> None:
    for table, indexes in _ADDED_INDEXES.items():
        inspector = inspect(engine)
        if not inspector.has_table(table):
            continue
        existing = {index["name"] for index in inspector.get_indexes(table)}
        columns = {c["name"] for c in inspector.get_columns(table)}
        for name, ddl in indexes:
            if name in existing or (table == "articles" and not {"status", "published_at"} <= columns):
                continue
            try:
                with engine.begin() as conn:
                    _limit_lock_wait(conn)
                    conn.execute(text(ddl))
            except OperationalError:
                if "UNIQUE" in ddl:
                    raise  # protects data integrity: do not start without it
                # A speed-up only. The app works without it; the next start tries again.
                logging.getLogger("uvicorn.error").warning(
                    "Could not create index %s (table busy); continuing without it.", name
                )


def ensure_schema(engine) -> list[str]:
    """Add any v4 columns missing from existing tables. Returns what was added."""
    # The table is state for the code-configured RSS registry; it does not
    # replace that registry. create_all/checkfirst is additive and preserves
    # existing article and user data.
    from models import (
        AdPerformanceEvaluation,
        AdPerformancePolicy,
        ContextualBanditState,
        ContextualFeedback,
        RSSFeed,
    )

    RSSFeed.__table__.create(bind=engine, checkfirst=True)
    AdPerformancePolicy.__table__.create(bind=engine, checkfirst=True)
    AdPerformanceEvaluation.__table__.create(bind=engine, checkfirst=True)
    ContextualBanditState.__table__.create(bind=engine, checkfirst=True)
    ContextualFeedback.__table__.create(bind=engine, checkfirst=True)
    is_sqlite = engine.dialect.name == "sqlite"
    fmt = {
        "true": "1" if is_sqlite else "TRUE",
        "false": "0" if is_sqlite else "FALSE",
        "timestamp": "DATETIME" if is_sqlite else "TIMESTAMP WITH TIME ZONE",
    }
    inspector = inspect(engine)
    added: list[str] = []
    with engine.begin() as conn:
        _limit_lock_wait(conn)
        # Inspect through the SAME connection: a second connection would wait on the table
        # this transaction has just altered, and startup would hang on itself.
        inspector = inspect(conn)
        for table, columns in _ADDED_COLUMNS.items():
            if not inspector.has_table(table):
                continue  # create_all will build it with every column
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns:
                if name in existing:
                    continue
                conn.execute(
                    text(f'ALTER TABLE {table} ADD COLUMN {name} {ddl.format(**fmt)}')
                )
                added.append(f"{table}.{name}")
        # Rows that predate the column get a sensible value.
        if "users.is_active" in added:
            conn.execute(text("UPDATE users SET is_active = " + fmt["true"]))
        if "ads.status" in added:
            conn.execute(text("UPDATE ads SET status = 'active'"))
        if "ads.placement" in added:
            conn.execute(text("UPDATE ads SET placement = 'any'"))
        if "articles.source_url" in added and inspector.has_table("articles"):
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_source_url ON articles (source_url)"))
        # PostgreSQL enforces VARCHAR lengths, so upgrade the columns created
        # by earlier attribution deployments. SQLite does not enforce a
        # VARCHAR length and does not support ALTER COLUMN TYPE; fresh SQLite
        # databases receive the current model definition via create_all.
        if engine.dialect.name == "postgresql":
            for table, column in _ANONYMOUS_SESSION_COLUMNS:
                if not inspector.has_table(table):
                    continue
                column_info = next(
                    (item for item in inspect(conn).get_columns(table) if item["name"] == column),
                    None,
                )
                length = getattr(column_info["type"], "length", None) if column_info else None
                if length is not None and length < _ANONYMOUS_SESSION_LENGTH:
                    conn.execute(
                        text(
                            f'ALTER TABLE "{table}" ALTER COLUMN "{column}" '
                            f"TYPE VARCHAR({_ANONYMOUS_SESSION_LENGTH})"
                        )
                    )
                    added.append(f"{table}.{column}:varchar({_ANONYMOUS_SESSION_LENGTH})")
    _add_indexes(engine)
    return added
