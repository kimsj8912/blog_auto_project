"""검수용 보고서(마크다운). 스토리보드 승인자가 원문 근거와 같이 읽는다."""
from .schemas import Analysis, Critique, MessagePlan, Perspective, SourceDoc, Storyboard
from .verify import Report

_LEVEL_LABEL = {"error": "오류", "warning": "경고", "check": "사람 확인"}


def render(source: SourceDoc, analysis: Analysis, perspective: Perspective,
           storyboard: Storyboard, report: Report, perspective_origin: str,
           plan: MessagePlan | None = None, critique: Critique | None = None) -> str:
    claims = {c.id: c for c in analysis.claims}
    numbers = {n.id: n for n in analysis.numbers}
    interps = {i.id: i for i in perspective.interpretations}

    status = "검사 통과, 사람 검수 대기" if report.ok else f"오류 {len(report.errors)}건, 수정 필요"
    out = [
        f"# 스토리보드 검수: {storyboard.title}",
        "",
        f"- 원문: {source.title} ({source.origin})",
        f"- 관점: {perspective_origin}",
        f"- 예상 길이: 약 {report.estimated_seconds:.0f}초, 장면 {len(storyboard.scenes)}개",
        f"- 상태: **{status}**",
        "",
        "> 기계 검사는 인용·숫자·표기·길이·해석 표시만 봅니다. 의미가 원문과 같은지는 사람이 확인해야 합니다.",
        "",
    ]

    out += glance(storyboard, plan, critique, md=True)

    if report.issues:
        out += ["## 검사 결과", "", "| 수준 | 위치 | 내용 |", "|---|---|---|"]
        order = {"error": 0, "warning": 1, "check": 2}
        for i in sorted(report.issues, key=lambda i: order[i.level]):
            out.append(f"| {_LEVEL_LABEL[i.level]} | {i.where} | {_cell(i.message)} |")
        out.append("")

    out += ["## 장면", ""]
    for s in storyboard.scenes:
        out += [f"### {s.index}. {s.purpose}", "", f"**내레이션** {s.narration}", ""]
        if s.on_screen_text:
            out.append("**화면**")
            out += [f"- {line}" for line in s.on_screen_text]
            out.append("")
        out += [f"**연출** {s.visual_intent}", ""]
        for cid in s.claim_ids:
            if c := claims.get(cid):
                out.append(f"- 근거 {cid}: {c.statement}")
                out.append(f"  > {c.quote}")
        for sn in s.numbers:
            src = numbers.get(sn.source_number_id)
            if src:
                note = f" · 설정: {src.setting}" if src.setting else ""
                tag = " · 예시값" if src.is_illustrative or sn.is_illustrative else ""
                out.append(f"- 숫자 {sn.display} ← {src.id} {src.value}: {src.meaning}{note}{tag}")
                out.append(f"  > {src.quote}")
            else:
                out.append(f"- 숫자 {sn.display}: 원문 출처 없음{' (예시값)' if sn.is_illustrative else ''}")
        for iid in s.interpretation_ids:
            if i := interps.get(iid):
                out.append(f"- 우리 해석 {iid}: {i.text} (근거 {', '.join(i.based_on)})")
        out.append("")

    if analysis.caveats:
        out += ["## 원문이 밝힌 한계·오해하기 쉬운 지점", ""]
        out += [f"- {c}" for c in analysis.caveats]
        out.append("")
    return "\n".join(out)


def glance(storyboard: Storyboard, plan: MessagePlan | None, critique: Critique | None,
           md: bool = False) -> list[str]:
    """한눈에 보기: 주제·후킹·엔딩을 한 줄씩. 검수자가 장면을 읽기 전에 판단할 수 있게 한다."""
    scenes = storyboard.scenes
    if not scenes:
        return []
    rows = []
    if plan:
        rows.append(("핵심 메시지", plan.thesis))
    rows.append(("후킹", f"{scenes[0].narration} / 화면: {scenes[0].on_screen_text[0] if scenes[0].on_screen_text else ''}"))
    rows.append(("엔딩", scenes[-1].narration))
    if critique:
        rows.append(("자체 평가", f"주제 {critique.clarity_score}/5 · 후킹 {critique.hook_score}/5 · "
                                f"엔딩 {critique.ending_score}/5 (AI가 매긴 점수)"))
        rows.append(("AI가 본 주제", critique.topic_in_one_sentence))
    if md:
        out = ["## 한눈에", ""] + [f"- **{k}**: {v}" for k, v in rows]
        if critique and critique.feedback:
            out += ["- **평가 메모**"] + [f"  - {f}" for f in critique.feedback]
        if plan and len(plan.hook_candidates) > 1:
            out += ["", "<details><summary>후킹 후보</summary>", ""]
            out += [f"{i}. [{h.pattern}] {h.narration} / {h.screen_text}{' ← 선택' if i == plan.chosen_hook else ''}"
                    for i, h in enumerate(plan.hook_candidates)]
            out += ["", f"고른 이유: {plan.chosen_reason}", "", "</details>"]
        return out + [""]
    return [f"{k}: {v}" for k, v in rows]


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")
