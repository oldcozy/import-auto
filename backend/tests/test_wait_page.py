"""서버가 답하지 않을 때 나오는 화면(frontend/lib/waitPage.ts, #58).

혼자 떠야 하는 화면이라 색을 globals.css에서 옮겨 적었다. 한쪽만 바뀌거나 바깥 파일을 부르게 되면 여기서 걸린다.
"""

import re
from pathlib import Path

FRONTEND = Path(__file__).parents[2] / "frontend"
PAGE = (FRONTEND / "lib" / "waitPage.ts").read_text(encoding="utf-8")
CSS = (FRONTEND / "app" / "globals.css").read_text(encoding="utf-8")
PROXY = (FRONTEND / "proxy.ts").read_text(encoding="utf-8")


def colors(text: str) -> list[dict[str, str]]:
    """:root 묶음(밝은 화면, 어두운 화면 순서)의 색 이름과 값."""
    return [dict(re.findall(r"--([\w-]+):\s*(#[0-9a-f]{6})", body)) for body in re.findall(r":root \{(.*?)\}", text, re.S)]


def test_colors_match_globals():
    page, css = colors(PAGE), colors(CSS)
    assert len(page) == len(css) == 2  # 밝은 화면, 어두운 화면
    for mine, shared in zip(page, css):
        assert mine and mine == {name: shared[name] for name in mine}
        assert set(re.findall(r"var\(--([\w-]+)\)", PAGE)) <= set(mine)


def test_page_stands_alone():
    """서버가 꺼져 있을 때 뜨므로 다른 파일을 부르지 않고, 주소를 글자로 끼워 넣지 않는다."""
    assert not re.search(r"https?://|\bsrc=|<link|@import|url\(", PAGE)
    assert set(re.findall(r"\$\{(.*?)\}", PAGE)) == {"STYLE", "SCRIPT"}


def test_button_works_without_script():
    assert '<a class="btn" id="again" href="">다시 열기</a>' in PAGE  # 빈 href = 지금 주소(?까지)
    assert "min-height: 48px" in PAGE


def test_proxy_keeps_503_and_no_store():
    """화면을 열어 주지도, 로그인으로 보내지도, 저장해 두지도 않는다."""
    failed = PROXY.split("} catch {")[-1].split("export const config")[0]
    assert "new NextResponse(WAIT_PAGE" in failed
    assert "status: 503" in failed and '"Cache-Control": "no-store"' in failed
    assert "redirect" not in failed and "NextResponse.next" not in failed
