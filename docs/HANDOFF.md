# 인수인계: 리서치 → 숏츠 영상 자동화

최종 갱신: 2026-12-09 (깃 액션 연결)

## 목표

리서치 자료(논문·기사·리포트)를 넣으면 아래 과정을 거쳐 60초 안팎의 세로 영상(1080×1920)이 나오게 한다.

```
원문 → 분석 → 관점 해석 → 스토리보드·대본 → 더빙 → 모션 그래픽 → 영상
```

이 과정은 한 번 수작업(AI와 대화하며)으로 끝까지 해 봤다. 논문 『Organizing Intelligence』(Google DeepMind, arXiv:2611.05417)를 소재로 해설 문서, 요약본, 발표 장표, 스토리보드, 더빙 영상(가로 1920×1080, 약 2분 40초)을 만들었다. 그 원형 프로젝트는 비공개 위치에 있고, 경로는 `.local/REFERENCES.md`에 적어 둔다.

## 확정한 사항

| 항목 | 결정 |
|---|---|
| 대본 쪽 LLM | **Gemini**: 분석 → 관점 → 스토리보드·대본. 출력은 **JSON Schema(Pydantic) 구조화 출력**으로 받는다 |
| 영상 쪽 LLM | **Claude Code 헤드리스(`claude -p`)**: 장면 코드를 **매번 새로 작성** → 스틸 렌더링으로 확인 → 수정을 반복 |
| 영상 프레임워크 | **Remotion**(React). Claude Code에 **Remotion 공식 Agent Skills**(`npx skills add remotion-dev/skills`) 설치 |
| 더빙 | **Typecast API**. 목소리 서현(`tc_69f2e455ea79fd197aa0476f`), 모델 `ssfm-v30`, 속도 0.9 |
| 자막·싱크 | Typecast **단어별 타임스탬프**(`/v1/text-to-speech/with-timestamps`)로 단어 단위 강조 자막과 화면 전환 시점을 맞춘다 |
| 관점 | 회사 관점. 관점 가이드·브랜딩 자료는 **레포 공개 여부를 정한 뒤** 추가한다 |
| 입력 소스 | 구성원에게 모은 자료를 나중에 추가한다 |
| 검수 | 스토리보드 단계에서 사람이 승인한 뒤 렌더링. mp4는 레포에 커밋하지 않는다 |
| 업로드 | 당분간 수동. 올릴 때 AI 생성 표시를 켠다 |

## 단계

- [x] **0. 클론과 인수인계**: 로컬 환경(`.venv`, Python 3.12), `.env` 템플릿, 이 문서와 `CLAUDE.md`
- [x] **1. 깃 액션 안정화**
  - Gemini 호출에 재시도(SDK `HttpRetryOptions`, 지수 백오프 5회)와 대체 모델(`gemini-2.5-flash`) 넣기
  - 기본 모델을 `gemini-3.5-flash`로 교체
  - 크론을 요일 기준(매주 월·목 KST 10시, `0 1 * * 1,4`)으로 변경: 예전 `*/3`은 월말에 이틀 연속 실행됐음
  - `planner.py` 삭제, `actions/checkout`·`actions/setup-python`을 v7로 올림
  - The Verge RSS 주소를 `https://www.theverge.com/rss/tech/index.xml`로 교체(예전 `/tech/rss/index.xml`은 404)
