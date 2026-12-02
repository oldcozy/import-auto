# 전체 검토 (2026-12-02)

백엔드·연결기·프런트를 읽기만 해서 검토한 결과다. '확인'은 메인이 코드에서 다시 본 것, 나머지는 검토 보고 그대로다.
고친 것은 줄 끝에 `→ 고침(커밋)`을 적는다.

## 1. 먼저 고칠 것 (안전·오동작)
1. **옛 Pay Now 흐름이 살아 있음**(확인) → 고침(45fb05c, 태그 before-pay-removal). 실패한 옛 고르기 주문의 상세에 [다시 결제하기](`RetryPay`, `orders/[id]/page.tsx:114`, `PickOrders.tsx:74`) → `POST /orders/{id}/retry-pay`(`pdd/checkout.py:317`) → 연결기 `pdd_pay`. 고르기 설정의 `auto_pay` 스위치도 남음. `POST /picks/{id}/checkout`은 화면에서 못 닿음(`setConfirming(true)` 없음).
   - 지울 때 주의: `wish.py`가 `checkout.usd_per_cny`를 쓰고, `checkout.pick_extras`가 고르기 화면에 `spend`·`orders`를 붙이고, `pdd/routes.py`가 `pay_retryable`을 쓴다. 환율·`spend_out`을 먼저 옮긴다.
2. **단계 글을 못 읽으면 '출고됨'으로 넘어감** → 고침(9c77cd6) (확인, `asap/status.py` `stage_of`). 에이셉은 입고대기 때부터 한국 운송장을 붙여 두고, 상태는 뒤로 안 간다.
3. **시간 초과된 Aside 작업이 계속 돎**(확인: `aside session stop` 호출 없음, `agent.py:114`, `pdd_jobs.py:137`). 다음 작업과 같은 프로필에서 겹친다. 세션 id도 결과에 없다.
4. **찜 확인(`pdd_wish_check`)이 AI 세션**. Wishlist에는 Checkout·Pay Now가 있고 '누르지 마'는 지시문뿐. `pdd_images`처럼 repl 스크립트로 읽으면 코드로 보장된다. `pdd_import`(My Orders의 결제 단추), `pdd_fill`(판매자 글이 로그인된 세션에)도 같은 종류.
5. **결제 직후 같은 물건을 또 살 수 있음**(확인) → [앱에서 결제했어요] 단추(23d86d2, 실제 화면 확인 남음). 어머니에게 [지금 가져오기]가 숨겨져 있어(`ImportPanel.tsx:123`) 다음 자동 가져오기(하루 3번)까지 '찜됨'으로 남는다.
6. **다시 사는 물건이 결제 전에 '샀어요'로**(가능성). `imports.merge_orders`가 새 주문과 다시 읽은 옛 주문을 모두 `wish.link_wished`에 넘긴다(`imports.py:557`).
7. **시각 9시간 어긋남**(확인). `created_at`·`updated_at`은 `func.now()`(SQLite UTC), `claimed_at`·`finished_at`·`applied_at`은 `datetime.now()`(KST). 섞어 비교하는 곳: `_tracking_late`(`pdd/routes.py:150`), `order_day`(`status.py`), `previous_ship_method`(`service.py:181`).
8. **서버가 다시 켜지면 잊는 것**(확인) → `schedule._done`만 고침(8af14c5), 나머지 남음. `agent/routes._last_seen`(잘못된 'PC 꺼짐' 알림), `asap/routes._told`(알림 반복), `schedule._done`(다시 켤 때마다 그날 자동 가져오기·상태 읽기가 한 번 더). 자동 배포로 다시 켜는 일이 잦아졌다.
9. **작업 오류 원인이 안 남음** → 고침(530c396) (확인, `agent.py:155`: 예외 종류 이름만).
10. 연결기: 가져가기 응답이 끊기면 60분 묶임, 작업 중 신호 없음, 늦은 결과는 `accepted:false`로 흔적 없이 버려짐(`agent.py:165`). 새 연결기가 떠도 옛 것이 작업 중이면 겹침(`superseded()`는 작업 사이에만).
11. `aside repl` 120초 고정인데 더 긴 일을 시킴(가능성, `asap_jobs.py:505,956,1067,571`). 상자가 여럿이면 상태 읽기 전체가 실패.
12. 상태 읽기가 조용히 실패(`asap_jobs.py:836`: 줄 맞추기가 깨지면 전부 `found:false`인데 작업은 done).
13. 푸시 보내기가 이벤트 루프를 막음(`main._watch_agent`가 sync DB·`webpush(timeout=10)` 직접 호출).
14. 어머니 브라우저에 관리자용 작업 글이 내려감(asap 쪽 `status.job_view`, `upload.job_state`, `upload.result_notice`의 푸시 본문).
15. `PDD_HOME` 값이 이상하면 조용히 기본값(`pdd_jobs.py:46`). `run_agent.cmd`는 도는 중 파일이 바뀌면 깨질 수 있고, `.venv`가 아닌 PATH의 python을 쓰고, 기록 파일이 무한히 커진다.

