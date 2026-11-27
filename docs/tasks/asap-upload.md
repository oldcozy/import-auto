# 에이셉에 자동으로 올리기 — 흐름 7번, asap 담당

사용자 요청(2026-11-27): 7번(엑셀을 에이셉에 올리기)도 Aside가 자동으로 하게 한다.
올리기에서는 돈이 나가지 않는다. 하지만 에이셉 신청서가 생기고, 그 내용이 세관 신고에 쓰인다. 그래서 Pay Now와 같은 방식으로 단계를 나눠 켠다.

## 에이셉 엑셀등록 화면 (`/service/service_03_excel.php`, 2026-11-27 메인이 읽기만 해서 확인)
| 칸 | name / id | 화면 기본값 | 우리가 할 것 |
|---|---|---|---|
| 주의사항 '동의합니다' | `or_type_check` | 꺼짐 | 켠다. 사람이 앱에서 [에이셉에 올리기]를 눌러 승인한 것으로 본다 |
| 배대지 웨이하이 / 일본 | `or_de_no`(`checkboxG_gume1` / `checkboxG_gume2`) | 웨이하이 켜짐 | 웨이하이만 켜져 있는지 확인한다 |
| 받는 국가 대한민국 | `or_to_code`(`checkboxT_gume1`) | 켜짐 | 켜져 있는지 확인한다 |
| **예치금 자동결제[배송비]** | `gr_ship_deposit_type__check`(`checkboxDP_gume1`) | **켜짐** | **반드시 끈다.** 끈 뒤 꺼져 있는지 다시 읽어서 확인한다. 꺼지지 않으면 멈춘다 |
| 파일 | `file`(type=file) | | 서버가 만든 그 묶음의 `.xls` |
| [신청하기] | submit | | 아래 단계에 따라 |

- 칸 이름이나 기본값이 위 표와 다르면 아무것도 누르지 않고 멈춘 뒤 알린다(화면이 바뀐 것).

## 방법
- 순서가 정해진 일이라 `aside exec`(AI가 판단)보다 **`aside repl`(Playwright 방식 코드)**를 쓴다. 정해진 칸만 만지고 다른 곳은 누르지 않는다.
- 작업 주인의 Aside 프로필로만 실행한다. 로그인 화면, 보안 확인, 캡차가 나오면 멈춘다.
- 연결기 작업 줄(`jobs`)로 서버에서 작업을 받아 온다. 공용 뼈대(메인): `backend/app/agent/`, `scripts/agent.py`. 이 일의 작업 코드는 `scripts/asap_jobs.py`.
- aside repl에서 확인한 것(2026-11-27 메인, localhost·data: 페이지로만 시험)
  - `--json` 출력은 `{"run": {"content": [{"type": "text", "text": "...\n{우리 JSON}"}], "error": null}}`로 감싸져 온다. `content[].text`를 이어 붙인 마지막 JSON 줄이 우리 결과다. `run.error`가 있으면 실패다.
  - `setInputFiles`는 Aside 세션 폴더 밖 경로를 막는다. 세션 폴더는 repl마다 새로 생긴다. 그래서 같은 repl 안에서 엑셀을 `fs.writeFile('asap_<묶음>.xls', Buffer.from(<base64>, 'base64'))`로 쓰고 상대 경로로 넣은 뒤 `fs.unlink`로 지운다.
  - `page.uncheck(sel)`는 된다. `closeTab()`은 인자가 꼭 필요하다.
  - **repl이 끝나면 그 repl에서 연 탭은 닫힌다.** 그래서 채우기와 [신청하기]를 한 번의 repl 안에서 하고, '탭을 열어 두고 사람이 Aside 브라우저에서 누르기'는 하지 않는다.
- 신청 내역 찾기는 주소로 바로 연다(2026-11-27 메인이 신청 내역 화면을 읽기만 해서 확인).
  - `/mypage/service_list.php?type=ship&state=&find=it_local_invoice&value=<트래킹 번호>&sdate=<1년 전>&edate=<오늘>`
    - 검색 폼은 `form[name="search"]`(GET). `find`=`it_local_invoice`는 '(제품)현지트래킹번호', 검색어 칸은 `value`.
    - 기간 `sdate`·`edate`의 화면 기본값은 최근 3개월이라 1년으로 넓힌다. `state`를 비우면 모든 단계다(출고완료는 307).
  - 열린 화면의 `select[name=find]`와 `input[name=value]`가 그 값인지 확인한다. 아니면 멈춘다.
  - 목록 글에 그 번호가 있으면 '이미 신청됨'이다(창고 메모 괄호가 뒤에 붙을 수 있어 포함 여부로 본다).
  - 번호가 없을 때는 '검색 결과 없음' 표시를 확인해야 '없음'으로 본다. 확인하지 못하면 멈춘다(failed, 이유 남김).

