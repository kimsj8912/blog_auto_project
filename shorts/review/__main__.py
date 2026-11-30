"""6단계 검수·전달.

    python -m shorts.review send --run-dir .local/runs/<폴더>               # 스토리보드를 슬랙으로 보낸다
    python -m shorts.review send --run-dir .local/runs/<폴더> --dry-run     # 보낼 문구만 출력
    python -m shorts.review status --run-dir .local/runs/<폴더>             # 승인 여부 확인
    python -m shorts.review status --run-dir .local/runs/<폴더> --wait 60   # 결정이 날 때까지 최대 60분 기다림
    python -m shorts.review deliver --run-dir .local/runs/<폴더>            # 승인된 영상(video.mp4)을 스레드에 올린다

순서: shorts.pipeline → review send → (슬랙에서 승인) → shorts.voice → npm run render → review deliver.
음성·렌더 단계는 승인된 스토리보드에서만 돈다(approval.json). 끝나면 0, 대기·반려는 2, 오류는 1.
"""
import argparse
import json
import sys
import time
from pathlib import Path

from shorts.pipeline.schemas import SourceDoc, Storyboard

from . import approval, message, slack

POLL_SECONDS = 30
EXIT_WAITING = 2


def _read(run_dir: Path, name: str) -> dict | None:
    path = run_dir / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _storyboard(run_dir: Path) -> Storyboard:
    path = run_dir / "storyboard.json"
    if not path.exists():
        sys.exit(f"❌ {path}가 없습니다. 먼저 python -m shorts.pipeline 을 실행하세요.")
    return Storyboard.model_validate_json(path.read_text(encoding="utf-8"))


def _client(session) -> tuple[slack.Settings, slack.Client]:
    try:
        settings = slack.Settings.from_env()
    except slack.SlackError as e:
        sys.exit(f"❌ {e}")
    return settings, slack.Client(settings.token, session=session)


def cmd_send(args, session) -> int:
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
    text = message.review_request(storyboard, verify, SourceDoc(**source) if source else None)

    if args.dry_run:
        print(text)
        return 0
    old = approval.load(run_dir)
    same = bool(old) and old.get("storyboard_sha256") == approval.fingerprint(run_dir)
    if same and old.get("status") in ("pending", "approved") and not args.force:
        label = "이미 승인됐습니다" if old["status"] == "approved" else "승인 대기 중입니다"
        print(f"ℹ️ 같은 스토리보드를 이미 보냈고 {label}. {old.get('permalink', '')} (다시 보내려면 --force)")
        return 0 if old["status"] == "approved" else EXIT_WAITING

    settings, client = _client(session)
    try:
        posted = client.post_message(settings.channel, text)
        channel, ts = posted["channel"], posted["ts"]
        if (run_dir / "review.md").exists():
            client.upload_file(channel, run_dir / "review.md", title=f"review.md · {storyboard.title}",
                               thread_ts=ts)
        link = client.permalink(channel, ts)
    except slack.SlackError as e:
        sys.exit(f"❌ 슬랙 전송 실패: {e}")
    approval.save(run_dir, {
        "status": "pending",
        "storyboard_sha256": approval.fingerprint(run_dir),
        "channel": channel, "ts": ts, "permalink": link,
        "sent_at": approval.now(),
        "history": (old or {}).get("history", []) + ([_summary(old)] if old else []),
    })
    print(f"📨 슬랙으로 보냈습니다. {link}")
    print(f"   승인 뒤: python -m shorts.review status --run-dir {run_dir}")
    return EXIT_WAITING


def _summary(state: dict) -> dict:
    return {k: state.get(k) for k in ("status", "ts", "sent_at", "decided_at", "decided_by", "feedback")}


