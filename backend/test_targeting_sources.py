from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import ai_lab, models, routes_v4


def test_counts_each_impression_and_click_once():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    for i, source in enumerate(("contextual", "contextual", "preference")):
        db.add(models.RecommendationDecision(decision_id=f"d{i}", model_name="m", model_version="1", ad_id=1, placement="feed", position=0, context_snapshot={"targeting_source": source}))
        db.add(models.AdImpression(impression_id=f"i{i}", decision_id=f"d{i}", ad_id=1, placement="feed"))
    db.add(models.Interaction(ad_id=1, interaction_type="click", impression_id="i0"))
    db.commit()
    got = {r["source"]: (r["impressions"], r["clicks"]) for r in routes_v4.targeting_source_analytics(None, None, db, None)}
    assert got["contextual"] == (2, 1) and got["preference"] == (1, 0) and got["general"] == (0, 0)


def test_explanation_falls_back_when_gemini_fails(monkeypatch):
    def boom(_):
        raise RuntimeError("quota")
    monkeypatch.setattr(ai_lab, "ask", boom)
    assert ai_lab._explain({}) is None
