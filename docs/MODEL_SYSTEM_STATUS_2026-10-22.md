# 일본어 판단·피드백 시스템 운영 체크포인트

기준일: 2026-10-22
대상 브랜치: `api`
상태: 기능 플래그 기본 OFF, 운영 승인 모델 없음, 커밋 전 작업 트리

## 결론

현재 GPU 경로는 Qwen3-4B `judgment-v0.2-D`가 일본어 문법 판단을 수행하고,
Qwen3-8B `feedback-verifier-v0.8`이 그 결과를 비동기로 검수하는 구조다.
두 모델 모두 내부 연구·제한적 staging/shadow에서만 사용한다. 학습자 노출, 운영 기본
활성화, 자동 재학습과 자동 배포는 승인하지 않았다.

판단모델은 고정된 안전 평가와 운영 계약 검증을 통과해 제한적 staging 기준선으로 유지한다.
피드백모델 v0.8은 내부 holdout을 통과했지만 실제 저장 STT 200건에서 audit coverage가
195/198(98.48%)로 99% 기준에 미달했다. 이후 신규 비중복 저장 STT 32건은 판단 계약과
피드백 audit가 모두 성공했고 verdict는 전부 `agree`였지만, 정답 라벨이 없는 운영
shadow이므로 언어 품질 승격 근거가 아니다.

## 현재 모델 정책

| 역할 | 모델 | 상태 | 허용 범위 |
| --- | --- | --- | --- |
| 1차 판단 | Qwen3-4B-Instruct-2507 + `judgment-v0.2-D` LoRA | 제한적 staging/shadow 기준선 | GPU, 기능 플래그 OFF |
| 2차 검수 | Qwen3-8B + `feedback-verifier-v0.8` LoRA | 내부 shadow 전용 | 판단 변경 없이 별도 audit |
| 피드백 v0.9 | Qwen3-8B + Stage 2 안정성 LoRA | 미채택 | 연구 기록만 유지 |
| 판단 후속 F/I/J | Qwen3-4B LoRA | 미채택 | 비교 기록만 유지 |
| Raspberry Pi Q4/Q5 | GGUF + v0.2-D LoRA | 보류 | 현재 GPU 피드백 범위에서 제외 |
| Qwen3-14B | BF16 기준선 | 오프라인 비교 전용 | 온라인 서비스 미사용 |

기계 판독 정책은 `production_model=null`, `v08_shadow_only=true`,
`v09_rejected=true`, `learner_exposure_allowed=false`를 유지한다.

## 판단모델 근거

- `judgment-v0.2-D`는 봉인된 holdout v0.3에서 사전 안전 기준을 통과했다.
- 비중복 실제 STT 100건에서 최종 계약 성공 99/100, 재시도율 1%, 성공 요청 p95
  1108.711ms였다.
- 후속 v0.2-J는 구조 120/120과 재현율 92%였지만 과교정 3/50, 정밀도 92%,
  허용 교정문 36/50으로 필수 기준을 실패했다.
- 따라서 새 후보가 아니라 D를 기본 비활성 staging 기준선으로 유지한다.

## 피드백모델 근거

- v0.8은 자동 생성·검증 holdout에서 내부 기준을 통과했다.
- 실제 저장 STT 200건에서는 판단 계약 198/200, 피드백 audit 195/198이었다.
- 최종 실패 3건은 worker의 최대 3회 재시도를 모두 거쳤으며, 읽기 전용 진단에서
  모두 Stage 2 계약 실패로 확인됐다. 단순 즉시 재시도를 추가하지 않는다.
- v0.9는 Stage 1 계약 120/120, 정밀도·재현율 100%였지만 Stage 2 계약
  76/80(95%)로 사전 99% 기준을 실패해 미채택했다.
- v0.8은 기존 판단을 덮어쓰지 않으며 관리자용 비노출 shadow에서만 사용한다.

## 추가 실제 STT shadow

