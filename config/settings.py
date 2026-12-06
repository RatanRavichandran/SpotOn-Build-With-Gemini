from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ANALYST_MAX_TURNS = 12


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    project: str = Field("", validation_alias=AliasChoices("GOOGLE_CLOUD_PROJECT", "project"))
    location: str = Field("asia-south1", validation_alias=AliasChoices("GOOGLE_CLOUD_LOCATION", "location"))
    check_location: str = "global"
    # The checker asks this fast model first (regional), and the slower check_model if it fails or stalls.
    check_fast_model: str = "gemini-3.5-flash-lite"
    check_fast_location: str = "asia-south1"
    check_hedge_s: float = 1.0
    check_engine: str = "direct"  # "direct": records looked up in code + one model call; "adk": the tool loop
    live_model: str = "gemini-3.8-live"
    spot_model: str = "gemini-3.5-flash-lite"
    check_model: str = "gemini-3.8-flash"
    tts_model: str = "gemini-3.8-flash-tts"  # test-call and noise rendering only (scripts/)
    tts_location: str = "global"
    use_vertex: bool = Field(True, validation_alias=AliasChoices("GOOGLE_GENAI_USE_VERTEXAI", "use_vertex"))
    vais_datastore_id: str = ""
    bq_dataset: str = "spot_on"
    pack: str = "electronics"  # config/packs/<pack>.yaml: keeps domain names out of backend/

    turn_silence_ms: int = 700
    max_joins: int = 2
    context_turns: int = 6
    confidence_floor: float = 0.6
    dedupe_s: int = 60
    alert_s: int = 20
    call_cap_s: int = 300
    calls_per_ip_hour: int = 3
    max_concurrent: int = 5
    # X-Forwarded-For entries our own infrastructure appends (1 = direct Cloud Run), see backend/limits.py
    trusted_proxy_hops: int = 1
    check_timeout_s: float = 7.0

    # Bring-your-own-document (backend/kb.py). Models come from here like every other model.
    embed_model: str = "text-embedding-005"
    embed_location: str = "asia-south1"
    kb_uploads_per_ip_day: int = 5
    kb_max_bytes: int = 10 * 1024 * 1024
    kb_max_pages: int = 60
    kb_max_live: int = 200  # uploaded documents kept at once; more are refused
    kb_ttl_hours: int = 24

    # Ask about the project (backend/project_qa.py): answers from backend/project_index.json only.
    project_qa_model: str = "gemini-3.8-flash"
    project_qa_location: str = "global"
    project_qa_thinking_budget: int = 0  # unbounded thinking took 10-20 s a question
    # No reply from project_qa_model by project_qa_hedge_s: the fallback is asked too, first valid reply wins.
    project_qa_fallback_model: str = "gemini-3.5-flash-lite"
    project_qa_hedge_s: float = 7.0
    project_qa_per_ip_hour: int = 30
    project_repo_url: str = "https://github.com/RatanRavichandran/SpotOn-Build-With-Gemini/blob/main/"

    allowed_origin: str = ""
    # Shared secret of the test harness (scripts/replay.py --source test). Empty: nobody can set a source.
    # Secret for judge links (?judge=...): skips the per-client rate limit only. Empty = disabled.
    judge_token: str = Field("", validation_alias=AliasChoices("JUDGE_TOKEN", "judge_token"))
    test_harness_token: str = Field("", validation_alias=AliasChoices("SPOT_ON_TEST_TOKEN", "test_harness_token"))
    after_call_agent_id: str = ""
    after_call_firestore_project: str = ""
    analyst_bq_project: str = ""


settings = Settings()