- [x] **2. 대본 단계** (`shorts/pipeline/`, Python): 원문 → 분석 → 관점 → 스토리보드 JSON. 화면에 나올 숫자를 원문과 대조하는 검사 포함
  - 실행: `python -m shorts.pipeline --source <PDF·텍스트·웹 주소>` → `.local/runs/<시각-제목>/`에 `source/analysis/perspective/storyboard.json`, `verify.json`, `review.md`
  - 뒷단계만 다시: `--run-dir <폴더> --from storyboard` (앞 단계 결과를 다시 쓰므로 Gemini 호출이 줄어든다)
  - 관점 가이드: `.local/perspective.md`(git 제외). 없으면 중립 해설. 서식은 `shorts/perspective.example.md`
  - 검사기(`verify.py`): 인용이 원문에 그대로 있는지, 화면 숫자가 원문 숫자와 같은지, 예시값·"우리 해석" 표시, 내레이션의 숫자·영문, 설정이 다른 숫자 섞임, 예상 길이. 상대 비교 claim을 쓴 장면은 "사람 확인"으로 남긴다
  - 길이 추정은 초당 6.3음절(속도 0.9 가정)이다. 3단계에서 실제 음성 길이로 다듬는다
  - 공개 논문(arXiv 2303.10130)으로 실제 Gemini 실행을 세 번 하며 프롬프트를 다듬었다: 단서 표현(could·weakly) 유지, 상관관계를 수준·인과로 바꾸지 않기, 원문 한계를 영상에 넣되 원문보다 세게 쓰지 않기, 숫자는 조건과 함께, hook은 소개 대신 숫자·질문으로, closing에는 해석을 넣지 않기. 검사기는 범위 값("47 and 56%")을 숫자마다 대조한다
  - 실행마다 결과가 조금씩 달라서 단서가 빠지거나 비교 대상이 생략되는 일이 여전히 가끔 있다. 기계 검사를 통과해도 review.md의 "사람 확인" 항목은 꼭 읽는다
  - PDF 메타데이터 때문에 제목이 "WORKING PAPER"처럼 잡힐 수 있다(`sources.py`, 아직 안 고침)
- [x] **3. 음성 단계** (`shorts/voice/`, Python): Typecast 타임스탬프 API(`POST /v1/text-to-speech/with-timestamps`)로 장면별 음성과 단어 시각 저장
  - 실행: `python -m shorts.voice --run-dir .local/runs/<폴더>` → `audio/sceneN.wav`, `voice.json`(장면별 음성 길이, 장면 길이 = 0.6 + 음성 + 0.9초, 단어별 start/end 초, 단어 시각이 내레이션을 덮는 비율)
  - 크레딧 절약: 기본은 없는 장면이나 내레이션이 바뀐 장면만 만든다. `--only 2,5`, `--force`, `--sample`(장면 1만 미리 듣기)
  - 앞뒤 장면 내레이션을 `prompt.previous_text/next_text`로 넘겨 억양을 잇는다(ssfm-v30 이상)
  - 첫 실측(ssfm-v30, 속도 0.9): 초당 약 5.8음절이라 `timing.CHARS_PER_SECOND`를 6.3에서 5.8로 낮췄다. 출력 wav는 44.1kHz 16비트 모노
- [x] **4. 영상 단계** (`shorts/video/`, Remotion 4.0.545, 1080×1920, 30fps)
  - 준비: `cd shorts/video && npm install`
  - 실행: `npm run stills -- --run-dir ../../.local/runs/<폴더>`(장면별 스틸, 겹침 확인) → `npm run render -- --run-dir ...`(→ `<폴더>/video.mp4`). `npm run studio -- --run-dir ...`로 미리 보기
  - 실행 폴더를 Remotion public 폴더로 열어 `storyboard.json`·`voice.json`·`source.json`·`audio/`를 바로 읽는다. 복사 없음
  - 고정 뼈대: `theme.ts`(색·글꼴·크기 토큰, 글꼴은 Noto Sans KR을 렌더 때 Google Fonts에서 받음), `components/`(자막·음성·공통 바탕: 진행 막대와 출처), `data.ts`(장면 길이 = voice.json의 scene_seconds, 대본이 음성과 다르면 멈춤)
  - 장면: 기본은 `scenes/DefaultScene.tsx`가 on_screen_text를 한 줄씩 띄운다. 숫자가 든 줄은 숫자를 크게, 첫 줄 "우리 해석"은 주황 표시, "예시값" 줄은 주의 표시. 원문별로 따로 연출할 장면은 `scenes/`에 파일을 만들어 `registry.ts`에 등록한다
  - 크롬이 설치돼 있으면 그것으로 렌더한다(`REMOTION_BROWSER`로 바꿀 수 있음). 54초 영상 렌더에 약 3분
  - 자막은 단어 시각으로 줄을 바꾸고 말한 단어를 노란색으로 칠한다
