from typing import List, Optional, Union
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        case_sensitive=True,
        env_file=".env",
        extra="ignore",
    )

    PROJECT_NAME: str = "AgriNexus AI API"
    API_V1_STR: str = "/api/v1"

    # Security (demo only — override via SECRET_KEY env var outside local demo)
    SECRET_KEY: str = "supersecretjwtkeyforagrinexusdevonly123!"  # demo only
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 days

    # Database
    DATABASE_URL: str = "postgresql://agrinexus_user:agrinexus_password@localhost:5432/agrinexus_db"

    # Demo Mode & Seeded Demonstration Accounts (single source of truth; optional env overrides)
    DEMO_MODE: bool = True
    DEMO_ADMIN_EMAIL: str = "admin@agrinexus.demo"
    DEMO_ADMIN_PASSWORD: str = "admin123"
    DEMO_FARMER_EMAIL: str = "john@gmail.com"
    DEMO_FARMER_PASSWORD: str = "Password123!"
    DEMO_REALDATA_EMAIL: str = "realdata.demo@agrinexus.dev"
    DEMO_REALDATA_PASSWORD: str = "RealData123!"

    # ML Model Directory & Vision/SAR Thresholds
    MODEL_DIR: Optional[str] = None
    CROP_GATE_THRESHOLD: float = 0.85
    CROP_CLASSIFIER_THRESHOLD: float = 0.80
    DISEASE_CLASSIFIER_THRESHOLD: float = 0.80
    SENTINEL1_STAC_URL: str = "https://earth-search.aws.element84.com/v1"

    # CORS (defaults to localhost dev origins + Netlify production/preview subdomains)
    BACKEND_CORS_ORIGINS: Union[str, List[str]] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]
    BACKEND_CORS_ORIGIN_REGEX: Optional[str] = (
        r"^https://([a-zA-Z0-9-]+--)?[a-zA-Z0-9-]+\.netlify\.app$"
    )

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            stripped = v.strip()
            if stripped.startswith("["):
                import json
                parsed = json.loads(stripped)
                if isinstance(parsed, list):
                    return [str(i).strip() for i in parsed if str(i).strip()]
            return [i.strip() for i in stripped.split(",") if i.strip()]
        if isinstance(v, list):
            return [str(i).strip() for i in v if str(i).strip()]
        raise ValueError(v)


settings = Settings()
