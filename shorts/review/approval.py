"""승인 상태(<run-dir>/approval.json)와 판정 규칙.

승인은 보낸 순간의 storyboard.json에 묶인다(sha256). 승인 뒤 스토리보드를 고치면 승인이 풀려
음성·렌더 단계가 멈추고, 다시 보내 승인받아야 한다.

판정(스토리보드 메시지 기준):
- 승인: 메시지에 ✅ 반응, 또는 스레드에 "승인"(·"승인합니다")만 적은 답글
- 반려: 메시지에 ❌ 반응, 또는 스레드에 "반려: …"·"수정 …"으로 시작하는 답글(뒤에 적은 내용이 수정 요청)
- 둘 다 있으면 반려가 이긴다. 승인자(SLACK_APPROVERS)를 정했으면 그 사람 것만 센다. 봇 자신은 세지 않는다.
"""
import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

FILE = "approval.json"
APPROVE_REACTIONS = {"white_check_mark", "heavy_check_mark"}
REJECT_REACTIONS = {"x", "no_entry"}
# 답글은 짧게 딱 잘라 쓴 것만 센다: "승인", "승인합니다." / "반려: 장면 3 숫자", "수정 요청 장면 2 문구"
_APPROVE_TEXT = re.compile(r"^\s*승인(합니다|해요|할게요|함)?\s*[.!]*\s*$")
_REJECT_TEXT = re.compile(r"^\s*(반려|수정)(\s*요청)?(\s*[:：]\s*|\s+|$)")


def fingerprint(run_dir: Path) -> str:
    return hashlib.sha256((run_dir / "storyboard.json").read_bytes()).hexdigest()


def load(run_dir: Path) -> dict | None:
    path = run_dir / FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def save(run_dir: Path, state: dict) -> None:
    (run_dir / FILE).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def check(run_dir: Path) -> tuple[bool, str]:
    """음성·렌더 단계 앞에서 부른다. (승인됐는지, 아니면 이유)."""
    state = load(run_dir)
    if state is None:
        return False, "스토리보드 승인 기록이 없습니다. python -m shorts.review send 로 슬랙에 보내 승인받으세요."
    if state.get("status") != "approved":
        label = {"pending": "승인 대기 중", "rejected": "반려됨"}.get(state.get("status"), state.get("status"))
        return False, f"스토리보드가 {label}입니다. python -m shorts.review status 로 확인하세요."
    if not (run_dir / "storyboard.json").exists() or state.get("storyboard_sha256") != fingerprint(run_dir):
        return False, "승인 뒤 storyboard.json이 바뀌었습니다. 다시 보내 승인받으세요."
    return True, ""


@dataclass
class Decision:
    status: str  # pending | approved | rejected
    by: list[str] = field(default_factory=list)
    feedback: list[str] = field(default_factory=list)


def decide(reactions: list[dict], replies: list[dict], *, bot_user: str = "",
           approvers: frozenset[str] = frozenset()) -> Decision:
    def counts(user: str) -> bool:
        return bool(user) and user != bot_user and (not approvers or user in approvers)

    approved, rejected, feedback = [], [], []
    for r in reactions:
        users = [u for u in r.get("users", []) if counts(u)]
        if r.get("name") in APPROVE_REACTIONS:
            approved += users
        elif r.get("name") in REJECT_REACTIONS:
            rejected += users
    for m in replies:
        user, text = m.get("user", ""), m.get("text", "")
        if m.get("bot_id") or not counts(user):
            continue
        if rm := _REJECT_TEXT.match(text):
            rejected.append(user)
            if rest := text[rm.end():].strip():
                feedback.append(rest)
        elif _APPROVE_TEXT.match(text):
            approved.append(user)

    if rejected:
        return Decision("rejected", sorted(set(rejected)), feedback)
    if approved:
        return Decision("approved", sorted(set(approved)))
    return Decision("pending")
