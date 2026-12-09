"""Gemini 없이 파이프라인 전체를 돌려 본다(가짜 응답 사용)."""
import json
from pathlib import Path

import gemini_client
from shorts.pipeline import __main__ as cli
from shorts.pipeline import sources
from shorts.pipeline.schemas import Analysis, Critique, MessagePlan, Perspective, Storyboard

from .test_verify import good_storyboard, make_analysis, make_critique, make_perspective, make_plan

FIXTURE = Path(__file__).parent / "fixtures" / "sample_source.txt"


def fake_generate_json(responses):
    """schema별 응답. 목록이면 호출할 때마다 차례로 돌려준다."""
    calls = []

    def _fake(prompt, schema, system=None):
        calls.append((schema, prompt, system))
        r = responses[schema]
        return r.pop(0) if isinstance(r, list) else r

    return _fake, calls


def test_full_run_writes_outputs(tmp_path, monkeypatch):
    fake, calls = fake_generate_json({
        Analysis: make_analysis(), Perspective: make_perspective(), MessagePlan: make_plan(),
        Storyboard: good_storyboard(), Critique: make_critique(),
    })
    monkeypatch.setattr(gemini_client, "generate_json", fake)
    run_dir = tmp_path / "run"

    code = cli.main(["--source", str(FIXTURE), "--run-dir", str(run_dir),
                     "--perspective", str(tmp_path / "없는파일.md")])

    assert code == 0
    assert [c[0] for c in calls] == [Analysis, Perspective, MessagePlan, Storyboard, Critique]
    # 관점 가이드가 없으면 중립 해설 문구가 들어간다.
    assert "특정 회사·브랜드 관점 없이" in calls[1][2]
    for name in ["source.json", "analysis.json", "perspective.json", "plan.json", "storyboard.json",
                 "critique.json", "verify.json", "review.md"]:
        assert (run_dir / name).exists(), name
    assert json.loads((run_dir / "verify.json").read_text(encoding="utf-8"))["ok"] is True
    review = (run_dir / "review.md").read_text(encoding="utf-8")
    assert "검사 통과" in review and "coordinators earn 2.41" in review
    # 한눈에: 핵심 메시지·후킹·엔딩·자체 평가
    assert "## 한눈에" in review and "**핵심 메시지**" in review and "후킹 5/5" in review
    # 스토리보드 프롬프트에 메시지 설계가 들어간다.
    assert "자동화가 오면 누가 더 받을까" in calls[3][1]


def test_low_critique_rewrites_storyboard_once_with_feedback(tmp_path, monkeypatch):
    fake, calls = fake_generate_json({
        Analysis: make_analysis(), Perspective: make_perspective(), MessagePlan: make_plan(),
        Storyboard: [good_storyboard(), good_storyboard()], Critique: [make_critique(2), make_critique(5)],
    })
    monkeypatch.setattr(gemini_client, "generate_json", fake)
    assert cli.main(["--source", str(FIXTURE), "--run-dir", str(tmp_path / "run")]) == 0
    assert [c[0] for c in calls][3:] == [Storyboard, Critique, Storyboard, Critique]
    assert "장면 1을 줄이세요." in calls[5][1]


def test_rerun_from_storyboard_reuses_earlier_stages(tmp_path, monkeypatch):
    bad = good_storyboard()
    bad.scenes[2].narration = "조정자는 2.41을 받습니다."
    fake, calls = fake_generate_json({
        Analysis: make_analysis(), Perspective: make_perspective(), MessagePlan: make_plan(),
        Storyboard: bad, Critique: make_critique(),
    })
    monkeypatch.setattr(gemini_client, "generate_json", fake)
    run_dir = tmp_path / "run"
    assert cli.main(["--source", str(FIXTURE), "--run-dir", str(run_dir)]) == 1

    fake2, calls2 = fake_generate_json({Storyboard: good_storyboard(), Critique: make_critique()})
    monkeypatch.setattr(gemini_client, "generate_json", fake2)
    assert cli.main(["--run-dir", str(run_dir), "--from", "storyboard"]) == 0
    assert [c[0] for c in calls2] == [Storyboard, Critique]


def test_perspective_guide_from_local_file(tmp_path):
    guide = tmp_path / "perspective.md"
    guide.write_text("테스트 관점", encoding="utf-8")
    from shorts.pipeline.stages import load_perspective_guide
    assert load_perspective_guide(guide) == ("테스트 관점", str(guide))


def test_load_html_file_drops_nav_and_scripts(tmp_path):
    page = tmp_path / "a.html"
    page.write_text(
        "<html><head><title>기사 제목</title><script>x=1</script></head><body>"
        "<nav>메뉴</nav><article><p>본문 첫 줄</p><p>둘째 줄</p></article><footer>꼬리</footer>"
        "</body></html>", encoding="utf-8")
    doc = sources.load_source(str(page))
    assert doc.title == "기사 제목"
    assert doc.text == "본문 첫 줄\n둘째 줄"


def test_load_text_file_uses_first_line_as_title():
    doc = sources.load_source(str(FIXTURE))
    assert doc.title.startswith("Coordination Premiums")


def test_arxiv_abs_url_is_fetched_as_pdf(monkeypatch):
    seen = {}

    class Resp:
        headers = {"content-type": "text/html"}
        content = b"<html><body><main>paper body</main></body></html>"
        text = content.decode()

        def raise_for_status(self):
            pass

    def fake_get(url, **kw):
        seen["url"] = url
        return Resp()

    monkeypatch.setattr(sources.requests, "get", fake_get)
    sources.load_source("https://arxiv.org/abs/2611.05417")
    assert seen["url"] == "https://arxiv.org/pdf/2611.05417"


def test_schemas_convert_for_gemini():
    """SDK가 스키마를 Gemini 형식으로 바꿀 수 있는지(네트워크 없이)."""
    from google.genai import types
    for schema in (Analysis, Perspective, MessagePlan, Storyboard, Critique):
        config = types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema)
        assert config.response_schema is schema


def test_blog_draft_markdown_is_a_source(tmp_path):
    """깃 액션은 블로그 원고(post_Category_*.md)를 숏츠 원문으로 쓴다."""
    post = tmp_path / "post_Category_A.md"
    post.write_text("# 기업가치 1,300억 원 AI 스타트업의 종료\n\n안녕하세요.\n\n## 1. 서비스 종료\n본문", encoding="utf-8")
    doc = sources.load_source(str(post))
    assert doc.title == "기업가치 1,300억 원 AI 스타트업의 종료"
    assert "서비스 종료" in doc.text