def _refresh(run_dir: Path, state: dict, settings: slack.Settings, client: slack.Client) -> dict:
    channel, ts = state["channel"], state["ts"]
    decision = approval.decide(client.reactions(channel, ts), client.replies(channel, ts),
                               bot_user=client.bot_user_id(), approvers=settings.approvers)
    if decision.status != state.get("status") or decision.feedback != state.get("feedback", []):
        state.update(status=decision.status, decided_by=decision.by, feedback=decision.feedback,
                     decided_at=approval.now() if decision.status != "pending" else None)
        approval.save(run_dir, state)
    return state


def cmd_status(args, session) -> int:
    run_dir = args.run_dir
    state = approval.load(run_dir)
    if state is None:
        print("ℹ️ 아직 보내지 않았습니다. python -m shorts.review send 를 먼저 실행하세요.")
        return 1
    if state.get("storyboard_sha256") != approval.fingerprint(run_dir):
        print("⚠️ 보낸 뒤 storyboard.json이 바뀌었습니다. 다시 send 하세요.")
        return 1
    settings, client = _client(session)
    deadline = time.monotonic() + args.wait * 60
    while True:
        try:
            state = _refresh(run_dir, state, settings, client)
        except slack.SlackError as e:
            sys.exit(f"❌ 슬랙 확인 실패: {e}")
        if state["status"] != "pending" or time.monotonic() >= deadline:
            break
        time.sleep(POLL_SECONDS)

    if state["status"] == "approved":
        print(f"✅ 승인됨 ({', '.join(state.get('decided_by', []))}). 다음: python -m shorts.voice --run-dir {run_dir}")
        return 0
    if state["status"] == "rejected":
        print("❌ 반려됨. 수정 요청:")
        for f in state.get("feedback") or ["(내용 없음, 스레드를 보세요)"]:
            print(f"   - {f}")
        print(f"   고친 뒤: python -m shorts.pipeline --run-dir {run_dir} --from storyboard → review send")
        return EXIT_WAITING
    print(f"⏳ 승인 대기 중. {state.get('permalink', '')}")
    return EXIT_WAITING


def cmd_deliver(args, session) -> int:
    run_dir = args.run_dir
    ok, reason = approval.check(run_dir)
    if not ok:
        sys.exit(f"❌ {reason}")
    video = run_dir / "video.mp4"
    if not video.exists():
        sys.exit(f"❌ {video}가 없습니다. 먼저 cd shorts/video && npm run render -- --run-dir ... 를 실행하세요.")
    state = approval.load(run_dir)
    storyboard = _storyboard(run_dir)
    settings, client = _client(session)
    try:
        client.upload_file(state["channel"], video, title=f"{storyboard.title}.mp4",
                           comment=message.delivery(storyboard, _read(run_dir, "voice.json")),
                           thread_ts=state["ts"])
    except slack.SlackError as e:
        sys.exit(f"❌ 슬랙 전달 실패: {e}")
    state["delivered"] = state.get("delivered", []) + [
        {"at": approval.now(), "file": video.name, "bytes": video.stat().st_size}]
    approval.save(run_dir, state)
    print(f"📦 영상을 검수 스레드에 올렸습니다. {state.get('permalink', '')}")
    return 0


def main(argv=None, session=None) -> int:
    p = argparse.ArgumentParser(prog="python -m shorts.review", description="스토리보드 슬랙 승인과 결과 전달")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send", help="스토리보드를 슬랙으로 보내 승인 요청")
    s.add_argument("--dry-run", action="store_true", help="보낼 문구만 출력")
    s.add_argument("--force", action="store_true", help="검사 오류가 있거나 이미 보냈어도 보낸다")
    st = sub.add_parser("status", help="슬랙에서 승인 여부를 읽어 approval.json에 적는다")
    st.add_argument("--wait", type=float, default=0, help="결정이 날 때까지 기다릴 최대 분")
    sub.add_parser("deliver", help="승인된 영상을 검수 스레드에 올린다")
    for sp in sub.choices.values():
        sp.add_argument("--run-dir", type=Path, required=True)
    args = p.parse_args(argv)
    return {"send": cmd_send, "status": cmd_status, "deliver": cmd_deliver}[args.cmd](args, session)


if __name__ == "__main__":
    sys.exit(main())
