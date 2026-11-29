"""서버 .env의 빈 비밀값을 채운다(서버 설정 스크립트가 백엔드 컨테이너 안에서 부른다). 이미 있는 값은 바꾸지 않는다.

    python make_env.py /repo/.env [PUBLIC_URL]

채우는 것: SESSION_SECRET, AGENT_TOKEN(무작위), VAPID_PUBLIC_KEY/PRIVATE_KEY(알림 키),
          COOKIE_SECURE=true, TRUST_CF_CONNECTING_IP=true, SESSION_DAYS=180, PUBLIC_URL(주면).
비밀값은 화면에 찍지 않는다.
"""

import base64
import secrets
import sys
from pathlib import Path


def vapid() -> tuple[str, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

    def b64(b: bytes) -> str:
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

    return b64(public), b64(private)


def main() -> int:
    path = Path(sys.argv[1])
    public_url = sys.argv[2] if len(sys.argv) > 2 else ""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    values = {}
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()

    want: dict[str, str] = {}
    if not values.get("SESSION_SECRET"):
        want["SESSION_SECRET"] = secrets.token_urlsafe(48)
    if not values.get("AGENT_TOKEN"):
        want["AGENT_TOKEN"] = secrets.token_urlsafe(32)
    if not values.get("VAPID_PRIVATE_KEY"):
        want["VAPID_PUBLIC_KEY"], want["VAPID_PRIVATE_KEY"] = vapid()
    want["COOKIE_SECURE"] = "true"
    want["TRUST_CF_CONNECTING_IP"] = "true"
    want["SESSION_DAYS"] = "180"
    if public_url:
        want["PUBLIC_URL"] = public_url

    out, done = [], set()
    for line in lines:
        k = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if k in want:
            out.append(f"{k}={want[k]}")
            done.add(k)
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in want.items() if k not in done]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    secret_keys = {"SESSION_SECRET", "AGENT_TOKEN", "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY"}
    print(".env: " + ", ".join(f"{k}({'새로 만듦' if k in secret_keys else want[k]})" for k in want))
    return 0


if __name__ == "__main__":
    sys.exit(main())
