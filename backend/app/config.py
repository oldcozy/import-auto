from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """환경 변수 또는 저장소 루트의 .env에서 읽는다(.env는 커밋하지 않는다)."""

    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    # 회사 PC는 Docker 없이 SQLite로 돈다. 서버에서는 postgresql+psycopg://... 로 바꾼다.
    database_url: str = "sqlite:///./data/dev.db"
    # 로그인 쿠키 서명 키. 32바이트 이상이어야 로그인할 수 있다.
    session_secret: str = ""
    session_days: int = 30
    # https로만 접속할 때(바깥 접속) true
    cookie_secure: bool = False
    # 연결기(Aside) 인증 토큰. 비어 있으면 연결기 API를 막는다.
    agent_token: str = ""
    # 150달러 면세 한도 알림에 쓰는 환율(1위안당 달러). 정확한 값이 아니라 알림용이다.
    usd_per_cny: float = 0.14


@lru_cache
def get_settings() -> Settings:
    return Settings()
