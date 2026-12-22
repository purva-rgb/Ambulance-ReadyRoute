from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    city_pack: str = str(_REPO / "city-packs" / "mumbai")
    database_url: str = "postgresql://readyroute:readyroute@localhost:5432/readyroute"
    redis_url: str = "redis://localhost:6379/0"
    # Symmetric key for pgcrypto field encryption in pii_vault (would live in KMS/Vault in production).
    vault_key: str = "dev-only-vault-key-change-me"
    audit_enabled: bool = True
    sim_autostart: bool = True
    sim_tick_real_s: float = 0.5        # real seconds between sim ticks
    app_mode: str = "live"              # live = real entries only | demo = simulated city
    use_db: bool = True                 # tests run without Postgres/Redis
    use_redis: bool = True
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings(**overrides) -> Settings:
    get_settings.cache_clear()
    for k, v in overrides.items():
        os.environ[k.upper()] = str(v)
    return get_settings()
