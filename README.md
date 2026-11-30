# OnSTT Japanese Conversation Tutor Backend

일본어 학습자의 STT 발화를 저장하고, 문법 판단·최소 교정·비동기 재검수를 수행하는 FastAPI 백엔드입니다. 외부 클라우드 LLM API에 의존하지 않고 GPU 서버의 로컬 모델을 사용하며, Raspberry Pi 5용 양자화 모델도 별도 실증했습니다.

> 기준일: 2026-11-30
> 브랜치: `api`
> 현재 상태: **연구·제한적 staging/shadow 완료, 운영 기본 활성화 및 학습자 노출 미승인**

## 1. 프로젝트 범위

이 저장소가 담당하는 기능은 다음과 같습니다.

- 외부 STT 클라이언트가 생성한 일본어 텍스트와 발화 메타데이터 저장
- 사용자·회화 세션·발화·분석·판단 결과 조회
- 기존 규칙/RAG 기반 일본어 분석 파이프라인
- 3분류 일본어 판단모델 호출 및 최소 교정문 저장
- 판단모델 결과를 검수하는 GPU 피드백모델의 비동기 audit
- 관리자 전용 검수 결과·반복 이슈·재학습 readiness 조회
- Raspberry Pi 오프라인 이벤트의 멱등 동기화
- 모델 개발 데이터, 봉인 평가셋, 실행기, 채점기와 재현 문서 관리

이 API는 음성 파일을 직접 STT로 변환하지 않습니다. 음성 녹음·전처리·STT는 Raspberry Pi 또는 별도 클라이언트가 수행하고, 이 서버는 생성된 텍스트 이후의 저장·분석·판단을 담당합니다.

## 2. 최종 모델 구성

### 2.1 GPU 일본어 판단모델

| 항목 | 내용 |
|---|---|
| 베이스 | `Qwen3-4B-Instruct-2507` BF16 |
| LoRA | `judgment-v0.2-D` |
| 출력 | `acceptable`, `needs_correction`, `insufficient_evidence` |
| 상태 | 제한적 staging/shadow 기준선, 기본 비활성 |

주요 독립 평가 결과:

| 지표 | 결과 |
|---|---:|
| holdout v0.3 판단 정확도 | 109/120, **90.83%** |
| 정상 문장 과교정 | 0/50, **0%** |
| 교정 탐지 정밀도/재현율 | **97.73% / 86.00%** |
| 허용 교정문 | 41/50, **82.00%** |
| 실제 저장 STT 출력 계약 | 99/100, **99.00%** |
| 실제 STT 성공 요청 p95 | **1.109초** |

더 어려운 holdout v0.4에서는 판단 정확도 94.17%였지만 허용 교정문이 64%에 머물렀습니다. 따라서 완성된 운영 모델이 아니라 현재 가장 안전한 GPU 판단 기준선으로 유지합니다.

상세: [GPU 기본환경 일본어 판단모델 보고서](docs/reports/BASE_JAPANESE_JUDGMENT_MODEL_REPORT.md) · [PDF](docs/reports/BASE_JAPANESE_JUDGMENT_MODEL_REPORT.pdf)

### 2.2 GPU 피드백 평가·검수모델

| 항목 | 내용 |
|---|---|
| 베이스 | `Qwen3-8B` BF16 |
| LoRA | `feedback-verifier-v0.8-stage2-recovery-style` |
| 구조 | Stage 1 동의/불일치 판정 → 불일치일 때만 Stage 2 권장 판단 생성 |
| 상태 | 관리자용 내부 shadow 전용, 기본 비활성 |

봉인 holdout v0.10에서는 Stage 1/2 계약 100%, 불일치 정밀도·재현율 100%, 권장 decision 95%, 허용 교정문 100%, 조건부 p95 2.782초를 기록했습니다. 그러나 실제 저장 STT 200건 shadow에서 audit coverage가 `195/198 = 98.48%`로 사전 99% 기준에 미달했습니다. 후속 v0.9도 Stage 2 계약 95%로 미채택했습니다.