## 단계(설정으로 켠다)
1. **시험 올리기 → 앱에서 신청 승인**(처음 기본값, `auto_submit` 끔)
   - [시험 올리기]: 신청 내역 확인, 칸 확인, 동의, 배대지·받는 국가 확인, 자동결제 끄고 확인, 파일 넣고 이름 확인까지 하고 [신청하기]는 누르지 않고 끝낸다(done, `stage=ready`). 탭은 닫혀도 된다.
   - 앱 묶음 화면에 "시험 올리기가 잘 됐어요. 이대로 신청할까요?"와 **[에이셉에 신청하기]**가 나온다. 사람이 이것을 누르는 것이 신청 승인이다. 어머니도 휴대폰에서 누를 수 있다.
   - 누르면 같은 엑셀(같은 sha256)로 `submit=true` 작업을 새로 만든다. 그 작업은 모든 확인을 다시 하고 [신청하기]를 누른다.
   - 시험 올리기 뒤 묶음이나 신청 정보가 바뀌어 엑셀이 달라지면 승인 버튼을 막고 시험부터 다시 한다.
2. **한 번에 신청까지**(`auto_submit` 켬)
   - 사용자가 설정에서 켜야 한다. 1단계가 몇 번 문제없이 맞은 뒤에 켠다.
   - 시험 없이 한 번의 작업에서 [신청하기]까지 누른다.
- 어느 단계든 [신청하기]를 누른 뒤에는 신청 내역에서 그 묶음의 트래킹 번호를 모두 찾아야 '신청됨'이다. 신청서 번호(GR…)를 묶음에 남기고 상태를 applied로 바꾼다. 모두 찾지 못하면 '확인 필요'로 둔다.

## 안전장치
- **한 묶음은 한 번만 신청한다.**
  - 올리기 전에 신청 내역에서 그 묶음의 트래킹 번호를 찾는다. 이미 있으면 올리지 않고 '이미 신청됨'으로 보고한다.
  - 결과를 모르면(멈춤, 시간 초과) 다시 누르지 않고 '확인 필요'로 둔다.
- 엑셀 막힘(트래킹 없음, 판매용 등)이 하나라도 있으면 작업을 만들지 않는다.
- 배송비 결제, 예치금 충전, 결제수단 화면은 열지 않는다.
- 개발과 시험 중에는 [신청하기]를 누르지 않는다. 테스트는 가짜 aside로 하고, 실제 1단계 확인은 메인이 사용자와 함께 한다.

## 먼저 확인할 것
- 에이셉에 문의한 9번: 엑셀로 낸 신청서에 트래킹 번호를 나중에 넣거나 고칠 수 있는지, 한 파일에서 여러 묶음을 낼 수 있는지.
- 신청 직후 화면이 무엇을 보여 주는지(신청서 번호가 나오는지). 첫 신청 승인 때 본다.

## 만든 것 (2026-11-27 asap)
- 서버(`backend/app/asap/upload.py`, `routes.py`)
  - `POST /api/bundles/{id}/upload`: 사람의 승인(1단계에서는 시험 올리기).
    - 개인용이고 엑셀 막힘이 없고 draft/excel_made이고 Aside 프로필이 있을 때만 된다.
    - 항구를 고정하고, payload에 `bundle_no`, `sha256`, `tracking_nos`, `item_count`, `submit`(그때의 `auto_submit`)만 넣는다.
    - 진행 중 작업이 있거나, 지난 작업이 [신청하기]까지 눌렀을 수 있는 '확인 필요'면 막는다.
  - `POST /api/bundles/{id}/submit`: 시험 올리기(ready) 뒤 신청 승인. 지금 엑셀 지문이 시험 때와 같아야 하고, 같은 payload에 `submit=true`로 새 작업을 만든다.
  - 올리는 동안(queued/running)은 묶음의 주문·항구를 바꾸거나 지울 수 없다.
  - `GET /api/agent/asap/bundles/{id}/excel?job=`(연결기 토큰): running 작업의 엑셀. 지문이 다르면 409.
  - 결과: done+`stage=submitted` → `asap_request_no`, applied. done+`ready`, failed(`already_applied` 등), needs_check는 묶음을 바꾸지 않고 화면에 보인다.
  - 묶음 상세에 `upload`(최근 작업, `view`), `upload_block`, `submit_block`, `agent_online`, `has_aside_profile`, `auto_submit`, `asap_request_no`.
- 연결기(`scripts/asap_jobs.py`): aside repl 두 번(신청 내역 찾기 → 엑셀등록 화면 채우기, `submit`이면 같은 repl에서 [신청하기]). 신청했으면 신청 내역을 한 번 더 찾는다.
  - [신청하기] 직전에 브라우저 코드가 상태(자동결제 꺼짐, 파일 이름 등)를 다시 읽는다. 시험 올리기 결과는 Python도 다시 확인한다.
- 첫 시험 올리기 때 볼 것
  - 신청 내역에서 결과가 없을 때의 화면 표시(`NO_RESULT_PATTERNS`, `NO_RESULT_SELECTORS`). 지금은 짐작이라 못 찾으면 멈춘다.
  - 에이셉 엑셀등록 화면에서 `fs.writeFile` + `setInputFiles`로 파일이 들어가는지, 자동결제를 끌 때 확인 창이 뜨는지(뜨면 지금은 닫고 멈춘다).
  - [신청하기] 버튼 셀렉터(`SUBMIT_SELECTOR`)와 신청 직후 화면(GR 번호). 첫 신청 승인 때 본다.
