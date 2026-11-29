from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg2://scm_user:scm_pass@localhost:5432/supply_chain"

    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"

    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: str = "http://localhost:5173"

    agent_auto_approve_below: float = 5000

    # Full reasoning trail (candidates considered, exact prompt sent, raw
    # model response, final choice) for every AI-assisted decision the
    # supplier_scoring and logistics agents make — see app/agents/reasoning_log.py.
    # Separate from the narrated summary shown in the run timeline UI, which
    # only carries the one-sentence rationale, not the full trail.
    agent_reasoning_log_path: str = "logs/agent_reasoning.log"

    # Browser-side errors reported by the frontend (uncaught exceptions,
    # unhandled promise rejections, failed API calls) — see
    # app/api/routes/client_errors.py and frontend/src/errorReporting.ts.
    # Separate from agent_reasoning_log_path above: this captures what went
    # wrong in the user's browser tab, not AI decision traces.
    frontend_error_log_path: str = "logs/frontend_errors.log"

    # Time-evolver simulation (Next Month button on the Agent Workflow page)
    sim_sales_reduction_min_pct: float = 10
    sim_sales_reduction_max_pct: float = 60
    sim_restock_min_pct: float = 120
    sim_restock_max_pct: float = 200
    sim_disruption_min_weeks: int = 1
    sim_disruption_max_weeks: int = 30

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
