from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", ".telegram.env"), extra="ignore"
    )
    mongo_uri: str
    mongo_db: str
    mini_key: str = Field(pattern="^[a-f0-9]{64}$")
    widget_key: str = Field(pattern="^[a-f0-9]{64}$")
    bot_username: str
    hydra_admin: str = "http://hydra:4445"
    s3_endpoint: str
    s3_region: str
    s3_bucket: str
    auth_internal: str = "http://auth-api:8000"
    redis_url: str = "redis://redis:6379/0"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_login: str = ""
    smtp_password: str = ""
    smtp_sender: str = ""
    otp_key: str = ""
    face_endpoint: str = ""
    face_key: str = ""
    face_threshold: float | None = Field(default=None, gt=0, le=1)
    global_admin_ids: str = ""
    hardware_portal_token: str = ""
