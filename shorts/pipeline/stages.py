"""대본 단계: 분석 → 관점 해석 → 메시지 설계 → 스토리보드 → 자체 평가. 각 단계는 Gemini 구조화 출력을 쓴다."""
from pathlib import Path

import gemini_client

from . import timing
from .schemas import Analysis, Critique, MessagePlan, Perspective, SourceDoc, Storyboard

# 관점 가이드는 공개 레포에 올리지 않는다. 없으면 중립 해설로 동작한다.
DEFAULT_PERSPECTIVE_PATH = Path(".local/perspective.md")
NEUTRAL_PERSPECTIVE = (
    "특정 회사·브랜드 관점 없이, 한국의 IT 실무자와 취업 준비생이 이 내용을 "
    "자기 일과 진로에 어떻게 연결해 볼 수 있을지 차분하게 풀어 준다."
)

ACCURACY_RULES = """
[정확성 규칙: 반드시 지킨다]
- 원문에 없는 결론을 만들지 않는다.
- 상대 비교를 절대적 주장으로 바꾸지 않는다. 예: 원문이 "A가 B보다 상대적으로 더 받는다"인데 "A의 가치가 커진다"로 쓰면 틀린다(A의 절대값은 떨어졌을 수 있다).
- 숫자는 원문 표기를 그대로 쓰고, 어떤 조건·설정에서 나온 숫자인지 기억한다. 설정이 다른 숫자를 한 비교에 섞지 않는다.
- 이론 모델의 예시값은 예측치가 아니다. 예시값임을 분명히 한다.
- 원문이 어떤 집단이 "사라진다"고 하지 않았다면 그렇게 그리지 않는다(예: 틈새로 이동하는 것과 실업은 다르다).
- 원문의 가능성·정도 표현을 지운 채 단정하지 않는다. could·may·potentially → "~할 수 있다", "~일 가능성", weakly → "약하게", about·around → "약". 예: "could be affected"를 "영향받습니다"로 쓰면 틀린다.
- 상관관계를 수준이나 인과로 바꾸지 않는다. 예: "글쓰기 능력은 노출도와 양의 상관"을 "글쓰기는 노출도가 높다"나 "글쓰기 때문에 노출된다"로 쓰면 틀린다.
- 원문에 없는 비교 대상을 만들지 않는다(예: 원문에 없는 "A 자체보다"를 덧붙이지 않는다).
""".strip()


def analyze(source: SourceDoc) -> Analysis:
    system = f"""당신은 리서치 자료를 정확하게 읽는 분석가입니다.
원문을 읽고 핵심 주장과 숫자를 뽑습니다. 출력의 설명은 한국어로 쓰되,
quote 필드는 원문 언어 그대로, 원문에서 한 글자도 바꾸지 않고 복사합니다(번역·요약 금지, 1~2문장 길이).

{ACCURACY_RULES}"""
    prompt = f"""다음 원문을 분석하세요.
- claims: 60초 영상에 쓸 만한 핵심 주장 5~10개.
- numbers: 영상에 나올 수 있는 중요한 숫자. value는 원문 표기 그대로.
  한 문장에 기준값·조건값이 함께 있으면(예: "80% of workers ... at least 10% of tasks"의 10%) 그것도 따로 적는다.
- caveats: 원문이 밝힌 한계, 영상에서 오해하기 쉬운 지점.
  특히 핵심 지표가 무엇을 뜻하지 않는지(예: "노출"은 일자리 대체인지 보완인지 구분하지 않는다)를 빠뜨리지 않는다.
  한계도 원문 표현의 강도 그대로 옮긴다("구분하지 않는다"를 "대체가 아니다"로 바꾸지 않는다).

[원문 제목] {source.title}
[원문]
{source.text}"""
    return gemini_client.generate_json(prompt, Analysis, system=system)


