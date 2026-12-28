from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_db: str = "delta_gridbot"

    admin_username: str = "admin"
    admin_password: str = ""
    jwt_secret: str = "dev-insecure-change-me"
    jwt_expire_hours: int = 24

    encryption_key: str = ""

    default_trading_mode: str = "paper"  # paper | live
    default_testnet: bool = True
    default_region: str = "india"  # india | global

    delta_india_live_rest: str = "https://api.india.delta.exchange"
    delta_india_live_ws: str = "wss://socket.india.delta.exchange"
    delta_global_live_rest: str = "https://api.delta.exchange"
    delta_global_live_ws: str = "wss://socket.delta.exchange"
    delta_india_testnet_rest: str = "https://cdn-ind.testnet.deltaex.org"
    delta_india_testnet_ws: str = "wss://socket-ind.testnet.deltaex.org"
    delta_global_testnet_rest: str = "https://testnet-api.delta.exchange"
    delta_global_testnet_ws: str = "wss://testnet-socket.delta.exchange"

    paper_initial_balance: float = 10000.0
    default_daily_max_loss: float = 500.0
    default_max_api_failures: int = 5
    log_dir: str = "backend/logs"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def resolved_log_dir(self) -> Path:
        p = Path(self.log_dir)
        if not p.is_absolute():
            p = ROOT_DIR / p
        p.mkdir(parents=True, exist_ok=True)
        return p


settings = Settings()


def env_profile_key(region: str, testnet: bool) -> str:
    r = (region or "india").lower()
    if testnet:
        return "global_demo" if r == "global" else "india_testnet"
    return "global_live" if r == "global" else "india_live"


def resolve_delta_endpoints(region: str, testnet: bool) -> dict[str, str]:
    region_norm = (region or "india").lower()
    if testnet:
        if region_norm == "global":
            return {
                "rest": settings.delta_global_testnet_rest.rstrip("/"),
                "ws": settings.delta_global_testnet_ws.rstrip("/"),
                "label": "Demo (Global)",
                "region": "global",
                "profile": "global_demo",
                "keys_url": "https://demo.delta.exchange/app/account/manageapikeys",
            }
        return {
            "rest": settings.delta_india_testnet_rest.rstrip("/"),
            "ws": settings.delta_india_testnet_ws.rstrip("/"),
            "label": "India Testnet",
            "region": "india",
            "profile": "india_testnet",
            "keys_url": "https://testnet.delta.exchange/app/account/manageapikeys",
        }
    if region_norm == "global":
        return {
            "rest": settings.delta_global_live_rest.rstrip("/"),
            "ws": settings.delta_global_live_ws.rstrip("/"),
            "label": "Global",
            "region": "global",
            "profile": "global_live",
            "keys_url": "https://www.delta.exchange/app/account/manageapikeys",
        }
    return {
        "rest": settings.delta_india_live_rest.rstrip("/"),
        "ws": settings.delta_india_live_ws.rstrip("/"),
        "label": "India",
        "region": "india",
        "profile": "india_live",
        "keys_url": "https://www.delta.exchange/app/account/manageapikeys",
    }
