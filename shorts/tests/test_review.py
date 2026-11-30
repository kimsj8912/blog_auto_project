"""슬랙 없이 검수·전달 단계를 돌려 본다(가짜 응답 사용)."""
import json

import pytest

from shorts.pipeline.schemas import SourceDoc
from shorts.review import __main__ as cli
from shorts.review import approval, message, slack

from .test_verify import good_storyboard

BOT = "UBOT"


class FakeResp:
    def __init__(self, data, status=200, headers=None):
        self._data = data
        self.status_code = status
        self.headers = headers or {}

    def json(self):
        return self._data


class FakeSlack:
    """슬랙 Web API 흉내. reactions·replies를 바꿔 가며 판정을 시험한다."""

    def __init__(self):
        self.calls = []
        self.reactions = []
        self.replies = []
        self.uploaded = []
        self.statuses = []

    def _route(self, method, body):
        self.calls.append((method, body))
        if self.statuses:
            return FakeResp({}, status=self.statuses.pop(0), headers={"Retry-After": "0"})
        if method == "chat.postMessage":
            return FakeResp({"ok": True, "channel": "C1", "ts": "111.222"})
        if method == "chat.getPermalink":
            return FakeResp({"ok": True, "permalink": "https://slack.example/p111222"})
        if method == "files.getUploadURLExternal":
            return FakeResp({"ok": True, "upload_url": "https://upload.example/u", "file_id": f"F{len(self.calls)}"})
        if method == "files.completeUploadExternal":
            return FakeResp({"ok": True, "files": body["files"]})
        if method == "auth.test":
            return FakeResp({"ok": True, "user_id": BOT})
        if method == "reactions.get":
            return FakeResp({"ok": True, "message": {"reactions": self.reactions}})
        if method == "conversations.replies":
            parent = {"ts": "111.222", "user": BOT, "text": "검수 요청"}
            return FakeResp({"ok": True, "messages": [parent, *self.replies]})
        return FakeResp({"ok": False, "error": "unknown_method"})

    def post(self, url, json=None, data=None, headers=None, timeout=None):
        if url.startswith("https://upload.example"):
            self.uploaded.append(data)
            return FakeResp({}, status=200)
        return self._route(url.removeprefix(slack.API), json)

    def get(self, url, params=None, headers=None, timeout=None):
        return self._route(url.removeprefix(slack.API), params)

    def methods(self):
        return [m for m, _ in self.calls]


@pytest.fixture
def run_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
    monkeypatch.setenv("SLACK_REVIEW_CHANNEL", "C1")
    monkeypatch.delenv("SLACK_APPROVERS", raising=False)
    monkeypatch.setattr(slack.time, "sleep", lambda s: None)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    (tmp_path / "storyboard.json").write_text(good_storyboard().model_dump_json(), encoding="utf-8")
    (tmp_path / "verify.json").write_text(json.dumps({"ok": True, "estimated_seconds": 52.0, "issues": [
        {"level": "check", "where": "장면 2", "message": "상대 비교: 전문가 대비"}]}), encoding="utf-8")
    (tmp_path / "source.json").write_text(
        SourceDoc(origin="https://arxiv.org/abs/0000", title="Paper", text="...").model_dump_json(), encoding="utf-8")
    (tmp_path / "review.md").write_text("# 검수", encoding="utf-8")
    return tmp_path


def test_send_posts_storyboard_and_review_md(run_dir):
    fake = FakeSlack()
    assert cli.main(["send", "--run-dir", str(run_dir)], session=fake) == cli.EXIT_WAITING
    method, body = fake.calls[0]
    assert method == "chat.postMessage" and body["channel"] == "C1"
    assert "조정자의 상대 프리미엄" in body["text"] and "상대 비교: 전문가 대비" in body["text"]
    assert "예시값, 예측치 아님" in body["text"]  # 화면 문구가 그대로 보인다
    complete = [b for m, b in fake.calls if m == "files.completeUploadExternal"][0]
    assert complete["thread_ts"] == "111.222" and fake.uploaded == [b"# \xea\xb2\x80\xec\x88\x98"]
    state = approval.load(run_dir)
    assert state["status"] == "pending" and state["ts"] == "111.222"
    assert state["storyboard_sha256"] == approval.fingerprint(run_dir)

    # 같은 스토리보드를 다시 보내지 않는다
    again = FakeSlack()
    assert cli.main(["send", "--run-dir", str(run_dir)], session=again) == cli.EXIT_WAITING
    assert again.calls == []