기준 200건 snapshot 이후 저장 STT를 누적 제외하여 네 번의 제한 배치를 수행했다.

| 배치 | 입력 | 판단 계약 | 피드백 audit | verdict |
| --- | ---: | ---: | ---: | --- |
| v0.1 | 5 | 5/5 | 5/5 | agree 5 |
| v0.2 | 10 | 10/10 | 10/10 | agree 10 |
| v0.3 | 10 | 10/10 | 10/10 | agree 10 |
| v0.4 | 7 | 7/7 | 7/7 | agree 7 |
| 합계 | 32 | 32/32 | 32/32 | agree 32 |

인증 snapshot 5개의 고유 입력 175종을 제외한 현재 신규 비중복 입력은 0건이다.
`check_feedback_actual_input_availability.py`는 이를 모델 기동 전에 읽기 전용으로 검사한다.
원본 staging DB SHA-256은 모든 배치 전후 동일하다.

## 피드백 기반 판단 재학습 상태

- admission 기준: 반복 불일치의 서로 다른 판단 100건
- 현재 적격 판단: 0/100
- 현재 상태: `awaiting_admission`
- materialized JSONL, 혼합 데이터, 수동 학습 계획, 신규 adapter: 없음
- 판단 재학습용 holdout v0.6: 봉인·후보 미결합·실제 추론 0회

향후 admission이 준비되면 다음 순서만 허용한다.

1. 피드백 권장안 materialize
2. 최소 50% `user_reviewed` 안전 앵커 혼합
3. 수동 학습 계획 생성
4. 명시적 승인 후 Qwen3-4B LoRA 학습
5. adapter·계획·receipt 해시 결합
6. holdout v0.6 단일 실행·채점
7. 결과와 무관하게 자동 배포 금지

단일 실행기는 원자적 claim을 먼저 만들고 성공·실패 모두 소비 receipt를 남긴다.
결과 확인 후 같은 holdout을 재실행하거나 재튜닝에 이용할 수 없다.

## 지금 가능한 다음 행동

- 신규 실제 STT가 저장되면 가용성 검사기를 먼저 실행한다.
- 신규 입력이 1건 이상일 때만 최대 10건의 격리 shadow snapshot을 만든다.
- 반복 불일치가 실제로 관측될 때만 admission 누적 대상으로 검토한다.
- 100건 admission 이전에는 학습 데이터·계획·adapter를 만들지 않는다.
- 현재 변경사항은 사용자 승인 전 커밋하거나 푸시하지 않는다.

## 금지 사항

- `agree` 결과나 합성 불일치를 실제 feedback admission으로 위장하지 않는다.
- 정답이 없는 shadow에서 문법 정확도·과교정률·발음 성능을 주장하지 않는다.
- 실패한 피드백 결과로 기존 판단을 자동 수정하지 않는다.
- 소비된 holdout을 재실행하거나 후보 선택에 다시 사용하지 않는다.
- v0.9 또는 다른 미채택 adapter를 운영 alias로 교체하지 않는다.
- 기능 플래그를 기본 활성화하거나 학습자에게 피드백 경고를 노출하지 않는다.

## 주요 근거

- 판단 학습·평가: `training/judgment/README.md`
- 피드백 v0.8 실제 shadow:
  `training/feedback/FEEDBACK_V0.8_ACTUAL_STT_SHADOW_RESULT.md`
- 피드백 v0.9 최종 결과:
  `training/feedback/FEEDBACK_V0.9_HOLDOUT_V0.11_RESULT.md`
- 모델 정책: `evaluation/feedback/model_policy_v0.1.result.json`
- admission: `evaluation/feedback/training_admission_v0.1.result.json`
- 전체 변경 이력: `PROGRESS.md`

이 체크포인트는 자동 생성·검증 자료와 운영 계약 시험을 정리한 내부 문서다.
사람 또는 일본어 전문가 인증, 실제 음성 발음 평가, 운영 승인 문서가 아니다.
