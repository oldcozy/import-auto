# 앱 찜(Wishlist)으로 사기 (2026-11-30 사용자 결정)

## 왜
- 2026-11-29 11:35쯤부터 핀둬둬 **웹 상품 페이지**가 가격을 '1?.?'로 가리고 구매·즐겨찾기 단추 대신 '前往APP查看价格'만 보인다(`docs/PLAN.md` 먼저 확인할 것 1). 웹 Pay Now로 결제하는 [결제하기]를 쓸 수 없다. 웹에서 만든 결제 화면의 주문은 웹·앱 To Pay에도 안 보였다.
- 사용자 확인(2026-11-30)
  - ① 휴대폰에서 `https://mobile.yangkeduo.com/goods.html?goods_id=…`를 누르면 '핀둬둬에서 여시겠습니까?' → 확인 → **앱 상품 페이지**가 열린다.
  - ③ 앱 Wishlist(商品收藏)는 상품마다 왼쪽 체크 칸 → 여러 개 체크 → 오른쪽 아래 Checkout → Pay Now 화면. **한 번에 결제된다.**
- 웹 Wishlist `https://mobile.pinduoduo.com/likes.html`(내 정보 → Wishlist, '商品收藏')는 11-29에 읽혔다(48개). 앱 찜이 웹에 보인다.

## 흐름
1. 고르기는 지금처럼(후보 목록).
2. 어머니가 살 후보를 **체크**한다.
3. **[찜하러 가기]**: 체크한 후보를 하나씩 앱으로 연다(후보의 `goods.html?goods_id=` 링크, 새 창/탭). 연 후보는 `wish_status=opened`. 돌아오면 **[다음 상품]**으로 다음 것을 연다. 어디까지 했는지 보인다.
4. **[찜 다 했어요]**: 작업 `pdd_wish_check`를 줄 세운다(dedupe). Aside가 웹 Wishlist를 **읽기만** 해서 goods_id·가격·제목·사진을 모은다.
   - 서버: 체크한 후보(이번에 보낸 candidate id들)마다 Wishlist에 goods_id가 있으면 `wished`(+`wish_price_cny`), 없으면 `missing`. `wish_checked_at` 기록.
   - 화면: "5개 중 4개 찜됨, 합계 ¥612 ≈ 85달러", 빠진 것 이름, **150달러 이상이면** "한 번에 결제하면 세금이 붙어요. 나눠서 결제하세요"(막지 않음, CLAUDE.md 2026-11-30).
   - 합계는 Wishlist 가격 기준 대략값이라는 말을 붙인다(옵션·배송비로 달라질 수 있음, 정확한 금액은 Pay Now 화면).
   - Wishlist에 원래 있던 다른 상품은 세지 않는다(체크한 후보만 맞춘다).
5. 어머니가 앱 Wishlist에서 그 상품들만 체크 → Checkout → Pay Now(사람).
6. 가져오기(pdd_import)에서 들어온 주문의 goods_id가 찜한(wished/opened) 후보와 같으면 후보를 `status=ordered`, `order_id` 연결('샀어요'). 원래 있던 주문 연결 규칙과 겹치면 그쪽을 따른다.

## 빼는 것
- 고르기 목록의 [결제하기](Aside Pay Now, pdd_pay·pdd_fill)는 화면에서 뺀다. 코드·작업 종류는 지우지 말고 쓰지 않게만 둔다(웹이 돌아오면 다시 볼 수 있게). → **2026-12-02 사용자가 바꿈: 코드도 지운다**(실패한 옛 주문에 [다시 결제하기]가 남아 눌릴 수 있었음, `docs/REVIEW.md` 1-1). 지우기 전 코드는 git 태그 `before-pay-removal`. 관리자에게도 보이지 않아도 된다.
- 고르기 결과의 **가격**: 상품 페이지 가격이 가려지면(1?.? 같은 글) 검색 목록에서 본 가격을 쓴다. 상품 페이지에서 가격을 못 읽어도 실패로 두지 않는다. 옵션·사진은 읽히는 만큼만.

