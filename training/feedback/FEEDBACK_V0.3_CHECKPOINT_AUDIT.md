# 판단·피드백 시스템 커밋 전 체크포인트 감사

감사일: 2026-10-22
상태: **통과, 로컬 체크포인트 커밋 완료·푸시 미실행**

이 문서는 `feedback-v0.3`에서 시작해 현재 판단모델 운영 준비, feedback-v0.8
shadow 검수, 실제 저장 STT 추가 관찰, 피드백 기반 재학습 안전장치까지 누적된 작업
트리를 커밋 전에 분류한 결과다. 모델 운영 승인이나 일본어 전문가 인증을 뜻하지 않는다.

## 최종 경로 분류

전용 감사기 `scripts/audit_feedback_v0_3_checkpoint.py`가 체크포인트 커밋 직전 변경 경로 108개를
빠짐없이 다음과 같이 분류했다.

| 분류 | 경로 수 | 처리 |
| --- | ---: | --- |
| 체크포인트 커밋 후보 | 104 | 추후 명시적으로만 stage |
| Raspberry Pi 후속 작업 | 4 | 이번 체크포인트에서 보류 |
| 미분류 | 0 | 없음 |
| 금지 산출물 | 0 | 없음 |

104개 후보의 영역별 구성은 다음과 같다.

| 영역 | 경로 수 | 주요 내용 |
| --- | ---: | --- |
| `tests/` | 31 | API·배포·shadow·재학습·홀드아웃 회귀 테스트 |
| `evaluation/` | 25 | 비식별 집계, 입력 manifest, 봉인된 홀드아웃 |
| `scripts/` | 24 | 실행·검증·materialize·상태 확인 도구 |
| `deployment/` | 10 | GPU 판단/피드백 staging 템플릿 |
| `docs/` | 7 | 시스템 현황·runbook·전시 문서 |
| `training/` | 3 | 재학습 실행기와 판단 학습 README |
| 루트 문서 | 2 | `README.md`, `PROGRESS.md` |
| 애플리케이션 | 2 | `main.py`, `analyzer/feedback_admin.py` |

Pi 보류 경로는 아래 4개다. 삭제하지 않고 작업 트리에 남기되, GPU 중심의 이번
체크포인트에는 섞지 않는다.

- `deployment/feedback-staging/finalize-runtime-pairs.sh`
- `deployment/judgment-pi5/run-feedback-pairs-50.sh`
- `evaluation/feedback/RUNTIME_PAIR_INTAKE.md`
- `tests/test_pi5_deployment_templates.py`

## Git에 포함하지 않는 산출물

다음은 체크포인트 후보가 아니며 계속 Git 밖에 둔다.

- HF/GGUF 베이스 모델 및 LoRA 가중치
- 모델 원시 요청·응답 JSONL과 실행 디렉터리
- shadow/격리 SQLite 및 운영 DB
- 음성 파일, 환경 변수와 인증 토큰
- admission이 `ready`가 아닐 때의 재학습 JSONL·학습 계획·후보 어댑터

현재 `training_admission`은 `0/100`이므로 materializer는 실제 학습 JSONL을 만들지
않았고, 판단 `holdout_v0.6`은 추론 0회 상태를 유지한다.

## 안전 검사

| 검사 | 결과 |
| --- | ---: |
| 이미 스테이징된 경로 | 0 |
| 금지된 DB·가중치·오디오·원시 run 경로 | 0 |
| 10 MiB 초과 변경 파일 | 0 |
| private key·AWS·GitHub·Hugging Face 토큰 패턴 | 0 |
| 분류되지 않은 변경 경로 | 0 |
| 핵심 내부 해시 불일치 | 0 |
| 외부 어댑터·원시 run·격리 DB 해시 불일치 | 0 |
| private artifact Git ignore 누락 | 0 |

감사기는 읽기 전용이며 `mutations_performed=false`를 반환했다. 보호 대상
`stt_data.db`, 기존 판단 홀드아웃과 외부 산출물 해시도 유지됐다.

## 현재 모델 상태

- 판단모델: `Qwen3-4B-Instruct-2507 + judgment-v0.2-D LoRA`
  - 제한적 staging/shadow 기준선
  - 기능 플래그 기본 비활성
- 피드백 검수모델: `Qwen3-8B + feedback-v0.8 LoRA`
  - 관리자용 shadow 전용
  - 학습자 노출 및 기존 판단 자동 덮어쓰기 금지
- `feedback-v0.9`
  - Stage 2 계약 성공률 `76/80 = 95%`로 필수 99% 기준 미달
  - 운영 후보에서 제외하고 연구 기록만 유지

실제 저장 STT 기반 추가 bounded shadow는 비중복 32건 모두 계약 및 audit에
성공했고 결과가 모두 `agree`였지만, 정답 라벨이 없으므로 품질 정확도의 증거로
사용하지 않는다. 저장된 현재 snapshot에서 추가 비중복 입력은 0건이다.

## 검증 기준선

- 전체 회귀 테스트: `551/551` 통과
- API 가상환경 `pip check`: 통과
- Qwen3 PEFT 학습 환경 `pip check`: 통과
- `git diff --check`: 통과
- 체크포인트 감사: 통과 (`104` 후보, `4` Pi 보류, 오류 `0`)

## 추후 커밋 절차

로컬 체크포인트 커밋은 다음 절차를 거쳐 완료했다. 이후 체크포인트에서도 같은
순서만 허용한다.

1. 전체 회귀 테스트와 두 환경 `pip check`를 다시 실행한다.
2. 체크포인트 감사를 다시 실행해 `unknown_paths=0`, `staged_paths=0`을 확인한다.
3. 감사 결과의 `checkpoint_paths` 104개만 명시적으로 stage한다.
4. Pi 보류 4개와 금지 산출물이 staged 목록에 없는지 확인한다.
5. `git diff --cached --check`와 staged 파일 목록 검토 후 단일 체크포인트로 커밋한다.
6. 사용자가 요청하기 전에는 push하지 않는다.
