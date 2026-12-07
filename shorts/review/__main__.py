"""6단계 검수·전달(Gmail).

    python -m shorts.review send --run-dir .local/runs/<폴더>               # 스토리보드를 메일로 보낸다
    python -m shorts.review send --run-dir .local/runs/<폴더> --dry-run     # 보낼 본문만 출력
    python -m shorts.review status --run-dir .local/runs/<폴더>             # 답장을 읽어 승인 여부 확인
    python -m shorts.review status --run-dir .local/runs/<폴더> --wait 60   # 결정이 날 때까지 최대 60분 기다림
    python -m shorts.review deliver --run-dir .local/runs/<폴더>            # 승인된 영상(video.mp4)을 같은 스레드로 보낸다
    python -m shorts.review deliver --run-dir .local/runs/<폴더> --link URL # 첨부 대신 링크(18MB 넘는 영상)

순서: shorts.pipeline → review send → (메일 답장 "승인") → review status → shorts.voice → npm run render → review deliver.
음성·렌더 단계는 승인된 스토리보드에서만 돈다(approval.json). 끝나면 0, 대기·반려는 2, 오류는 1.
"""
import argparse
import json
import sys
import time
from pathlib import Path

from shorts.pipeline.schemas import Critique, MessagePlan, SourceDoc, Storyboard

from . import approval, mail, message

POLL_SECONDS = 60
EXIT_WAITING = 2


def _read(run_dir: Path, name: str) -> dict | None:
    path = run_dir / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _storyboard(run_dir: Path) -> Storyboard:
    path = run_dir / "storyboard.json"
    if not path.exists():
        sys.exit(f"❌ {path}가 없습니다. 먼저 python -m shorts.pipeline 을 실행하세요.")
    return Storyboard.model_validate_json(path.read_text(encoding="utf-8"))


def _settings() -> mail.Settings:
    try:
        return mail.Settings.from_env()
    except mail.MailError as e:
        sys.exit(f"❌ {e}")


def _summary(state: dict) -> dict:
    return {k: state.get(k) for k in ("status", "message_id", "sent_at", "decided_at", "decided_by", "feedback")}


def cmd_send(args, io) -> int:
    run_dir = args.run_dir
    storyboard = _storyboard(run_dir)
    verify = _read(run_dir, "verify.json")
    if verify is None:
        sys.exit(f"❌ {run_dir / 'verify.json'}가 없습니다. shorts.pipeline 을 끝까지 실행하세요.")
    if not verify.get("ok") and not args.force:
        print("❌ 원문 대조 검사에 오류가 있어 보내지 않습니다. review.md를 보고 고친 뒤 다시 실행하세요"
              " (그래도 보내려면 --force).")
        return 1
    source = _read(run_dir, "source.json")
    source = SourceDoc(**source) if source else None
    plan = _read(run_dir, "plan.json")
    plan = MessagePlan(**plan) if plan else None
    critique = _read(run_dir, "critique.json")
    critique = Critique(**critique) if critique else None

    if args.dry_run:
        print(message.review_body(storyboard, verify, source, plan, critique))
        return 0
    old = approval.load(run_dir)
    same = bool(old) and old.get("storyboard_sha256") == approval.fingerprint(run_dir)
    if same and old.get("status") in ("pending", "approved") and not args.force:
        label = "이미 승인됐습니다" if old["status"] == "approved" else "답장을 기다리는 중입니다"
        print(f"ℹ️ 같은 스토리보드를 이미 보냈고 {label}. (다시 보내려면 --force)")
        return 0 if old["status"] == "approved" else EXIT_WAITING

    settings = _settings()
    msg = message.review_request(settings, storyboard, verify, source, run_dir / "review.md", plan, critique)
    try:
        mail.send(settings, msg, io.get("smtp"))
    except mail.MailError as e:
        sys.exit(f"❌ {e}")
    approval.save(run_dir, {
        "status": "pending",
        "storyboard_sha256": approval.fingerprint(run_dir),
        "message_id": msg["Message-ID"], "subject": msg["Subject"], "to": settings.to,
        "sent_at": approval.now(),
        "history": (old or {}).get("history", []) + ([_summary(old)] if old else []),
    })
    print(f"📨 검수 메일을 보냈습니다: {', '.join(settings.to)}")
    print("   답장 첫 줄에 '승인' 또는 '반려: 고칠 내용'을 적으면 됩니다.")
    print(f"   확인: python -m shorts.review status --run-dir {run_dir}")
    return EXIT_WAITING