피드백모델은 기존 판단을 자동 수정하지 않습니다. audit 결과를 별도 테이블에 저장하고 관리자에게만 표시합니다.

상세: [GPU 피드백 평가·검수모델 보고서](docs/reports/FEEDBACK_AUDIT_MODEL_REPORT.md) · [PDF](docs/reports/FEEDBACK_AUDIT_MODEL_REPORT.pdf)

### 2.3 Raspberry Pi 5용 일본어 판단모델

| 항목 | 내용 |
|---|---|
| 베이스 | `Qwen3-4B-Instruct-2507 Q4_K_M GGUF` |
| LoRA | `judgment-v0.2-D F16 GGUF LoRA` |
| 엔진 | ARM용 `llama.cpp` |
| 장치 | Raspberry Pi 5 16GB |
| 상태 | 로딩·실제 추론 확인, 운영 대체 경로 미승인 |

실제 Pi Q4 72문항 결과:

| 지표 | 결과 |
|---|---:|
| 전송 성공 | 72/72, **100%** |
| JSON/계약 성공 | 58/72, **80.56%** |
| 3분류 판단 정확도 | 53/72, **73.61%** |
| 과교정 | 0/33, **0%** |
| p50 / p95 | **16.227초 / 102.379초** |

실패 14문항을 context 1024·thread 1로 재검사했을 때 13건이 회복됐지만, 동일 설정의 전체 재실행이 아니므로 공식 전체 성능에 합치지 않았습니다. 능동 냉각이 없어 열·RSS·throttling 운영 게이트도 미완료입니다. Q5_K_M는 x86 회귀 후보일 뿐 Pi 전체 실측 후보로 승인하지 않았습니다.

상세: [Raspberry Pi 일본어 판단모델 보고서](docs/reports/RASPBERRY_PI_JAPANESE_JUDGMENT_MODEL_REPORT.md) · [PDF](docs/reports/RASPBERRY_PI_JAPANESE_JUDGMENT_MODEL_REPORT.pdf)

## 3. 전체 시스템 구조

```text
Raspberry Pi / 외부 STT 클라이언트
  └─ 일본어 STT 텍스트
          │
          ▼
FastAPI + SQLite
  ├─ 사용자·세션·발화 저장
  ├─ 기존 /analyze 규칙·RAG 분석
  ├─ /judgment → Qwen3-4B + judgment-v0.2-D
  │                ├─ 판단·최소 교정·한국어 근거
  │                └─ 백엔드 Unicode diff/edit 계산
  ├─ feedback_audit_job 영속 생성
  │        └─ Qwen3-8B + feedback-v0.8 비동기 검수
  │                └─ 기존 판단을 덮어쓰지 않고 별도 저장
  └─ /edge/v1/sync → Pi 오프라인 outbox 멱등 동기화
```

현재 구현과 목표 Linguistic RAG 구조의 차이는 다음 문서에서 확인할 수 있습니다.

- [현재·목표 시스템 아키텍처 비교](docs/architecture/SYSTEM_ARCHITECTURE_FUTURE_VS_GITHUB.md) · [PDF](docs/architecture/system_architecture_future_vs_github.pdf)
- [계층형 Linguistic RAG 듀얼모델 아키텍처](docs/architecture/HIERARCHICAL_RAG_DUAL_MODEL_ARCHITECTURE.md) · [PDF](docs/architecture/hierarchical_rag_dual_model_architecture.pdf)
- [계층형 Linguistic RAG 처리 명세](docs/architecture/HIERARCHICAL_RAG_PROCESSING_SPEC.md) · [PDF](docs/architecture/hierarchical_rag_processing_spec.pdf)

계층형 RAG는 목표 설계이며 현재 운영 판단 경로의 성능 주장에 포함하지 않습니다.

## 4. 빠른 실행

### 4.1 요구 환경

- Python 3.12
- SQLite
- Linux 권장
- 모델 기능 없이 API·기존 분석만 실행 가능
- 판단/피드백 기능은 별도 GPU 모델 서버 필요