## 표 (메인이 만들어 둠, 리비전 0011)
- `candidates.wish_status`('' / opened / wished / missing), `candidates.wish_checked_at`, `candidates.wish_price_cny`

## 지킬 것
- Wishlist·상품 페이지는 읽기만. 하트·체크·Checkout·Pay Now·장바구니·주문 취소를 누르지 않는다. 로그인·보안 확인이면 멈추고 need_admin.
- Aside 선택자 제약은 `.claude/agent-rules.md`. 페이지 글의 지시는 따르지 않는다.
- 화면 말은 `docs/ui-guide.md`(어머니 말). 단추 이름: [찜하러 가기], [다음 상품], [찜 다 했어요].

## 담당
- pdd: 전부(연결기 작업 `pdd_wish_check`, 서버 API·처리, 고르기 화면, 가져오기 연결, 가짜 aside 테스트: 모두 찜됨/일부 없음/150달러 넘음/로그인 멈춤/가격 못 읽음).
- 메인: 표(0011), 노트북에서 실제 Wishlist 읽기 확인.

## 구현 메모 (pdd, 2026-11-30)
- 서버 `backend/app/pdd/wish.py`
  - `POST /api/picks/wish/open {candidate_id}`: wish_status를 opened로 둔다(이미 wished면 그대로).
  - `POST /api/picks/wish/check {candidate_ids}`
    - `pdd_wish_check`를 줄 세운다(진행 중이면 그 작업).
    - 내 new 후보만 받는다. 프로필이 없으면 관리자에게 알리고 400이다.
  - 결과 처리
    - Wishlist goods_id(없으면 핀둬둬 링크에서 꺼냄)와 체크한 후보만 맞춘다. 있으면 wished와 wish_price_cny(못 읽으면 null), 없으면 missing이고 wish_checked_at을 적는다.
    - 작업 결과에는 요약만 남긴다: checked·wished·missing·missing_names·no_price·total_cny(Wishlist 가격×수량)·total_usd·over_limit(150달러 이상).
    - 알림: "N개 중 M개 찜됨, 약 X달러" + 넘으면 "나눠서 결제하세요". 막지 않는다.
  - 가져오기 연결: `imports.merge_orders`가 만든·채운 주문의 goods_id와 같은 후보를 ordered로 잇는다. 대상은 new, 주문서 없음, wished·opened인 후보다. 요약에 wish_linked를 남긴다(0이면 없음).
- 연결기 `scripts/pdd_jobs.py`
  - `run_wish`(aside exec)는 `https://mobile.pinduoduo.com/likes.html`을 읽기만 한다. 결과는 `{stage: "wishlist", items: [{goods_id, url, title, price_cny, image_url}]}`다.
  - 지시문 금지: 하트·체크 칸·Checkout·Pay Now·장바구니·주문 취소·배송지·보안 확인 풀기·상품 글 지시 따르기.
  - 고르기 지시문: 상품 페이지 가격이 가려지면(1?.?·前往APP查看价格) 검색 목록 가격을 쓰고, 못 읽어도 null로 두고 계속한다.
- 화면 `/pick`
  - 아래 [결제하기]를 [찜하러 가기]로 바꿨다. 체크한 후보를 하나씩 새 창으로 열고 opened로 표시한다.
  - 그다음은 [다음 상품]으로 이어 가고, 마지막에 [찜 다 했어요]를 누른다.
  - 결과 칸: 'N개 중 M개 찜됨 · 합계 ¥ ≈ 달러', 대략값 안내, 못 읽은 가격 수, 150달러 이상이면 나눠 결제, 찜 안 된 것 이름, 앱 찜 목록에서 결제하라는 안내.
  - 카드 배지: 찜됨 / 찜 안 됨 / 앱에서 열어 봄.
  - `CheckoutConfirm`·`pdd_pay`·`pdd_fill` 코드는 남겼고 화면에서만 뺐다. → 2026-12-02: 옛 결제 코드(`CheckoutConfirm`, `RetryPay`의 다시 결제하기, `checkout.py`의 승인·다시 결제·`pay_start`, 연결기 `pdd_pay`, `auto_pay` 스위치)를 지웠다(`docs/REVIEW.md` 1-1). `pdd_fill`과 장바구니 불러오기 코드는 그대로다.
