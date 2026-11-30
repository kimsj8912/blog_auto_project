"""슬랙에 보낼 문구(mrkdwn)."""
from shorts.pipeline.schemas import SourceDoc, Storyboard

_LEVEL = {"error": "오류", "warning": "경고", "check": "사람 확인"}
MAX_TEXT = 38000  # chat.postMessage 한도(40,000자)보다 조금 작게


def esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def review_request(storyboard: Storyboard, verify: dict, source: SourceDoc | None) -> str:
    issues = verify.get("issues", [])
    count = {lv: sum(i["level"] == lv for i in issues) for lv in _LEVEL}
    lines = [f"*🎬 숏츠 스토리보드 검수 요청: {esc(storyboard.title)}*"]
    if source:
        origin = f" (<{source.origin}|원문 링크>)" if source.origin.startswith(("http://", "https://")) else ""
        lines.append(f"원문: {esc(source.title)}{origin}")
    lines.append(f"예상 길이 약 {verify.get('estimated_seconds', 0):.0f}초 · 장면 {len(storyboard.scenes)}개 · "
                 f"경고 {count['warning']} · 사람 확인 {count['check']}")
    flagged = [i for i in issues if i["level"] in ("warning", "check")]
    if flagged:
        lines += ["", "*꼭 볼 항목*"]
        lines += [f"• [{_LEVEL[i['level']]}] {esc(i['where'])}: {esc(i['message'])}" for i in flagged]

    lines += ["", "*장면*"]
    for s in storyboard.scenes:
        lines.append(f"*{s.index}. {s.purpose}*  {esc(s.narration)}")
        if s.on_screen_text:
            lines.append("    화면: " + " / ".join(esc(t) for t in s.on_screen_text))
    lines += [
        "",
        "원문 근거와 숫자 출처는 스레드의 review.md에 있습니다. 기계 검사는 의미까지 보지 못하니 원문과 대조해 주세요.",
        "*승인* ✅ 반응 또는 스레드에 `승인`  ·  *반려* ❌ 반응 또는 스레드에 `반려: 고칠 내용`",
    ]
    text = "\n".join(lines)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "\n…(길어서 잘림, review.md를 보세요)"
    return text


def delivery(storyboard: Storyboard, voice: dict | None) -> str:
    length = f" ({voice['total_seconds']:.0f}초)" if voice and voice.get("total_seconds") else ""
    return (f"*✅ 승인된 스토리보드로 만든 영상입니다: {esc(storyboard.title)}*{length}\n"
            "업로드는 수동입니다. 올릴 때 AI 생성 표시를 켜 주세요.")
