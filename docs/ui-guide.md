# 화면 모양 (공용, 메인 담당)

휴대폰 먼저. 어머니가 쓰므로 글씨는 조금 크게(17px), 누르는 곳은 높이 48px 이상으로 한다.
모양은 `frontend/app/globals.css`의 클래스만 쓴다. 없는 모양이 필요하면 메인에 요청한다.

| 클래스 | 쓰는 곳 |
|---|---|
| `.card`, `.card-sub`, `.link-card` | 묶음·주문 한 건, 누르면 들어가는 카드 |
| `.stack`, `.row` | 세로 목록(간격 12px), 가로 줄 |
| `.btn` + `.primary` / `.danger` / `.ghost` / `.small` / `.grow` | 버튼. 한 화면에 `.primary`는 하나 |
| `.actions` | 버튼 줄 |
| `.form`, `label`, `.hint`, `input`, `select`, `textarea` | 입력 화면 |
| `.notice` + `.warn` / `.error` | 알림(150달러 넘음 등은 `.warn`, 실패는 `.error`) |
| `.badge` + `.personal` / `.business` | 용도 표시(개인용/판매용) |
| `.muted` | 흐린 글씨 |
| `.page-head`, `.back` | 화면 머리(제목 + 오른쪽 작은 버튼), 뒤로 가기 링크 |
| `.section`, `.section-card` | 화면 안 구역(구역 사이 24px), 구역을 카드로 묶을 때 |
| `.field`(+`.required`, `.invalid`), `.grid-2` | 입력 한 칸(이름표·입력·안내), 두 칸 나란히(단가·수량 등) |
| `details.more > summary` | 덜 쓰는 칸 접어 두기('더 적기') |
| `.sticky-actions > .inner` | 화면 아래에 붙는 저장·엑셀 버튼 줄(아래 탭 바로 위) |
| `.badge.ok` / `.warn` / `.error` | 상태 배지(예: 트래킹 없음은 `.error`) |
| `ol.steps > li.done/.current` | 진행 단계(모으는 중 → 엑셀 받음 → 올림 …) |
| `label.check-row` | 체크박스로 여러 개 고르는 줄(줄 전체가 눌림) |
| `.media > .thumb + .body`, `.title-line`, `.mono` | 사진 있는 카드, 한 줄 제목(넘치면 …), 운송장 번호 같은 번호 글씨 |
| `<ImageViewer images={[...]} />`(components/ImageViewer.tsx) | 사진 여러 장: 작은 사진 줄 → 누르면 전체 화면, 옆으로 밀어 넘기기(고르기 후보, 입고 사진) |
| `.title-wrap` | 긴 상품명을 자르지 않고 다 보일 때(`.title-line`은 한 줄로 자름) |
| `.chips > .chip(.active)` | 걸러 보기 단추 줄(전체/트래킹 없음 …) |

- 맨 위 막대와 아래 탭은 `components/AppBar.tsx`(메인)에서 관리한다. 지금 탭은 홈, 고르기(`/pick`), 구매 목록(`/orders`), 배송신청(`/bundles`), 배송내역(`/shipments`, asap)이다(2026-11-27 사용자: 흐름 순서대로).
- 돈은 위안을 `¥12.50`처럼 적는다. 원화 환산을 함께 보일 때는 `약 2,500원`처럼 적는다.
- 통관번호는 `P*********123`처럼 끝 3자리만 보인다.

## 화면 원칙 (2026-11-27 다듬기)
- 화면마다 할 일 하나가 먼저 보이게 한다. 주 버튼(`.primary`)은 한 화면에 하나이고, 길면 `.sticky-actions`로 아래에 붙인다.
- 꼭 적을 칸을 위에, 덜 쓰는 칸(링크, 옵션3·4 등)은 `details.more`로 접는다. 꼭 적을 칸은 `.field.required`.
- 문제는 숫자보다 말로 보인다. 예: '트래킹 번호 없음'(빨강 배지), '엑셀에 필요한 칸이 비었어요'.
- 번호(운송장, 주문번호)는 `.mono`로 보여서 읽고 비교하기 쉽게 한다.
- 인라인 `style`은 쓰지 않는다. 필요한 모양은 메인에 요청한다.