- [x] **5. 자막·동기화** (`shorts/voice/sync.py`): 음성 단계 끝에 `voice.json`의 단어마다 `caption`, 장면마다 `screen_cues`를 채운다
  - 자막 표기: "사십칠에서 오십육 퍼센트로" → "47에서 56%로", "엘엘엠" → "LLM". 잘못 바꾸지 않도록 숫자는 그 장면 화면 숫자(원문 대조를 거친 값)일 때만, 영문은 화면 문구에 있는 대문자 약어일 때만 바꾼다
  - 화면 문구 시각: on_screen_text 줄마다 처음 들리는 단어(한글은 앞 두 글자, 숫자·약어는 그대로)를 줄 순서대로 찾는다. 영상은 그 단어 0.2초 전에 줄을 띄우고, 못 찾은 줄은 앞 줄 뒤에 띄운다. "우리 해석" 표시는 장면 시작에 뜬다
  - 크레딧 없이 다시 계산: `python -m shorts.voice --run-dir <폴더> --sync-only`(화면 문구를 고친 뒤 등)
  - 한계: "이 점 사일"처럼 여러 단어로 나뉜 소수, "열 배" 같은 고유어 수사, 약어가 아닌 영단어(에이전트)는 바꾸지 않는다
- [x] **6. 검수·전달** (`shorts/review/`, Python): 스토리보드를 Gmail로 보내 답장으로 승인받고, 승인된 영상을 같은 메일 스레드로 전달
  - 순서: `shorts.pipeline` → `python -m shorts.review send --run-dir <폴더>` → (메일 답장 `승인`) → `review status` → `shorts.voice` → `npm run render` → `review deliver`
  - `send`: 장면별 내레이션·화면 문구, 검사의 경고·"사람 확인" 항목을 메일 본문에 넣고 `review.md`를 첨부한다. 검사 오류가 있으면 보내지 않는다(`--force`로 강제). `--dry-run`은 본문만 출력
  - 결정 방법: 검수 메일에 답장하고 첫 줄에 `승인`(또는 `승인합니다`). 반려는 `반려: 고칠 내용`(다음 줄까지 approval.json의 feedback에 남는다). 인용된 원문은 무시하고, 승인과 반려가 둘 다 있으면 반려가 이긴다
  - `status`: Gmail IMAP으로 검수 메일의 스레드(X-GM-THRID)를 전체보관함에서 읽어 `<폴더>/approval.json`에 적는다. 본인에게 보내고 본인이 답장해도 잡힌다. `--wait 60`이면 1분마다 확인하며 최대 60분 기다린다. 종료 코드: 승인 0, 대기·반려 2, 오류 1
  - 승인은 보낸 순간의 storyboard.json(sha256)에 묶인다. 승인 뒤 스토리보드를 고치면 음성·렌더가 멈추고 다시 보내야 한다. 이전 결정은 approval.json의 history에 남는다
  - 관문: 크레딧이 드는 `shorts.voice`와 `npm run render`는 승인된 스토리보드에서만 돈다. `--sample`·`--sync-only`·`npm run stills`·`studio`는 승인 없이 된다. 시험용은 `--skip-approval`
  - `deliver`: 검수 메일에 대한 답장으로 `video.mp4`를 첨부해 보내고 AI 생성 표시 안내를 붙인다. 18MB를 넘으면(Gmail 첨부 25MB 한도) 드라이브 등에 올린 뒤 `--link <주소>`로 보낸다. 업로드(유튜브 등)는 여전히 수동
  - 메일 준비: 블로그 알림(main.py)과 같은 `GMAIL_ADDRESS`·`GMAIL_APP_PASSWORD`를 `.env`에 넣는다. 받는 사람은 `REVIEW_EMAIL_TO`, 없으면 `NOTIFY_EMAIL_TO`, 그것도 없으면 보내는 계정. 승인 답장을 인정할 주소는 `REVIEW_APPROVERS`, 없으면 받는 사람과 보내는 계정. Gmail IMAP은 앱 비밀번호로 그대로 쓸 수 있다
  - 한계: 보낸 사람 주소만 보고 판단한다(위조 메일 검사 없음). 처음에는 슬랙 봇으로 만들었다가 알림을 메일로 옮기면서 바꿨다
  - 아직 실제 Gmail로는 돌려 보지 않았다(가짜 SMTP·IMAP으로 테스트만 함)

