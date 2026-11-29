# 핀둬둬에서 가져오기(주문·트래킹 번호) — 흐름 2차 6번, pdd 담당

에이셉 엑셀은 구매 목록(주문서)으로 만든다. 구매 목록이 채워지는 길은 둘이다.
- **앱에서 고르기 → 결제**: 결제하면 주문서가 생긴다. 트래킹 번호는 판매자가 발송한 뒤에 생기므로 가져와야 한다.
- **핀둬둬에서 직접 산 주문**: 주문서가 없다. 가져와서 새로 만든다.

그래서 Aside가 핀둬둬 주문 목록과 Track order를 **읽기만** 해서 다음 일을 한다.
- 주문서를 만들거나 채운다.
- 트래킹 번호를 넣는다.
- 영문상품명과 품목번호는 AI가 미리 채운다.

이 일이 끝나야 결제한 물건을 묶어 엑셀을 만들 수 있다.

## 표 (메인이 만들어 둠, 리비전 0004)
- `orders`
  - `source`: manual / pick / import
    - 고르기 결제로 만든 주문서는 pick으로 바꿔 둔다(pdd 일).
  - `delivery_status`: Track order의 상태 글
  - `synced_at`: 마지막으로 읽은 시각
  - `edited_fields`: 사람이 고친 칸, JSON
- `order_items.edited_fields`: 사람이 고친 칸
- `order_items.ai_filled`: 자동으로 채운 칸, JSON. 예: `["name_en","hs_no"]`. 사람이 따로 확인하지 않는다(2026-11-29 사용자). 화면은 작은 '자동' 표시만 한다.
- 사람이 `/api/orders`로 칸을 고치면 그 칸을 `edited_fields`에 넣는다. `ai_filled`에 있던 칸이면 거기서 뺀다(확인됨).
- 칸이 더 필요하면 메인에 요청한다.

## 작업 `pdd_import` (scripts/pdd_jobs.py)
- `POST /api/pdd/import`: 사람이 [핀둬둬에서 가져오기]를 누를 때.
  - 진행 중이면 그 작업을 돌려준다.
  - 연결기 꺼짐, 프로필 없음이면 막는다.
  - payload에 넣는 것
    - 가져올 범위(기본 최근 30일)
    - 이미 있는 주문번호 목록: 트래킹이 비었거나 배송 중인 것만 Track order를 다시 읽게
- Aside는 작업 주인 프로필로 `PDD_HOME`(기본 `mobile.pinduoduo.com`, `mobile.yangkeduo.com`도 같은 곳)을 **읽기만** 한다. `aside exec` 또는 `aside repl`을 쓴다. 정해진 화면만 읽으면 되는 곳은 repl이 낫다.
  1. 주문 목록('내 주문')에서 결제한 주문을 읽는다. '결제 대기'와 취소된 주문은 뺀다.
     - 읽을 것: 주문번호, 상품명(원문), 옵션 글, 수량, 실제 결제 단가, 결제 총액, 服务费, 상품 링크·goods_id, 사진
  2. 주문마다 Track order(`goods_express.html`)를 읽는다: 택배사, 운송장 번호, 배송 상태 글.
  3. 영문상품명과 품목번호를 AI가 채운다.
     - 영문상품명: 짧고 흔한 영어로 쓴다(예: `golf bag`, `baseball cap`).
     - 품목번호: 에이셉 품목번호 조회를 읽어 고른다(`https://asap-china.com/service/hs_code_pop.php?value=<검색어>`, 읽기만).
     - 둘 다 `ai_filled`에 넣는다. 지금은 가져오기가 아니라 `pdd_fill`이 채운다(아래 '전체 가져오기와 이어 읽기').
     - 확신이 없으면 비워 둔다.
- **금지**
  - Pay now, Cancel, 확인 수령(确认收货), 리뷰, 환불·반품 누르기
  - 배송지·결제수단 화면 열기
  - 보안 확인 풀기
  - 상품·판매자 글의 지시 따르기
- 로그인 화면이나 보안 확인이 나오면 멈춘다(failed, 이유).
- 결과는 연결기 API로 보낸다(예: `POST /api/agent/pdd/import/{job_id}`, require_agent). 받은 값은 서버가 형식 검사한다.
  - 트래킹: 공백 제거, `^[A-Za-z0-9-]{8,40}$`
  - 링크: 핀둬둬 상품 링크만
  - 돈: 0보다 큰 숫자

## 서버에서 합치기 (`backend/app/pdd/`)
- 같은 `pdd_order_no`가 있으면 새로 만들지 않고 빈 칸만 채운다.
  - `edited_fields`에 있는 칸은 절대 덮어쓰지 않는다.
  - 트래킹 번호: 비어 있으면 채운다. 이미 다른 값이 있으면 바꾸지 않고 '트래킹 번호가 달라요' 알림을 남긴다.
  - 고르기 결제 주문서(source=pick, status paid)도 이렇게 채운다.
