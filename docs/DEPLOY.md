# 써봄 서버 노트북에 올리기 (2026-11-27)

정한 것은 `docs/tasks/launch.md`에 있다.
- 써봄 서버 노트북(Windows, 늘 켜짐)에서 돌린다.
- 바깥 접속: Cloudflare Tunnel + Access
- 알림: 웹 푸시
- 데이터는 계정마다 따로 둔다.

```
휴대폰 ─ https://<앱>.<도메인> ─ Cloudflare Access(메일 코드) ─ Tunnel ─ 노트북 localhost:3100(프런트) ─ :8100(백엔드)
                                                                        노트북 연결기(scripts/agent.py) ─ :8100
                                                                        노트북 Aside(핀둬둬·에이셉 로그인)
```

써봄과 겹치지 않게 **프런트 3100, 백엔드 8100**을 쓴다. 두 포트 모두 노트북 안(127.0.0.1)에서만 연다.

## 사용자가 할 일 (화면에서 누르는 일, 로그인, 결제가 필요한 일)
1. **도메인**
   - 써봄 도메인의 서브도메인을 쓰면 새로 살 필요가 없다(예: `buy.<써봄 도메인>`).
   - 새 도메인을 사면 DNS를 Cloudflare로 옮긴다(써봄 `docs/INFRA.md` 0-3과 같은 방법).
2. **Cloudflare Tunnel**
   - Zero Trust → Networks → Tunnels → 써봄이 쓰는 터널 → Public Hostname 추가
   - 서브도메인: 예 `buy`
   - Service: `http://localhost:3100`. 써봄 cloudflared가 Docker 안에서 돌면 `http://host.docker.internal:3100`
3. **Cloudflare Access**
   - Zero Trust → Access → Applications → Self-hosted → 위 주소
   - 정책: Allow, Emails = 어머니 이메일, 아들 이메일
   - Session Duration: 1 month
4. **노트북에 Aside**
   - 깔고 Claude 구독을 연결한다.
   - Aside 브라우저에서 **핀둬둬(mobile.pinduoduo.com, 옛 주소 mobile.yangkeduo.com도 됨. 로그인은 도메인마다 따로)와 에이셉에 어머니 계정으로 로그인**한다.
   - `aside host profiles`로 프로필 id를 본다.
5. **노트북 Windows 설정**
   - 전원 → 절전 안 함
   - 덮개를 닫아도 아무것도 안 함
   - 자동 로그인(작업 스케줄러가 로그인 때 연결기를 켠다)

## 노트북에서 한 번 하는 일 (명령)
**먼저 지킬 것(써봄 `docs/SERVER_SETUP.md` 맨 위 규칙)**: 이 노트북에는 다시 구할 수 없는 사진·영상이 있다. 작업 파일은 **`D:\prod`와 WSL 안에만** 만들고, 그 밖의 폴더는 읽지도 쓰지도 않는다. 지우기·옮기기는 사용자 허락을 받은 정확한 경로 하나씩만 한다.

노트북 구성(2026-11-30 확인)
- Docker는 **WSL2 우분투 안의 Docker Engine**이다(Docker Desktop 아님). Windows cmd에서는 `docker`가 없다.
- WSL은 virtioproxy라서 127.0.0.1로 연 포트가 Windows로 넘어오지 않는다. `.env`에 `PUBLISH_HOST=0.0.0.0`을 넣고 Windows 방화벽으로 바깥을 막는다(써봄과 같음).
- 메모리 12GB, WSL 4GB 제한(써봄과 같이 씀). 루다 컨테이너 한도는 백엔드 300MB·프런트 400MB·cloudflared 128MB.
- 이 노트북에서 PowerShell 창이 켜진 채 입력을 받지 않은 적이 있다(2026-11-30). 그래서 설정은 cmd와 WSL로 한다. `scripts/server_setup.ps1`·`.cmd`는 Docker Desktop을 가정한 옛 파일이라 쓰지 않는다.
- 저장소: `D:\prod\ruda`. 써봄 저장소는 `D:\prod\app` 자체라서 그 안에 두지 않는다(2026-11-30 `D:\prod\app\import-auto`에서 옮김). 폴더 이름이 바뀌어도 compose 이름은 `import-auto`(docker-compose.yml `name:`)라 볼륨·컨테이너는 그대로다. DB는 Docker 볼륨 `import-auto_appdata` 안 `app.db`(WSL에서 Windows 드라이브 위 SQLite는 잠금이 불안정해서).

