"""검수·전달 메일 만들기."""
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

from shorts.pipeline.report import glance
from shorts.pipeline.schemas import Critique, MessagePlan, SourceDoc, Storyboard

from .mail import MARK_HEADER, Settings

_LEVEL = {"error": "오류", "warning": "경고", "check": "사람 확인"}
# Gmail 첨부 한도는 25MB(인코딩 뒤 약 1.37배로 커짐)라 원본은 18MB까지만 붙인다.
MAX_ATTACHMENT_BYTES = 18 * 1024 * 1024


def subject(storyboard: Storyboard) -> str:
    return f"[숏츠 검수] {storyboard.title}"


def review_body(storyboard: Storyboard, verify: dict, source: SourceDoc | None,
                plan: MessagePlan | None = None, critique: Critique | None = None) -> str:
    issues = verify.get("issues", [])
    count = {lv: sum(i["level"] == lv for i in issues) for lv in _LEVEL}
    lines = [
        "이 메일에 답장으로 결정해 주세요. 답장 첫 줄에:",
        "  승인",
        "  반려: 고칠 내용 (다음 줄부터 더 적어도 됩니다)",
        "",
        f"■ {storyboard.title}",
    ]
    if source:
        lines.append(f"원문: {source.title}" + (f" ({source.origin})" if source.origin.startswith("http") else ""))
    lines.append(f"예상 길이 약 {verify.get('estimated_seconds', 0):.0f}초 · 장면 {len(storyboard.scenes)}개 · "
                 f"경고 {count['warning']} · 사람 확인 {count['check']}")
    lines += ["", "■ 한눈에"] + glance(storyboard, plan, critique)
    flagged = [i for i in issues if i["level"] in ("warning", "check")]
    if flagged:
        lines += ["", "■ 꼭 볼 항목"]
        lines += [f"- [{_LEVEL[i['level']]}] {i['where']}: {i['message']}" for i in flagged]

    lines += ["", "■ 장면"]
    for s in storyboard.scenes:
        lines.append(f"{s.index}. [{s.purpose}] {s.narration}")
        if s.on_screen_text:
            lines.append("   화면: " + " / ".join(s.on_screen_text))
    lines += ["", "원문 근거와 숫자 출처는 첨부한 review.md에 있습니다. "
                  "기계 검사는 의미까지 보지 못하니 원문과 대조해 주세요."]
    return "\n".join(lines) + "\n"


def review_request(settings: Settings, storyboard: Storyboard, verify: dict, source: SourceDoc | None,
                   review_md: Path | None, plan: MessagePlan | None = None,
                   critique: Critique | None = None) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject(storyboard)
    msg["From"] = settings.address
    msg["To"] = ", ".join(settings.to)
    msg["Message-ID"] = make_msgid(domain=settings.address.rsplit("@", 1)[-1])
    msg[MARK_HEADER] = "request"
    msg.set_content(review_body(storyboard, verify, source, plan, critique))
    if review_md and review_md.exists():
        msg.add_attachment(review_md.read_bytes(), maintype="text", subtype="markdown", filename="review.md")
    return msg


def delivery(settings: Settings, storyboard: Storyboard, state: dict, voice: dict | None,
             video: Path, link: str = "") -> EmailMessage:
    """검수 메일에 대한 답장으로 보내 같은 스레드에 묶는다."""
    msg = EmailMessage()
    msg["Subject"] = "Re: " + state.get("subject", subject(storyboard))
    msg["From"] = settings.address
    msg["To"] = ", ".join(settings.to)
    msg["Message-ID"] = make_msgid(domain=settings.address.rsplit("@", 1)[-1])
    msg["In-Reply-To"] = state["message_id"]
    msg["References"] = state["message_id"]
    msg[MARK_HEADER] = "delivery"
    length = f" ({voice['total_seconds']:.0f}초)" if voice and voice.get("total_seconds") else ""
    body = [f"승인된 스토리보드로 만든 영상입니다: {storyboard.title}{length}", ""]
    size = video.stat().st_size
    if link:
        body.append(f"영상 링크: {link}")
    else:
        body.append(f"첨부: {video.name} ({size / 1024 / 1024:.1f}MB)")
    body += ["", "업로드는 수동입니다. 올릴 때 AI 생성 표시를 켜 주세요."]
    msg.set_content("\n".join(body) + "\n")
    if not link:
        msg.add_attachment(video.read_bytes(), maintype="video", subtype="mp4", filename=video.name)
    return msg
