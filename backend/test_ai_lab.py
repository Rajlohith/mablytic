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


def _db():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_generate_preview_does_not_save_but_default_still_saves(monkeypatch):
    db = _db()
    monkeypatch.setattr(ai_lab, "ask", lambda prompt: {"name": "Gen", "interests": "hiking"})
    preview = ai_lab.generate_persona(brief="outdoorsy", preview=True, db=db)
    assert preview["name"] == "Gen" and "id" not in preview
    assert db.query(models.SyntheticPersona).count() == 0
    saved = ai_lab.generate_persona(brief="outdoorsy", db=db)  # existing behaviour
    assert saved["id"] and db.query(models.SyntheticPersona).count() == 1


def test_improve_returns_rationale_caps_cta_and_never_saves(monkeypatch):
    db = _db()
    db.add(models.Ad(title="T", content="C", category="Travel", variant="A"))
    pid = ai_lab.create_persona(ai_lab.Persona(name="Sam"), db)["id"]
    db.commit()
    monkeypatch.setattr(ai_lab, "ask", lambda prompt: [{"persona_id": pid, "scores": {c: 6 for c in ai_lab.CRITERIA}, "explanation": "e", "strengths": [], "weaknesses": ["vague"]}])
    report = ai_lab.evaluate(ai_lab.EvalRequest(ad_ids=[1], persona_ids=[pid]), db)
    monkeypatch.setattr(ai_lab, "ask", lambda prompt: {"title": "New", "content": "Better", "call_to_action": "x" * 90, "rationale": "Clearer."})
    out = ai_lab.improve(report["id"], 1, db)
    assert out.rationale == "Clearer." and len(out.call_to_action) == 60
    ad = db.get(models.Ad, 1)
    assert (ad.title, ad.content) == ("T", "C")  # suggestions never auto-save


def test_old_style_improvement_without_rationale_still_valid():
    assert ai_lab.Improvement(title="a", content="b", call_to_action="c").rationale == ""