def load_perspective_guide(path: Path | None = None) -> tuple[str, str]:
    """(가이드 본문, 출처 설명)을 돌려준다."""
    path = path or DEFAULT_PERSPECTIVE_PATH
    if path.exists():
        return path.read_text(encoding="utf-8"), str(path)
    return NEUTRAL_PERSPECTIVE, "중립 해설(관점 가이드 없음)"


def interpret(analysis: Analysis, guide: str) -> Perspective:
    system = f"""당신은 리서치 내용을 정해진 관점으로 풀어 주는 해설자입니다.
해석은 원문 내용이 아니라 '우리 해석'입니다. 원문이 말한 것처럼 쓰지 않습니다.
모든 해석은 analysis의 claim에 근거해야 하고, based_on에 그 claim id를 적습니다.

{ACCURACY_RULES}

[관점 가이드]
{guide}"""
    prompt = f"""아래 분석 결과를 관점 가이드에 따라 해석하세요. 해석은 2~4개.

[분석 결과]
{analysis.model_dump_json(indent=2)}"""
    return gemini_client.generate_json(prompt, Perspective, system=system)


# 후킹에서 쓰지 않을 말. 정보 전달형 도입은 숏츠에서 바로 넘겨진다.
HOOK_BANNED = ["알고 계신가요", "아시나요", "알고 계셨나요", "연구입니다", "연구에 따르면", "분석했습니다",
               "소개합니다", "오늘은", "살펴보겠습니다", "알아보겠습니다"]
HOOK_MAX_CHARS = 25        # 후킹 내레이션(공백 제외). 초당 약 5.8음절이라 약 4초
HOOK_SCREEN_MAX_CHARS = 14  # 후킹 화면 첫 줄

STORY_PRINCIPLES = f"""
[숏츠 원칙]
- 한 영상은 한 가지만 말한다(핵심 메시지). 핵심 메시지를 받치지 않는 claim은 아무리 흥미로워도 버린다.
- 시청자는 첫 3초 안에 넘길지 정한다. 첫 문장은 "그래서 나랑 무슨 상관?"에 답하거나 궁금증을 남겨야 한다.
- 후킹이 던진 질문에 엔딩이 답한다. 엔딩에 새 개념·새 숫자를 꺼내지 않는다.
- 후킹 금지어: {", ".join(HOOK_BANNED)}.
- 정확성 규칙은 후킹·엔딩에도 그대로 적용한다. 강한 후킹은 과장이 아니라 대비·반전·나와의 관련에서 나온다.
  숫자의 조건이 길면 후킹 내레이션은 짧게 두고, 조건은 화면 보조 줄이나 바로 다음 장면에서 밝힌다.
""".strip()


def plan_message(analysis: Analysis, perspective: Perspective) -> MessagePlan:
    system = f"""당신은 세로형 숏츠의 기획자입니다. 리서치 분석과 우리 해석을 보고,
60초 영상 한 편이 말할 핵심 메시지 하나와 그것을 여는 후킹, 닫는 엔딩을 설계합니다.

{STORY_PRINCIPLES}

[설계 규칙]
- thesis는 원문 claim에 근거한 한 문장이다(우리 해석이 아니다). 전문 용어 대신 시청자가 쓰는 말로 쓴다.
- 핵심 메시지 후보가 여럿이면, 숫자 대비가 가장 선명하고 시청자 일과 가장 가까운 것을 고른다.
- viewer_question은 후킹을 본 시청자가 품을 질문, answer는 엔딩에서 주는 답이다. answer는 thesis와 같은 방향이어야 한다.
- payoff_interpretation_id는 thesis와 이어지는 우리 해석 하나만 고른다. 해석의 단서 표현("~할 수 있다")을 지우지 않는다.
- ending_action은 시청자가 오늘 바로 해 볼 수 있는 작은 행동 하나다. 해석에 근거하고, 단정하지 않는다.
- hook_candidates는 서로 다른 pattern으로 3개. narration은 공백 빼고 {HOOK_MAX_CHARS}자 안,
  screen_text는 {HOOK_SCREEN_MAX_CHARS}자 안. 그중 가장 강하면서 정확성 규칙을 지키는 것을 chosen_hook으로 고른다.
- 내레이션 표기: 숫자와 영문은 읽는 소리대로 한글로 적는다(예: 15% → 십오 퍼센트, AI → 에이아이).

{ACCURACY_RULES}"""
    prompt = f"""아래 분석과 해석으로 영상 한 편의 메시지를 설계하세요.

[분석 결과]
{analysis.model_dump_json(indent=2)}

[우리 해석]
{perspective.model_dump_json(indent=2)}"""
    return gemini_client.generate_json(prompt, MessagePlan, system=system)


