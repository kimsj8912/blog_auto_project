"""대본 단계의 입출력 스키마.

Gemini 구조화 출력(response_schema)에 그대로 넘기므로 기본값·복잡한 검증기는 두지 않는다.
"""
from typing import Literal

from pydantic import BaseModel, Field


# ── 원문 ──────────────────────────────────────────────


class SourceDoc(BaseModel):
    """읽어 들인 원문. LLM 출력이 아니라 sources.py가 만든다."""

    origin: str = Field(description="파일 경로나 웹 주소")
    title: str
    text: str


# ── 1. 분석 ───────────────────────────────────────────


class Claim(BaseModel):
    id: str = Field(description="c1, c2... 처럼 붙이는 식별자")
    statement: str = Field(description="원문이 말하는 내용을 한국어로 정확히 옮긴 문장")
    quote: str = Field(description="근거가 되는 원문 구절을 원문 언어 그대로 한 글자도 바꾸지 않고 복사")
    comparison: str = Field(
        description="상대 비교라면 무엇과 비교한 것인지(예: '전문가 대비'). 절대적 주장이면 빈 문자열"
    )


class SourceNumber(BaseModel):
    id: str = Field(description="n1, n2... 처럼 붙이는 식별자")
    value: str = Field(description="원문에 적힌 숫자 표기 그대로(예: '2.41', '40%')")
    meaning: str = Field(description="이 숫자가 무엇을 뜻하는지 한국어로")
    quote: str = Field(description="이 숫자가 들어 있는 원문 구절을 그대로 복사")
    setting: str = Field(description="이 숫자가 나온 조건·실험 설정. 특별한 조건이 없으면 빈 문자열")
    is_illustrative: bool = Field(description="이론 모델의 예시값이면 true, 실측·예측치면 false")


class Analysis(BaseModel):
    title: str = Field(description="원문 제목")
    one_line_summary: str
    claims: list[Claim]
    numbers: list[SourceNumber]
    caveats: list[str] = Field(description="원문이 밝힌 한계나 오해하기 쉬운 지점")


# ── 2. 관점 해석 ──────────────────────────────────────


class Interpretation(BaseModel):
    id: str = Field(description="i1, i2... 처럼 붙이는 식별자")
    text: str = Field(description="우리 관점의 해석. 원문 내용처럼 쓰지 않는다")
    based_on: list[str] = Field(description="근거가 되는 claim id 목록")


class Perspective(BaseModel):
    angle: str = Field(description="이 원문을 어떤 각도로 풀지 한 문장")
    interpretations: list[Interpretation]
    takeaway: str = Field(description="시청자가 가져갈 한 문장")


# ── 3. 메시지 설계(핵심 메시지·후킹·엔딩) ─────────────


class HookCandidate(BaseModel):
    pattern: Literal["대비", "반전", "나와의 관련", "통념 깨기", "질문"] = Field(
        description="후킹 방식")
    narration: str = Field(description="첫 3초에 읽을 문장. 공백 빼고 25자 안. 숫자·영문은 읽는 소리대로 한글로")
    screen_text: str = Field(description="첫 화면에 크게 뜰 한 줄. 14자 안. 숫자는 그대로 써도 된다")
    claim_ids: list[str] = Field(description="근거 claim id")
    why: str = Field(description="시청자가 왜 넘기지 않고 계속 볼지 한 문장")


class MessagePlan(BaseModel):
    """영상 한 편이 말할 것 하나와, 그것을 여는 후킹·닫는 엔딩."""

    thesis: str = Field(description="핵심 메시지 한 문장. 시청자가 영상을 본 뒤 남에게 한 문장으로 전할 내용. 원문 근거")
    thesis_claim_ids: list[str] = Field(description="핵심 메시지의 근거 claim id")
    supporting_claim_ids: list[str] = Field(description="핵심 메시지를 받쳐 줄 근거 claim id 2~3개. 나머지 claim은 영상에 쓰지 않는다")
    viewer_question: str = Field(description="후킹이 시청자 머릿속에 심을 질문 하나")
    answer: str = Field(description="엔딩에서 그 질문에 주는 답 한 문장")
    payoff_interpretation_id: str = Field(description="엔딩 앞뒤에 쓸 우리 해석 하나의 id. 없으면 빈 문자열")
    ending_action: str = Field(description="시청자가 바로 해 볼 수 있는 행동 하나. '~해 보세요'처럼 단정하지 않게")
    hook_candidates: list[HookCandidate] = Field(description="서로 다른 방식의 후킹 후보 3개")
    chosen_hook: int = Field(description="고른 후킹 후보의 번호(0부터)")
    chosen_reason: str = Field(description="그 후보를 고른 이유 한 문장")


# ── 4. 스토리보드 ─────────────────────────────────────


class ScreenNumber(BaseModel):
    display: str = Field(description="화면에 보이는 숫자 표기(예: '2.41', '40%')")
    source_number_id: str = Field(description="analysis.numbers의 id. 원문 숫자가 아니면 빈 문자열")
    is_illustrative: bool = Field(description="예시값이면 true")


class Scene(BaseModel):
    index: int
    purpose: Literal["hook", "context", "point", "interpretation", "closing"]
    narration: str = Field(description="더빙할 문장. 숫자·영문은 읽는 소리대로 한글로 적는다")
    on_screen_text: list[str] = Field(description="화면에 나오는 문구. 짧게")
    numbers: list[ScreenNumber] = Field(description="화면에 나오는 숫자 전부")
    claim_ids: list[str] = Field(description="이 장면이 근거로 삼는 claim id")
    interpretation_ids: list[str] = Field(description="이 장면이 쓰는 interpretation id")
    visual_intent: str = Field(description="화면 연출 의도. 장면 코드를 쓸 사람이 읽는다")


class Storyboard(BaseModel):
    title: str
    scenes: list[Scene]


# ── 5. 자체 평가 ──────────────────────────────────────


class Critique(BaseModel):
    """스토리보드를 처음 보는 시청자 입장에서 매긴 점수. 기준에 못 미치면 스토리보드를 한 번 다시 쓴다."""

    topic_in_one_sentence: str = Field(description="이 영상의 주제를 시청자 입장에서 한 문장으로. 한 문장으로 말할 수 없으면 그렇다고 쓴다")
    clarity_score: int = Field(description="주제가 분명한가 1~5. 첫 두 장면 안에 핵심 메시지가 보이고 모든 장면이 그것을 받치면 5")
    hook_score: int = Field(description="첫 3초에 넘기지 않고 볼 이유가 생기는가 1~5")
    ending_score: int = Field(description="엔딩이 후킹의 질문에 답하며 깔끔하게 끝나는가 1~5")
    feedback: list[str] = Field(description="점수를 올리려면 고칠 점. 장면 번호와 함께 구체적으로. 없으면 빈 목록")

    def passed(self, threshold: int = 4) -> bool:
        return min(self.clarity_score, self.hook_score, self.ending_score) >= threshold