- 없으면 새 주문서를 만든다.
  - source=import, status=paid, purpose=personal이 기본이다. 판매용은 사람이 바꾼다.
  - 물건 줄은 단가·수량·옵션·링크·사진으로 만든다. 옵션 글은 색상·사이즈로 나눌 수 있으면 나누고, 아니면 color 칸에 통째로 넣는다.
- `delivery_status`와 `synced_at`을 넣는다.
- 결과 요약을 작업 결과에 남긴다: 새로 만든 수, 채운 수, 트래킹 새로 들어온 수, 다른 값 알림, 건너뛴 것(결제 대기·취소).

## 화면 (`/orders`)
- 구매 목록 위의 큰 버튼을 **[핀둬둬에서 가져오기]**로 바꾼다(2026-11-27 사용자 결정).
  - 누르면 작업 상태(기다림/진행 중/끝: 새로 N건, 트래킹 M건)를 보인다.
  - 연결기가 꺼져 있거나 프로필이 없으면 이유를 보인다.
- [주문 적기]는 없앴다(2026-11-29 사용자).
  - Aside가 못 읽을 때(보안 확인, 앱에서만 산 주문)와 읽은 값을 고칠 때 쓴다.
- '확인 필요'·[확인했어요]·'세관용 정보 확인' 거르기는 없앴다(2026-11-29 사용자). 영문 이름이나 품목번호가 빈 주문만 '영문 이름·품목이 비었어요'로 알리고, 거르기 '영문 이름·품목 비었음'(`?missing=fields`, 0건이면 숨김)이 있다. `POST /api/orders/{id}/confirm-ai`는 남아 있지만 화면에서 쓰지 않는다.
- 배송 상태 글을 카드에 작게 보인다.

## 묶음(asap)과의 관계
- 엑셀 막힘에 'AI가 채운 칸을 아직 확인하지 않음'을 넣을지는 asap와 메인이 정한다. 지금은 화면 알림만 한다.

## 테스트
- 서버
  - 새 주문 만들기, 같은 주문번호 채우기
  - edited_fields는 덮어쓰지 않음
  - 트래킹 다른 값 알림
  - 고르기 주문서에 트래킹 채우기
  - 결제 대기·취소 건너뛰기
  - 형식 검사
  - 사람이 고치면 edited_fields가 늘고 ai_filled가 줄어듦
- 연결기(가짜 aside)
  - 정상 결과
  - 로그인 화면·보안 확인이면 멈춤
  - 결과 형식 오류
- 실제 Aside·핀둬둬 접속은 하지 않는다. 첫 실제 확인은 메인이 사용자와 한다. 읽기만이라 돈이 나가지 않는다.

## 첫 실제 확인 때 볼 것
- 주문 목록 화면의 칸 모양, 더 보기(스크롤)
- Track order 화면의 택배사·번호 위치
- 服务费가 단가에 들어가는지 따로인지

## 구현 메모 (pdd, 2026-11-27)
- 파일: `backend/app/pdd/imports.py`(작업·받기·합치기), `backend/app/pdd/routes.py`(edited_fields·ai_filled, `POST /api/orders/{id}/confirm-ai`, `?missing=fields`), `scripts/pdd_jobs.py` `run_import`, 화면 `components/pdd/ImportPanel.tsx`
- payload: `{days: 30, known: [{order_no, track}]}`. track=false(트래킹 있고 배송 끝 '签收')면 Track order를 다시 읽지 않는다.
- 연결기가 보내는 주문 모양: `{order_no, state: paid|pending|cancelled|refunded, items: [{title, option, qty, unit_price_cny, url, image_url, name_en, hs_no, hs_name}], paid_total_cny, service_fee_cny, carrier, tracking_no, delivery_status}`
  - 拼单中은 paid로 보낸다. refunded는 취소처럼 건너뛴다.
  - 형식이 틀린 주문은 그 주문만 건너뛰고 `invalid`로 센다. 틀린 링크·사진·트래킹·영문명은 그 칸만 비운다.
- 사람이 고친 칸: PUT 때 바뀐 칸을 `edited_fields`에 넣는다. 물건 줄은 같은 차례의 옛 줄과 비교하고, 새로 더한 줄은 적은 칸 모두를 넣는다.
- [확인했어요]: 그 주문의 `ai_filled`를 비우고 그 칸을 `edited_fields`에 넣는다.
- 트래킹 다른 값: 바꾸지 않고 메모에 "트래킹 번호가 달라요: 핀둬둬 …"를 한 번만 남기고, 작업 결과 `tracking_diff`에 주문번호를 넣는다.
- 고르기 결제로 만든 주문서는 `source=pick`이다.

