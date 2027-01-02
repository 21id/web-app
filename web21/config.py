from ipaddress import ip_network

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .client_ip import TRUSTED_PROXIES


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", ".telegram.env"), extra="ignore"
    )
    mongo_uri: str
    mongo_db: str
    mini_key: str = Field(pattern="^[a-f0-9]{64}$")
    widget_key: str = Field(pattern="^[a-f0-9]{64}$")
    bot_username: str
    # Public numeric bot id (the part of the token before the colon).
    telegram_bot_id: int | None = Field(default=None, gt=0)
    hydra_admin: str = "http://hydra:4445"
    # Portal sign-in is an OAuth client of Hydra: the browser-facing issuer, the address
    # the API exchanges codes at, the portal's own origin and its client id.
    hydra_public: str = "https://auth.21id.uz"
    hydra_internal: str = "http://hydra:4444"
    portal_origin: str = "https://app.21id.uz"
    portal_client_id: str = "21id-portal"
    s3_endpoint: str
    s3_region: str
    s3_bucket: str
    # Private bucket of files that apps keep; same provider and credentials.
    app_files_bucket: str = "miniapp-files"
    auth_internal: str = "http://auth-api:8000"
    community_link_origin: str = "https://community.21id.uz"
    docs_origin: str = "https://docs.21id.uz"
    docs_client_id: str = "21id-docs"
    redis_url: str = "redis://redis:6379/0"
    # Comma-separated addresses whose X-Forwarded-For is believed.
    trusted_proxies: str = TRUSTED_PROXIES
    # Comma-separated CIDRs of campus networks: many students behind one address.
    campus_networks: str = ""
    # Local MaxMind-format city database, as auth-api's; empty or missing shows no place.
    geoip_database_path: str = ""
    campus_ip_multiplier: int = Field(default=10, ge=1, le=100)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_login: str = ""
    smtp_password: str = ""
    smtp_sender: str = ""
    otp_key: str = ""
    # Invitations that apps send by mail. The key makes the hashes of addresses in the
    # block list: 32+ characters, never rotated. Empty keeps app mail closed.
    app_mail_key: str = Field(default="", repr=False)
    # A day: new addresses of one student, mails to one address, mails of one app.
    app_mail_student_daily: int = Field(default=20, ge=0)
    app_mail_address_daily: int = Field(default=5, ge=0)
    app_mail_app_daily: int = Field(default=500, ge=0)
    # Invitations to 21ID leave evenly at this pace; the same account sends sign-in codes.
    invite_mail_per_minute: int = Field(default=5, ge=1, le=600)
    # With the apps' invitation mails; sign-in codes are never held by these.
    invite_mail_per_hour: int = Field(default=100, ge=1)
    invite_mail_per_day: int = Field(default=400, ge=1)
    # A mail account of invitations; without a host the sign-in one is used.
    invite_smtp_host: str = ""
    invite_smtp_port: int = 587
    invite_smtp_login: str = ""
    invite_smtp_password: str = Field(default="", repr=False)
    invite_smtp_sender: str = ""
    face_enabled: bool = False
    face_detector: str = ""
    face_detector_sha256: str = ""
    face_recognizer: str = ""
    face_recognizer_sha256: str = ""
    face_antispoof: str = ""
    face_antispoof_sha256: str = ""
    face_antispoof_wide: str = ""
    face_antispoof_wide_sha256: str = ""
    face_encryption_key: str = ""
    face_room_standalone: bool = False
    face_threshold: float | None = Field(default=None, gt=0, le=1)
    # NOT VALIDATED: in scripts/face_eval.py a tilted print still passes 8 of 20 and no
    # physical spoof or webcam user was measured. Do not rely on face sign-in alone.
    # Searching everyone may be made stricter than checking a named student by this.
    face_search_extra: float = Field(default=0.0, ge=0, le=0.3)
    # Liveness: mean of a capture, every frame, and each model on its own.
    face_live_mean: float = Field(default=0.6, ge=0, le=1)
    face_live_frame: float = Field(default=0.3, ge=0, le=1)
    face_live_model: float = Field(default=0.5, ge=0, le=1)
    face_max_moire: float = Field(default=60.0, gt=0)
    global_admin_ids: str = ""
    # The bot's moderator; without one no official card is delivered.
    moderation_admin_id: str = ""
    hardware_portal_token: str = ""
    # Shared with auth-api: approvals in Telegram. Empty leaves passkeys and e-mail.
    confirm_portal_token: str = ""
    room_identity_token: str = ""
    room_bot_token: str = ""
    issuance_portal_token: str = ""
    multicard_live_enabled: bool = False
    multicard_store_uuid: str = ""
    multicard_store_id: int = Field(default=0, ge=0)
    issuance_fiscal_name: str = ""
    issuance_fiscal_mxik: str = ""
    issuance_fiscal_package_code: str = ""
    s21api_base_url: str = "https://platform.21-school.ru/services/21-school/api"
    s21api_auth_url: str = "https://auth.21-school.ru"
    s21api_auth_realm: str = "EduPowerKeycloak"
    s21api_login: str = ""
    s21api_password: str = ""
    school_privileged_reads: bool = False
    # Mini-apps. Empty token or key keeps the runtime API or launches closed.
    mini_runtime_token: str = ""
    mini_launch_private_key: str = ""
    mini_launch_previous_public_keys: str = ""
    mini_issuer: str = "https://app.21id.uz"
    mini_hosting_domain: str = "21app.uz"
    # Short name of our own app shown at that domain itself; the host needs the same value.
    directory_slug: str = ""
    mini_apps_host_ips: str = ""
    mini_host_url: str = ""
    # For the host's owner API; 32+ characters, different from the runtime token.
    host_internal_token: str = ""
    cli_client_id: str = "21id-cli"
    # The AI API of mini-apps; empty keeps it closed.
    anthropic_api_key: str = Field(default="", repr=False)
    mini_public_origin: str = "https://21id.uz"

    @field_validator("campus_networks")
    @classmethod
    def _campus(cls, value: str) -> str:
        """A bad list fails at startup; every address is nobody's campus."""
        for item in value.split(","):
            if item.strip() and ip_network(item.strip()).prefixlen == 0:
                raise ValueError("campus_networks must not cover every address")
        return value
