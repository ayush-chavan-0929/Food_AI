from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root: .../FoodBridge_AI
PROJECT_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = PROJECT_ROOT / "data"
MODELS_DIR = PROJECT_ROOT / "models"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "FoodBridge AI"
    app_env: str = "development"
    debug: bool = True

    # Database: defaults to local SQLite file; override with PostgreSQL+PostGIS in prod.
    database_url: str = f"sqlite:///{(DATA_DIR / 'foodbridge.db').as_posix()}"

    # Optional Google Gemini API (MakerSuite / Google AI Studio free tier)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"

    # Configurable food-safety decision-support windows (hours from prepared_at)
    max_collection_window_hours_prepared: int = 4
    max_collection_window_hours_bakery: int = 12
    max_collection_window_hours_produce: int = 24
    max_collection_window_hours_dairy: int = 12
    max_collection_window_hours_packaged: int = 72

    # Matching & optimisation defaults
    max_match_distance_km: float = 25.0

    # Transparent impact estimation factors (clearly documented as estimates)
    meals_per_kg_estimate: float = 2.5
    co2_kg_per_kg_food_estimate: float = 2.5


@lru_cache
def get_settings() -> Settings:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    return Settings()