```bash
cd /home/cap-minsung/stt_api
python3.12 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
```

### 4.2 API 실행

```bash
source venv/bin/activate
uvicorn main:app --host 127.0.0.1 --port 8001
```

```text
Swagger UI  http://127.0.0.1:8001/docs
Health      http://127.0.0.1:8001/health
```

모델 기능은 기본적으로 꺼져 있습니다. GPU staging은 환경 파일과 사용자 systemd 서비스를 사용합니다.

- 판단모델: [deployment/judgment-staging](deployment/judgment-staging/README.md)
- 듀얼모델: [deployment/feedback-staging](deployment/feedback-staging/README.md)
- Raspberry Pi: [deployment/judgment-pi5](deployment/judgment-pi5/README.md)

## 5. 기능 플래그와 안전 기본값

| 기능 | 기본값 | 설명 |
|---|---|---|
| `JUDGMENT_ENABLED` | `false` | 3분류 판단 API 모델 호출 |
| `FEEDBACK_AUDIT_ENABLED` | `false` | 비동기 피드백 audit 생성·처리 |
| `EDGE_SYNC_ENABLED` | `false` | Pi 오프라인 이벤트 동기화 |

판단모델 staging 예시:

```bash
export JUDGMENT_ENABLED=true
export JUDGMENT_ENDPOINT=http://127.0.0.1:1234/v1/chat/completions
export JUDGMENT_MODEL=judgment-v02d
export JUDGMENT_ADAPTER=judgment-qwen3-4b-failure-focus-v0.2-d
export JUDGMENT_TIMEOUT_SECONDS=120
```

피드백모델과 edge sync의 실제 비밀값은 Git에 저장하지 않습니다. `.env.example`을 복사하고 32자 이상의 임의 토큰을 별도 주입합니다.

## 6. 주요 API

| Method | 경로 | 역할 |
|---|---|---|
| `GET` | `/health` | API 상태 |
| `GET` | `/health/judgment` | 판단모델 비식별 집계 |
| `GET` | `/ready/judgment` | 판단모델 readiness |
| `POST` | `/users` | 사용자 생성 |
| `POST` | `/sessions` | 회화 세션 생성 |
| `GET` | `/users/{user_id}/sessions` | 사용자별 세션 조회 |
| `POST` | `/utterances` | STT 발화 저장 |
| `GET` | `/utterances/{utterance_id}` | 발화 조회 |
| `PATCH` | `/utterances/{utterance_id}/preprocess` | 전처리 결과 갱신 |
| `GET` | `/sessions/{session_id}/utterances` | 세션별 발화 조회 |
| `POST` | `/utterances/{utterance_id}/analyze` | 기존 규칙/RAG 분석 |
| `GET` | `/utterances/{utterance_id}/analysis` | 분석 이력 조회 |
| `POST` | `/utterances/{utterance_id}/judgment` | 3분류 판단 실행 |
| `GET` | `/utterances/{utterance_id}/judgments` | 판단 이력 조회 |
| `POST` | `/edge/v1/sync` | Pi outbox 멱등 동기화 |

관리자 전용 피드백 API:

| Method | 경로 |
|---|---|
| `GET` | `/health/feedback` |
| `GET` | `/ready/feedback` |
| `GET` | `/admin/feedback/audits` |
| `GET` | `/admin/feedback/audits/{judgment_id}` |
| `GET` | `/admin/feedback/issues` |
| `GET` | `/admin/feedback/candidates` |
| `GET` | `/admin/feedback/training-readiness` |
| `POST` | `/admin/feedback/audits/{judgment_id}/retry` |

관리자 API는 별도 Bearer token이 필요합니다. 목록 응답에는 원문을 기본 포함하지 않습니다.

판단 요청 예시:

```http
POST /utterances/1/judgment
Content-Type: application/json

{
  "context": "어제 무엇을 했는지 답하는 상황",
  "learner_level": "N5"
}
```

판단 결과는 다음 4개 모델 필드를 기반으로 하며 `edits`는 백엔드가 계산합니다.