def chosen_hook(plan: MessagePlan):
    i = plan.chosen_hook if 0 <= plan.chosen_hook < len(plan.hook_candidates) else 0
    return plan.hook_candidates[i] if plan.hook_candidates else None


def write_storyboard(analysis: Analysis, perspective: Perspective, plan: MessagePlan,
                     feedback: list[str] | None = None) -> Storyboard:
    min_s, max_s = timing.TARGET_SECONDS
    system = f"""당신은 세로형 숏츠(1080×1920) 해설 영상의 스토리보드 작가입니다.
기획자가 정한 메시지 설계(핵심 메시지·후킹·엔딩)를 그대로 따라 장면을 씁니다.

{STORY_PRINCIPLES}

[형식]
- 전체 {min_s}~{max_s}초, 장면 {timing.MIN_SCENES}~{timing.MAX_SCENES}개.
- 내레이션 전체는 공백을 빼고 약 {timing.target_chars_low()}~{timing.target_chars_high()}자.
- on_screen_text는 장면당 1~3줄, 줄마다 짧게.
- title은 핵심 메시지를 담은 짧은 제목으로 쓴다("~분석", "~스토리보드" 같은 말은 붙이지 않는다).

[흐름: 이 순서를 지킨다]
1. hook(장면 1): 메시지 설계의 고른 후킹을 쓴다. 내레이션은 공백 빼고 {HOOK_MAX_CHARS}자 안,
   on_screen_text 첫 줄은 {HOOK_SCREEN_MAX_CHARS}자 안의 한 줄. 숫자 조건은 둘째 줄에 작게 붙여도 된다.
2. context(장면 2): 핵심 메시지를 한 문장으로 예고하고, 후킹 숫자의 조건과 원문 한계를 짚는다.
   claim_ids에 thesis_claim_ids를 넣는다.
3. point(장면 3~4): supporting_claim_ids만 쓴다. 장면마다 핵심 메시지와 어떻게 이어지는지 한 문장 안에서 드러낸다.
4. interpretation: payoff 해석을 쓴다(없으면 생략).
5. closing(마지막): viewer_question에 answer로 답하고, ending_action을 권한다.
   후킹의 핵심 단어를 다시 써서 처음과 이어지게 한다. 새 개념·새 숫자·되묻는 질문으로 끝내지 않는다.
   closing에서 우리 해석(ending_action 등)을 쓰면 interpretation_ids를 채우고 on_screen_text 첫 줄을 "우리 해석"으로 한다.

[내레이션 표기: TTS가 그대로 읽는다]
- 아라비아 숫자와 영문을 쓰지 않고 읽는 소리대로 한글로 적는다.
  예: 10배 → 열 배, 1인당 → 일인당, 2.41 → 이 점 사일, 40% → 사십 퍼센트, AGI → 에이지아이, Agent → 에이전트.
- 화면 문구(on_screen_text)에는 숫자를 그대로 써도 된다.

[근거 표시]
- 화면에 나오는 숫자는 모두 numbers에 적는다. 원문 숫자면 source_number_id에 analysis의 id를 적는다.
- 예시값을 화면에 쓰면 is_illustrative를 true로 하고, on_screen_text에 "예시값, 예측치 아님"을 넣는다.
- 우리 해석을 쓰는 장면은 interpretation_ids를 채우고, on_screen_text 첫 줄을 "우리 해석"으로 한다.
  원문 내용 장면(hook·context·point)에는 해석을 섞지 않는다.
- 원문 내용 장면은 claim_ids에 근거 claim id를 적는다.
- 화면 숫자는 analysis.numbers에 있는 값만 쓴다. 거기 없는 숫자는 화면에 쓰지 않는다(예시값 제외).
- 숫자를 쓸 때 그 숫자의 조건을 같은 장면에 함께 쓴다. hook은 화면 둘째 줄에 조건을 붙인다.
  예: "80% of workers could have at least 10% of tasks affected"를 "80%가 영향받는다"로만 쓰면 틀린다(최소 10% 업무라는 조건이 빠졌다).
- 설정이 다른 숫자를 한 장면에서 비교할 때는 화면에 각 숫자의 조건을 붙인다.

[원문 한계]
- analysis.caveats 가운데 핵심 메시지를 오해하게 만들 수 있는 것을 하나 이상 원문 내용 장면의 내레이션이나 화면에 넣는다.
- 한계를 옮길 때 원문 표현보다 세게 쓰지 않는다. 예: "대체인지 보완인지 구분하지 않는다"를 "대체를 의미하지 않는다"로 쓰면 틀린다.
- hook과 closing도 caveats와 어긋나게 과장하지 않는다. 예: 원문이 노출은 대체인지 보완인지 구분하지 않는다고 했는데 "내 일자리가 사라질까?"로 시작하면 틀린다.
- 해석 문장의 단서("~할 수 있다", "~가 도움이 될 수 있다")를 내레이션에서 지우지 않는다. "~이 전략이 됩니다" 같은 단정형으로 바꾸지 않는다.

{ACCURACY_RULES}"""
    hook = chosen_hook(plan)
    prompt = f"""아래 메시지 설계를 따라 스토리보드를 쓰세요.

[메시지 설계]
{plan.model_dump_json(indent=2)}

[고른 후킹]
{hook.model_dump_json(indent=2) if hook else "(없음: 설계 규칙대로 새로 쓴다)"}

[분석 결과]
{analysis.model_dump_json(indent=2)}

[우리 해석]
{perspective.model_dump_json(indent=2)}"""
    if feedback:
        prompt += "\n\n[이전 스토리보드 평가: 아래를 고쳐서 다시 쓰세요]\n" + "\n".join(f"- {f}" for f in feedback)
    return gemini_client.generate_json(prompt, Storyboard, system=system)


