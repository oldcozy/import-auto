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

- 맨 위 막대와 아래 탭은 `components/AppBar.tsx`(메인)에서 관리한다. 지금 탭은 처음, 구매 목록(`/orders`), 묶음·신청(`/bundles`)이다.
- 돈은 위안을 `¥12.50`처럼 적는다. 원화 환산을 함께 보일 때는 `약 2,500원`처럼 적는다.
- 통관번호는 `P*********123`처럼 끝 3자리만 보인다.