처음 올리기(cmd에 한 줄씩 붙여 넣기)
```
git clone https://github.com/oldcozy/import-auto.git D:\prod\ruda
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- sh scripts/server/setup.sh
```
- `setup.sh`가 하는 일: 상태 점검 → `.env` 만들기(`PUBLISH_HOST=0.0.0.0`) → 빌드 → 비밀값·알림 키 채우기(`scripts/make_env.py`, 화면에 안 보임) → 켜기 → 백엔드 8100·프런트 3100 응답과 메모리 확인.
- 다시 올리기(코드 고친 뒤): `cd /d D:\prod\ruda && git pull --ff-only && wsl -d Ubuntu --cd /mnt/d/prod/ruda -- sh scripts/server/setup.sh`

계정(비밀번호는 명령이 물으면 직접 입력)
```
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose exec backend python -m app.users create --username son --display-name 아들 --admin
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose exec backend python -m app.users create --username mom --display-name 엄마
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose exec backend python -m app.users set-profile --username son --profile <Aside 프로필 id>
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose exec backend python -m app.users set-profile --username mom --profile <Aside 프로필 id>
```
- 있는 계정의 아이디만 바꾸기(주문·비밀번호·Aside 프로필·이미 로그인한 기기는 그대로다. 표시 이름도 바꾸려면 `--display-name <이름>`을 더한다):
```
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose exec backend python -m app.users rename --username <옛 아이디> --new-username <새 아이디>
```
- 잘못 지운 주문 되돌리기(앞의 명령으로 주문번호를 보고, 뒤의 명령으로 되돌린다):
```
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose exec backend python -m app.orders deleted --username mom
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose exec backend python -m app.orders restore --username mom --order-no <주문번호>
```
- Aside 프로필은 사용자 이름 프로필 하나를 두 계정이 같이 쓴다(2026-11-30 사용자). 그 프로필에서 핀둬둬·에이셉에 로그인해 둔다.

루다 전용 터널(2026-11-30 사용자: 써봄 터널과 따로)
1. (사용자) Cloudflare **네트워킹 → 터널 → 만들기 → Cloudflared**, 이름 `ruda-laptop`. Docker 안내의 `--token` 값만 메모장으로 노트북 `D:\prod\ruda\.env`의 `CLOUDFLARE_TUNNEL_TOKEN=` 뒤에 붙이고, `COMPOSE_PROFILES=tunnel`을 넣는다(채팅·화면 출력 금지).
2. (사용자) Access 먼저: **Zero Trust → 액세스 제어 → 애플리케이션 → 자체 호스팅**, 공개 호스트 이름 `ruda.oldcozy.com`, 정책 허용(어머니·아들 이메일), 세션 1개월, 로그인은 One-time PIN만(써봄 9절의 주의 그대로).
3. (사용자) 터널 → 경로 추가 → 게시된 애플리케이션: `ruda` / `oldcozy.com` → 서비스 URL `http://frontend:3100`.
4. `setup.sh https://ruda.oldcozy.com`을 다시 돌린다(PUBLIC_URL이 들어가고 cloudflared가 뜬다).
- 터널은 TCP(http2)로 붙는다(`docker-compose.yml`의 `TUNNEL_TRANSPORT_PROTOCOL`). 올리기 회선이 꽉 차면 QUIC 연결이 끊겨 502·530이 났다.