def critique(storyboard: Storyboard, plan: MessagePlan) -> Critique:
    system = """당신은 숏츠를 하루에 수백 개 넘겨 보는 시청자이자 냉정한 편집자입니다.
스토리보드를 처음 보는 사람 입장에서 읽고 점수를 매깁니다. 후하게 주지 않습니다.
- clarity: 첫 두 장면 안에 "이 영상은 ~를 말한다"가 보이는가, 모든 장면이 그 한 가지를 받치는가.
- hook: 첫 장면 내레이션과 화면 첫 줄만 보고 3초 안에 계속 볼 이유가 생기는가. 숫자 나열·소개·상투어면 2점 이하.
- ending: 마지막 장면이 후킹의 질문에 답하고, 새 개념 없이, 여운 있게 끝나는가. 되묻는 질문으로 끝나면 2점 이하.
feedback은 작가가 바로 고칠 수 있게 장면 번호와 함께 쓴다. 원문 정확성은 따로 검사하므로 여기서는 보지 않는다."""
    prompt = f"""[기획 의도]
핵심 메시지: {plan.thesis}
시청자 질문: {plan.viewer_question}
답: {plan.answer}

[스토리보드]
{storyboard.model_dump_json(indent=2)}"""
    return gemini_client.generate_json(prompt, Critique, system=system)
