from backend.models import CheckResult, Note

EXAMPLE = {
    "id": "s1",
    "speaker": "rep",
    "type": "OFFER",
    "text": "This phone has no-cost EMI on any card.",
    "details": {"product_id": "NOVA-X-5G", "card_type": "credit", "bank": "any"},
    "result": "WRONG",
    "confidence": 0.93,
    "seriousness": "HIGH",
    "sources": [
        {
            "from": "offers",
            "record": "OFF-12",
            "field": "eligible_cards",
            "value": "Credit cards from HDFC Bank, ICICI Bank and Axis Bank only",
        }
    ],
    "right_fact": "No-cost EMI applies only to HDFC, ICICI and Axis credit cards.",
    "say_this": "No-cost EMI works on HDFC, ICICI and Axis credit cards only.",
}


def test_checkresult_roundtrip():
    cr = CheckResult.model_validate(EXAMPLE)
    assert cr.sources[0].from_ == "offers"
    assert cr.model_dump(by_alias=True)["sources"][0]["from"] == "offers"


def test_note_timings_default():
    cr = CheckResult.model_validate(EXAMPLE)
    n = Note(id="n1", seq=1, color="red", status="open", check=cr, latency_ms=900, created_at=1.0)
    assert n.timings == {}
