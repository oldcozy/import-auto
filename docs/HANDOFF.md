# 인계 기록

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
