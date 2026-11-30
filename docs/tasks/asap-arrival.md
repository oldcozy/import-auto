# 물건(운송장)별 창고 도착과 입고 사진 (asap, 2026-11-30)

사용자 보고(2026-11-30): 신청서 GR261129932939(주문 9개)에서 에이셉은 2개 입고완료인데 루다는 '1개 도착'이었다.
어떤 물건이 왔는지 알 수 없었고, 사진에 중국 국기가 섞였다.

## 실제 화면에서 확인한 것 (2026-11-30, 이 PC Aside에서 GR261129932939를 읽기만 함)
- 신청 내역 목록(`service_list.php?find=or_gr_code&value=GR…`)의 `tbody#nt_order_list_member`
  - 첫 tr: 신청서 머리(`[배송대행] GR… 입고대기 …`). 물건 2개가 입고돼도 머리 단계는 '입고대기'였다.
  - 둘째 tr: td 4개. [0] 창고 칸(`/img/cn_co.gif` **중국 국기**, SH 번호), [1] `table.item_info`, [2] 신청일, [3] 수취인·항구.
  - `table.item_info > tbody > tr` 하나가 물건(운송장) 하나다.
    - `td.nodata_img`: `.thumb-box` 첫 img는 **핀둬둬 상품 사진**(`img.pddpic.com`), `.sub-thumbnails img`가 **입고 사진**(목록에는 2장까지).
      입고된 물건에는 `입고사진` 단추(`popup_open('/guide/img_slide_01.php?it_code=IT…')`)가 있다.
    - `td.tracking-cell`: `.code-text`(IT 번호), `.info-header`에 입고되면 `입고완료` 글이 붙는다.
      입고 전에는 `input.tracking-input` 값이 트래킹 번호, 입고 뒤에는 `.action-area` 글(`773…935（已验11.29小件5）`)의 앞 번호다.
- 입고사진 창(`/guide/img_slide_01.php?it_code=IT…`, GET)에는 사진이 모두 있다(`<img alt="입고사진">`, 목록 2장보다 많을 수 있음: 3장).
- 입고 사진 주소 모양: `https://asap-china.com/data/member/<2글자>/<회원 아이디>_<IT번호>_<숫자>.jpg|png`.
- 옛 코드가 '1개'로 센 까닭: 물건 9개가 모두 둘째 tr 하나에 들어 있어서, tr마다 '입고완료'를 세면 1이 된다.
- 국기가 섞인 까닭: 목록의 모든 img를 모아서(`cn_co.gif`, 핀둬둬 사진까지).
- 머리에 CJ대한통운 번호가 입고대기 때부터 있다(미리 배정). 지금 krOf는 줄바꿈 때문에 이 번호를 안 잡는다.
  그래서 단계 글이 있으면 단계 글만 따르고, 한국 운송장은 단계 글을 못 읽었을 때만 '출고'의 근거로 쓴다
  (`status.stage_of`, asap_status와 asap_match 둘 다). 배송내역의 한국 트래킹 넘버·택배 조회는 출고(shipped) 뒤에만 보인다.

## 읽는 법 (`scripts/asap_jobs.py` run_status, 읽기만)
- 물건 줄마다 `{it_code, tracking, arrived, state_text, photos}`를 보낸다. 묶음 `arrived_count`는 입고된 운송장 수,
  물건 줄을 못 읽으면 null(서버는 전 값을 둔다).
- 입고된 물건(또는 사진이 보이는 물건)은 입고사진 창 주소를 `fetch`(GET)로 받아 사진을 더 읽는다. 창을 열거나 누르지 않는다.
- 어떤 단추도 누르지 않는다(배송비 결제, 신청서 수정·삭제, 반송·교환, 트레킹번호 [저장]).
- 로그인·보안 확인이 나오면 멈추고 need_admin(전과 같음).

## 사진 거르기
1. **주소 모양**: `^https://(…\.)?asap-china\.com/data/…\.(jpg|jpeg|png|webp)$`만 입고 사진으로 본다
   (연결기 `ARRIVAL_PHOTO_PATTERN`, 서버 `app/asap/status.py ARRIVAL_PHOTO`가 같다). 국기·아이콘·로고(`/img/…`, gif),
   핀둬둬 상품 사진(`img.pddpic.com`)은 여기서 빠진다.
2. **들어 있는 칸**: 물건 사진은 그 물건 줄의 `.sub-thumbnails img`와 입고사진 창의 img만 쓴다(`.thumb-box` 첫 img=상품 사진은 안 씀).
3. **물건 번호**: 물건 사진은 주소에 그 물건의 IT 번호가 든 것만 붙인다(서버도 다시 확인).
- 크기로는 거르지 않았다. 주소 모양과 칸으로 충분했다(국기는 25px gif, `/img/` 아래).
- 화면에서도 저장된 사진을 같은 모양으로 다시 걸러, 예전에 잘못 모인 국기·핀둬둬 사진은 바로 안 보인다.

## 서버 (`app/asap/status.py`)
- `orders.asap_arrived_at`: 그 운송장이 처음 입고로 읽힌 시각. 되돌리지 않는다.
- `orders.asap_photos_json`: 그 주문의 입고 사진(최대 20장). 사진이 읽혔을 때만 바꾼다.
- 주문 맞추기: 물건 줄의 트래킹 번호 = 묶음 주문의 `tracking_no`(정리한 값).
- `bundles.arrived_count` = 입고된 주문 수 + 주문에 못 맞춘 입고 운송장 수.
- `bundles.photos_json`: 물건별로 읽은 뒤에는 **어느 주문에도 안 붙은 입고 사진만** 둔다(옛 사진은 이때 정리된다).
  화면의 묶음 사진은 주문 사진과 겹치는 것을 또 뺀다.
- 묶음 단계: 입고된 주문이 하나라도 있으면 '창고 도착'(arrived)까지는 올린다(머리 단계가 입고대기여도).
- `shipment_out.items`와 `bundle_detail.arrival`(신청한 뒤에만)이 같은 `arrival_items`를 쓴다:
  `{order_id, name, image_url, option, arrived, arrived_at, photos}`. 한 주문에 물건이 여럿이면 사진은 첫 물건에만.

## 화면 (`components/asap/ArrivalItems.tsx`, 배송내역 카드와 상자 보기)
- 카드 요약: 'N개 중 M개 창고 도착'(N=주문 수, 하나라도 도착했을 때만).
- '물건 보기'는 처음부터 펼친다. 물건마다 사진·한국어 이름·옵션·'도착'(초록)/'아직'(회색, 창고 도착 전 단계에서만).
  도착한 물건은 그 칸 안에 창고 사진 줄(ImageViewer, 누르면 크게).
- 어느 물건에도 안 붙은 창고 사진이 있을 때만 아래에 '중국 창고에서 찍은 다른 사진' 줄.

## 남은 것
- 입고사진 주소가 휴대폰에서 바로 열리는지(에이셉이 외부 참조를 막는지)는 실제 화면에서 확인 필요. ImageViewer는 no-referrer로 부른다.
- 한 주문에 물건이 여럿인 신청서(IT 줄 여러 개가 같은 트래킹)는 아직 실제로 못 봤다.
