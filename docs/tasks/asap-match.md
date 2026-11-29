# 이미 에이셉에 신청한 주문 찾기 (2026-11-27 사용자, 집에서 이어서 함)

## 왜
- 핀둬둬에서 가져오기(최근 30일)를 하면 **이미 에이셉에 신청해서 받은 주문**도 구매 목록에 들어온다.
  - 회사 PC 시험 DB 기준 11건: 골프백·핸드백·모자, 모두 已签收. 2026-11-07 신청서 등과 같은 물건으로 보인다.
- 이 주문들이 '묶음 안 됨', '세관용 정보 확인'에 남아 있으면 안 된다. 사용자: "이미 배송까지 받은 물건들이라 저 탭에 있으면 안 되겠네."
- 정식 서버에서 처음 가져오기를 해도 같은 일이 생기므로, 한 번 치우는 게 아니라 **알아서 걸러지게** 만든다.

## 어떻게
1. **asap: 작업 `asap_match`**
   - 운송장이 있는데 묶음이 없고 `orders.asap_checked_at`이 비어 있는 주문의 운송장 번호로, 에이셉 신청 내역을 **읽기만** 해서 찾는다.
     - 검색 주소: `find=it_local_invoice&value=<번호>&sdate=<1년 전>&edate=<오늘>`(asap_jobs의 history 검색과 같다)
     - 결과가 있으면 `tbody#nt_order_list_member`에 줄이 있다. 신청서 번호(GR…)와 단계 글(출고완료 등)을 읽는다.
     - 출고일, 한국 택배사·운송장도 읽을 수 있으면 같이 읽는다.
   - 서버 처리
     - 찾은 주문은 같은 GR끼리 묶음을 **만든다**.
       - `found_in_asap=true`, `bundle_no=GR…`, `asap_request_no=GR…`, purpose=personal
       - status는 에이셉 단계에 맞춘다(applied/arrived/payment_wait/shipped)
       - 출고완료이고 출고일이 7일 넘게 지났으면 `received`로 바로 넘긴다
     - 주문의 `bundle_id`를 넣는다.
     - 못 찾은 주문은 `asap_checked_at`만 넣는다. 다시 찾지 않는다. 사람이 [다시 찾기]를 누를 수는 있다.
   - 금지: 신청서 수정·삭제, 배송비 결제, 반송·교환. 로그인·보안 확인이면 멈추고 need_admin.
2. **언제 도나**
   - pdd 가져오기(수동·자동)가 끝나 새 주문이 생기면 `jobs.enqueue(…, "asap_match", {})`로 줄 세운다(dedupe).
   - asap의 하루 3번 `asap_status` 일정에서도, 확인 안 한 주문이 있으면 같이 돈다.
3. **화면**
   - 배송내역: `found_in_asap` 묶음에 '에이셉에서 찾음' 작은 배지를 단다. '받은 것'에 들어간 지난 신청서도 볼 수 있다.
   - 구매 목록(pdd)
     - '묶음 안 됨'·'세관용 정보 확인' 건수와 거르기에서 **묶음 상태가 applied 이후인 주문은 뺀다**. 이미 신고가 끝났기 때문이다.
     - 카드에는 '신청함(GR…)' 또는 '받음' 배지를 보인다.
   - 홈 할 일: 이미 신청한 주문으로 '묶어서 보낼까요?'가 뜨지 않게 한다.
4. **회사 PC 시험 DB의 11건**: 기능을 합친 뒤 한 번 돌려서 배송내역 '받은 것'으로 들어가는지 확인한다.

## 표 (메인이 만들어 둠, 리비전 0009)
- `orders.asap_checked_at`
- `bundles.found_in_asap`

## 담당
- asap: 1, 2의 asap_status 일정, 3의 배송내역 배지, 4
- pdd: 2의 가져오기 뒤 줄 세우기, 3의 구매 목록 거르기·배지·홈 할 일
- 테스트는 가짜 aside로 한다: 찾음/못 찾음/여러 GR/출고 오래됨→받음/로그인 멈춤