- [x] **7. 후킹·주제·엔딩 개선** (2026-12-07): 첫 영상(GPTs are GPTs, 54초)을 보고 "주제가 안 보이고, 후킹이 없고, 마무리가 어색하다"는 검수 의견을 받아 고쳤다
  - 원인: 해석 2~4개 중 하나를 고르는 단계가 없어 claim을 나열했고, 후킹 방법을 알려 주지 않아 수치를 읽는 문장이 됐고, "closing에 해석 금지" 규칙 때문에 앞에서 답을 주고 끝에서 다시 묻는 모양이 됐다
  - 메시지 설계 단계(`stages.plan_message` → `plan.json`): 핵심 메시지 한 문장(원문 근거), 근거 claim 2~3개, 시청자 질문과 답, 엔딩 행동, 서로 다른 방식의 후킹 후보 3개와 고른 것. `--from plan`으로 여기부터 다시 돈다
  - 스토리보드 흐름: 후킹(공백 빼고 25자, 화면 첫 줄 14자 안, 상투어 금지) → 핵심 메시지 예고·조건·한계 → 근거 → 해석 → 엔딩(후킹 질문에 답하고 행동 하나 권함, 새 개념·되묻기 금지). 엔딩에 우리 해석을 쓸 수 있고 그때는 "우리 해석" 표시를 한다
  - 자체 평가(`stages.critique` → `critique.json`): 주제·후킹·엔딩 1~5점. 하나라도 4점 미만이면 평가 메모를 넣어 스토리보드를 한 번 다시 쓴다
  - verify 구조 경고: 후킹 길이·화면 첫 줄 길이·상투어, 엔딩이 질문으로 끝남·앞에 없던 근거·후킹 단어를 다시 안 씀, 핵심 메시지 근거가 두 번째 장면까지 없음, 핵심과 무관한 장면
  - review.md와 검수 메일 맨 위에 "한눈에"(핵심 메시지·후킹·엔딩·점수). review.md에는 후킹 후보도 있다
  - 음성·영상: 첫 장면 말 시작 전 여백 0.6→0.1초, 마지막 장면 끝 여백 0.9→0.6초(`--sync-only`로 예전 실행에도 적용). 후킹 첫 줄은 첫 프레임부터 떠 있다

- [x] **8. 깃 액션으로 숏츠 만들기** (`.github/workflows/shorts_pipeline.yml`, 2026-12-09): Actions 탭 → Shorts Pipeline → Run workflow
  - 입력: 원문 주소(비워 두면 블로그 원고부터), 답장 기다릴 시간(기본 60분), 승인 건너뛰기(시험용)
  - 원문을 비우면 `main.py`로 블로그 원고를 먼저 쓰고(원고 알림 메일, 원고 커밋, 카테고리 순서도 넘어감) 그 원고(`post_Category_*.md`)를 숏츠 원문으로 쓴다. 이때 "원문"은 AI가 쓴 원고라, 원고 속 사실은 원래 기사와 따로 대조해야 한다
  - 순서: 대본(검사 오류면 `--from plan`으로 두 번까지 다시) → 검수 메일 → `review status --wait`로 답장 대기 → 음성 → 렌더(리눅스 라이브러리와 `remotion browser ensure`) → 영상을 같은 메일 스레드로 전달 → 실행 폴더를 Artifacts(`shorts-<실행 번호>`, 14일)로 올림
  - 시크릿: 블로그와 같은 `GEMINI_API_KEY`·`GMAIL_ADDRESS`·`GMAIL_APP_PASSWORD`·`NOTIFY_EMAIL_TO`에 더해 `TYPECAST_API_KEY`가 꼭 필요하다. 선택: `TYPECAST_VOICE_ID`(기본 서현), `REVIEW_EMAIL_TO`, `REVIEW_APPROVERS`, `SHORTS_PERSPECTIVE_MD`(관점 가이드 본문, 없으면 중립 해설)
  - 결과물은 레포에 커밋하지 않는다. 답장을 기다리는 동안 러너 시간이 쓰인다(공개 레포는 무료)

