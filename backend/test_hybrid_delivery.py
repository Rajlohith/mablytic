import random
from types import SimpleNamespace as N
import hybrid_delivery as h

def test_mix_is_two_to_one_without_duplicates():
    ads = [N(id=i, category="Technology" if i < 4 else "Sports", title="ad") for i in range(8)]
    article = N(title="Chips", summary="", category="Technology")
    for seed in range(30):
        state, trace = [], []
        def pick(pool, n, skip):
            got = pool[:n]
            state.extend({"id": a.id} for a in got)
            return got
        out = h.select(pick, ads, 3, set(), {"sports"}, article, state, trace, random.Random(seed))
        assert len({a.id for a in out}) == 3
        assert sum(a.id < 4 for a in out) in (1, 2)
        assert [s["id"] for s in state] == [a.id for a in out]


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
    finally:
        main.app.dependency_overrides = {}
