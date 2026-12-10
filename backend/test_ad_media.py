import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import models, routes_v4


def test_media_type_is_derived_and_validated():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    data = {"media_url": "https://e.com/a.MP4?x=1"}
    routes_v4._validate_ad_fields(data, db)
    assert data["media_type"] == "video"
    with pytest.raises(HTTPException):
        routes_v4._validate_ad_fields({"media_url": "https://e.com/page"}, db)
