"""Six-provider scheduling, GDELT, quota guard and plan policy. All HTTP is mocked; no real quota is used."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import models, news_providers as np

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
GDELT_BODY = {"articles": [
    {"url": "https://example.com/a", "title": "New AI chip announced", "seendate": "20261201T100000Z", "socialimage": "https://example.com/a.jpg", "domain": "example.com", "language": "English"},
    {"url": "https://example.org/b", "title": "Markets rally on trade news", "seendate": "20261201T090000Z", "socialimage": "", "domain": "example.org"},
]}
KEYS = ["GNEWS_API_KEY", "MEDIASTACK_API_KEY", "NEWSAPI_API_KEY", "WORLDNEWS_API_KEY", "NEWSDATA_API_KEY"]


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("MABLYTIC_ENV", "development")
    for k in KEYS + ["NEWS_API_REFRESH_HOURS", "GDELT_QUERY", "GDELT_MAX_RECORDS", "GDELT_REFRESH_HOURS", "GDELT_ENABLED"]:
        monkeypatch.delenv(k, raising=False)
    for p in ("GNEWS", "MEDIASTACK", "NEWSAPI", "WORLDNEWS", "NEWSDATA"):
        monkeypatch.delenv(f"{p}_REFRESH_HOURS", raising=False)
        monkeypatch.delenv(f"{p}_PLAN", raising=False)
        monkeypatch.delenv(f"{p}_ENABLED", raising=False)
    return monkeypatch


@pytest.fixture
def S():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def run(S, handler, now=T0):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    np.run_providers(S, client, now=now, sleep=lambda s: None)


def ok_handler(calls):
    def h(req):
        calls.append(req)
        if "gdeltproject" in req.url.host:
            return httpx.Response(200, json=GDELT_BODY)
        return httpx.Response(200, json={"articles": [{"title": "A", "url": "https://e.com/a"}] * 2, "data": [], "news": [], "results": []})
    return h


def test_default_intervals_for_all_six(env):
    assert {n: np.interval_hours(n) for n in np.ORDER} == {"GNews": 48, "Mediastack": 72, "NewsAPI": 72, "WorldNewsAPI": 72, "NewsData.io": 72, "GDELT": 72}


def test_intervals_are_independent_validated_and_ignore_legacy_shared_variable(env):
    env.setenv("NEWS_API_REFRESH_HOURS", "1")  # obsolete; must not override anything
    env.setenv("GNEWS_REFRESH_HOURS", "96")
    env.setenv("GDELT_REFRESH_HOURS", "0")      # invalid -> default
    env.setenv("MEDIASTACK_REFRESH_HOURS", "abc")
    assert np.interval_hours("GNews") == 96 and np.interval_hours("GDELT") == 72
    assert np.interval_hours("Mediastack") == 72 and np.interval_hours("NewsData.io") == 72


def test_gdelt_needs_no_api_key_and_sends_one_documented_request(env, S):
    calls = []
    assert np.eligibility("GDELT") == (True, "")
    run(S, ok_handler(calls))
    assert len(calls) == 1
    q = dict(calls[0].url.params)
    assert calls[0].method == "GET" and str(calls[0].url).startswith("https://api.gdeltproject.org/api/v2/doc/doc")
    assert (q["mode"], q["format"], q["sort"], q["maxrecords"]) == ("artlist", "json", "datedesc", "10")
    assert "startdatetime" in q and q["query"].startswith("(technology OR business") and not any("key" in k for k in q)
    assert "Authorization" not in calls[0].headers


def test_gdelt_normalizes_articles_and_does_not_duplicate(env, S):
    calls = []
    run(S, ok_handler(calls))
    db = S()
    rows = db.query(models.Article).order_by(models.Article.id).all()
    assert len(rows) == 2 and {r.ingest_provider for r in rows} == {"GDELT"} and {r.ingest_method for r in rows} == {"api"}
    first = next(r for r in rows if r.source_url == "https://example.com/a")
    assert first.source_name == "example.com via GDELT" and first.image_url == "https://example.com/a.jpg" and first.category == "Technology"
    run(S, ok_handler(calls), now=T0 + timedelta(hours=73))
    assert S().query(models.Article).count() == 2 and len(calls) == 2


def test_gdelt_watermark_uses_last_success_with_overlap(env, S):
    calls = []
    run(S, ok_handler(calls))
    run(S, ok_handler(calls), now=T0 + timedelta(hours=73))
    start = dict(calls[1].url.params)["startdatetime"]
    assert start == (T0 - timedelta(hours=2)).strftime("%Y%m%d%H%M%S")


def test_gdelt_max_records_is_configurable_and_capped(env, S):
    env.setenv("GDELT_MAX_RECORDS", "500")
    assert np.gdelt_max_records() == 250
    env.setenv("GDELT_MAX_RECORDS", "3")
    many = {"articles": [{"url": f"https://e.com/{i}", "title": f"T{i}", "seendate": "20261201T100000Z", "domain": "e.com"} for i in range(10)]}
    assert len(np.parse_gdelt(many, T0)) == 3
    env.delenv("GDELT_MAX_RECORDS")
    assert np.gdelt_max_records() == 10


def test_blank_gdelt_query_uses_documented_default_single_query(env):
    env.setenv("GDELT_QUERY", "   ")
    assert np.gdelt_query() == np.GDELT_DEFAULT_QUERY
    env.setenv("GDELT_QUERY", "(sourcelang:spanish OR climate)")
    assert "sourcelang:" in np.gdelt_params(None, T0)["query"] and np.gdelt_params(None, T0)["query"].count("sourcelang") == 1


@pytest.mark.parametrize("response", [
    httpx.Response(200, text="<html><body>Gateway error</body></html>"),
    httpx.Response(200, text="not json at all"),
    httpx.Response(200, json=["unexpected", "list"]),
])
def test_gdelt_malformed_or_unexpected_responses_fail_safely(env, S, response):
    run(S, lambda req: response)
    s = S().get(models.NewsProviderState, "GDELT")
    assert s.last_error and s.last_success_at is None and S().query(models.Article).count() == 0
    assert s.next_eligible_fetch_at is not None and s.consecutive_failures == 1


def test_gdelt_rate_limit_body_and_429_set_cooldown_without_retry(env, S):
    calls = []
    def h(req):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "7200"}, text="Please limit requests to one every 5 seconds")
    run(S, h)
    s = S().get(models.NewsProviderState, "GDELT")
    assert s.last_status_code == 429 and "rate" in s.last_error.lower() and len(calls) == 1
    nxt = np._utc(s.next_eligible_fetch_at)
    assert nxt - T0 >= timedelta(hours=12)
    run(S, h, now=T0 + timedelta(hours=1))  # still cooling down: no request
    assert len(calls) == 1
    body_limit = httpx.Response(200, text="Please limit requests to one every 5 seconds.")
    with pytest.raises(np.ProviderError) as e:
        np._json(body_limit)
    assert e.value.rate_limited


def test_pacing_enforces_five_seconds_between_requests(env, S):
    db = S()
    np._state(db, "GDELT", create=True)
    t = {"now": T0}
    sleeps = []
    assert np.reserve_slot(db, "GDELT", lambda: t["now"], sleeps.append) is True
    t["now"] = T0 + timedelta(seconds=2)
    assert np.reserve_slot(db, "GDELT", lambda: t["now"], sleeps.append, tries=2) is False and sleeps
    t["now"] = T0 + timedelta(seconds=5)
    assert np.reserve_slot(db, "GDELT", lambda: t["now"], sleeps.append) is True


def test_two_workers_cannot_both_claim_the_same_slot(env, S):
    a, b = S(), S()
    sa, sb = np._state(a, "GDELT", create=True), np._state(b, "GDELT")
    assert np.claim(a, sa, "GDELT", T0) is True
    assert np.claim(b, sb, "GDELT", T0) is False
    assert a.get(models.NewsProviderState, "GDELT").runs == 1


def test_second_worker_run_sends_no_duplicate_request(env, S):
    calls = []
    run(S, ok_handler(calls))
    run(S, ok_handler(calls), now=T0 + timedelta(seconds=30))
    assert len(calls) == 1


def test_restart_does_not_repeat_request_and_schedule_persists(env, S):
    calls = []
    run(S, ok_handler(calls))
    s = S().get(models.NewsProviderState, "GDELT")
    assert np._utc(s.next_eligible_fetch_at) == T0 + timedelta(hours=72) and np._utc(s.last_attempt_at) == T0
    run(S, ok_handler(calls), now=T0 + timedelta(hours=71))
    assert len(calls) == 1


def test_all_six_providers_run_on_independent_schedules(env, S):
    for k in KEYS:
        env.setenv(k, "x")
    env.setenv("GNEWS_REFRESH_HOURS", "48")
    env.setenv("NEWSAPI_ENABLED", "true")
    hosts = []
    def h(req):
        hosts.append(req.url.host)
        return httpx.Response(200, json={"articles": [], "data": [], "news": [], "results": []})
    run(S, h)
    assert len(hosts) == 6 and len(set(hosts)) == 6
    hosts.clear()
    run(S, h, now=T0 + timedelta(hours=49))
    assert hosts == ["gnews.io"]
    hosts.clear()
    run(S, h, now=T0 + timedelta(hours=73))
    assert sorted(hosts) == sorted(["api.mediastack.com", "newsapi.org", "api.worldnewsapi.com", "newsdata.io", "api.gdeltproject.org"])


def test_one_provider_failing_does_not_touch_the_others(env, S):
    env.setenv("GNEWS_API_KEY", "x")
    def h(req):
        if "gnews" in req.url.host:
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json=GDELT_BODY)
    run(S, h)
    db = S()
    g, d = db.get(models.NewsProviderState, "GNews"), db.get(models.NewsProviderState, "GDELT")
    assert g.last_error == "HTTP 500" and g.last_success_at is None
    assert d.last_success_at is not None and np._utc(d.next_eligible_fetch_at) == T0 + timedelta(hours=72)


def test_failure_cooldown_is_persisted_and_grows(env, S):
    env.setenv("GNEWS_API_KEY", "x")
    fail = lambda req: httpx.Response(500, text="x") if "gnews" in req.url.host else httpx.Response(200, json={"articles": []})
    run(S, fail)
    s = S().get(models.NewsProviderState, "GNews")
    assert np._utc(s.next_eligible_fetch_at) == T0 + timedelta(hours=6) and s.last_attempt_at is not None
    run(S, fail, now=T0 + timedelta(hours=7))
    assert np._utc(S().get(models.NewsProviderState, "GNews").next_eligible_fetch_at) == T0 + timedelta(hours=7 + 12)


def test_health_lists_six_providers_and_never_calls_out(env, S):
    rows = np.health(S())
    assert [r["provider"] for r in rows] == ["GNews", "Mediastack", "NewsAPI", "WorldNewsAPI", "NewsData.io", "GDELT"]
    g = rows[-1]
    assert g["auth_label"] == "Public API - No API key required" and g["requires_api_key"] is False and g["configured"] is True
    assert g["enabled"] is True and g["interval_hours"] == 72 and g["max_articles_per_request"] == 10
    assert "5 seconds" in g["rate_limit_note"] and g["quota_status"].startswith("Rate-limited; no fixed daily/monthly allowance")
    assert rows[0]["configured"] is False and rows[0]["disabled_reason"] == "No API key configured."


def test_gdelt_disabled_flag_sends_nothing_and_shows_reason(env, S):
    env.setenv("GDELT_ENABLED", "false")
    calls = []
    run(S, ok_handler(calls))
    assert calls == [] and "GDELT_ENABLED" in np.health(S())[-1]["disabled_reason"]


def test_production_plan_policy(env):
    env.setenv("MABLYTIC_ENV", "production")
    for k in KEYS:
        env.setenv(k, "x")
    env.setenv("NEWSAPI_ENABLED", "true")
    ok, why = np.eligibility("NewsAPI")
    assert not ok and "Developer plan" in why
    env.setenv("NEWSAPI_PLAN", "free_verified")
    assert not np.eligibility("NewsAPI")[0]  # a free NewsAPI plan can never run in production
    env.setenv("NEWSAPI_PLAN", "paid")
    assert np.eligibility("NewsAPI")[0]
    ok, why = np.eligibility("GNews")
    assert not ok and "GNEWS_PLAN" in why
    env.setenv("GNEWS_PLAN", "free_verified")
    assert np.eligibility("GNews")[0] and np.eligibility("GDELT")[0]
    env.setenv("MABLYTIC_ENV", "development")
    env.delenv("GNEWS_PLAN")
    assert np.eligibility("GNews")[0]


def test_newsapi_is_off_by_default_even_with_a_key(env):
    env.setenv("NEWSAPI_API_KEY", "x")
    assert np.eligibility("NewsAPI") == (False, "Disabled by configuration (NEWSAPI_ENABLED).")


def test_quota_tracking_counts_real_requests_and_worldnews_points(env, S):
    env.setenv("WORLDNEWS_API_KEY", "x")
    body = {"news": [{"title": f"T{i}", "url": f"https://e.com/{i}"} for i in range(10)]}
    run(S, lambda req: httpx.Response(200, json=body) if "worldnews" in req.url.host else httpx.Response(200, json={}))
    n, pts = np.usage(S(), "WorldNewsAPI", T0 + timedelta(minutes=1))
    assert n == 1 and pts == pytest.approx(1.1)
    row = next(r for r in np.health(S()) if r["provider"] == "WorldNewsAPI")
    assert row["points_30d"] == 0 or row["points_30d"] is not None


def test_local_quota_guard_blocks_requests_over_the_cap(env, S):
    env.setenv("MEDIASTACK_API_KEY", "x")
    env.setenv("MEDIASTACK_REFRESH_HOURS", "1")
    db = S()
    for i in range(12):
        db.add(models.NewsProviderRequest(provider="Mediastack", requested_at=T0 - timedelta(days=i), status_code=200, points=1.0, outcome="ok"))
    db.commit()
    calls = []
    run(S, lambda req: calls.append(req.url.host) or httpx.Response(200, json={"data": []}))
    assert "api.mediastack.com" not in calls
    assert "quota guard" in S().get(models.NewsProviderState, "Mediastack").last_error.lower()


def test_pagination_and_retries_do_not_exist_one_request_per_run(env, S):
    env.setenv("GNEWS_API_KEY", "x")
    calls = []
    run(S, lambda req: calls.append(req) or httpx.Response(500, text="x"))
    assert sum("gnews" in c.url.host for c in calls) == 1
