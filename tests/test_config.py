from config.pack import load_pack
from config.settings import settings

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
