"""메일 서버 없이 검수·전달 단계를 돌려 본다(가짜 SMTP·IMAP)."""
import json
from email.message import EmailMessage

import pytest

from shorts.pipeline.schemas import SourceDoc
from shorts.review import __main__ as cli
from shorts.review import approval, mail, message

from .test_verify import good_storyboard, make_critique, make_plan

ME = "bot@gmail.com"
BOSS = "boss@example.com"


class FakeSMTP:
    sent: list = []

    def __init__(self):
        self.logged_in = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, password):
        self.logged_in = (user, password)

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


class FakeMailbox:
    """스레드에 쌓인 메일을 돌려준다. 보낸 검수 메일도 스레드에 들어 있다."""

    def __init__(self):
        self.extra = []
        self.calls = 0

    def thread(self, message_id):
        self.calls += 1
        own = [m for m in FakeSMTP.sent if m["Message-ID"] == message_id]
        return own + self.extra


def reply(frm, text, html=False):
    msg = EmailMessage()
    msg["From"] = f"Boss <{frm}>"
    msg["Subject"] = "Re: [숏츠 검수]"
    msg["Message-ID"] = f"<r{len(text)}@example.com>"
    quoted = "\n\n2026년 12월 7일 (월) 오후 5:26, <bot@gmail.com>님이 작성:\n> 승인\n> 반려: 고칠 내용\n"
    if html:  # 본문이 HTML뿐인 답장
        msg.set_content(f"<div>{text}</div><blockquote>승인</blockquote>", subtype="html")
        return msg
    msg.set_content(text + quoted)
    return msg


@pytest.fixture
def run_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("GMAIL_ADDRESS", ME)
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    monkeypatch.setenv("NOTIFY_EMAIL_TO", BOSS)
    monkeypatch.delenv("REVIEW_EMAIL_TO", raising=False)
    monkeypatch.delenv("REVIEW_APPROVERS", raising=False)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    FakeSMTP.sent = []
    (tmp_path / "storyboard.json").write_text(good_storyboard().model_dump_json(), encoding="utf-8")
    (tmp_path / "verify.json").write_text(json.dumps({"ok": True, "estimated_seconds": 52.0, "issues": [
        {"level": "check", "where": "장면 2", "message": "상대 비교: 전문가 대비"}]}), encoding="utf-8")
    (tmp_path / "source.json").write_text(
        SourceDoc(origin="https://arxiv.org/abs/0000", title="Paper", text="...").model_dump_json(), encoding="utf-8")
    (tmp_path / "review.md").write_text("# 검수", encoding="utf-8")
    return tmp_path


def io(mailbox=None):
    return {"smtp": FakeSMTP, "mailbox": mailbox or FakeMailbox()}


def test_send_mails_storyboard_with_review_md(run_dir):
    assert cli.main(["send", "--run-dir", str(run_dir)], io()) == cli.EXIT_WAITING
    (msg,) = FakeSMTP.sent
    assert msg["To"] == BOSS and msg["From"] == ME and msg[mail.MARK_HEADER] == "request"
    body = msg.get_body(("plain",)).get_content()
    assert "조정자의 상대 프리미엄" in body and "상대 비교: 전문가 대비" in body
    assert "예시값, 예측치 아님" in body  # 화면 문구가 그대로 보인다
    assert [a.get_filename() for a in msg.iter_attachments()] == ["review.md"]
    state = approval.load(run_dir)
    assert state["status"] == "pending" and state["message_id"] == msg["Message-ID"]
    assert state["storyboard_sha256"] == approval.fingerprint(run_dir)
    # 같은 스토리보드를 다시 보내지 않는다
    assert cli.main(["send", "--run-dir", str(run_dir)], io()) == cli.EXIT_WAITING
    assert len(FakeSMTP.sent) == 1


def test_send_refuses_when_verify_failed(run_dir):
    (run_dir / "verify.json").write_text(json.dumps({"ok": False, "issues": []}), encoding="utf-8")
    assert cli.main(["send", "--run-dir", str(run_dir)], io()) == 1
    assert FakeSMTP.sent == [] and approval.load(run_dir) is None


def test_dry_run_sends_nothing(run_dir, capsys):
    assert cli.main(["send", "--run-dir", str(run_dir), "--dry-run"], io()) == 0
    assert FakeSMTP.sent == [] and "답장 첫 줄에" in capsys.readouterr().out


def test_mail_shows_thesis_hook_and_ending_first(run_dir, capsys):
    (run_dir / "plan.json").write_text(make_plan().model_dump_json(), encoding="utf-8")
    (run_dir / "critique.json").write_text(make_critique().model_dump_json(), encoding="utf-8")
    assert cli.main(["send", "--run-dir", str(run_dir), "--dry-run"], io()) == 0
    out = capsys.readouterr().out
    glance = out.index("■ 한눈에")
    assert glance < out.index("■ 장면")
    assert "핵심 메시지: 자동화가 퍼지면" in out and "후킹: 자동화가 오면 누가 더 받을까요?" in out
    assert "엔딩: " in out and "주제 5/5" in out


