# 묶음과 배송대행 엑셀 받기 — 개인용 1단계 2번, asap 담당

구매 목록(pdd 담당)의 주문을 묶음(합배송 = 에이셉 신청서 1개)에 넣고, 첫 조각(`backend/app/asap/excel.py`, `rules.py`)으로 엑셀을 받는다.
사람이 받은 엑셀을 에이셉 마이페이지 > 엑셀대량등록 > 배송대행신청에 직접 올린다. 이때 예치금 자동결제[배송비]는 끈다.

## 표 (메인이 만들어 둠, `backend/app/models.py`)
- `bundles`
  - 번호·용도: `bundle_no`(엑셀 B열), `purpose`
  - 운송: `ship_method`(비우면 번갈아)
  - 상태: `status`. draft → excel_made → applied → arrived → shipping_paid
  - 그 밖: `note`
- `asap_settings`(계정별)
  - 수취인: 이름, 영문 이름, 우편번호, 주소, 상세주소, 영문 주소, 전화
  - 번호: `personal_customs_no`, `business_no`(판매용, 나중)
  - 운송: `last_ship_method`(바로 전 묶음 항구)
- 주문서(`orders`, `order_items`)는 읽기만 한다. 묶음에 넣고 뺄 때 `orders.bundle_id`만 바꾼다.
- 칸이 더 필요하면 메인에 요청한다.

## API (`backend/app/asap/routes.py`, 로그인 필요, 자기 것만)
- `GET /api/asap/settings`
  - 통관번호는 `P*********123`처럼 가린 값과 "적혀 있음" 여부만 준다.
- `PUT /api/asap/settings`
  - 통관번호 칸이 비어 오면 그대로 둔다.
  - 형식(P와 숫자 12자리)이 틀리면 400이다. 오류 문구에 번호를 넣지 않는다.
- `GET /api/bundles`, `POST /api/bundles {purpose}`
  - 묶음번호는 자동(예: `261127-1`)이다.
  - 판매용 묶음은 만들 수는 있지만 엑셀은 아직 막는다.
- `GET /api/bundles/{id}`: 아래를 함께 준다.
  - 들어간 주문과 물건
  - 합계 ¥와 약 달러(환율은 `get_settings().usd_per_cny`)
  - 이번 운송방법(정해진 값, 없으면 `last_ship_method`와 다른 항구)
  - 검사 결과(`rules.check_bundles`의 errors·warnings와 수취인·통관번호 빠짐)
- `PUT /api/bundles/{id}`
  - 바꿀 수 있는 것: `ship_method`(29/31, 비우기 가능), `note`, `status`
  - `status`는 사람이 "에이셉에 올렸어요"를 누를 때 applied로 바꾼다.
- `POST /api/bundles/{id}/orders {order_ids}`, `DELETE /api/bundles/{id}/orders/{order_id}`
  - 용도가 다른 주문, 다른 묶음에 든 주문, 다른 계정 주문은 막는다.
  - excel_made 뒤에도 넣고 뺄 수 있다. 바뀌면 status를 draft로 되돌려 엑셀을 다시 받게 한다.
- `POST /api/bundles/{id}/excel`: `.xls`를 내려준다.
  - 파일 이름은 `asap_<묶음번호>.xls`다.
  - 오류가 있으면 400과 문구 목록을 주고, 알림은 응답 머리글로 보내지 않고 상세 화면에서 보인다.
  - 성공하면 status를 excel_made로 바꾸고 `last_ship_method`를 이번 운송방법으로 바꾼다.
  - 주문서의 `tracking_no`, `pdd_order_no`, `local_shipping_cny`는 그 주문의 모든 물건 줄에 적는다. `local_shipping_cny`는 첫 물건 줄에만 적어 두 번 세지 않는다.
- `DELETE /api/bundles/{id}`: draft일 때만 된다. 주문은 묶음에서 빠진다.

## 화면 (휴대폰 먼저)
- `/bundles`: 묶음 목록(번호, 용도, 주문 수, 합계, 상태). [새 묶음] 버튼, 신청 정보 설정으로 가는 링크를 둔다.
- `/bundles/[id]`: 묶음 하나
  - 들어간 주문을 보이고, 묶음에 안 든 같은 용도 주문을 골라 넣는다.
  - 항구를 고른다(해운인천/평택해운, 기본은 전 묶음과 다른 항구).
  - 알림(150달러 넘음, 같은 물건 5개 이상)과 막힘(빈 칸, 트래킹 번호 없음·틀림 등)을 보인다. 트래킹 번호는 2026-11-27부터 필수다.
  - [엑셀 받기] 버튼과 올리는 방법을 안내한다. "예치금 자동결제[배송비]는 꺼 주세요"를 꼭 보인다.
  - 엑셀을 받은 뒤 [에이셉에 올렸어요] 버튼을 둔다.
- `/asap/settings`: 수취인 정보와 개인통관고유부호. 번호는 가려서 보이고, [바꾸기]를 눌러야 입력칸이 열린다.

## 테스트
`backend/tests/test_asap_bundles.py`
- 설정: 가리기, 형식 검사, 빈 값이면 그대로 둠
- 묶음 만들기와 번호, 주문 넣고 빼기(용도 섞임·다른 계정·다른 묶음 막기)
- 엑셀 받기 성공(엑셀 내용 확인)과 실패(수취인 없음, 판매용)
- 항구 번갈아(엑셀 두 번)