```json
{
  "decision": "needs_correction",
  "corrected_text": "昨日は図書館で本を読みました。",
  "error_types": ["particle_misuse", "verb_conjugation"],
  "reason_ko": "장소 조사와 동사 활용을 최소 교정했습니다."
}
```

모델 연결 실패나 계약 위반은 `insufficient_evidence`로 위장하지 않고 HTTP 503으로 차단합니다.

## 7. 저장 구조

주요 테이블:

- `users`, `sessions`, `utterances`
- `analyses`: 기존 분석 결과
- `judgment_results`: 3분류 판단 결과
- `judgment_provenance`: GPU/Pi 모델·어댑터·양자화 출처
- `feedback_audit_jobs`: 비동기 검수 queue와 lease 상태
- `feedback_audits`: 동의·불일치·검수불가 및 권장 판단
- edge receipt/mapping 테이블: `(node_id, event_id)` 기반 멱등 동기화

판단 저장과 feedback job 생성은 같은 DB 트랜잭션에서 처리합니다. 피드백 실패는 기존 판단 결과나 판단 API 성공을 되돌리지 않습니다.

## 8. 데이터와 평가 원칙

- 기존 72문항은 반복 개발·회귀 분석용입니다.
- 모델 선택은 사전에 봉인한 미사용 holdout으로 수행합니다.
- 자동 생성·검증 데이터는 `generated_validated`로 표시합니다.
- 익명 사용자 검수는 일본어 전문가 인증으로 표현하지 않습니다.
- 실제 STT shadow에 정답 라벨이 없으면 문법 정확도·과교정률을 주장하지 않습니다.
- 음성 원본 없이 표기 오류를 발음 오류로 단정하지 않습니다.
- 원시 실행 JSONL과 모델 가중치는 Git에 포함하지 않고 해시와 요약만 기록합니다.
- 소비된 holdout은 모델 선택이나 재튜닝에 재사용하지 않습니다.

피드백 기반 자동 재학습은 현재 차단 상태입니다. admission 기준은 서로 다른 적격 반복 불일치 100건이며 현재 `0/100`입니다. `ready`가 아니면 학습 JSONL·계획·어댑터를 생성하지 않습니다. 운영 모델 승격은 항상 수동 승인 대상입니다.

## 9. 저장소 구조

```text
stt_api/
├── main.py, crud.py, models.py, schemas.py
├── analyzer/                  # 분석·판단·피드백·계약 검증
├── rag_data/                  # 단어·문법·오류·TF-IDF 예문
├── evaluation/                # 데이터셋·실행기·채점·요약 결과
├── training/                  # 학습 설정·데이터 생성·결과 문서
├── deployment/
│   ├── judgment-staging/      # GPU 판단모델 staging
│   ├── feedback-staging/      # GPU 듀얼모델·worker staging
│   └── judgment-pi5/          # Pi GGUF·outbox·sync 배포
├── docs/
│   ├── architecture/          # 현재/목표 아키텍처와 RAG 설계
│   ├── reports/               # 3개 모델 최종 기술 보고서
│   └── exhibition/            # 작품전시회 패널 자료
├── presentation/final_capstone/ # 최종 발표 PPT/PDF/그래프/미리보기
├── scripts/                   # 검증·shadow·재학습·운영 도구
├── tests/                     # 회귀 테스트
└── PROGRESS.md                # 전체 작업 이력
```

## 10. 핵심 문서

### 현재 상태와 운영

- [전체 진행 이력](PROGRESS.md)
- [판단·피드백 시스템 체크포인트](docs/MODEL_SYSTEM_STATUS_2026-10-22.md)
- [판단모델 staging runbook](docs/JUDGMENT_STAGING_RUNBOOK.md)
- [피드백 듀얼모델 설계](docs/FEEDBACK_DUAL_MODEL_DESIGN.md)

### 최종 모델 보고서