def test_reply_approve_then_deliver(run_dir):
    box = FakeMailbox()
    cli.main(["send", "--run-dir", str(run_dir)], io(box))
    # 보낸 검수 메일 자체(본문에 "승인"이 있음)는 답장으로 세지 않는다
    assert cli.main(["status", "--run-dir", str(run_dir)], io(box)) == cli.EXIT_WAITING
    with pytest.raises(SystemExit):
        cli.main(["deliver", "--run-dir", str(run_dir)], io(box))

    box.extra = [reply(BOSS, "승인합니다.")]
    assert cli.main(["status", "--run-dir", str(run_dir)], io(box)) == 0
    state = approval.load(run_dir)
    assert state["status"] == "approved" and state["decided_by"] == [BOSS]
    assert approval.check(run_dir) == (True, "")

    with pytest.raises(SystemExit, match="video.mp4"):
        cli.main(["deliver", "--run-dir", str(run_dir)], io(box))
    (run_dir / "video.mp4").write_bytes(b"MP4")
    assert cli.main(["deliver", "--run-dir", str(run_dir)], io(box)) == 0
    out = FakeSMTP.sent[-1]
    assert out["In-Reply-To"] == state["message_id"] and out["Subject"].startswith("Re: [숏츠 검수]")
    assert "AI 생성 표시" in out.get_body(("plain",)).get_content()
    (att,) = list(out.iter_attachments())
    assert att.get_filename() == "video.mp4" and att.get_content() == b"MP4"
    assert approval.load(run_dir)["delivered"][0]["file"] == "video.mp4"


def test_large_video_needs_link(run_dir, monkeypatch):
    box = FakeMailbox()
    cli.main(["send", "--run-dir", str(run_dir)], io(box))
    box.extra = [reply(BOSS, "승인")]
    cli.main(["status", "--run-dir", str(run_dir)], io(box))
    (run_dir / "video.mp4").write_bytes(b"0" * 100)
    monkeypatch.setattr(message, "MAX_ATTACHMENT_BYTES", 10)
    with pytest.raises(SystemExit, match="--link"):
        cli.main(["deliver", "--run-dir", str(run_dir)], io(box))
    assert cli.main(["deliver", "--run-dir", str(run_dir), "--link", "https://drive.example/v"], io(box)) == 0
    out = FakeSMTP.sent[-1]
    assert "https://drive.example/v" in out.get_body(("plain",)).get_content()
    assert list(out.iter_attachments()) == []


def test_rejection_keeps_feedback_and_blocks(run_dir, capsys):
    box = FakeMailbox()
    cli.main(["send", "--run-dir", str(run_dir)], io(box))
    box.extra = [reply(BOSS, "승인"), reply(BOSS, "반려: 장면 3 숫자에 조건을 붙여 주세요\n장면 5도 짧게")]
    assert cli.main(["status", "--run-dir", str(run_dir)], io(box)) == cli.EXIT_WAITING
    state = approval.load(run_dir)
    assert state["status"] == "rejected"
    assert state["feedback"] == ["장면 3 숫자에 조건을 붙여 주세요\n장면 5도 짧게"]
    assert "장면 3 숫자" in capsys.readouterr().out
    assert not approval.check(run_dir)[0]


def test_only_approvers_count(run_dir):
    box = FakeMailbox()
    cli.main(["send", "--run-dir", str(run_dir)], io(box))
    box.extra = [reply("stranger@example.com", "승인")]
    assert cli.main(["status", "--run-dir", str(run_dir)], io(box)) == cli.EXIT_WAITING
    # 본인에게 보내고 본인이 답장하는 경우(받는 사람 없음)도 승인된다
    box.extra = [reply(ME, "승인")]
    assert cli.main(["status", "--run-dir", str(run_dir)], io(box)) == 0


def test_changed_storyboard_invalidates_approval(run_dir):
    box = FakeMailbox()
    cli.main(["send", "--run-dir", str(run_dir)], io(box))
    box.extra = [reply(BOSS, "승인")]
    cli.main(["status", "--run-dir", str(run_dir)], io(box))
    sb = good_storyboard()
    sb.title = "고친 제목"
    (run_dir / "storyboard.json").write_text(sb.model_dump_json(), encoding="utf-8")
    ok, reason = approval.check(run_dir)
    assert not ok and "바뀌었습니다" in reason
    assert cli.main(["send", "--run-dir", str(run_dir)], io(box)) == cli.EXIT_WAITING
    state = approval.load(run_dir)
    assert state["status"] == "pending" and state["history"][0]["status"] == "approved"
    assert FakeSMTP.sent[-1]["Subject"] == "[숏츠 검수] 고친 제목"