## 만든 것 (asap, 2026-11-29)
- 연결기 `asap_match`(`scripts/asap_jobs.py` run_match): payload `{}`. `GET /api/agent/asap/match/orders?job=…`로 찾을 주문(주문 번호·운송장)을 받고, 운송장마다 신청 내역을 읽기만 한다. 같은 운송장은 한 번만 찾는다.
  - 결과 `{"stage": "matched", "found": [{order_ids, request_no, state_text, ship_date, kr_carrier, kr_tracking_nos}], "none", "unknown", "ambiguous"}`
  - 줄은 있는데 번호가 안 보이면 unknown(다음에 다시), 신청서가 없거나 여러 개면 ambiguous(확인 표시만, 사람이 봄). 로그인·보안 확인이면 need_admin으로 멈춤.
- 서버(`backend/app/asap/match.py`)
  - 대상: 운송장 있음, 묶음 없음, `asap_checked_at` 비어 있음(pdd `common.needs_asap_match`와 같은 기준). 한 작업에 30건, 남으면 끝난 뒤 다음 작업을 줄 세움. 고른 주문은 작업 payload `order_ids`에 적고 그것만 반영한다.
  - 찾음: 같은 GR끼리 묶음(이미 그 GR 묶음이 있으면 거기에). 판매용 주문은 묶지 않고 확인 표시만 남긴다(섞지 않음).
  - 상태: 단계 글 → `status.status_for`, 글이 없고 한국 운송장이 있으면 shipped, 둘 다 없으면 applied. shipped이면서 배송완료이거나 출고일이 7일 넘게 지났으면 received. 출고일을 못 읽으면 shipped로 두고 shipped_at은 비워 둔다. '받았나요?'는 `status.receive_check_since`(출고일 → 찾은 묶음은 찾은 시각 → 신청 시각)부터 7일 뒤.
  - 끝난 뒤 pdd `imports.ready_to_bundle`이 True면 '묶어서 보낼까요?' 알림.
- API: `GET /api/asap/match`(아직 확인 안 한 주문 수, 마지막 작업), `POST /api/asap/match/retry` `{order_ids?}`([다시 찾기]).
- 일정: `asap_status` 하루 3번 때 확인 안 한 주문이 있으면 `asap_match`도 줄 세움(중복 방지).
- 홈 할 일 '묶음에 안 든 결제 주문 N건'에서 아직 찾아보지 않은 주문은 뺀다.
- 배송내역: `found_in_asap` 묶음에 '에이셉에서 찾음' 배지, '받은 것'에 신청서 번호·출고일.
- pdd용: `app.asap.status.APPLIED_OR_LATER`, `status.is_applied(bundle_status)`.

## 실제 목록 모양 (2026-11-29 메인이 집 PC에서 읽기만 해서 확인)
- th: 신청서 / 내용 / 신청일/출고일 / 수취인. `tbody#nt_order_list_member` 안에서 한 신청서가 tr 여러 개를 쓴다.
- 첫 tr은 td 하나: `[배송대행 ] GR… 출고완료 신청서조회 CJ대한통운 <운송장> <운송장> 통관번호 …`. 한국 택배사·운송장은 여기서 읽는다(빈칸으로 이어진 번호 모두, 통관번호는 잡지 않음).
- 다음 tr들은 td 4개. [2] 신청일/출고일 칸 innerHTML은 `<!-- 신청일 --> 2026-11-07 09:40:52 <div style="border-top:1px dotted …"></div> 2026-11-09`. 점선 div 뒤 날짜가 출고일(출고 전이면 비어 있음).
- 연결기 공용 JS `readGroups`·`shipDateOf`·`krOf`(scripts/asap_jobs.py)로 asap_match와 asap_status 둘 다 이 모양을 읽는다. asap_status도 출고일을 읽어 `shipped_at`에 실제 날짜를 넣는다.
- 항구(2026-11-29 메인 실제 확인): 신청서 둘째 줄부터의 수취인 칸(td[3])에 '받는분 (인천-해운 (仁川海运))'처럼 나온다. `portOf`로 인천-해운→29, 평택-해운→31, 모르면 비움. asap_match는 찾은 상자에, asap_status는 따라가는 상자에 `ship_method`로 적는다.
- 새 상자의 자동 항구는 `service.previous_ship_method`: 실제로 신청된 가장 최근 상자(applied 이후, 찾은 상자 포함, 신청일→출고일→만든 시각)의 반대. 미리 채워 보기·엑셀 받기는 기준을 바꾸지 않는다. `settings.last_ship_method`는 신청이 끝났을 때(submitted)만 바뀌고, 신청된 상자가 없을 때만 쓴다.
