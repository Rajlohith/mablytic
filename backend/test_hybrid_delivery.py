"""Fixed article distribution: signed-in 2 relevant + 1 preference, anonymous relevant only, never unrelated filler."""
import random
from types import SimpleNamespace as N

import ad_rotation
import hybrid_delivery as h

SECTIONS = ad_rotation.sections_by_ad_category({"tech": ["Technology"], "sports": ["Sports"], "food": ["Health"], "travel": ["Travel"]})
ARTICLE = N(title="Chips", summary="", category="Technology")


def ads(spec):
    """spec: list of (category, n); ids are unique and increasing."""
    out, i = [], 0
    for category, n in spec:
        for _ in range(n):
            out.append(N(id=i, category=category, title=f"{category} ad {i}"))
            i += 1
    return out


def run(candidates, count=3, preferences=(), logged_in=False, seed=0, excluded=()):
    state, trace = [], []

    def pick(pool, n, skip):
        got = [a for a in pool if a.id not in skip][:n]
        state.extend({"id": a.id} for a in got)
        return got

    out = h.select(pick, candidates, count, set(excluded), set(preferences), ARTICLE, state, trace,
                   random.Random(seed), logged_in=logged_in, ad_sections=SECTIONS)
    return out, state


def labels(state):
    return [s["targeting_source"] for s in state]


def test_logged_in_gets_two_relevant_and_one_preference_every_time():
    pool = ads([("tech", 6), ("sports", 6), ("food", 6)])
    for seed in range(40):
        out, state = run(pool, preferences={"sports"}, logged_in=True, seed=seed)
        assert len(out) == 3 and len({a.id for a in out}) == 3
        assert sorted(a.category for a in out) == ["sports", "tech", "tech"]
        assert sorted(labels(state)) == ["contextual", "contextual", "preference"]
        assert [s["id"] for s in state] == [a.id for a in out]  # metadata stays aligned with the ads


def test_no_random_split_between_two_one_and_one_two():
    pool = ads([("tech", 6), ("sports", 6)])
    counts = {sum(a.category == "tech" for a in run(pool, preferences={"sports"}, logged_in=True, seed=s)[0]) for s in range(60)}
    assert counts == {2}


def test_anonymous_gets_only_article_relevant_ads():
    pool = ads([("tech", 6), ("sports", 6), ("food", 6)])
    for seed in range(20):
        out, state = run(pool, logged_in=False, seed=seed)
        assert len(out) == 3 and all(a.category == "tech" for a in out)
        assert set(labels(state)) == {"contextual"}


def test_anonymous_ignores_preferences_even_if_passed():
    out, _ = run(ads([("tech", 4), ("sports", 4)]), preferences={"sports"}, logged_in=False)
    assert all(a.category == "tech" for a in out)


def test_fewer_ads_rather_than_unrelated_ones():
    only_one_relevant = ads([("tech", 1), ("food", 8), ("travel", 8)])
    out, _ = run(only_one_relevant, logged_in=False)
    assert [a.category for a in out] == ["tech"]
    out, _ = run(ads([("food", 8)]), logged_in=False)
    assert out == []
    out, _ = run(only_one_relevant, preferences={"sports"}, logged_in=True)  # no sports ads exist
    assert [a.category for a in out] == ["tech"]


def test_logged_in_without_saved_preferences_gets_two_relevant_not_filler():
    out, _ = run(ads([("tech", 6), ("food", 6)]), preferences=set(), logged_in=True)
    assert len(out) == 2 and all(a.category == "tech" for a in out)


def test_short_relevant_pool_does_not_borrow_preference_ads_for_relevant_slots():
    out, state = run(ads([("tech", 1), ("sports", 6)]), preferences={"sports"}, logged_in=True)
    assert sorted(a.category for a in out) == ["sports", "tech"]
    assert sorted(labels(state)) == ["contextual", "preference"]


def test_preference_slot_may_not_repeat_a_relevant_ad_and_excluded_ads_are_skipped():
    pool = ads([("tech", 3), ("sports", 1)])
    out, _ = run(pool, preferences={"sports", "tech"}, logged_in=True)
    assert len({a.id for a in out}) == len(out) == 3
    out, _ = run(pool, preferences={"sports"}, logged_in=True, excluded={0, 1, 2, 3})
    assert out == []  # everything excluded (e.g. already shown in a nearby slot) -> nothing, no duplicates


def test_topic_overlap_makes_an_ad_relevant():
    pool = [N(id=1, category="books", title="Chips and circuits handbook")] + ads([("food", 5)])
    out, _ = run(pool, logged_in=False)
    assert [a.id for a in out] == [1]


def test_other_counts_follow_the_same_rule():
    pool = ads([("tech", 6), ("sports", 6)])
    out, _ = run(pool, count=2, preferences={"sports"}, logged_in=True)
    assert len(out) == 2 and all(a.category == "tech" for a in out)  # one preference slot only per three
    out, _ = run(pool, count=1, logged_in=False)
    assert len(out) == 1 and out[0].category == "tech"


