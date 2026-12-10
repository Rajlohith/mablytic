from types import SimpleNamespace as N
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import models, routes_v4, schemas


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