## 깃 액션 실패 원인 (2026-11 기준)

최근 12회 중 2회 실패(11/4, 11/19). 둘 다 `gemini-2.5-flash`의 `503 UNAVAILABLE`(서버 과부하)이었고, 재시도가 없어 작업 전체가 실패했다. 코드 오류는 아니다.

## 원형 작업에서 배운 것

**정확성**

AI가 만든 요약·장면 문구에서 원문과 다른 표현이 여러 번 나왔다. 사람의 원문 대조가 반드시 필요하다.
- "조정자의 가치가 커진다": 원문은 *전문가보다 상대적으로* 더 받는다는 뜻이고, 절대 임금은 떨어졌다.
- "혼자서는 가장 못하는 사람이 가장 많이 번다": 원문에서 조정자 2.41, 전문가 4.15라 틀린 표현이었다.
- 초역량 단계에서 전문가를 실업처럼 그렸다: 원문은 전문가가 틈새시장으로 이동한다고 말한다.
- 예시 수치는 설정이 다른 예시에서 가져온 것일 수 있다: 바깥 선택지 0.25와 1의 차이처럼, 같은 영상 안에서 설정이 섞이지 않게 표시한다.

**더빙과 길이**
- 장면 길이를 고정하면 말이 끝난 뒤 조용한 구간이 길어진다.
- 해결: 장면 애니메이션은 원래 타임라인 기준으로 짜고, 구간별로 늘이거나 줄여 **장면 길이를 음성 길이에 맞춘다**(시간 매핑). 말 시작 전 0.6초, 끝난 뒤 0.9초.
- 여러 단계가 있는 장면은 대본을 조각으로 나눠 각 단계가 시작될 때 말이 나오게 한다.
- 특정 단어를 화면 사건에 맞출 때 지금은 글자 수 비율로 추정한다. 타임스탬프 API로 바꿀 예정이다.
- TTS가 잘못 읽기 쉬운 표기는 대본에서 읽는 소리대로 적는다: 10배 → 열 배, 1인당 → 일인당, AGI → 에이지아이, Agent → 에이전트.

**레이아웃**
- 화면 구석의 캐릭터·말풍선이 라벨과 자주 겹친다. 장면마다 스틸 렌더링으로 겹침을 확인한다.

## Typecast API 메모

- 인증: `X-API-KEY` 헤더. 음성 합성: `POST https://api.typecast.ai/v1/text-to-speech` → wav/mp3 바이너리.
- 목소리 목록: `GET /v3/voices?model=ssfm-v30`.
- 본문 필드: `voice_id`, `text`(최대 2000자), `model`, `language: "kor"`, `prompt`, `output`
  - `prompt`: `ssfm-v30` 이상은 `{emotion_type: "smart", previous_text, next_text}`로 앞뒤 문맥을 주면 억양이 이어진다
  - `output`: `audio_tempo`, `audio_pitch`, `audio_format`
- 오류 코드: 401 키 오류, 402 크레딧 부족, 404 목소리가 해당 모델을 지원하지 않음, 429 요청 과다.
- 다시 생성할 때마다 크레딧이 든다. 일부 장면만 다시 만드는 옵션을 둔다.
