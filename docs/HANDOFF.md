# 인계 기록

## 지금 이어 할 것 (12-31 저녁, 회사 PC 메인. 집 PC에서 볼 때도 여기부터)
- **누가 맡나**: 회사 PC는 켜져 있고 루다 메인이 연휴 동안 계속 맡는다. 집에서는 이 저장소에 이슈를 올리면 회사 PC가 받아서 한다. 집 PC에서 직접 고치려면 `git pull`을 먼저 하고, 아래 '하는 중'의 브랜치와 겹치지 않게 한다.
- **1월 1일 낮에 쓸 것**: 어머니 핀둬둬 앱으로 로그인 QR을 찍어 노트북의 핀둬둬 로그인을 되살린다.
- **배포한 것(12-31 오후)**
  - 홈 안내(#74): 핀둬둬·에이셉 로그인이 풀리면 홈에 안 되는 일을 알린다. 관리자에게는 [핀둬둬 로그인 QR 보기].
  - 아이디 바꾸기(#76): 노트북에서 `python -m app.users rename ...`(`docs/DEPLOY.md`). 바꿔도 로그인은 안 풀린다.
  - QR 고침(#78): 처음 화면이면 연결기가 연 탭에서만 'Sign in with QR code'를 한 번 누른다. 이름만 captcha인 요소는 퍼즐로 보지 않는다. 'QR code failed to load'면 그림을 보내지 않고 'Refresh'를 누른다(한 작업에 3번까지). 무엇을 보고 정했는지 종류만 작업 결과에 남긴다(`tab`, `switch`, `qr_by`, `puzzle_by`, `expiry`).
- **하는 중**: #81(`claude/ruda-20261231-mom-qr`) 어머니가 자기 휴대폰 한 대로 로그인하기. 홈 단추를 어머니에게도 보인다(사용자 결정). 권한이 바뀌므로 합치기 전에 infra가 읽는다.
- **아직 모르는 것**: 연결기가 실제 화면에서 QR을 띄우는지, 핀둬둬 앱의 스캔 화면이 사진첩 그림을 받아 주는지. QR이 안 되면 크롬 원격 데스크톱으로 노트북에서 직접 띄운다. 급히 고치지 말고 작업 결과의 종류부터 본다.
- **실제 로그인 화면**(12-31 노트북, 영어): 처음에는 'Sign in with phone'과 'Sign in with QR code'만 있다. QR 화면에는 안내 두 줄과 QR 칸이 있고, 못 불러오면 흐린 QR 위에 'QR code failed to load'와 'Refresh'가 뜬다. 한 번 누르니 QR이 나왔다.
- 에이셉은 자동 로그인을 켰고 16:07에 됐다. 켠 채로 둔다. 남은 노트북 시험은 #27.
- 급하지 않은 것: `leftover_check`가 도는 동안 진행을 보여 주기(#79), 취소·환불 표시(#49, 핀둬둬 로그인 뒤).
- **1월 4일 아침**: `git pull`, `https://ruda.oldcozy.com/api/agent/status.txt`(마지막 숫자는 풀린 로그인 수), 연휴 동안의 관리자 알림과 멈춘 작업, 04:00 백업. 진짜 알림이 나갔으면 서버 기록의 `알림 보냄: 기기 N, 성공 N …`을 infra에 알린다(#69).
- 로그인이 풀린 동안: 저절로 도는 가져오기와 상태 읽기는 조용히 건너뛴다. 읽는 일을 누르면 1시간까지 로그인을 기다렸다가 시작하고, 에이셉에 올리기는 거절된다.

## 2026-12-31: 자동 재로그인·QR 승인 합침, 앱 전체 돌아보기 (회사 PC 메인)
- **일하는 방식 바뀜**(infra `docs/how-we-run.md`, `docs/find-work.md`): 무엇을 맡길지는 루다 메인이 정한다. 일반 등급은 검토·CI 통과면 바로 합치고, 핵심 등급(로그인·비밀번호·결제·자료 구조·배포 파일)만 합치기 전에 infra에 알린다. 사용자에게 직접 묻지 않고 `사용자-결정` 라벨로 넘긴다. 손이 비면 앱 전체를 돌아보며 하나씩 찾는다(본 곳은 `docs/LOOKED.md`). 저장소 감시 `watch-repo.py import-auto`를 백그라운드로 켜 둔다.
- `git worktree`를 만들지 않는다(하위 에이전트의 isolation도). 돌려 볼 것은 `git archive`로 임시 폴더에 풀어 쓴다(infra 12-31).
- 규칙(#8): 핀둬둬·에이셉 로그인 정보는 서버 노트북 안에 저장해도 되고 자동 재로그인도 된다. 카드 번호 규칙은 그대로.
- 합치고 배포까지 확인한 것(main 8e9f1d1)
  - 로그인: #12 에이셉 자동 로그인(`ASAP_AUTO_LOGIN`, 12-31 16시에 켬), #14 핀둬둬 QR을 관리자 화면 `/pdd-login`에서 승인, #29 비밀번호·QR이 노트북 기록에 남았는지 보는 도구 `leftover_check.cmd`
  - Aside: #13 시간 초과된 세션 멈추기, #34 로그인이 풀려 있으면 시작하지 않고 기다리기(읽기만 하는 일만 저절로 시작, 에이셉 신청은 다시 눌러야 함, 1시간까지), #32 QR 승인 뒤 다시 막혀도 이어서 고르기(사람을 세 번, 모두 20분까지 기다림)
  - 알림·백업: #16 알림 등록 다시 보내기, #19 백업이 48시간 넘게 멈추면 관리자 알림과 되살리는 법(`docs/DEPLOY.md`). 새 스크립트는 노트북에서 10:01에 돌아 파일이 생김(infra 확인). 되살리기는 안 해 봄.
  - 화면: #24 고르기에서 골라 둔 것 잃기·또 사기 막기, #25 구매 목록 보던 자리, #28 상자 담는 화면(사용자 결정), #33 고르기의 '산 물건' 칸 빼고 구매 목록 링크(사용자 결정). 장바구니 불러오기는 일부러 남겨 둠
- 막힘 조사(#11, 11-30~12-09의 55건): 성공 38, 막힘 17(로그인 9, 보안 확인 3, 시간 제한 2, 그 밖 3).

### 오후에 합치고 배포까지 확인한 것
- 두 번 신청 막기와 늦은 결과 살리기(#45), 로그인 다듬기(#51), 빈 DB 백업은 실패로(#52), 상자를 못 찾으면 실패(#39), 고치기 화면은 바꾼 칸만 저장(#46), 큰 글자·끊김 화면(#47), 서버가 켜지는 동안 기다리는 화면(#58), 기록에 개인 값 안 남기기(#59)
- 관리자가 어머니 상자 풀어 주기(#48, DB 리비전 **0015** `bundle_help_logs`): 남의 상자에서는 [에이셉에 올렸어요]·[에이셉에 없음]·엑셀 받기만 되고 연 것과 누른 것이 기록된다. 신청됐는지 모르는 상자는 확인이 끝날 때까지 지우거나 바꿀 수 없다.
- 지운 주문은 다시 안 들어옴(#49의 앞부분): 행을 남기고 상태를 `deleted:<전 상태>`로 둔다. 되돌리기는 노트북에서 `python -m app.orders deleted/restore`(`docs/DEPLOY.md`). 취소·환불 표시는 #27 시험 뒤라 이슈는 열어 둠.
- 신청 정보 형식 확인과 확인 중 상자의 엑셀 받기 막기(#64), 서버 부품 판 고정(#65). 부품은 `requirements*.in`을 고치고 `uv`로 다시 만든다(`docs/DEPLOY.md`). 회사·집 PC는 `.venv\Scripts\pip install -r backend\requirements-dev.txt`를 한 번 돌리면 판이 맞는다.
- 알림과 홈 카드를 누르면 배송내역의 그 상자로 감(#68, `/shipments#box-<번호>`). 모르는 단계 글 관리자 알림은 서버만 만들어 둠: 연결기가 아는 낱말만 보내 아직 울리지 않는다. 실제 글과 자리는 #27 때 본다.
- 저절로 돈 가져오기의 실패는 어머니가 아니라 관리자에게 하루 한 번(#69). 알림을 보낼 때마다 서버 기록에 `알림 보냄: 기기 N, 성공 N, 만료 N, 실패 N`이 남는다. **배포 뒤 첫 진짜 알림이 나가면 이 줄을 확인해 infra에 알린다**(시험 알림을 일부러 보내지 않는다).
- 거르기 단추·상품 링크 높이 48px, 올리는 중인 상자의 엑셀 받기를 서버도 막음(#72). 연결기는 `/api/agent/...` 길로 받아 안 걸린다.

### 알아 둘 것
- 0015가 들어간 뒤 코드를 통째로 앞 커밋으로 되돌리면 백엔드가 안 켜진다(리비전이 있는 배포는 모두 같음). 고쳐서 다시 올리거나, 되돌리더라도 리비전 파일은 남긴다.
- 루다는 배포할 때 백업하지 않는다(매일 04:00뿐). 자료 구조가 바뀌는 배포 전에 저절로 백업하는 것은 infra가 만드는 중이다. 그때까지는 합치기 전에 infra에 백업을 부탁한다.
- 바깥 주소 530은 앱이 아니라 노트북 터널 쪽이다. 바로 infra에 알린다(1~2분에 풂). 배포는 묶어서 하고 3분 뒤 바깥 주소를 한 번 더 본다.
- infra가 먼저 읽을 PR은 메인 검토가 끝나면 이슈에 `infra-검토`를 붙이고 infra 메인에 바로 말한다. 자료 구조·로그인·돈 PR은 합치기 전에 Fable로 한 번 더 읽는다(infra `docs/cloud-workers.md`).
- 회사 API 키는 쓰지 않는다: `.claude/settings.json`이 빈 값으로 덮고, `claude -p` 앞에 `env -u ANTHROPIC_API_KEY`를 붙인다.

### 남은 일
- **노트북 시험 #27**: 순서가 이슈에 있다. 사용자가 노트북 앞에 있을 때만. 에이셉 자동 로그인은 12-31에 됐다. 남은 것은 Aside를 끄고 보는 `leftover_check`와 핀둬둬 QR이다. 함께 볼 것: Aside 세션 번호가 나오는 모양과 `aside session stop`이 정말 멈추는지, 화면이 잠겼을 때, 재부팅 뒤 로그인.
- **휴대폰에서 볼 것**: 루다를 연 뒤 알림이 실제로 오는지, 핀둬둬 앱이 앨범의 QR을 읽는지, 새 상자 화면, 로그인 화면과 실제 저장, 관리자 계정으로 본 어머니 상자 화면, 알림을 누르면 그 상자가 열리는지.
- 다음 후보는 `docs/LOOKED.md`.
- infra가 맡음: Aside 저절로 켜기(노트북 시험 뒤), 네 앱 공통 백업(infra #30).
- 끝난 클라우드 세션 보관(오늘 닫은 이슈 모두).

## 2026-12-12: 집 PC 맞춤 끝 (집 PC 메인, infra 부탁)
- `git pull`(12커밋, 2b97b38까지), `core.hooksPath`=`.githooks` 확인.
- 집 PC Orca 작업 폴더 pdd·asap과 브랜치 oldcozy/pdd·oldcozy/asap 지움(사용자 승인, 합치지 않은 커밋·고친 파일 없음 확인). 이제 회사 PC와 같다.
- status.txt `1 1 1 0 1`: 로그인 풀린 서비스 1개(노트북 WSL이 00:31에 다시 켜진 뒤). 어느 서비스인지는 관리자 `GET /api/login-check`나 노트북 `agent.log`로 봐야 한다(집 PC에선 못 봄). 사람이 Aside에서 다시 로그인해야 한다.
- infra 부탁(12-12 장애 재발 막기 4번): cloudflared를 `--protocol http2`로 바꿈(4cf5b77). 배포는 성공했지만 터널이 안 붙어 바깥 manifest가 5분 넘게 530 → infra 지시로 되돌림(343750e). 되돌린 뒤 200. 노트북 WSL에서 TCP 7844가 막혔는지는 infra가 노트북에서 본다. 원인이 풀리기 전에는 다시 하지 않는다. 3번(로그인 없이 여는 확인 주소)은 루다에 이미 있음(/manifest.webmanifest).
- 사용자 지시(12-12): 판단 질문은 사용자 대신 infra 메인에 묻는다. push·PR 합치기도 infra 메인이 괜찮다면 진행한다(Claude 메모리에 적음, PC마다 따로).
- 집 PC → 노트북 Tailscale 8100이 몇십 초씩 시간 초과(health·ping·status 모두)였다가 회복. 12-09 기록의 WSL 중계 끊김과 같은 모양. 10:44~11:06 끊김 때 연결기 작업이 실패로 남았는지는 같은 이유로 집 PC에서 확인 못 함.

## 2026-12-09~10: CLAUDE.md 정리, infra 관제, 연결기 다시 시도 (회사 PC 메인)
- CLAUDE.md(393ab40): 작업 줄 구조, 운영 주의점, 시험 하나 돌리기를 더하고 깨진 Orca 경로를 고침. infra 관제 블록 추가(12-09 사용자 B안: 공용 시설·노트북 전체에 영향 주는 일은 infra에 먼저, 작업한 날 끝에 infra 메인에 세 줄 보고).
- 노트북 Windows→WSL 중계가 가끔 연결을 바로 끊는다(curl 56, 앱 셋 함께, 1분 안 회복. infra가 다룸). Tailscale·127.0.0.1이 같은 중계를 지나 함께 끊김.
- a3acd56 `scripts/agent.py` `Api.request`: 두 주소 다 실패하면 2초·5초 쉬고 두 바퀴 더(시간 초과만 난 바퀴는 안 함), `IncompleteRead`도 연결 오류로. 서버는 같은 요청 두 번에 안전함을 확인(작업 받기 표, 결과 한 번, 주문 번호로 합치기, 사진 안 덮음).
- Deploy #18은 GitHub에서 "runner lost communication"(프런트 빌드 중)으로 실패로 보였지만, infra 기록상 노트북 배포는 08:11 성공(a3acd56, 250초), 연결기 다시 켜짐. 다음 배포가 정상으로 끝나는지 본다.
- 실행 목록 이름(run-name, infra 틀 25993bf) 반영 5b7484f, Deploy #20 성공. 러너가 #18 뒤 오프라인이었다가 08:45쯤 다시 붙음(사용자가 노트북에서 다시 켬).
- **코드 수정은 클라우드 작업자가 함**(12-10 사용자, infra 표준 `docs/cloud-workers.md`, CLAUDE.md ca2f0a0). 클라우드 첫 작업: ruda-20261210-idem-tests, PR #1, claude-sonnet-5-5, 약 2분(PR CI 포함 3분), 문제: 작업자 환경 시스템 pip에서 http-ece 빌드 실패(venv로 해결). 연결기 재전송 안전 시험 2개.
- 12-10 아침 status.txt `1 1 9 0 1`(로그인 풀린 서비스 1개) → 사용자가 Aside에서 다시 로그인, 13:43 `1 1 4 0 0`으로 해결. 회사 PC에서는 Tailscale 주소가 안 닿아 공개 주소(Chrome, Access 통과)로 봄.
- infra 표준 13b74ca: 배정서에 "준비:" 줄(앱에만 필요한 설치 명령, 없으면 "없음"). 루다는 "venv 만들고 backend/requirements-dev.txt 설치"를 적는다.
- Orca 작업 폴더 pdd·asap과 브랜치 oldcozy/pdd·oldcozy/asap 지움(12-10 사용자, 안 합친 커밋 없음 확인). CLAUDE.md "에이전트 분담"의 Orca 설명은 아직 옛 내용.

### 집 개발 PC에서 열 때 (12-10, 회사 PC와 같게)
1. `git pull`로 표준을 받는다(CLAUDE.md의 infra 관제·클라우드 작업자 절, 이 인계).
2. 코드 일은 클라우드 작업자에게 배정서로 맡긴다(infra `docs/cloud-workers.md`). 클라우드 작업은 계정 단위라 집에서도 같은 목록이 보인다. 합치기와 push는 사용자 승인 뒤.
3. 집 PC에 Orca 작업 폴더(import-auto pdd·asap 등)가 있으면 오늘처럼 확인한다: `git log --oneline main..<브랜치>`가 비었는지, `git -C <폴더> status --short`에 고친 파일이 없는지(줄바꿈만 다른지 `git diff --ignore-cr-at-eol --stat`), 추적 안 하는 파일이 메인 사본과 같은지. 그 뒤 사용자 승인을 받아 `orca worktree rm --worktree "path:<폴더>" --force --delete-branch`.
4. Claude 메모리는 PC마다 따로다. 지켜야 할 규칙은 CLAUDE.md에 둔다(회사 PC 메모리에만 있던 "작업 끝나면 HANDOFF 갱신·커밋·push(docs만)"는 12-10 사용자 요청으로 CLAUDE.md "인계"로 옮김).

## 2026-12-06: 정기 로그인 확인 (집 PC 메인)
- 사용자 요청: 로그인 풀림을 작업하다 걸릴 때만 알던 것(하루 3번, 할 일 없으면 안 돎)을 정기 확인으로.
- `backend/app/agent/login_check.py`: `LOGIN_CHECK_MINUTES`(기본 30, 0이면 끔)마다 Aside 프로필마다 `pdd_login_check`·`asap_login_check`를 줄 세움. 연결기가 안 붙었거나 그 계정에 다른 작업이 진행 중이면 건너뜀. ok → login/security로 바뀔 때만 관리자 알림 한 번. 이틀 지난 기록은 지움. `/api/jobs` 기본 목록에서 뺌.
- 연결기: 핀둬둬는 `personal.html`(안 되면 다른 도메인), 에이셉은 신청 내역 화면을 열어 로그인·보안 확인 화면인지만 봄. 누르는 코드 없음.
- 상태 주소 `/api/agent/status.txt`가 숫자 **다섯**이 됨(다섯째 = 로그인 풀린 서비스 수). infra watchdog은 다섯째가 있으면 `laptop_agent_logged_out_services{app="ruda"}`로 냄(코드 그대로 됨). infra `laptop/watchdog/README.md`의 루다 설명(숫자 넷)은 monitor가 고칠 것.
- 관리자 API: `GET/POST /api/login-check`(상태 보기 / 지금 확인). 화면은 아직 없음.
- 실제 노트북 확인 안 함. 배포 뒤 연결기가 새 작업 종류를 받는지(연결기 다시 켜짐), 30분 뒤 status.txt 다섯째 숫자를 본다.

## 2026-12-03: 연결 끊김, 고르기 시간 제한 없앰 (회사 PC 메인)

### 지금 상태
- `main` = GitHub = 노트북 = 2ee1acb(배포 `health: OK`). 백엔드 테스트 483개. DB 리비전 0014.
- 연결기 주소는 **노트북 Tailscale 먼저, 안 되면 그 요청만 127.0.0.1**(`scripts/server/run_agent.cmd`: `http://100.118.184.104:8100,http://127.0.0.1:8100`). 15:43에 이 주소로 띄운 연결기 하나가 돈다.
- 20개 고르기(85번)가 시간 제한 없이 끝까지 됨(사용자 확인).

### 있었던 일과 원인(로그로 확인)
- 82번 고르기가 60분 묶였다가 '확인 필요': 노트북 WSL 중계(127.0.0.1 → WSL, virtioproxy)가 10~20초씩 끊겨(13:54부터, infra 조사), 서버는 작업을 줬는데 연결기는 대답을 못 받았다. 연결기 기록에 `작업 82 시작`이 없었다.
- 76·84번 고르기: 20개를 15분 제한 안에 못 끝내 끊김(후보도 0개로 버려짐).
- 처음엔 로그 없이 'QR 기다리기 탓'으로 짐작해 틀리게 말했다. **멈춘 이유는 먼저 노트북 `%LOCALAPPDATA%\import-auto\agent.log`를 본다**(사용자가 `notepad`로 열어 붙여 줌).

### 한 것
- 2c52dea `fix(agent)`
  - 서버 주소 여러 개(쉼표), 연결 오류·시간 초과면 그 요청만 다음 주소로. HTTP 오류는 넘기지 않음.
  - 작업 받기 표 `claim_token`(DB 0013): 대답을 잃으면 같은 표로 다시 물어 같은 작업을 받음.
  - QR 기다리기를 횟수가 아니라 시계로 10분. 연결기 기록 끝에 `[stage=… wait=…]`.
- 2ee1acb `feat(pdd)`: **고르기는 시간 제한 없음**(사용자: 오류·로그인·보안 확인일 때만 멈춤). 연결기가 작업 중 1분마다 `POST /api/agent/jobs/{id}/alive`, 서버는 신호(`alive_at`, DB 0014)가 20분 끊기면 '확인 필요'(예전: 가져간 뒤 60분). 다른 작업의 시간 제한은 그대로.

### 주의
- `run_agent.cmd`는 돌고 있는 cmd가 바이트 위치로 다시 읽는다. python 줄까지 길이를 바꾸면 배포 뒤 엉뚱한 줄을 읽으므로 길이를 맞춘다(테스트가 지킴, 996바이트·CRLF).
- `run_agent.cmd`의 설정(주소 등)은 cmd 창이 새로 뜰 때만 읽는다. 배포는 python만 다시 켠다. 이 노트북에서는 `schtasks /run /tn "import-auto 연결기"`가 SUCCESS인데 창이 안 떴다 → `start "루다 연결기" /min D:\prod\ruda\scripts\server\run_agent.cmd`로 직접 띄움. 창이 2개면 둘 다 닫고 하나만 띄운다.
- 고르기가 끝없이 돌면 멈출 방법이 없다([멈추기] 단추 없음). 배포는 진행 중 작업을 최대 70분 기다리고 넘으면 실패(아무것도 안 바뀜) → 끝난 뒤 다시 돌리면 된다.

### 남은 일
- infra: watchdog 루다 확인 주소도 Tailscale 먼저로(651034f, infra가 push함, 노트북 반영 대기).
- 필요하면 고르기 [멈추기] 단추.
- 오늘 13:28 핀둬둬 로그인 풀림, 07·09시 에이셉 로그인 풀림이 있었다(사람이 다시 로그인).
- 핀둬둬·에이셉 API 조사 결과(12-03): 핀둬둬 사는 사람용 공개 API 없음, 多多进宝(검색만)는 중국 실명 인증이 필요해 보여 접음. 에이셉 'API 회원'은 픽투셀 같은 바깥 구매대행 프로그램 연동용(새 아이디·A동 주소·홈페이지에서 내역 안 보임)이라 맞지 않음 → Aside 유지.

## 2026-12-01~02: 자동 배포, 전체 검토, 옛 결제 지움, 보안 확인 기다리기 (회사 PC 메인)

### 지금 상태
- `main` = GitHub = 노트북. **`main`에 push하면 노트북에 자동으로 올라간다**(CI 통과 → Deploy, `docs/DEPLOY.md`). 손으로 올리는 명령은 이제 안 써도 된다.
  - 배포는 진행 중 작업이 끝나길 기다린 뒤(최대 70분) 코드를 받고 서버·연결기를 다시 켠다. 다시 켜는 2~3분 사이에 누른 작업은 끊길 수 있다(안 고침, 사용자: 일단 둠).
  - 결과는 GitHub Actions의 Deploy 실행 요약(`health: OK`, `연결기: 다시 켬`)에서 본다.
- 인프라(자동 배포 스크립트, 모니터링, OCI 서버, watchdog)는 **`D:\dev\infra` 저장소와 인프라 세션**이 맡는다. 여기서 고치지 않고 그쪽에 요청한다.
- 백엔드 테스트 473개. 커밋 제목은 `종류(영역): 한 일`(`.claude/agent-rules.md`). 저장소를 새로 받은 곳에서는 한 번 `git config core.hooksPath .githooks`.
- 노트북을 다시 켜면: 자동 로그인 → WSL·컨테이너·러너·연결기가 저절로 뜬다. 에이셉 로그인은 풀리므로 Aside에서 다시 로그인한다(핀둬둬는 남는다).
- 실제 데이터: 11-29 상자(9개)가 에이셉 '무게측정' 단계. 9/9 도착으로 읽힌다.

### 한 것
- 자동 배포: `.github/workflows/ci.yml`·`deploy.yml`, 연결기는 PID 파일(`%ProgramData%\infra-deploy\ruda-agent.pid`)로 다시 켠다(`scripts/agent.py`, `scripts/server/run_agent.cmd`).
- 에이셉 '무게측정'부터는 물건 줄의 '입고완료' 글이 사라진다 → 그 단계부터는 모두 도착으로 본다. 한국 트래킹 넘버만으로 '출고됨'으로 넘기지 않는다.
- 배송내역에 '무게 재는 중 · 곧 배송비가 나와요'(상태는 arrived 그대로, `weighing`).
- 전체 검토 `docs/REVIEW.md`(고친 것은 줄 끝에 표시).
- **옛 Pay Now 흐름을 코드째 지움**(사용자 결정, 지우기 전은 태그 `before-pay-removal`). 장바구니 불러오기는 그대로.
- 찜 확인 뒤 [앱에서 결제했어요] 단추(바로 주문 가져오기). 홈 카드·알림은 구매 목록 '전체'로 간다.
- 자동 가져오기·상태 읽기가 서버를 다시 켤 때마다 한 번 더 돌던 것(`data/schedule.json`에 기록).
- 연결기 오류 원인을 결과(`admin_detail`)와 기록에 남김.
- 핀둬둬 보안 확인
  - 12-02 실제: 퍼즐이 아니라 **휴대폰 앱으로 QR 찍기**였다. 사흘간 고르기 13번 중 한 번(노트북 재부팅 뒤 첫 고르기). 간격은 아직 모른다.
  - 멈출 때 종류(`check`: qr·puzzle·sms)와 화면 글(`check_text`)을 결과에 남기고, 고르기는 그 전에 읽은 후보를 목록에 남긴다.
  - 고르기는 10분 기다렸다가 사람이 확인해 주면 이어서 고른다(`wait_for_check`, 열린 핀둬둬 탭의 주소·글만 읽음). 기다리기 시작할 때 관리자에게 알린다(`POST /api/agent/jobs/{id}/waiting`).

### 남은 일
- 실제 화면 확인(아직 한 번도 못 봄)
  - QR 기다렸다 이어 고르기: 다음에 막힐 때 작업 결과의 `wait`(clear·blocked·no_tab·error)·`wait_path`·`check_text`를 보고 판단 글(`_CHECK_JS`)을 맞춘다.
  - [앱에서 결제했어요], 에이셉 '결제대기' 글과 배송비 알림, 늦게 온 물건(모자) 사진.
- 보안 확인이 얼마나 자주 나오는지 일주일쯤 본다. 매번 나오면 고르기 방식을 다시 생각한다(사용자와 얘기함).
- `docs/REVIEW.md`의 나머지: 단계 표시·말 통일, 시간 초과된 Aside 작업 멈추기, 찜 목록을 스크립트로 읽기, 시각 9시간 어긋남, 서버를 다시 켜면 잊는 알림 기록.
- 임시 작업 폴더 `.claude/worktrees/agent-a6e33d8b009c646d4`와 그 브랜치 지우기(사용자 승인 뒤).
- 어머니 휴대폰: 홈 화면에 추가, 알림 켜기.

### 확인하는 법 (회사 PC에서 노트북 보기)
- 브라우저로 `https://ruda.oldcozy.com/api/jobs?kind=pdd_pick`(연결기 상태와 최근 작업 20개), `/api/picks/current`, `/api/shipments`.
- 작업 번호는 모든 종류가 같이 쓰는 순번이다(고르기 횟수가 아님).

## 2026-11-30 오후: 실제 데이터로 다듬기 (회사 PC 메인 → 집 PC에서 이어서)

### 지금 상태
- `main` = GitHub = 노트북(마지막 올림 73916f5 직전까지 사용자가 노트북에 반영함, 73916f5는 push만 함). pdd·asap 브랜치는 모두 합쳐짐. 백엔드 테스트 530개.
- mom 계정에 실제 데이터: 핀둬둬 가져오기 끝, 11-29 에이셉 신청(9개, 묶음 GR261129932939)이 배송신청·배송내역에 보인다. 에이셉에서 9개 중 2개 입고완료가 앱에도 '9개 중 2개 창고 도착'·물건별 사진으로 나온다(사용자 확인).
- 노트북 다시 올리기(코드만 바뀌었을 때): `cd /d D:\prod\ruda & git pull --ff-only & wsl -d Ubuntu --cd /mnt/d/prod/ruda -- sh scripts/server/setup.sh https://ruda.oldcozy.com`
  - **`scripts/asap_jobs.py`·`pdd_jobs.py`·`agent.py`가 바뀌면 연결기도 다시 켠다.** 연결기는 Docker가 아니라 노트북 Windows에서 돌고, 켜질 때 코드를 읽는다. `tasklist /fi "imagename eq python.exe"` → `taskkill /pid <번호> /f` → `run_agent.cmd`가 30초 뒤 새 코드로 다시 켠다. 이걸 안 해서 물건별 도착이 '1개'·전부 '아직'으로 보였다.
- Access: 허용 메일은 사용자 Gmail 하나, 세션 1개월. Access 메일 코드는 문자로 못 받는다. 어머니는 이메일이 없어서, 어머니 휴대폰도 처음 한 번 사용자 Gmail로 코드를 받아 들어간다(어머니 메일이 생기면 `ruda-allow`에 더하기). 루다 계정에는 이메일 칸이 없다.

### 오늘 오후 고친 것
- 백엔드 컨테이너 `TZ=Asia/Seoul`(정해진 시각이 UTC로 9시간 늦게 돌았음). 그 전에 쌓인 시각과 SQLite `server_default=func.now()` 칸은 UTC로 남아 있다(안 고침).
- 고르기 → **앱 찜으로 사기**(`docs/tasks/pdd-wishlist.md`, CLAUDE.md 결정). [찜하러 가기]는 체크한 물건 목록 칸(`WishSheet`)을 열고 물건마다 [열기]/[다시 열기], 목록은 localStorage `ruda.wishQueue`에 남는다. [찜 다 했어요] → `pdd_wish_check`(웹 likes.html 읽기만) → 'N개 중 M개 찜됨, 합계'·150달러 넘으면 나눠 결제 알림.
- 에이셉 물건(운송장)별 창고 도착·입고 사진(리비전 0012 `orders.asap_arrived_at`·`asap_photos_json`, `docs/tasks/asap-arrival.md`). 국기(`/img/cn_co.gif`)는 거른다. 단계 글이 있으면 단계 글만 따르고, 한국 운송장은 출고 뒤에만 보인다.
- 배송내역 카드: 위쪽 물건 사진 대신 주문일(핀둬둬 주문번호 앞 6자리), 물건 보기는 펼침, 물건마다 '11월 30일 도착'.
- 구매 목록 거르기 '신청함'·'받음', 배송신청 맨 아래 '배송내역에서 보기' 카드 뺌, 신청한 묶음은 '비었어요' 숨김.
- 도는 표시(`components/Spinner.tsx`, ui-guide): 화면 불러오기, 지금 확인하기, 가져오기, 고르기, 찜 확인, 에이셉 올리기.
- `scripts/server_setup.cmd` 저장소 줄바꿈을 LF로(320fe1f). 이게 어긋나 노트북 `git pull`이 계속 멈췄다. 노트북은 `git reset --hard origin/main`으로 한 번 맞췄다.
- `AGENTS.md`(Codex용, CLAUDE.md와 같은 내용)와 `.codex/agents/`를 저장소에 넣었다. CLAUDE.md를 고치면 AGENTS.md도 같이 고친다.

### 남은 일 (집에서 이어서)
- 노트북에 73916f5(찜 목록 칸) 올리고 휴대폰에서 찜 흐름 처음 실제 확인: [열기] → 앱 찜 → 돌아와 목록 유지 → [찜 다 했어요] → Wishlist 실제 읽기(가격 가려지는지, 스크롤 끝까지 읽는지).
- 휴대폰에서 에이셉 입고 사진이 뜨는지(asap-china.com 사진 막힘 여부) 계속 볼 것.
- 휴대폰 홈 화면에 추가·알림 켜기, 어머니 메일 생기면 `ruda-allow`에 더하기.
- 노트북 Windows 방화벽 켜져 있는지 확인.
- 판매용(사업자 통관)은 아직 안 만듦.

## 2026-11-30 서버 노트북에 올림 (회사 PC 메인)

### 지금 상태
- 써봄 서버 노트북(WSL Docker Engine)에서 돈다. 저장소 `D:\prod\ruda`(compose 이름은 `import-auto`, DB는 볼륨 `import-auto_appdata`).
  - 써봄 저장소는 `D:\prod\app` 자체다. 처음에 그 안(`D:\prod\app\import-auto`)에 받았다가 옮겼고, 옛 폴더는 사용자 허락으로 지웠다.
- 바깥 주소 `https://ruda.oldcozy.com`
  - Cloudflare Tunnel `ruda-laptop`(id a306d347-8be3-4224-9f8d-8e22db031e80), 경로 → `http://frontend:3100`. 토큰은 노트북 `.env`에만 있다.
  - Access 앱 `ruda`, 정책 `ruda-allow`(허용 메일은 아직 사용자 것 하나, 어머니 메일은 나중에), 메일 코드만, 세션 1개월.
- 계정 son(관리자)·mom. 두 계정 모두 Aside 프로필 안재영(young) `d3ee1b67-…`. 데이터는 **mom 계정에 모은다**(같은 핀둬둬라 son에서 가져오기를 누르면 같은 주문이 두 번 들어감).
- 작업 스케줄러: 연결기(로그인 때)·DB 백업(04:00), `scripts\server\install_tasks.cmd`로 등록.
- mom 계정 첫 핀둬둬 가져오기를 돌리는 중. 끝나면 asap_match로 에이셉에 이미 신청한 주문(11-29 엑셀 신청분 포함)이 배송내역으로 가는지 본다.

### 고친 것
- 처음 한 번(전체 가져오기 전)은 관리자 아닌 계정에도 [핀둬둬에서 지금 가져오기]를 보인다. 자동 가져오기는 배송 안 끝난 주문이 있는 계정만 돌아서 첫 가져오기를 시작할 길이 없었다.
- 프로필 없음 안내가 두 번 보이던 것(a2dcb23).

### 남은 일
- 휴대폰 LTE로 메일 코드 → 로그인 확인, 홈 화면에 추가·알림 켜기.
- 어머니 메일을 `ruda-allow`에 더하기.
- 첫 실제 확인: 결제 전 시험, 에이셉 실제 신청, 에이셉 상태 읽기.

## 2026-11-29 집 개발 PC (메인)

### 지금 상태
- 집 PC에서 Docker로 앱(3100·8100)과 연결기(호스트 Python)를 돌리며 실제 Aside로 흐름을 시험했다. 백엔드 테스트 503개(node 포함) 통과.
- **첫 실제 에이셉 신청 성공**: 상자 '11월 29일 상자'(9건) → GR261129932939, 입고대기, 평택해운, 예치금 자동결제 꺼짐.
- 핀둬둬 전체 주문 가져오기를 끝까지 했다(결제 44건). 이미 받은 33건은 에이셉 신청서 9개에서 찾아 '받음'. 트래킹 없는 9월 주문 1건(no_tracking 처리 예정).
- 화면: 어머니 기준으로 다듬음(말 표·관리자 전용은 `docs/ui-guide.md`), 한국어 이름(name_ko, 리비전 0010), 상자 이름·항구 선택·지우기, 홈 순서.

### 실제로 찾아 고친 것 (가짜 aside로는 안 잡힘)
- Aside 선택자 제약(쉼표 목록 안 `:has-text`, `:visible`, `text=` → DOMException): `.claude/agent-rules.md`.
- 에이셉: 숫자 칸 거절('품목번호[General] 입력오류') → 글자 칸. 서버 검사는 [신청하기] 뒤. 입고대기는 트래킹이 input 안. 등록 직후 검색은 늦을 수 있음.
- 핀둬둬 결제 대조: 옵션 글 모양(`A / 22` ↔ `Colour: A Size: 22`), 남은 결제 화면 탭, 멈춘 결제 다시 하기.
- 연결기를 다시 켤 때 진행 중인 작업이 끊긴다. **작업이 없을 때만 다시 켠다.**

### 열린 문제
- **핀둬둬 웹 (다음에 가장 먼저)**: 11:35~11:59 사이부터 상품 페이지 가격이 '1?.?'로 가려지고 구매·즐겨찾기 단추가 없다. 16:00에도 그대로. 검색 목록 가격과 웹 즐겨찾기 목록(`likes.html`)은 보인다. 단정하지 않는다.
  - 제안 흐름(앱 즐겨찾기 → 루다가 읽기 → 앱에서 한 번에 결제)과 확인할 것 ①②③은 `docs/PLAN.md` 먼저 확인할 것 1 끝에 있다.
  - 사용자: 이 흐름이면 고르기는 의미가 없다. ① 휴대폰에서 상품 링크가 앱으로 열리는지(사용자 확인 대기)를 보고 고르기를 계속할지 정한다. 그때까지 고르기·결제 코드는 고치지 않는다.
- 웹 로그인은 한 번에 한 주소만 유지되는 것으로 보인다(pinduoduo.com 로그인 → yangkeduo 풀림).
- 웹 결제 화면 결제 수단에 카드가 안 보였다(글로만 확인).
- 에이셉 세션 긴 시간 유지(안 쓸 때) 측정은 아직.
- 집 PC 연결기는 켜 둔 채로 끝냄(할 일 없음). 회사 PC에서 이어갈 때는 회사 PC 연결기·DB(`backend/data/dev.db`)가 집 PC Docker DB와 다르다는 점에 주의한다. 오늘 실제 신청·가져오기 데이터는 집 PC Docker DB에만 있다.

### 집 PC 메모
- 애플리케이션 제어가 `.venv`와 파이썬 확장 DLL을 막는다 → 테스트는 Docker(`.claude/agent-rules.md`).
- Aside 명령은 Git Bash에서 가끔 연결이 안 되고 PowerShell에서 된다. 한 번에 여러 장 큰 사진을 찍으면 연결이 끊긴다(한 장씩).

## 2026-11-27 회사 PC → 집 개발 PC

### 지금 상태
- `main`을 GitHub(oldcozy/import-auto)에 올렸다. 백엔드 테스트 366개 통과, 프런트 타입 검사 통과.
- 앱 이름은 **루다**다. 하단 메뉴는 홈 · 고르기 · 구매 목록 · 배송신청 · 배송내역.
- 흐름별로 된 것

  | 단계 | 상태 | 실제 확인 |
  |---|---|---|
  | 고르기(요청사항 + 기본 기준: 판매점 주문량·후기·가격 비교) | 됨 | 실제 고르기 2번 됨(후보 10개씩) |
  | 다시 고르기(체크한 건 남김), 삭제·선택 삭제·모두 비우기 | 됨 | 화면만 |
  | 장바구니 불러오기(앱이 안 될 때) | 됨 | 실제 됨(30줄) |
  | 사진 여러 장(최대 10장) + 크게 보기·밀어 넘기기 | 됨 | 크게 보기 화면 확인. 사진 더 가져오기는 실제로 아직 안 돌림 |
  | [결제하기] → Aside Pay Now | 됨(기본은 결제 직전까지) | **아직**. 결제 화면 주소 모양·탭 찾기를 첫 '결제 직전' 시험에서 맞춘다 |
  | 개인용 결제 한 번 150달러 미만 | 됨 | 테스트 |
  | 핀둬둬에서 가져오기(주문·운송장) | 됨 | 실제 됨(새 11건, 운송장 11건, 결제 대기 18·취소 10 건너뜀) |
  | 운송장 자동 가져오기(08:00·12:30·19:00) | 됨 | 실제로 아직 안 돌아감 |
  | 묶음 → 엑셀 → 에이셉 시험 올리기 → [에이셉에 신청하기] | 됨 | **시험 올리기는 실제 성공**(동의·웨이하이·대한민국·자동결제 꺼짐·파일 들어감). 실제 신청은 아직 |
  | 배송내역(에이셉 상태 하루 3번 읽기, [받았어요]) | 됨 | 실제로 아직 안 돌림(신청 건이 없음) |
  | 휴대폰 앱(PWA)·알림(웹 푸시)·[홈 화면에 추가]·관리자 알림 | 됨 | https가 있어야 해서 아직 |
- **다음 할 일: `docs/tasks/asap-match.md`**(이미 에이셉에 신청한 주문 찾기)
  - 표 칸(리비전 0009)은 메인이 만들어 두었다.
  - 아직 에이전트에게 주지 않았다.
- 그다음: 써봄 서버 노트북에 올리기(`docs/DEPLOY.md`), 실제 첫 결제 직전 시험, 실제 첫 에이셉 신청.

### 정한 것 (오늘 사용자)
결정 전체는 `CLAUDE.md`와 각 `docs/tasks/*.md`에 있다. 요약은 아래와 같다.
- 개인용 먼저 만든다. 판매용은 사업자 통관 준비 뒤 만든다. 고르기 화면에는 용도 칸이 없다(고르기 주문은 개인용).
- 결제 금액 한도(한 건·하루·한 달)는 없다. 개인용은 결제 한 번 150달러 미만으로 막는다. 아직 안 보낸 주문 합계는 알리기만 한다.
- 공동구매(拼单)·단독 구매는 상관없다.
- 엑셀에는 수취인·개인통관번호를 채운다(앱의 신청 정보에 한 번 적어 둔다).
- 에이셉 올리기도 Aside가 한다. 시험 올리기 → 앱에서 [에이셉에 신청하기] 승인 순서다. 예치금 자동결제는 반드시 끈다.
- 데이터는 계정마다 따로 둔다. 바깥 접속은 Cloudflare Tunnel + Access, 알림은 웹 푸시다. 운영은 써봄 서버 노트북(프런트 3100·백엔드 8100)에서 한다.
- DB는 써봄과 같은 구성이지만 따로 쓴다. 서버 메모리는 나중에 검토한다.

### 실제로 확인한 Aside·에이셉 사실 (코드에 반영됨)
- `aside repl --json` 출력은 `{"run":{"content":[{"text":"...\n{우리 JSON}"}],"error":null}}`처럼 감싸져 나온다.
- repl은 처음에 `page`가 없다. `openTab(url)`으로 연다. repl 안에서 연 탭은 repl이 끝나면 닫힌다.
- `aside exec`로 연 탭은 남는다. repl에서 `listBrowserTabs()` → `attachBrowserTab(targetId)`로 붙는다. 붙은 탭은 `closeTab`으로 닫히지 않고 분리만 된다.
- 파일 넣기는 repl 세션 폴더 안에서만 된다. `fs.writeFile(이름, Buffer)` 다음 `page.setInputFiles(sel, 이름)`.
- 에이셉 신청 내역 검색: `/mypage/service_list.php?type=ship&state=&find=it_local_invoice&value=<번호>&sdate=&edate=`. 결과가 없으면 `tbody#nt_order_list_member`가 빈다.
- 에이셉 엑셀등록 화면 칸: `or_type_check`(동의), `or_de_no`(웨이하이), `or_to_code`(대한민국), `gr_ship_deposit_type__check`(예치금 자동결제, 기본 켜짐), `file`

### 집 개발 PC에서 시작하기 (Docker만 있음, 호스트 Python·Node 없음)
```bash
git clone https://github.com/oldcozy/import-auto.git D:/dev/import-auto   # 이미 있으면 git pull
cd D:/dev/import-auto
cp .env.example .env    # SESSION_SECRET, AGENT_TOKEN 채우기(아무 긴 무작위 글자)
```
- 백엔드 테스트(일회용 컨테이너)
  ```bash
  MSYS_NO_PATHCONV=1 docker run --rm -v "D:/dev/import-auto/backend:/app" -v "D:/dev/import-auto/scripts:/scripts" -w /app python:3.12-slim \
    sh -c "pip install -q -r requirements-dev.txt >/dev/null 2>&1; python -m pytest -q -p no:cacheprovider"
  ```
  - `test_agent_script.py`·`test_asap_jobs.py`는 `../scripts`를 읽는다. 컨테이너에서는 `/scripts`로 붙였으니, 실패하면 `-v .../scripts:/scripts` 대신 저장소 전체를 붙인다(`-v D:/dev/import-auto:/repo -w /repo/backend`).
  - node가 있어야 하는 asap 테스트 몇 개는 node가 없으면 건너뛴다.
- 프런트 타입 검사: `docker run --rm -v "D:/dev/import-auto/frontend:/app" -w /app node:22 sh -c "npm ci --silent && npx tsc --noEmit"`
- 앱 띄워 보기: `docker compose up -d --build` → http://localhost:3100. 계정은 `docker compose exec backend python -m app.users create --username dev --admin`.
- (2026-11-29) 집 PC에도 Aside가 있다(프로필 `안재영 (young)`). 연결기는 표준 라이브러리만 써서 호스트 Python으로 돈다: `python scripts\agent.py --server http://localhost:8100 ping|serve`.
- (2026-11-29) 집 PC는 애플리케이션 제어가 `.venv`의 exe와 파이썬 확장 DLL을 막는다. 백엔드 테스트와 실행은 위 Docker 방식으로 한다. Node는 없다.
- 계정 만들기는 비밀번호를 물으니 따로 연 터미널에서 `docker compose exec -it backend ...`로 한다. 비밀번호 길이 제한은 없다(빈 값만 막음).

### 에이전트(Orca)
- 구성: 메인 + `pdd`(핀둬둬) + `asap`(에이셉). 규칙은 `.claude/agent-rules.md`에 있다.
- 회사 PC 작업 폴더는 `C:\Users\jy.ahn\orca\workspaces\import-auto\pdd`, `...\asap`(브랜치 `oldcozy/pdd`, `oldcozy/asap`, 둘 다 main에 합쳐짐)이다.
- 집 PC에서는 메인 세션이 `orca orchestration worker-start --worktree new-child --name pdd|asap --agent claude --keep-open`으로 새로 띄운다. 띄운 다음 `git merge main`부터 하게 한다.
- `asap-match`는 asap(찾기·묶음 만들기·배송내역 배지)와 pdd(가져오기 뒤 줄 세우기·구매 목록 거르기)로 나눠 준다.

### 회사 PC에 켜 둔 것 (퇴근 뒤에도 돈다)
- 백엔드 `uvicorn :8000`(개발용, `backend/data/dev.db`), 프런트 `next dev :3000`, 연결기 `scripts/agent.py serve`(Aside 프로필 안재영)
- 하루 3번 자동 일정이 돈다(운송장 가져오기·에이셉 상태 읽기). 둘 다 읽기만 하고, 대상이 없으면 아무것도 안 한다.
- 끄려면 작업 관리자에서 python(uvicorn, agent.py)과 node를 끝낸다.
- 시험 계정: `dev`(관리자). 비밀번호는 회사 PC 대화에만 있고 저장소에는 없다.