def _refresh(run_dir: Path, state: dict, settings: mail.Settings, mailbox) -> dict:
    replies = [approval.Reply(mail.sender(m), mail.reply_text(m))
               for m in mailbox.thread(state["message_id"])
               if not m.get(mail.MARK_HEADER) and m.get("Message-ID") != state["message_id"]]
    decision = approval.decide(replies, settings.approvers)
    if decision.status != state.get("status") or decision.feedback != state.get("feedback", []):
        state.update(status=decision.status, decided_by=decision.by, feedback=decision.feedback,
                     decided_at=approval.now() if decision.status != "pending" else None)
        approval.save(run_dir, state)
    return state


def cmd_status(args, io) -> int:
    run_dir = args.run_dir
    state = approval.load(run_dir)
    if state is None:
        print("ℹ️ 아직 보내지 않았습니다. python -m shorts.review send 를 먼저 실행하세요.")
        return 1
    if state.get("storyboard_sha256") != approval.fingerprint(run_dir):
        print("⚠️ 보낸 뒤 storyboard.json이 바뀌었습니다. 다시 send 하세요.")
        return 1
    settings = _settings()
    mailbox = io.get("mailbox") or mail.Mailbox(settings, io.get("imap"))
    deadline = time.monotonic() + args.wait * 60
    while True:
        try:
            state = _refresh(run_dir, state, settings, mailbox)
        except mail.MailError as e:
            sys.exit(f"❌ {e}")
        if state["status"] != "pending" or time.monotonic() >= deadline:
            break
        time.sleep(POLL_SECONDS)

    if state["status"] == "approved":
        print(f"✅ 승인됨 ({', '.join(state.get('decided_by', []))}). 다음: python -m shorts.voice --run-dir {run_dir}")
        return 0
    if state["status"] == "rejected":
        print("❌ 반려됨. 수정 요청:")
        for f in state.get("feedback") or ["(내용 없음, 메일 스레드를 보세요)"]:
            print(f"   - {f}")
        print(f"   고친 뒤: python -m shorts.pipeline --run-dir {run_dir} --from storyboard → review send")
        return EXIT_WAITING
    print(f"⏳ 답장 대기 중 ({', '.join(state.get('to', []))}).")
    return EXIT_WAITING


def cmd_deliver(args, io) -> int:
    run_dir = args.run_dir
    ok, reason = approval.check(run_dir)
    if not ok:
        sys.exit(f"❌ {reason}")
    video = run_dir / "video.mp4"
    if not video.exists():
        sys.exit(f"❌ {video}가 없습니다. 먼저 cd shorts/video && npm run render -- --run-dir ... 를 실행하세요.")
    if not args.link and video.stat().st_size > message.MAX_ATTACHMENT_BYTES:
        sys.exit(f"❌ 영상이 {video.stat().st_size / 1024 / 1024:.0f}MB라 메일에 붙일 수 없습니다"
                 f"(최대 {message.MAX_ATTACHMENT_BYTES // 1024 // 1024}MB). "
                 "드라이브 등에 올린 뒤 --link <주소>로 보내세요.")
    state = approval.load(run_dir)
    settings = _settings()
    msg = message.delivery(settings, _storyboard(run_dir), state, _read(run_dir, "voice.json"), video, args.link)
    try:
        mail.send(settings, msg, io.get("smtp"))
    except mail.MailError as e:
        sys.exit(f"❌ {e}")
    state["delivered"] = state.get("delivered", []) + [
        {"at": approval.now(), "file": video.name, "bytes": video.stat().st_size, "link": args.link or None}]
    approval.save(run_dir, state)
    print(f"📦 영상을 검수 메일 스레드로 보냈습니다: {', '.join(settings.to)}")
    return 0


def main(argv=None, io=None) -> int:
    """io: 테스트용 주입. {"smtp": SMTP 팩토리, "imap": IMAP 팩토리, "mailbox": thread()를 가진 객체}"""
    p = argparse.ArgumentParser(prog="python -m shorts.review", description="스토리보드 메일 승인과 결과 전달")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send", help="스토리보드를 메일로 보내 승인 요청")
    s.add_argument("--dry-run", action="store_true", help="보낼 본문만 출력")
    s.add_argument("--force", action="store_true", help="검사 오류가 있거나 이미 보냈어도 보낸다")
    st = sub.add_parser("status", help="답장을 읽어 approval.json에 적는다")
    st.add_argument("--wait", type=float, default=0, help="결정이 날 때까지 기다릴 최대 분")
    d = sub.add_parser("deliver", help="승인된 영상을 검수 메일 스레드로 보낸다")
    d.add_argument("--link", default="", help="첨부 대신 넣을 영상 주소(18MB 넘을 때)")
    for sp in sub.choices.values():
        sp.add_argument("--run-dir", type=Path, required=True)
    args = p.parse_args(argv)
    return {"send": cmd_send, "status": cmd_status, "deliver": cmd_deliver}[args.cmd](args, io or {})


if __name__ == "__main__":
    sys.exit(main())
