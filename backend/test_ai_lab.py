from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import ai_lab, models


def test_compare_two_ads_with_same_personas(monkeypatch):
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add_all([models.Ad(title=t, content="c", category="Travel", variant=t) for t in "AB"])
    db.commit()
    pid = ai_lab.create_persona(ai_lab.Persona(name="Sam"), db)["id"]
    scores = iter([8, 5])

    def fake(prompt):
        n = next(scores)
        return [{"persona_id": pid, "scores": {c: n for c in ai_lab.CRITERIA}, "explanation": "e", "strengths": [], "weaknesses": []}]

    monkeypatch.setattr(ai_lab, "ask", fake)
    out = ai_lab.evaluate(ai_lab.EvalRequest(ad_ids=[1, 2], persona_ids=[pid]), db)
    assert out["comparison"]["recommended"] == "A" and out["ads"][0]["overall"] == 8
    assert len(ai_lab.history(db)) == 1 and db.query(models.Interaction).count() == 0
