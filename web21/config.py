from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    mongo_uri: str
    mongo_db: str
    botapi_token: str = Field(min_length=20)
    bot_username: str
    hydra_admin: str = "http://hydra:4445"
    s3_endpoint: str
    s3_region: str
    s3_bucket: str
