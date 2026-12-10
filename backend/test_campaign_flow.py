from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import main, models, routes_v4
from database import get_db


def test_campaign_controls_delivery():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine)
    db = S()

    def override():
        s = S()
        try:
            yield s
        finally:
            s.close()

    main.app.dependency_overrides = {get_db: override, routes_v4.require_admin: lambda: models.User(id=1)}
    try:
        api = TestClient(main.app)
        cid = api.post("/admin/campaigns", json={"name": "Launch", "budget": 100}).json()["id"]
        db.add(models.Ad(title="t", category="Technology", status="active", campaign_id=cid))
        db.commit()

        def live():
            db.expire_all()
            return len(routes_v4.deliverable_ads(db))

        def put(**body):
            assert api.put(f"/admin/campaigns/{cid}", json=body).status_code == 200

        assert live() == 1
        put(status="paused")
        assert live() == 0
        put(status="active", start_date="2999-01-01T00:00:00Z")
        assert live() == 0
        put(start_date=None, end_date="2000-01-01T00:00:00Z")
        assert live() == 0
        put(end_date=None, budget=None)
        assert live() == 1
        assert api.delete(f"/admin/campaigns/{cid}").status_code == 200
        assert live() == 1
    finally:
        main.app.dependency_overrides = {}


def test_admin_article_filters():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine)
    with S() as db:
        for m in ("rss", "api"):
            db.add(models.Article(slug=m, title=m, category="Technology", ingest_method=m))
        db.commit()
    main.app.dependency_overrides = {get_db: lambda: S(), routes_v4.require_admin: lambda: models.User(id=1)}
    try:
        r = TestClient(main.app).get("/admin/articles?method=api&sort=fetched&published_from=2000-01-01").json()
        assert [a["ingest_method"] for a in r["items"]] == ["api"]
    finally:
        main.app.dependency_overrides = {}
