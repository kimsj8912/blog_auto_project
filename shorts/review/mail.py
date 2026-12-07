"""Gmail 보내기(SMTP)와 답장 읽기(IMAP). 블로그 알림(main.py)과 같은 계정·앱 비밀번호를 쓴다.

환경 변수
- GMAIL_ADDRESS, GMAIL_APP_PASSWORD: 보내는 계정과 앱 비밀번호(main.py와 같음)
- REVIEW_EMAIL_TO: 검수 메일 받는 사람(쉼표로 여러 명). 없으면 NOTIFY_EMAIL_TO, 그것도 없으면 보내는 계정
- REVIEW_APPROVERS: 승인 답장을 인정할 주소(쉼표). 없으면 받는 사람과 보내는 계정
"""
import email
import imaplib
import os
import re
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from email.policy import default as default_policy
from email.utils import getaddresses

from dotenv import load_dotenv

load_dotenv()  # 로컬 실행은 .env에서 읽는다(typecast.py·gemini_client.py와 같음)

SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 465
IMAP_HOST, IMAP_PORT = "imap.gmail.com", 993
# 우리가 보낸 메일 표시. 스레드를 읽을 때 이 메일은 답장으로 세지 않는다.
MARK_HEADER = "X-Shorts-Review"


class MailError(RuntimeError):
    pass


def _addresses(value: str) -> list[str]:
    return [a.lower() for _, a in getaddresses([value or ""]) if a]


@dataclass
class Settings:
    address: str
    password: str
    to: list[str]
    approvers: frozenset[str]

    @classmethod
    def from_env(cls) -> "Settings":
        address = os.getenv("GMAIL_ADDRESS", "").strip()
        password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
        missing = [n for n, v in (("GMAIL_ADDRESS", address), ("GMAIL_APP_PASSWORD", password)) if not v]
        if missing:
            raise MailError(f".env에 {', '.join(missing)}가 없습니다. (main.py 알림 메일과 같은 값)")
        to = _addresses(os.getenv("REVIEW_EMAIL_TO") or os.getenv("NOTIFY_EMAIL_TO") or address)
        approvers = _addresses(os.getenv("REVIEW_APPROVERS", "")) or [*to, address.lower()]
        return cls(address=address, password=password, to=to, approvers=frozenset(approvers))


def send(settings: Settings, msg: EmailMessage, smtp_factory=None) -> None:
    factory = smtp_factory or (lambda: smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=60))
    try:
        with factory() as smtp:
            smtp.login(settings.address, settings.password)
            smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise MailError("Gmail 로그인 실패. GMAIL_APP_PASSWORD(앱 비밀번호)를 확인하세요.") from e
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(f"메일 보내기 실패: {e}") from e


# ── 답장 읽기 ─────────────────────────────────────────


_LIST_RE = re.compile(r'\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$')


class Mailbox:
    """Gmail IMAP. 보낸 메일의 Message-ID로 스레드(X-GM-THRID)를 찾아 그 스레드의 메일을 전부 읽는다.
    본인에게 보내고 본인이 답장해도 잡히도록 받은편지함이 아니라 전체보관함에서 찾는다."""

    def __init__(self, settings: Settings, imap_factory=None):
        self.settings = settings
        self.factory = imap_factory or (lambda: imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=60))

    def thread(self, message_id: str) -> list[EmailMessage]:
        try:
            conn = self.factory()
            try:
                conn.login(self.settings.address, self.settings.password)
                conn.select(self._all_mail(conn), readonly=True)
                mid = message_id.strip("<>")
                uids = self._uid_search(conn, "X-GM-RAW", f'"rfc822msgid:{mid}"')
                if not uids:
                    return []
                typ, data = conn.uid("FETCH", uids[0], "(X-GM-THRID)")
                m = re.search(rb"X-GM-THRID (\d+)", b" ".join(d if isinstance(d, bytes) else d[0] for d in data if d))
                if typ != "OK" or not m:
                    raise MailError("메일 스레드를 찾지 못했습니다.")
                out = []
                for uid in self._uid_search(conn, "X-GM-THRID", m.group(1).decode()):
                    typ, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
                    raw = next((d[1] for d in data if isinstance(d, tuple)), None)
                    if typ == "OK" and raw:
                        out.append(email.message_from_bytes(raw, policy=default_policy))
                return out
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass
        except imaplib.IMAP4.error as e:
            raise MailError(f"IMAP 오류: {e} (Gmail 설정에서 IMAP 사용을 확인하세요)") from e
        except OSError as e:
            raise MailError(f"IMAP 연결 실패: {e}") from e

    @staticmethod
    def _all_mail(conn) -> str:
        """전체보관함 이름은 언어마다 달라서(예: [Gmail]/전체보관함) \\All 표시로 찾는다."""
        typ, data = conn.list()
        for line in data or []:
            text = line.decode() if isinstance(line, bytes) else str(line)
            m = _LIST_RE.match(text)
            if m and "\\All" in m.group("flags"):
                return m.group("name")
        return "INBOX"

    @staticmethod
    def _uid_search(conn, *criteria) -> list[bytes]:
        typ, data = conn.uid("SEARCH", *criteria)
        if typ != "OK":
            raise MailError(f"IMAP 검색 실패: {criteria[0]}")
        return (data[0] or b"").split()


# ── 답장 본문 ─────────────────────────────────────────

# 답장 아래 붙는 인용 머리말: "On Mon, ... wrote:", "2026년 12월 7일 (월) 오후 5:26, ...님이 작성:"
_QUOTE_HEAD = re.compile(r"^(On .+wrote:|.*님이 작성:|-{2,} ?Original Message ?-{2,}|-{5,})\s*$", re.I)


def reply_text(msg: EmailMessage) -> str:
    """답장에서 새로 쓴 부분만. 인용된 원문(> 줄, 'wrote:' 아래)은 뺀다."""
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = part.get_content()
    if part.get_content_type() == "text/html":
        text = re.sub(r"<(br|/p|/div)[^>]*>", "\n", text, flags=re.I)
        text = re.sub(r"<blockquote.*", "", text, flags=re.I | re.S)
        text = re.sub(r"<[^>]+>", "", text)
    lines = []
    for line in text.splitlines():
        if _QUOTE_HEAD.match(line.strip()):
            break
        if line.lstrip().startswith(">"):
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def sender(msg: EmailMessage) -> str:
    found = _addresses(str(msg.get("From", "")))
    return found[0] if found else ""
