import os

import pytest

from agents.checker.agent import Checker
from config.pack import load_pack
from config.settings import Settings, settings

TYPES = {"PRICE", "OFFER", "EXCHANGE", "DELIVERY", "STOCK", "WARRANTY", "RETURNS", "SPEC", "CUSTOMER_FACT"}


def test_pack_has_nine_types():
    pack = load_pack("electronics")
    assert set(pack.statement_types) == TYPES
    for t in ("PRICE", "OFFER", "EXCHANGE"):
        assert pack.statement_types[t].seriousness == "HIGH"
    assert pack.statement_types["SPEC"].seriousness == "LOW"
    for t in ("DELIVERY", "STOCK", "WARRANTY", "RETURNS", "CUSTOMER_FACT"):
        assert pack.statement_types[t].seriousness == "MEDIUM"
    assert pack.statement_types["OFFER"].key_fields == ["product_id", "card_type", "bank"]
    assert pack.customer_side_types == ["CUSTOMER_FACT"]
    assert pack.domain_prompt


def test_vocab():
    vocab = load_pack("electronics").vocab
    assert "Nova X 5G" in vocab and "no-cost EMI" in vocab
    hindi = {"kitna", "milega", "wapas", "abhi", "chahiye", "haan", "nahi", "EMI"}
    assert len(hindi & set(vocab)) >= 8


def test_settings_defaults():
    assert settings.live_model == "gemini-3.8-live"
    assert settings.spot_model == "gemini-3.5-flash-lite"
    assert settings.check_model == "gemini-3.8-flash"
    assert settings.alert_s == 20
    assert settings.bq_dataset == "spot_on"
    assert "2.5" not in settings.live_model


@pytest.mark.parametrize(
    ("check_location", "project", "use_vertex", "expected_kwargs"),
    [
        (None, "project-id", True,
         {"enterprise": True, "project": "project-id", "location": "global"}),
        ("us-central1", "", True, {"enterprise": True, "location": "us-central1"}),
        (None, "project-id", False, {"enterprise": False}),
    ],
)
def test_checker_endpoint_is_independent(monkeypatch, check_location, project, use_vertex,
                                         expected_kwargs):
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "asia-south1")
    if check_location is None:
        monkeypatch.delenv("CHECK_LOCATION", raising=False)
    else:
        monkeypatch.setenv("CHECK_LOCATION", check_location)
    # Conflicting process defaults must neither override nor be changed by the checker.
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    config = Settings(_env_file=None, project=project, use_vertex=use_vertex)

    model = Checker([], load_pack("electronics"), config)._get_adk("en").agent.model

    assert config.location == "asia-south1"
    assert config.check_location == (check_location or "global")
    assert model.model == config.check_model
    assert model.client_kwargs == expected_kwargs
    assert os.environ["GOOGLE_CLOUD_LOCATION"] == "asia-south1"
    assert "GOOGLE_CLOUD_PROJECT" not in os.environ
    assert os.environ["GOOGLE_GENAI_USE_VERTEXAI"] == "true"