연결기(Windows, Python 3.12 필요)
- `.env`의 `AGENT_TOKEN`과 같은 값을 연결기가 쓴다(같은 `.env`를 읽는다). 서버 주소는 `http://100.118.184.104:8100,http://127.0.0.1:8100`(노트북 Tailscale 주소 먼저, 끊기면 그 요청만 루프백. 2026-12-03 infra: WSL 중계 127.0.0.1이 10~20초씩 끊김). `run_agent.cmd`의 주소는 연결기 창(cmd)이 새로 뜰 때 읽으므로, 바꾼 뒤에는 `schtasks /run /tn "import-auto 연결기"`로 새 연결기를 띄운다(옛 연결기는 하던 작업을 마치고 스스로 끝낸다).
- `run_agent.cmd`는 돌고 있는 cmd가 바이트 위치로 다시 읽는다. python 줄까지의 길이를 바꾸면 배포 뒤 엉뚱한 줄을 읽으니, 고칠 때는 길이를 맞추거나 연결기 창을 먼저 닫는다(테스트가 지킨다).
- 확인: `cd /d D:\prod\ruda & set AGENT_SERVER=http://127.0.0.1:8100 & python scripts\agent.py ping`(2026-11-30 노트북에서 됨)
- 등록(cmd, PowerShell 없이): `D:\prod\ruda\scripts\server\install_tasks.cmd` → 연결기(로그인 때, `scripts\server\run_agent.cmd`, 꺼지면 다시 켬)와 DB 백업(매일 04:00, `scripts/server/backup.sh`, `backups\`에 최근 14개)
- 에이셉이 풀리면 저절로 다시 로그인(이슈 #9, 기본 꺼짐)
  1. (사용자) 노트북에서 `D:\prod\ruda\scripts\server\login_setup.cmd`를 더블클릭 → 에이셉 아이디·비밀번호 → [저장]. 연결기가 도는 Windows 사용자로, 관리자 권한 없이 연다. 이 노트북의 Windows 자격 증명 관리자에만 남는다(채팅·파일·`.env`에 적지 않는다).
  2. `.env`에 `ASAP_AUTO_LOGIN=true`를 넣고 백엔드 컨테이너를 다시 만든다.
  3. 한 번 풀렸을 때 두 번까지만 해 보고 멈춘 뒤 관리자에게 알린다. 비밀번호를 바꿔 다시 등록했으면 관리자로 `POST /api/login-check`를 보내면 횟수를 새로 센다.
- 지금 켜기: `schtasks /run /tn "import-auto 연결기"`. 기록은 `%LOCALAPPDATA%\import-auto\agent.log`.
- WSL·Docker는 써봄의 'WSL 시작' 작업이 로그인 때 띄운다. 루다 컨테이너는 `restart: unless-stopped`라 같이 뜬다.
- `scripts\install_tasks.ps1`·`backup_db.ps1`은 Docker Desktop을 가정한 옛 파일이라 노트북에서는 쓰지 않는다.

## 어머니 휴대폰에서 한 번
1. 주소를 연다 → Access 메일 코드 → 앱 로그인(아이디 `mom`)
2. **홈 화면에 추가**(맨 위 [홈 화면에 추가] 단추. 카톡으로 받은 링크면 먼저 [크롬으로 열기])
   - 아이폰: 사파리 [공유] → [홈 화면에 추가]
   - 안드로이드: 크롬 메뉴 → [홈 화면에 추가]
3. 홈 화면의 '루다'로 연 뒤 처음 화면에서 **[알림 켜기]**를 누른다. 시험 알림이 오면 끝이다.
4. 로그인은 180일, Access는 한 달 동안 유지된다. 한 달에 한 번쯤 메일 코드를 다시 넣는다.

## 확인
- 처음 화면에 'PC가 꺼져 있어요'가 없으면 연결기가 붙은 것이다.
- 관리자(아들) 휴대폰에서도 [알림 켜기]를 한다. 연결기 꺼짐, 로그인 풀림, 확인 필요 알림은 관리자에게 간다.

## Access 예외: 앱 정보·아이콘·sw.js (2026-12-01)
- 안드로이드 크롬은 설치([홈 화면에 추가]) 전에 `manifest.webmanifest`와 아이콘을 **쿠키 없이** 받는다. Access가 입구로 돌려보내면 설치 단추가 안 나온다.
- Access 앱 `ruda-public`(정책 `public-files`, Bypass, 모든 사람): `ruda.oldcozy.com/manifest.webmanifest`, `/icon-*`, `/sw.js`. 나머지 화면·API는 그대로 `ruda`(ruda-allow)가 막는다.
- 확인: 쿠키 없이 `curl -s -o /dev/null -w "%{http_code}" https://ruda.oldcozy.com/icon-192.png` → 200, `/pick` → 302.

## 연결기가 서버에 못 닿을 때 (2026-12-01)
- 화면에 'PC가 꺼져 있어요'인데 노트북은 켜져 있고 `curl -s -m 5 http://127.0.0.1:8100/api/health`가 응답이 없으면, WSL ↔ Windows 중계(virtioproxy)가 꼬인 것이다(백엔드 컨테이너 IP로는 응답함).
- `wsl --shutdown` → `wsl -d Ubuntu --exec /bin/true`. 써봄도 1분쯤 같이 꺼졌다 켜진다.
- 그 사이 '진행 중'으로 남은 작업은 연결기의 '하는 중' 신호(1분마다)가 20분 끊기면 저절로 '확인 필요'로 정리된다(2026-12-03부터, 예전엔 가져간 뒤 60분).

## 자동 배포와 재부팅 (2026-12-02)
- `main`에 push하면 GitHub Actions가 테스트(CI) 뒤 노트북 러너(`ruda-laptop`)에서 배포한다. 원격 데스크톱 복붙은 비상용(infra `ci-cd/RUNNER.md` 7번).
- 연결기는 시작할 때 번호를 `C:\ProgramData\infra-deploy\ruda-agent.pid`에 적는다. 배포는 이 번호로 python만 끄고, cmd 반복이 다시 켠 새 번호를 확인한다. 새 연결기가 켜지면 옛 연결기는 물러난다(끝 코드 3).
- 작업 스케줄러 "import-auto 연결기"는 `start`로 창만 띄우고 끝나므로 상태가 늘 '준비'다(작업 끄기·켜기로는 연결기를 못 끈다).
- 재부팅하면 자동 로그인 → WSL·컨테이너·러너 → 연결기가 사람 손 없이 뜬다(2026-12-02 확인). **에이셉 로그인은 재부팅하면 풀린다**(Aside에서 다시 로그인). 핀둬둬 로그인은 유지된다.

## 서버 부품 올리기
- `backend/requirements.txt`·`requirements-dev.txt`는 딸린 부품까지 판을 `==`로 고정한 파일이다. 손으로 고치지 않는다. 직접 쓰는 부품은 `.in` 파일에 적고, 아래 명령(`uv`가 없으면 `pip install uv`)을 `backend`에서 차례로 돌려 다시 만든다.
```
uv pip compile --universal --python-version 3.12 requirements.in -o requirements.txt
uv pip compile --universal --python-version 3.12 requirements-dev.in -c requirements.txt -o requirements-dev.txt
```
- 그대로 돌리면 지금 판이 남는다. 하나만 올릴 때는 첫 명령 끝에 `-P fastapi`처럼, 모두 올릴 때는 두 명령 끝에 `-U`를 붙인다(`pytest`·`httpx`는 둘째 명령에). 그다음 두 `.txt`를 함께 PR로 올리고 CI가 통과하면 합친다.

## 백업 되살리기
- 백업은 매일 04:00에 `D:\prod\ruda\backups\app-날짜-시각.db`로 남는다(최근 14개). 복사한 DB가 깨졌거나 계정이 하나도 없으면(빈 DB) 실패로 끝내고, 옛 백업은 지우지 않는다. 48시간 넘게 성공이 없으면 관리자에게 '백업이 멈췄어요' 알림이 간다. 지금 바로 백업: `schtasks /run /tn "import-auto DB 백업"`
- **아래 순서는 노트북에서 아직 해 보지 않았다.** 되살리면 그 백업 뒤에 적은 내용은 사라진다. 하는 동안에는 `main`에 push하지 않는다(배포가 백엔드를 다시 켠다).
- cmd에 한 줄씩 붙여 넣는다. `app-20270101-0400.db`는 고른 파일 이름으로 바꾼다. 한 줄이 실패하면 다음 줄로 가지 않는다.

백업 고르기
```
dir /o-d D:\prod\ruda\backups
```
1. 앱 멈추기
```
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose stop backend
```
2. 지금 DB를 따로 두기(`app.db`와 같이 있는 `-wal`·`-shm`·`-journal`까지 함께 옮긴다. 옛 `-wal`이 남으면 넣은 백업이 망가질 수 있다)
```
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose run --rm --no-deps backend sh -c "mkdir /app/data/before-restore && mv /app/data/app.db* /app/data/before-restore/"
```
`File exists`가 나오면 전에 따로 둔 것이 있는 것이다. 덮어쓰지 말고 두 군데의 `before-restore`를 다른 이름(예: `before-restore-2`)으로 바꿔 쓴다.

3. 백업 넣기
```
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose run --rm --no-deps -v /mnt/d/prod/ruda/backups:/restore:ro backend cp /restore/app-20270101-0400.db /app/data/app.db
```
4. 켜기
```
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose start backend
```
5. 확인: 첫 줄이 `{"ok":true}`이고, 기록에 오류가 없고, 휴대폰에서 로그인해 구매 목록이 보이면 된다.
```
curl -s -m 5 http://127.0.0.1:8100/api/health
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose logs --tail 30 backend
```

되돌리기(되살리기 전으로): 1번으로 멈춘 뒤 아래 줄, 그다음 4·5번. 2번이 성공했을 때만 쓴다.
```
wsl -d Ubuntu --cd /mnt/d/prod/ruda -- docker compose run --rm --no-deps backend sh -c "rm -f /app/data/app.db* && mv /app/data/before-restore/app.db* /app/data/"
```