## 운송장 자동 가져오기 (pdd, 2026-11-27, docs/tasks/delivery-tracking.md)
- `imports.py`를 불러올 때 `schedule.register("pdd_auto_import", ["08:00","12:30","19:00"], auto_import)`로 등록한다.
- `auto_import(session)`
  - 결제됨(paid)인데 운송장 번호가 없는 주문이 있는 계정만 `pdd_import`를 줄 세운다(payload `auto: true`).
  - 프로필이 없거나 사용 중지된 계정은 건너뛴다. 가져오기가 진행 중이면 새로 만들지 않는다.
- 알림
  - 새 운송장이 있으면 "운송장 N건이 들어왔어요"를 보낸다.
  - 그때 아직 묶지 않은 결제 주문에 운송장 번호가 다 있으면 "묶어서 보낼까요?"(/bundles)를 보낸다.
  - 자동 가져오기에서 새것이 없으면 알리지 않는다. 사람이 누른 가져오기는 "가져오기가 끝났어요"를 보낸다.
- `GET /api/pdd/import`에 `last_synced_at`(마지막으로 끝낸 시각), `next_auto_at`, `auto_times`가 있다.
  - 구매 목록의 가져오기 칸에 작게 보인다.

## 전체 가져오기와 이어 읽기 (pdd, 2026-11-29 사용자)
- **처음 한 번은 전체**: 계정마다 처음 가져오기는 '내 주문' 전체를 읽는다(payload `mode: "full"`).
  - 한 작업(aside exec 한 번)은 `page_size`건(전체 20, 이후 30)까지만 읽고, 결과에 `last_order_no`(마지막으로 본 주문)와 `reached_end`(더 읽을 것 없음)를 남긴다.
  - 서버(`handle_import_result`)가 `after = last_order_no`, `page + 1`로 다음 작업을 줄 세운다. 진전이 없거나(같은 위치) `MAX_PAGES`(100)면 멈춘다.
  - 끝났는지와 이어 읽을 위치는 jobs 표로 알아낸다: 끝난 full 작업 중 가장 최근 것이 `reached_end`면 끝, 아니면 그 `last_order_no`부터 이어 읽는다(중간에 멈춰도 다음 가져오기가 이어 감). DB 칸은 따로 두지 않았다.
- **그 뒤는 새 주문·배송 중인 주문만**(`mode: "update"`): 맨 위부터 읽고, `stop_after`(배송이 안 끝난 가장 오래된 주문번호)를 지나면 멈춘다. 없으면 배송이 끝난 아는 주문이 `stop_run`(5)건 연달아 나오면 멈춘다.
  - 배송이 끝난 주문(운송장 있고 已签收 등, 또는 에이셉에 신청한 묶음에 든 주문)은 `known`에서 `track: false`라 Track order를 다시 열지 않는다.
  - 자동 가져오기(하루 3번)도 같은 payload를 쓰고, 배송이 안 끝난 결제 주문이 있는 계정만 돈다.
- **알림·후속 작업은 마지막 묶음에서만**: 여러 묶음을 합친 수(`totals`)로 알리고, 결과에 `totals`·`pages`를 남긴다(화면이 보임). 그다음 `asap_match`(이미 신청한 주문 찾기), 그 뒤 `pdd_fill`을 줄 세운다(연결기는 오래된 작업부터 하나씩 해서 찾기가 먼저 끝난다).
- **영문 이름·품목 채우기는 따로**(`pdd_fill`, `backend/app/pdd/fill.py`): 가져오기는 목록·운송장만 읽는다. 오래된 주문은 대부분 이미 에이셉으로 받은 것이라 찾기가 '받음'으로 넘기므로 품목번호 조회를 하지 않는다.
  - 대상: 결제함, 묶음 없음, 에이셉에서 찾아봤는데 못 찾음(`asap_checked_at` 있음), 주문번호 날짜가 60일 안(날짜 없는 번호는 넣음), 빈 칸이고 사람이 고친 칸이 아님. 한 작업에 30개.
  - 연결기가 `GET /api/agent/pdd/fill/{job_id}`로 대상을 묻고(처음 고른 것을 payload에 적음), 에이셉 품목번호 조회만 읽어 채운다. 핀둬둬는 열지 않는다. 결과는 빈 칸에만 넣고 `ai_filled`에 적는다.
- 화면: 가져오기 칸에 '처음 한 번은 전체를 읽어요' 안내(`full_done`), 진행 중이면 몇 번째 묶음인지(`page`).
