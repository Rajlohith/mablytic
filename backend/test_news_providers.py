import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import models, news_providers as np

def test_once_per_interval_and_dedup(monkeypatch):
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine)
    monkeypatch.setenv("GNEWS_API_KEY", "x")
    calls = []
    def handler(req):
        calls.append(1)
        return httpx.Response(200, json={"articles": [{"title": "A", "url": "https://e.com/a"}] * 2})
    c = httpx.Client(transport=httpx.MockTransport(handler))
    np.run_providers(S, c)
    np.run_providers(S, c)
    assert len(calls) == 1 and S().query(models.Article).count() == 1
