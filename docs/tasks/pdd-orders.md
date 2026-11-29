# 구매 목록(주문서) — 개인용 1단계 2번, pdd 담당

이미 핀둬둬에서 결제한 주문을 사람이 휴대폰으로 적는다. 나중에 Aside가 주문 정보와 운송장을 읽어 채운다(3번).
적은 주문은 에이셉 묶음(asap 담당)에 넣어 배송대행 엑셀을 만든다.

## 표 (메인이 만들어 둠, `backend/app/models.py`)
- `orders`(주문서 = 핀둬둬 주문 1건)
  - 용도: `purpose` personal/business, 기본 personal
  - 상태: `status`. 1단계는 이미 결제한 주문이라 기본 `paid`
  - 핀둬둬 정보: `pdd_order_no`, `carrier`, `tracking_no`, `local_shipping_cny`, `service_fee_cny`, `paid_total_cny`
  - 묶음: `bundle_id`(asap가 바꾼다)
  - 그 밖: `note`
- `order_items`(물건 한 줄 = 에이셉 엑셀 한 줄)
  - 이름: `title`(핀둬둬 원문), `name_en`, `hs_no`, `hs_name`
  - 값: `unit_price_cny`, `qty`
  - 링크: `url`, `image_url`
  - 옵션: `color`, `size`, `option3`, `option4`
  - 입고메모: `memo`
- 칸이 더 필요하면 메인에 요청한다.

## API (`backend/app/pdd/routes.py`, 로그인 필요, 자기 주문만)
- `GET /api/orders?purpose=&status=&unbundled=true&tracking=missing`: 최근 것부터. 물건 목록, 합계(위안), 묶음 번호, `tracking_missing`을 함께 준다.
- `POST /api/orders`: 주문서와 물건을 한 번에 만든다.
- `GET /api/orders/{id}`, `PUT /api/orders/{id}`(물건 목록 통째로 바꿈), `DELETE /api/orders/{id}`
- 검사
  - 단가는 0보다 크고, 수량은 1 이상이다.
  - 용도는 personal 또는 business다.
  - 트래킹 번호(`tracking_no`)는 공백을 모두 지운 뒤, 값이 있으면 `^[A-Za-z0-9-]{8,40}$`여야 한다. 아니면 400 "트래킹 번호는 영문과 숫자로 적어요(예: SF1234567890)". 비어도 저장된다(발송 전 주문).
    - 에이셉은 이 번호로 입고를 찾는다(없으면 '미트레킹 입고대기'). 에이셉 화면의 괄호 창고 메모(`(已验…)`)는 창고가 붙이는 것이라 적지 않는다.
  - 영문상품명과 품목번호는 비어도 저장된다. 엑셀을 만들 때 asap가 막는다. 목록에는 "엑셀에 필요한 칸이 비었어요"를 표시한다.
- 묶음에 들어간 주문(`bundle_id` 있음)의 용도는 바꾸지 못하게 한다(묶음 용도 섞임 방지). 지우기는 묶음에서 뺀 뒤에만 된다.
- `bundle_id`는 이 API로 바꾸지 않는다.
- 다른 계정의 주문은 404다.

## 화면 (휴대폰 먼저)
- `/orders`: 구매 목록
  - 카드마다 상품명(원문 또는 영문), 용도 배지, 합계 ¥, 운송장 있음/없음, 묶음 번호, 빈 칸 알림을 보인다.
  - [주문 적기]와 `/orders/new`는 없앴다(2026-11-29 사용자: 핀둬둬만 쓰므로 가져오기로만 모은다). `POST /api/orders`는 테스트에서 주문을 만드는 데 쓰여 남긴다.
  - 건수가 많아 30건씩 보이고 [더 보기]로 이어 붙인다(`?limit=&offset=`, 거른 뒤 나눔). 건수는 `/api/orders/counts`가 센다.
- `/orders/[id]`: 주문 고치기(영문 이름·품목 고치기에 씀)
  - 주문 칸: 용도, 핀둬둬 주문번호, 택배사, 운송장 번호, 중국 내 배송비, 메모
  - 물건 칸(여러 개): 상품명 원문, 영문상품명, 품목번호, 단가, 수량, 색상, 사이즈, 상품 링크, 사진 링크, 입고메모
  - 영문상품명 안내: "통관에 쓰여요. 영어로 짧게(예: Cotton T-shirt)"
  - 품목번호 안내: 에이셉 품목번호 조회 주소를 새 창으로 연다(`https://asap-china.com/service/hs_code_pop.php?value=<검색어>`). 사람이 직접 찾는다.
  - 단가 안내: "핀둬둬에서 실제로 낸 단가를 적어요"
  - 판매용을 고르면 "판매용 에이셉 신청은 사업자 통관 준비 뒤에 열려요"를 알린다(저장은 된다).

## 테스트
`backend/tests/test_pdd_orders.py`: 만들기, 고치기, 지우기, 검사, 다른 계정 막기, 묶음에 든 주문의 용도 바꾸기와 지우기 막기.