## 2. 화면 (어머니가 쓰기 편하게)
1. → 고침(d6d3f1a, 가져오기 알림과 주소 바뀔 때 거르기도). 홈 카드 '결제됐는지 확인할 물건'이 `/orders`로 가는데 기본 거르기가 '신청함'이라 안 보임(확인, `pdd/todo.py:97`).
2. (무게측정은 고침 df022b0) 단계 표시가 배송내역에만. 주문 상세는 배지뿐이고 상자 링크 없음(`orders/[id]:16`). 상자 화면은 신청 전 단계가 안 보임(`Steps.tsx:26`). 에이셉 '무게측정'은 어머니에게 안 보임.
3. 같은 것을 다르게 부름: '자동 도우미가 잠시 쉬고 있어요'/'PC가 꺼져 있어요', '배송비 결제 대기'/'배송비', '주문'/'물건'.
4. 상자 안 주문 카드 제목이 핀둬둬 주문번호(`bundles/[id]:132`).
5. 상자 목록 큰 단추가 늘 [새 상자 만들기](`bundles/page.tsx:63`).
6. ✕ 하나 지우기는 바로 지워짐(여러 개는 확인을 물음).
7. 할 일이 없을 때 홈이 빔.
8. 배송비 낸 뒤 안내 없음. 홈 카드가 그 상자로 바로 안 감.
9. 구매 목록 검색 없음.
10. 단추 36px(`.chip`, `.cand-link`), 글자 키우면 탭 넘침, 주황 위 흰 글자 대비 4.46:1, 어두운 화면 위험 단추 2.7:1.
11. 알림: 브라우저에 구독이 있으면 '켜짐'으로만 보이고 서버에 다시 안 보냄(`PushSetup.tsx:42`).
12. 사진 크게 보기: 화살표 키 두 번, 포커스 이동 없음, 뒤로 가기 한 번 먹통(`ImageViewer.tsx:58-83`). 설치 안내 시트는 뒤로 가기·바깥 눌러 닫기 없음.

## 3. 구조 정리
1. 안 쓰는 코드: 옛 결제(`checkout.py`, `pdd_jobs.py:316-834`, `CheckoutConfirm`·`checkout.ts`·`RetryPay`·`PickOrders`), 장바구니 불러오기(`pick.py:292-375`, `/picks/cart`), AI 확인(`confirm-ai`, `needs_review`), 안 쓰는 API(`POST /orders`, `/pdd/todo`, `/asap/todo`, `GET /jobs`는 메인이 확인용으로 씀, `/push/unsubscribe`), `asapMatchApi`, `HomeState.shipping`.
2. 상태 정의 한 곳으로: '신청함 이후' 3벌, 고칠 수 있는 상자 상태 2벌, 에이셉 단계 글이 연결기(`STAGE_WORDS`)와 서버(`STATE_RULES`)에 따로, '모두 도착' 판단 3벌. 연결기는 본 글자만 보내고 서버가 판단.
3. 겹치는 작은 함수: `_money` 5벌, 환율 3벌, 물건 이름 3벌, 운송장 정리 3벌, JSON 칸 읽기 4벌, 연결기 `Outcome` 3벌·`.env` 읽기 2벌·검색 폼 확인 3벌.
4. 개수 기준 통일: '아직 안 보낸 물건'(`asap/todo.py:57` vs `/asap/available` vs `/orders/counts`), 운송장 기다림.
5. import 때 저절로 등록되는 것(`on_result`, `register_todo`, `schedule.register`)과 순환 import(service↔status, status↔match).
6. `asap/routes.py`: `GET /bundles/{id}`가 commit·알림·엑셀 두 번 만들기를 함. 올리기 상태 로직 120줄은 `upload.py`로.
7. 프런트: 불러오기+새로 고침 5벌(화면이 가려져도 계속 돎), 관리자 여부 7가지, `api.ts` 760줄(작업 타입 4벌), CSS 겹침·고정 숫자(`top:65px`), 실패한 새로 고침의 오류가 다음 성공 뒤에도 남음.
8. 연결기 JS가 파이썬 글자 안에 있음. `images_script`가 `_COMMON_JS`를 `split("function numbers(")`로 자름(이름을 바꾸면 결제 코드가 딸려 옴).
9. API 모양: 돈이 `"12.30"`·`None`·`"12,300"`·정수, 상태 충돌이 asap 400·pdd 409.

## 4. 잘 되어 있는 것
로그인 쿠키·시도 제한, 주인 확인, 통관번호 가리기, 토큰 비교와 로그, 작업 중복 방지, 에이셉 올리기의 [신청하기] 코드 잠금과 예치금 확인, 상태·찾기 읽기는 클릭 없음, 관리자 전용 정보 숨김, 지우기 전 확인, 아이콘 단추 설명, 아래 여백(safe-area).

## 순서
1. 안전: 1-1, 1-2, 1-5, 1-9
2. 화면: 2-1, 2-2(무게측정 포함), 2-3
3. 연결기: 1-3, 1-4, 1-10
4. 구조: 1-7, 1-8, 3-2, 3-3
