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
- 가장 쉬운 길: 노트북 명령 프롬프트(cmd)에 아래 한 줄을 붙여 넣는다. 받기·빌드·.env 비밀값·알림 키·켜기·확인까지 `scripts/server_setup.cmd`가 한다(여러 번 실행해도 된다). 서버 노트북은 PowerShell이 잘 안 켜져서(2026-11-30) cmd와 Docker만 쓴다. 바깥 주소를 정하면 끝에 주소를 붙인다(예: `scripts\server_setup.cmd https://buy.oldcozy.com`).
  ```
  if not exist D:\dev\import-auto git clone https://github.com/oldcozy/import-auto.git D:\dev\import-auto & D:\dev\import-auto\scripts\server_setup.cmd
  ```
- 아래는 하나씩 할 때의 명령이다.
```powershell
git clone https://github.com/oldcozy/import-auto.git D:\dev\import-auto
cd D:\dev\import-auto
copy .env.example .env
#  .env 채우기:
#   SESSION_SECRET=  (python -c "import secrets;print(secrets.token_urlsafe(48))")
#   AGENT_TOKEN=     (같은 방법으로 하나 더)
#   PUBLIC_URL=https://buy.<도메인>
#   VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY → 아래 keys 명령의 출력
#   VAPID_SUBJECT=mailto:<아들 이메일>
docker compose up -d --build
docker compose exec backend python -m app.notify keys      # 출력 두 줄을 .env에 넣고
docker compose up -d                                       # 다시 켠다
docker compose exec backend python -m app.users create --username son --display-name 아들 --admin
docker compose exec backend python -m app.users create --username mom --display-name 엄마
docker compose exec backend python -m app.users set-profile --username mom --profile <Aside 프로필 id>
docker compose exec backend python -m app.users set-profile --username son --profile <Aside 프로필 id>
# 연결기는 호스트 Python(3.12, 표준 라이브러리만)으로 돈다
python -m venv .venv
.\scripts\install_tasks.ps1          # 연결기(로그인 때 자동) + DB 백업(매일 4시)
Start-ScheduledTask -TaskName "import-auto 연결기"
```
- 연결기 기록: `%LOCALAPPDATA%\import-auto\agent.log`
- DB: `data\app.db`. 백업: `backups\`(14일치)
- 고친 코드 받기: `git pull && docker compose up -d --build`. 연결기는 `Stop-ScheduledTask`/`Start-ScheduledTask`로 다시 켠다.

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