def test_send_refuses_when_verify_failed(run_dir):
    (run_dir / "verify.json").write_text(json.dumps({"ok": False, "issues": []}), encoding="utf-8")
    fake = FakeSlack()
    assert cli.main(["send", "--run-dir", str(run_dir)], session=fake) == 1
    assert fake.calls == [] and approval.load(run_dir) is None


def test_dry_run_sends_nothing(run_dir, capsys):
    fake = FakeSlack()
    assert cli.main(["send", "--run-dir", str(run_dir), "--dry-run"], session=fake) == 0
    assert fake.calls == [] and "스토리보드 검수 요청" in capsys.readouterr().out


def test_status_approve_then_deliver(run_dir):
    fake = FakeSlack()
    cli.main(["send", "--run-dir", str(run_dir)], session=fake)
    assert cli.main(["status", "--run-dir", str(run_dir)], session=fake) == cli.EXIT_WAITING
    assert not approval.check(run_dir)[0]
    with pytest.raises(SystemExit):
        cli.main(["deliver", "--run-dir", str(run_dir)], session=fake)

    fake.reactions = [{"name": "white_check_mark", "users": ["U1"], "count": 1}]
    assert cli.main(["status", "--run-dir", str(run_dir)], session=fake) == 0
    state = approval.load(run_dir)
    assert state["status"] == "approved" and state["decided_by"] == ["U1"]
    assert approval.check(run_dir) == (True, "")

    with pytest.raises(SystemExit, match="video.mp4"):
        cli.main(["deliver", "--run-dir", str(run_dir)], session=fake)
    (run_dir / "video.mp4").write_bytes(b"MP4")
    assert cli.main(["deliver", "--run-dir", str(run_dir)], session=fake) == 0
    complete = [b for m, b in fake.calls if m == "files.completeUploadExternal"][-1]
    assert complete["thread_ts"] == "111.222" and "AI 생성 표시" in complete["initial_comment"]
    assert fake.uploaded[-1] == b"MP4"
    assert approval.load(run_dir)["delivered"][0]["file"] == "video.mp4"


def test_rejection_keeps_feedback_and_blocks(run_dir, capsys):
    fake = FakeSlack()
    cli.main(["send", "--run-dir", str(run_dir)], session=fake)
    fake.reactions = [{"name": "white_check_mark", "users": ["U1"]}]
    fake.replies = [{"ts": "111.300", "user": "U2", "text": "반려: 장면 3 숫자에 조건을 붙여 주세요"}]
    assert cli.main(["status", "--run-dir", str(run_dir)], session=fake) == cli.EXIT_WAITING
    state = approval.load(run_dir)
    assert state["status"] == "rejected" and state["feedback"] == ["장면 3 숫자에 조건을 붙여 주세요"]
    assert "장면 3 숫자" in capsys.readouterr().out
    assert not approval.check(run_dir)[0]


def test_changed_storyboard_invalidates_approval(run_dir):
    fake = FakeSlack()
    cli.main(["send", "--run-dir", str(run_dir)], session=fake)
    fake.reactions = [{"name": "white_check_mark", "users": ["U1"]}]
    cli.main(["status", "--run-dir", str(run_dir)], session=fake)
    sb = good_storyboard()
    sb.title = "고친 제목"
    (run_dir / "storyboard.json").write_text(sb.model_dump_json(), encoding="utf-8")
    ok, reason = approval.check(run_dir)
    assert not ok and "바뀌었습니다" in reason
    # 다시 보내면 새 메시지로 대기 상태가 되고 이전 결정은 기록으로 남는다
    assert cli.main(["send", "--run-dir", str(run_dir)], session=FakeSlack()) == cli.EXIT_WAITING
    state = approval.load(run_dir)
    assert state["status"] == "pending" and state["history"][0]["status"] == "approved"