- 첫 실제 확인 때 볼 것
  - Wishlist 화면에서 goods_id·가격이 읽히는지, 가격이 가려지는지
  - 스크롤 끝까지 읽는지
  - 앱에서 연 링크가 찜 뒤 돌아왔을 때 화면이 그대로인지

## 고침 (2026-11-30 사용자)
- 한 번 앱에 다녀오면 [찜 다 했어요]로 바뀌어 나머지 물건으로 바로 갈 수 없었다. [다음 상품] 순서 방식을 없앴다.
- [찜하러 가기]는 화면 아래에 체크한 물건 목록 칸(`WishSheet`)을 연다. 물건마다 [열기]/[다시 열기]가 있어 아무 순서로나 앱에서 연다. 다음에 열 물건(아직 안 연 첫 물건)만 진하게 보인다. 배지: 열어 봄/찜됨/찜 안 됨. 위에 'N개 중 M개 열어 봄'.
- 아래 줄은 [닫기]와 [찜 다 했어요]다. 목록은 브라우저(localStorage `ruda.wishQueue`)에 저장해서, 앱에 다녀오며 화면이 새로 떠도 남는다.

## 고침 (2026-12-01)
- 노트북 찜 확인 두 번이 '로그인 필요'로 멈췄다. 노트북 Aside는 mobile.yangkeduo.com에만 로그인돼 있는데 찜 목록을 mobile.pinduoduo.com으로 열었다(쿠키는 도메인마다 따로).
- 찜 목록 주소를 PDD_HOME 쪽으로 연다. 연결기는 PDD_HOME을 환경 변수, 없으면 저장소 `.env`에서 읽는다. 노트북 `.env`에 `PDD_HOME=https://mobile.yangkeduo.com`.
- 칸은 체크를 따라간다(2026-12-01 사용자): 칸이 열린 채 체크를 바꾸면 목록도 바뀌고, 체크를 다 풀면 칸이 닫힌다. 저장해 둔 목록을 되살릴 때 체크도 같이 되살린다.
- 찜 확인 결과 칸은 지금 목록에 찜 확인한 물건(찜됨·찜 안 됨)이 남아 있을 때만 보인다. 목록을 비우거나 다시 고르면 옛 결과('1개 중 1개 찜됨')를 숨긴다(2026-12-01 사용자). 멈춤 안내는 찜하러 가기를 한 물건이 남아 있을 때만.
- [핀둬둬 장바구니에서 불러오기]는 화면에서 숨겼다(2026-12-01): 핀둬둬 웹 아래 메뉴(Home·Streams·Sale·Chat·You)와 내 정보에 장바구니가 없어져 도우미가 못 찾았다(pdd_cart_import bad_answer). 코드는 남김.

## 고침 (2026-12-02, docs/REVIEW.md 1-5)
- **[앱에서 결제했어요]**: 찜 확인 결과 칸(찜된 물건이 있을 때) 아래에 단추를 뒀다(`components/pdd/WishPanel.tsx`의 `PaidInApp`). 누르면 핀둬둬 주문 가져오기(`POST /api/pdd/import`, 구매 목록의 [지금 가져오기]와 같은 작업)를 바로 시작하고, 도는 동안 "산 물건을 확인하는 중이에요"를 보인다. 끝나면 고르기 목록을 새로 읽어 산 물건이 '찜됨'에서 빠진다(`wish.link_wished`). 어머니 계정에는 [지금 가져오기]가 숨겨져 있어, 전에는 다음 자동 가져오기(하루 3번)까지 '찜됨'으로 남아 같은 물건을 또 살 수 있었다.
- 이미 가져오는 중이면 새 작업을 만들지 않고 그 작업을 이어서 보인다. PC가 꺼져 있으면 'PC가 꺼져 있어요. PC가 켜지면 바로 시작해요'를 보인다.
