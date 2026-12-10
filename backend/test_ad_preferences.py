from types import SimpleNamespace as N
from sqlalchemy import create_engine, text
import migrations
from sqlalchemy.orm import sessionmaker
import main, models, routes_v4, schemas


def test_opt_in_changes_pool_and_withdrawal_deletes():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    db, user = sessionmaker(bind=engine)(), N(id=1)
    ads = [N(category="Sports"), N(category="Travel")]
    routes_v4.put_ad_preferences(schemas.AdPreferences(consent=True, ad_categories=["Travel"], disliked_categories=["Sports"]), db, user)
    user.ad_preference = db.get(models.UserAdPreference, 1)
    pool, interests = routes_v4._apply_ad_prefs(db, user, ads, {"sports"})
    assert pool == ads[1:] and interests == {"travel"}
    routes_v4.put_ad_preferences(schemas.AdPreferences(consent=False), db, user)
    user.ad_preference = db.get(models.UserAdPreference, 1)
    assert routes_v4._apply_ad_prefs(db, user, ads, {"sports"}) == (ads, {"sports"})


def test_single_and_multi_get_endpoints_respect_dislikes_and_return_cta():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    user = models.User(username="u", password_hash="x", is_admin=False)
    db.add(user)
    for title, cat in (("s", "Sports"), ("t", "Travel")):
        db.add(models.Ad(title=title, content="c", category=cat, variant="A", call_to_action="Book now"))
    db.commit()
    routes_v4.put_ad_preferences(schemas.AdPreferences(consent=True, disliked_categories=["Sports"]), db, user)
    db.refresh(user)
    one = main.serve_ad(user.id, "", db, user, None)
    many = routes_v4.serve_ads_batch(user.id, 2, "any", "", db, user, None)
    assert one.title == "t" and [a.title if hasattr(a, "title") else a["title"] for a in many] == ["t"]
    assert schemas.AdResponse.model_validate(one).call_to_action == "Book now"


def test_language_and_formats_upgrade_save_and_withdraw():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with engine.begin() as c:
        for col in ("preferred_language", "content_types"):
            c.execute(text(f"ALTER TABLE user_ad_preferences DROP COLUMN {col}"))
    migrations.ensure_schema(engine)
    db, user = sessionmaker(bind=engine)(), N(id=1)
    routes_v4.put_ad_preferences(schemas.AdPreferences(consent=True, preferred_language="kn", content_types=["video"]), db, user)
    got = routes_v4.get_ad_preferences(db, user)
    assert (got.preferred_language, got.content_types) == ("kn", ["video"])
    routes_v4.put_ad_preferences(schemas.AdPreferences(consent=False), db, user)
    assert routes_v4.get_ad_preferences(db, user).preferred_language == ""