def test_wait_polls_until_decision(run_dir):
    class SlowBox(FakeMailbox):
        def thread(self, message_id):
            if self.calls == 2:
                self.extra = [reply(BOSS, "승인")]
            return super().thread(message_id)

    box = SlowBox()
    cli.main(["send", "--run-dir", str(run_dir)], io(box))
    assert cli.main(["status", "--run-dir", str(run_dir), "--wait", "60"], io(box)) == 0
    assert box.calls == 3


def test_decide_rules():
    ok = frozenset({BOSS})
    R = approval.Reply
    assert approval.decide([], ok).status == "pending"
    assert approval.decide([R(BOSS, "승인")], ok).by == [BOSS]
    assert approval.decide([R(BOSS.upper(), "승인")], ok).status == "approved"
    # 첫 줄이 "승인"뿐일 때만 승인. 대화 중에 나온 "승인"은 세지 않는다
    assert approval.decide([R(BOSS, "승인 전에 장면 2 다시 볼게요")], ok).status == "pending"
    assert approval.decide([R(BOSS, "장면 2는 승인해도 될 듯")], ok).status == "pending"
    assert approval.decide([R(BOSS, "수정해도 되나요?")], ok).status == "pending"
    assert approval.decide([R(BOSS, "반려")], ok).status == "rejected"
    rejected = approval.decide([R(BOSS, "수정 장면 4 문구")], ok)
    assert rejected.status == "rejected" and rejected.feedback == ["장면 4 문구"]


def test_reply_text_strips_quotes():
    assert mail.reply_text(reply(BOSS, "반려: 장면 2")) == "반려: 장면 2"
    english = EmailMessage()
    english.set_content("승인\n\nOn Mon, Dec 7, 2026 at 5:26 PM <bot@gmail.com> wrote:\n> 반려: x\n")
    assert mail.reply_text(english) == "승인"
    assert mail.reply_text(reply(BOSS, "승인", html=True)) == "승인"
    assert mail.sender(reply(BOSS, "x")) == BOSS


def test_settings_defaults(monkeypatch):
    monkeypatch.setenv("GMAIL_ADDRESS", ME)
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh")
    monkeypatch.delenv("NOTIFY_EMAIL_TO", raising=False)
    monkeypatch.delenv("REVIEW_EMAIL_TO", raising=False)
    monkeypatch.delenv("REVIEW_APPROVERS", raising=False)
    s = mail.Settings.from_env()
    assert s.password == "abcdefgh" and s.to == [ME] and s.approvers == {ME}
    monkeypatch.setenv("REVIEW_EMAIL_TO", "a@x.com, B@x.com")
    monkeypatch.setenv("REVIEW_APPROVERS", "B@x.com")
    s = mail.Settings.from_env()
    assert s.to == ["a@x.com", "b@x.com"] and s.approvers == {"b@x.com"}
    monkeypatch.delenv("GMAIL_APP_PASSWORD")
    with pytest.raises(mail.MailError, match="GMAIL_APP_PASSWORD"):
        mail.Settings.from_env()


class FakeIMAP:
    """Gmail IMAP 응답 흉내: 전체보관함 이름이 한글(수정 UTF-7)인 계정."""

    def __init__(self, thread_msgs):
        self.thread_msgs = thread_msgs
        self.selected = None

    def login(self, user, pw):
        pass

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"',
                      b'(\\All \\HasNoChildren) "/" "[Gmail]/&yATMtLz0rQDVaA-"']

    def select(self, name, readonly=False):
        self.selected = name
        return "OK", [b"3"]

    def uid(self, cmd, *args):
        if cmd == "SEARCH" and args[0] == "X-GM-RAW":
            return "OK", [b"7"]
        if cmd == "SEARCH" and args[0] == "X-GM-THRID":
            assert args[1] == "1234"
            return "OK", [b" ".join(str(i).encode() for i in range(len(self.thread_msgs)))]
        if cmd == "FETCH" and args[1] == "(X-GM-THRID)":
            return "OK", [b"1 (X-GM-THRID 1234 UID 7)"]
        if cmd == "FETCH":
            raw = self.thread_msgs[int(args[0])].as_bytes()
            return "OK", [(b"1 (UID 7 BODY[] {%d}" % len(raw), raw), b")"]
        raise AssertionError(cmd)

    def logout(self):
        pass


def test_mailbox_reads_thread_from_all_mail():
    msgs = [reply(BOSS, "승인"), reply(BOSS, "반려: x")]
    fake = FakeIMAP(msgs)
    settings = mail.Settings(ME, "pw", [BOSS], frozenset({BOSS}))
    got = mail.Mailbox(settings, lambda: fake).thread("<abc@gmail.com>")
    assert fake.selected == '"[Gmail]/&yATMtLz0rQDVaA-"'
    assert [mail.reply_text(m) for m in got] == ["승인", "반려: x"]


def test_missing_env_exits(run_dir, monkeypatch):
    monkeypatch.delenv("GMAIL_ADDRESS")
    with pytest.raises(SystemExit, match="GMAIL_ADDRESS"):
        cli.main(["send", "--run-dir", str(run_dir)], io())
