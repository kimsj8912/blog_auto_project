"""승인 상태(<run-dir>/approval.json)와 판정 규칙.

승인은 보낸 순간의 storyboard.json에 묶인다(sha256). 승인 뒤 스토리보드를 고치면 승인이 풀려
음성·렌더 단계가 멈추고, 다시 보내 승인받아야 한다.

판정(검수 메일 스레드의 답장 기준):
- 승인: 답장 첫 줄이 "승인"(·"승인합니다")
- 반려: 답장 첫 줄이 "반려: …"·"수정 …"으로 시작. 뒤에 적은 내용(다음 줄까지)이 수정 요청
- 둘 다 있으면 반려가 이긴다. 승인자 주소(REVIEW_APPROVERS, 없으면 받는 사람과 보내는 계정)가 보낸 답장만 센다.
"""
import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

FILE = "approval.json"
# 답장 첫 줄은 짧게 딱 잘라 쓴 것만 센다: "승인", "승인합니다." / "반려: 장면 3 숫자", "수정 요청 장면 2 문구"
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
        return False, "스토리보드 승인 기록이 없습니다. python -m shorts.review send 로 메일을 보내 승인받으세요."
    if state.get("status") != "approved":
        label = {"pending": "승인 대기 중", "rejected": "반려됨"}.get(state.get("status"), state.get("status"))
        return False, f"스토리보드가 {label}입니다. python -m shorts.review status 로 확인하세요."
    if not (run_dir / "storyboard.json").exists() or state.get("storyboard_sha256") != fingerprint(run_dir):
        return False, "승인 뒤 storyboard.json이 바뀌었습니다. 다시 보내 승인받으세요."
    return True, ""


@dataclass
class Reply:
    sender: str
    text: str  # 인용을 뺀, 새로 쓴 부분


@dataclass
class Decision:
    status: str  # pending | approved | rejected
    by: list[str] = field(default_factory=list)
    feedback: list[str] = field(default_factory=list)


def decide(replies: list[Reply], approvers: frozenset[str]) -> Decision:
    approved, rejected, feedback = [], [], []
    for r in replies:
        if r.sender.lower() not in approvers:
            continue
        first, _, rest = r.text.strip().partition("\n")
        if rm := _REJECT_TEXT.match(first):
            rejected.append(r.sender)
            note = "\n".join(x for x in (first[rm.end():].strip(), rest.strip()) if x)
            if note:
                feedback.append(note)
        elif _APPROVE_TEXT.match(first):
            approved.append(r.sender)

    if rejected:
        return Decision("rejected", sorted(set(rejected)), feedback)
    if approved:
        return Decision("approved", sorted(set(approved)))
    return Decision("pending")