def test_wait_polls_until_decision(run_dir):
    fake = FakeSlack()
    cli.main(["send", "--run-dir", str(run_dir)], session=fake)
    polls = {"n": 0}
    original = fake.get

    def get(url, params=None, headers=None, timeout=None):
        if url.endswith("reactions.get"):
            polls["n"] += 1
            if polls["n"] == 3:
                fake.replies = [{"ts": "111.400", "user": "U1", "text": "승인합니다"}]
        return original(url, params=params, headers=headers, timeout=timeout)

    fake.get = get
    assert cli.main(["status", "--run-dir", str(run_dir), "--wait", "60"], session=fake) == 0
    assert polls["n"] == 3


def test_decide_rules():
    approve = [{"name": "white_check_mark", "users": [BOT, "U1"]}]
    assert approval.decide([], [], bot_user=BOT).status == "pending"
    assert approval.decide(approve, [], bot_user=BOT).by == ["U1"]
    # 봇 자신의 반응과 봇 메시지는 세지 않는다
    assert approval.decide([{"name": "white_check_mark", "users": [BOT]}], [], bot_user=BOT).status == "pending"
    assert approval.decide([], [{"user": "U9", "bot_id": "B1", "text": "승인"}], bot_user=BOT).status == "pending"
    # 승인자를 정하면 그 사람만 센다
    assert approval.decide(approve, [], bot_user=BOT, approvers=frozenset({"U2"})).status == "pending"
    # 답글은 "승인"만 적은 것만 승인으로 센다. 대화 중에 나온 "승인"은 세지 않는다
    assert approval.decide([], [{"user": "U1", "text": "승인합니다."}]).status == "approved"
    assert approval.decide([], [{"user": "U1", "text": "승인 전에 장면 2 다시 볼게요"}]).status == "pending"
    assert approval.decide([], [{"user": "U1", "text": "장면 2는 승인해도 될 듯"}]).status == "pending"
    assert approval.decide([], [{"user": "U1", "text": "수정해도 되나요?"}]).status == "pending"
    assert approval.decide([], [{"user": "U1", "text": "반려"}]).status == "rejected"
    rejected = approval.decide([{"name": "x", "users": ["U1"]}], [{"user": "U2", "text": "수정 장면 4 문구"}])
    assert rejected.status == "rejected" and rejected.feedback == ["장면 4 문구"]


def test_slack_errors_and_retry(monkeypatch):
    monkeypatch.setattr(slack.time, "sleep", lambda s: None)
    fake = FakeSlack()
    fake.statuses = [429]
    client = slack.Client("t", session=fake)
    assert client.post_message("C1", "hi")["ts"] == "111.222"
    assert fake.methods() == ["chat.postMessage", "chat.postMessage"]
    with pytest.raises(slack.SlackError, match="unknown_method"):
        client.call("nope", params={})


def test_missing_env_exits(run_dir, monkeypatch):
    monkeypatch.delenv("SLACK_BOT_TOKEN")
    with pytest.raises(SystemExit, match="SLACK_BOT_TOKEN"):
        cli.main(["send", "--run-dir", str(run_dir)], session=FakeSlack())


def test_message_escapes_and_truncates():
    sb = good_storyboard()
    sb.scenes[0].narration = "A < B & C > D"
    text = message.review_request(sb, {"issues": []}, None)
    assert "A &lt; B &amp; C &gt; D" in text
    sb.scenes[0].narration = "가" * 50000
    assert len(message.review_request(sb, {"issues": []}, None)) < 40000
