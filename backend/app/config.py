from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """환경 변수 또는 저장소 루트의 .env에서 읽는다(.env는 커밋하지 않는다)."""

    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    # 회사 PC는 Docker 없이 SQLite로 돈다. 서버에서는 postgresql+psycopg://... 로 바꾼다.
    database_url: str = "sqlite:///./data/dev.db"
    # 로그인 쿠키 서명 키. 32바이트 이상이어야 로그인할 수 있다.
    session_secret: str = ""
    # 어머니가 자주 다시 로그인하지 않게 길게(2026-11-27). 비밀번호를 바꾸면 기존 로그인은 모두 풀린다.
    session_days: int = 180
    # https로만 접속할 때(바깥 접속) true
    cookie_secure: bool = False
    # Cloudflare Tunnel 뒤에서 돌 때 true: 로그인 실패 제한을 Cf-Connecting-Ip(실제 접속자) 기준으로 센다.
    trust_cf_connecting_ip: bool = False
    # 연결기(Aside) 인증 토큰. 비어 있으면 연결기 API를 막는다.
    agent_token: str = ""
    # 150달러 면세 한도 알림에 쓰는 환율(1위안당 달러). 정확한 값이 아니라 알림용이다.
    usd_per_cny: float = 0.14
    # 원화 환산(화면에 "약 ○원"으로만 보임, 1위안당 원). 0이면 숨김
    krw_per_cny: float = 190.0
    # 휴대폰 앱 알림(웹 푸시) VAPID 키. python -m app.notify keys 로 만든다. 비어 있으면 알림을 보내지 않는다.
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = "mailto:admin@example.com"
    # 바깥 주소(알림을 눌렀을 때 열 주소의 앞부분). 예: https://app.example.com
    public_url: str = ""
    # 정해진 시각의 일(자동 운송장 가져오기, 에이셉 배송 상태 읽기 등). 테스트에서는 끈다.
    schedule_enabled: bool = True
    # 정해진 일이 이미 돈 시각을 남기는 파일(DB와 같은 볼륨). 서버를 다시 켜도 같은 시각을 또 돌지 않게. 비우면 메모리만
    schedule_state: str = "./data/schedule.json"
    # 핀둬둬·에이셉 로그인만 확인하는 간격(분, app/agent/login_check.py). 0이면 끈다. 서버를 다시 켜야 바뀐다
    login_check_minutes: int = 30
    # 에이셉 로그인이 풀리면 연결기가 노트북에 저장된 로그인 정보로 다시 로그인한다(app/agent/login_check.py).
    # 서버는 로그인 정보를 모른다. login_check_minutes가 0이면 켜도 안 한다. 서버를 다시 켜야 바뀐다
    asap_auto_login: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
