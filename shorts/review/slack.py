"""슬랙 Web API 최소 클라이언트(봇 토큰). 공개 주소가 필요한 인터랙티브 버튼 대신
반응·스레드 답글을 읽어 승인 여부를 판단하므로 서버 없이 돈다.

필요한 봇 권한(scope): chat:write, files:write, reactions:read,
channels:history(비공개 채널이면 groups:history). 봇을 검수 채널에 초대해 둔다.
"""
import os
import time
from dataclasses import dataclass
from pathlib import Path

import requests

API = "https://slack.com/api/"
RETRIES = 4


class SlackError(RuntimeError):
    pass


@dataclass
class Settings:
    token: str
    channel: str
    approvers: frozenset[str] = frozenset()

    @classmethod
    def from_env(cls) -> "Settings":
        token = os.getenv("SLACK_BOT_TOKEN", "").strip()
        channel = os.getenv("SLACK_REVIEW_CHANNEL", "").strip()
        missing = [n for n, v in (("SLACK_BOT_TOKEN", token), ("SLACK_REVIEW_CHANNEL", channel)) if not v]
        if missing:
            raise SlackError(f".env에 {', '.join(missing)}가 없습니다. (SLACK_REVIEW_CHANNEL은 채널 ID, 예: C0123456789)")
        approvers = frozenset(u.strip() for u in os.getenv("SLACK_APPROVERS", "").split(",") if u.strip())
        return cls(token=token, channel=channel, approvers=approvers)


class Client:
    def __init__(self, token: str, session=None):
        self.token = token
        self.session = session or requests.Session()

    def call(self, method: str, *, json=None, params=None) -> dict:
        headers = {"Authorization": f"Bearer {self.token}"}
        for attempt in range(RETRIES + 1):
            if json is not None:
                r = self.session.post(API + method, json=json, headers=headers, timeout=30)
            else:
                r = self.session.get(API + method, params=params, headers=headers, timeout=30)
            if r.status_code == 429 and attempt < RETRIES:
                time.sleep(float(r.headers.get("Retry-After", 2 ** attempt)))
                continue
            if r.status_code >= 500 and attempt < RETRIES:
                time.sleep(2 ** attempt)
                continue
            break
        if r.status_code != 200:
            raise SlackError(f"{method}: HTTP {r.status_code}")
        data = r.json()
        if not data.get("ok"):
            raise SlackError(f"{method}: {data.get('error', 'unknown_error')}{_hint(data.get('error'))}")
        return data

    # ── 보내기 ──
    def post_message(self, channel: str, text: str, thread_ts: str | None = None) -> dict:
        body = {"channel": channel, "text": text, "unfurl_links": False, "unfurl_media": False}
        if thread_ts:
            body["thread_ts"] = thread_ts
        return self.call("chat.postMessage", json=body)

    def upload_file(self, channel: str, path: Path, *, title: str, comment: str = "",
                    thread_ts: str | None = None) -> str:
        """files.upload(지원 종료) 대신 외부 업로드 두 단계를 쓴다. 파일 ID를 돌려준다."""
        data = path.read_bytes()
        ticket = self.call("files.getUploadURLExternal",
                           params={"filename": path.name, "length": len(data)})
        r = self.session.post(ticket["upload_url"], data=data, timeout=600)
        if r.status_code != 200:
            raise SlackError(f"파일 올리기 실패: HTTP {r.status_code}")
        body = {"files": [{"id": ticket["file_id"], "title": title}], "channel_id": channel}
        if comment:
            body["initial_comment"] = comment
        if thread_ts:
            body["thread_ts"] = thread_ts
        self.call("files.completeUploadExternal", json=body)
        return ticket["file_id"]

    # ── 읽기 ──
    def bot_user_id(self) -> str:
        return self.call("auth.test", params={})["user_id"]

    def reactions(self, channel: str, ts: str) -> list[dict]:
        data = self.call("reactions.get", params={"channel": channel, "timestamp": ts, "full": "true"})
        return data.get("message", {}).get("reactions", [])

    def replies(self, channel: str, ts: str) -> list[dict]:
        out, cursor = [], None
        while True:
            params = {"channel": channel, "ts": ts, "limit": 200}
            if cursor:
                params["cursor"] = cursor
            data = self.call("conversations.replies", params=params)
            out += [m for m in data.get("messages", []) if m.get("ts") != ts]
            cursor = data.get("response_metadata", {}).get("next_cursor")
            if not cursor:
                return out

    def permalink(self, channel: str, ts: str) -> str:
        try:
            return self.call("chat.getPermalink", params={"channel": channel, "message_ts": ts})["permalink"]
        except SlackError:
            return ""


def _hint(error: str | None) -> str:
    return {
        "not_in_channel": " (봇을 검수 채널에 초대하세요)",
        "channel_not_found": " (SLACK_REVIEW_CHANNEL에 채널 이름 대신 채널 ID를 넣으세요)",
        "missing_scope": " (봇 권한을 확인하세요: chat:write, files:write, reactions:read, channels:history)",
        "invalid_auth": " (SLACK_BOT_TOKEN을 확인하세요)",
        "not_authed": " (SLACK_BOT_TOKEN을 확인하세요)",
    }.get(error or "", "")