- [GPU 판단모델 MD](docs/reports/BASE_JAPANESE_JUDGMENT_MODEL_REPORT.md) · [PDF](docs/reports/BASE_JAPANESE_JUDGMENT_MODEL_REPORT.pdf)
- [GPU 피드백모델 MD](docs/reports/FEEDBACK_AUDIT_MODEL_REPORT.md) · [PDF](docs/reports/FEEDBACK_AUDIT_MODEL_REPORT.pdf)
- [Raspberry Pi 모델 MD](docs/reports/RASPBERRY_PI_JAPANESE_JUDGMENT_MODEL_REPORT.md) · [PDF](docs/reports/RASPBERRY_PI_JAPANESE_JUDGMENT_MODEL_REPORT.pdf)

### 평가·학습 상세

- [판단모델 학습·평가 색인](training/judgment/README.md)
- [feedback-v0.8 최종 내부 평가](training/feedback/FEEDBACK_V0.8_HOLDOUT_V0.10_RESULT.md)
- [feedback-v0.8 실제 STT shadow](training/feedback/FEEDBACK_V0.8_ACTUAL_STT_SHADOW_RESULT.md)
- [feedback-v0.9 미채택 결과](training/feedback/FEEDBACK_V0.9_HOLDOUT_V0.11_RESULT.md)
- [피드백 연구 동결 체크포인트](training/feedback/FEEDBACK_RESEARCH_FREEZE_2026-10-18.md)

## 11. 발표·전시 산출물

최종 발표 자료는 [presentation/final_capstone](presentation/final_capstone)에 있습니다.

- [최종발표 전체 48쪽 PDF](presentation/final_capstone/최종발표_전체48쪽.pdf)
- [최종발표 전체 48쪽 PPTX](presentation/final_capstone/최종발표_전체48쪽.pptx)
- [핵심 15쪽 + ABC 시안 PDF](presentation/final_capstone/최종발표_핵심15쪽_ABC시안45쪽.pdf)
- 판단모델 비교 그래프: `presentation/final_capstone/judgment_comparison/`
- 피드백모델 발표·그래프: `presentation/final_capstone/feedback_audit/`
- AI+X 전시 패널: [docs/exhibition](docs/exhibition)

프레젠테이션의 성능 수치는 각 모델 보고서와 동일한 실행 산출물에서 가져왔습니다. 내부 holdout 결과와 실제 STT의 라벨 없는 운영 지표를 구분해 해석해야 합니다.

## 12. 검증

```bash
cd /home/cap-minsung/stt_api
venv/bin/python -m unittest discover -s tests -v
venv/bin/python -m pip check
git diff --check
```

모델용 Qwen3 PEFT 환경이 있는 경우:

```bash
/home/cap-minsung/lora-adapter-bank/envs/qwen3-peft/bin/python -m pip check
```

현재 회귀 스위트는 API 계약, 판단·피드백 저장, worker, 관리자 보호 API, holdout 단일 사용, 재학습 admission, Pi 배포 템플릿과 동기화 경계를 포함합니다.

## 13. 현재 한계

- 운영 기본값으로 승인된 판단·피드백모델은 없습니다.
- 모든 모델 기능 플래그는 기본 OFF입니다.
- 피드백 결과는 학습자에게 노출하지 않고 기존 판단을 덮어쓰지 않습니다.
- 자동 생성 평가셋 결과는 일본어 전문가 인증이 아닙니다.
- 실제 음성 발음 평가는 현재 범위가 아닙니다.
- Pi Q4는 실행 가능성을 확인했지만 속도·계약·열 안정성 기준을 통과하지 못했습니다.
- Linguistic RAG 계층형 관문은 목표 설계이며 현재 판단모델 성능에 포함되지 않습니다.

## 14. 라이선스·모델 파일

이 저장소에는 대용량 베이스 모델, LoRA 가중치, GGUF 파일과 원문이 포함된 원시 실행 JSONL을 저장하지 않습니다. 모델 사용 시 각 원본 모델의 라이선스와 배포 조건을 별도로 확인해야 합니다. 추적 가능한 데이터·설정·결과 요약·SHA-256만 Git에 보존합니다.