def test_rotation_window_keeps_preference_ads_for_the_preference_slot():
    pool = ads([("tech", 40), ("sports", 40)])
    ctx = ad_rotation.RotationContext(section="Technology", preferences=frozenset({"sports"}), ad_sections=SECTIONS,
                                      reserve_preferences=True)
    for seed in range(20):
        window = ad_rotation.narrow_pool(pool, 3, ctx, rng=random.Random(seed))
        assert sum(a.category == "tech" for a in window) >= 3
        assert sum(a.category == "sports" for a in window) >= 1
        out, _ = run(window, preferences={"sports"}, logged_in=True, seed=seed)
        assert sorted(a.category for a in out) == ["sports", "tech", "tech"]
    plain = ad_rotation.RotationContext(section="Technology", preferences=frozenset({"sports"}), ad_sections=SECTIONS)
    window = ad_rotation.narrow_pool(pool, 3, plain, rng=random.Random(1))
    assert all(a.category == "tech" for a in window)  # without the reserve flag relevance still wins outright


def test_rotation_still_varies_relevant_ads():
    pool = ads([("tech", 50), ("sports", 10)])
    seen = set()
    for seed in range(30):
        out, _ = run(ad_rotation.narrow_pool(pool, 3, ad_rotation.RotationContext(section="Technology", ad_sections=SECTIONS),
                                             rng=random.Random(seed)), logged_in=False, seed=seed)
        seen |= {a.id for a in out}
    assert len(seen) > 15


def test_article_batch_records_targeting_source():
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    import main, models
    from database import get_db

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine)
    with S() as db:
        db.add(models.Article(slug="chips", title="Chips", category="Technology", status="published"))
        db.add_all([models.Ad(title=f"ad{i}", content="c", variant="A", category="Technology", status="active", placement="any") for i in range(4)])
        db.commit()
    main.app.dependency_overrides = {get_db: lambda: S()}
    try:
        r = TestClient(main.app).post("/public/ads/batch", json={"article_slug": "chips", "placements": {"inline": {"count": 3}}})
        assert r.status_code == 200 and len(r.json()["placements"]["inline"]) == 3
        with S() as db:
            rows = db.query(models.RecommendationDecision).all()
            dumped = " ".join(str({c.name: getattr(x, c.name) for c in x.__table__.columns}) for x in rows)
            assert "targeting_source" in dumped
            assert "contextual" in dumped and "general" not in dumped
    finally:
        main.app.dependency_overrides = {}


def _article_db(n_tech=6, n_sports=6, n_food=6, preferences="sports"):
    import tempfile
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    import models

    engine = create_engine(f"sqlite:///{tempfile.mkdtemp()}/a.db")
    models.Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine, autoflush=False)
    with S() as db:
        db.add(models.Article(slug="chips", title="Chips expand", summary="Plants", category="Technology", status="published"))
        for cat, n in (("tech", n_tech), ("sports", n_sports), ("food", n_food)):
            db.add_all([models.Ad(title=f"{cat} ad {i}", content="c", variant="A", category=cat, status="active", placement="any") for i in range(n)])
        db.add(models.User(username="reader", password_hash="x", preferences=preferences))
        db.commit()
    return S


def test_handlers_anonymous_relevant_only_and_signed_in_two_plus_one(monkeypatch):
    import models, routes_v4
    from schemas import AdBatchPlacement, AdBatchRequest

    S = _article_db()
    req = AdBatchRequest(article_slug="chips", placements={"inline": AdBatchPlacement(count=3)})
    for seed in range(15):
        random.seed(seed)
        with S() as db:
            anon = routes_v4.public_ads_batch(req, db)["placements"]["inline"]
            assert len(anon) == 3 and {a.category for a in anon} == {"tech"}
        random.seed(seed)
        with S() as db:
            user = db.query(models.User).one()
            signed = routes_v4.serve_ads_batch_multi(user.id, req, db, user)["placements"]["inline"]
            assert sorted(a.category for a in signed) == ["sports", "tech", "tech"]
            assert len({a.id for a in signed}) == 3


def test_handlers_return_fewer_ads_when_pool_is_short(monkeypatch):
    import models, routes_v4
    from schemas import AdBatchPlacement, AdBatchRequest

    S = _article_db(n_tech=1, n_sports=0)
    req = AdBatchRequest(article_slug="chips", placements={"inline": AdBatchPlacement(count=3)})
    with S() as db:
        user = db.query(models.User).one()
        assert [a.category for a in routes_v4.public_ads_batch(req, db)["placements"]["inline"]] == ["tech"]
        assert [a.category for a in routes_v4.serve_ads_batch_multi(user.id, req, db, user)["placements"]["inline"]] == ["tech"]
    S = _article_db(n_tech=0)
    req = AdBatchRequest(article_slug="chips", placements={"inline": AdBatchPlacement(count=3)})
    with S() as db:
        assert routes_v4.public_ads_batch(req, db)["placements"]["inline"] == []  # no unrelated filler


def test_handlers_do_not_repeat_ads_across_article_slots():
    import models, routes_v4
    from schemas import AdBatchPlacement, AdBatchRequest

    S = _article_db(n_tech=12)
    req = AdBatchRequest(article_slug="chips", placements={"inline": AdBatchPlacement(count=3), "sidebar": AdBatchPlacement(count=2),
                                                           "banner": AdBatchPlacement(count=1)})
    for seed in range(15):
        random.seed(seed)
        with S() as db:
            user = db.query(models.User).one()
            for out in (routes_v4.public_ads_batch(req, db)["placements"], routes_v4.serve_ads_batch_multi(user.id, req, db, user)["placements"]):
                flat = [a.id for ads_ in out.values() for a in ads_]
                assert len(flat) == len(set(flat))
