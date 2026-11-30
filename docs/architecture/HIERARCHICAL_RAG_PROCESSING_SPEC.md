# 계층형 Linguistic RAG 동작 처리 방식 상세 명세

> 작성일: 2026-11-29
> 상위 문서: `HIERARCHICAL_RAG_DUAL_MODEL_ARCHITECTURE.md`
> 적용 대상: GPU 기본환경 일본어 판단 경로
> 판단모델: `Qwen3-4B-Instruct-2507 + judgment-v0.2-D LoRA`
> 문서 지위: **목표 처리 명세 및 구현 기준**
> 중요: 점수 가중치와 임계값은 A/B 평가 전의 초기 제안값이며 운영 확정값이 아니다.

## 1. 문서 목적

이 문서는 일본어 학습자 문장이 들어온 뒤 계층형 RAG가 어떤 순서로 언어 특징을 추출하고, 어떤 자료를 검색하며, 근거의 관련도를 어떻게 계산하고, 어떤 조건에서 판단모델에 전달하는지를 상세히 정의한다.

핵심 목표는 RAG가 문법 정답을 대신 결정하는 것이 아니라 다음 세 역할만 담당하게 하는 것이다.

1. 입력 문장에서 판단에 필요한 언어 특징을 구조화한다.
2. 현재 문장과 직접 관련된 문법 근거를 제한적으로 검색한다.
3. 판단모델이 참고할 수 있는 짧고 추적 가능한 근거를 만든다.

RAG 검색 결과가 없거나 신뢰하기 어려운 경우에는 기존 v0.2-D 판단모델을 그대로 호출한다. 따라서 RAG는 필수 의존성이 아니라 성능 향상을 위한 선택적 근거 계층이다.

## 2. 현재 방식과 목표 방식

| 구분 | 현재 `/analyze` RAG | 목표 `/judgment` RAG |
|---|---|---|
| 실행 모델 | Base Qwen3-4B | Qwen3-4B + v0.2-D LoRA |
| 검색 방식 | JSON 키워드·규칙, 예문 TF-IDF | 언어 특징 gate + metadata + 텍스트 관련도 |
| 검색량 | 단어 20, 문법 5, 오류 5, 예문 5 | 최종 근거 최대 2개 |
| 프롬프트 | 약 5천 자의 긴 자연어 프롬프트 | 기존 v0.2 계약 + 400~600자 이하 근거 |
| 판단 출력 | `is_correct` 중심 6필드 | `decision` 중심 4필드 |
| 보류 | 전용 계약이 약함 | `insufficient_evidence` |
| 점수 의미 | retriever별 내부 유사도 | 분해 가능한 근거 관련도 |
| 추적성 | context 문자열 저장 | corpus·rule·score·선택 사유·해시 저장 |
| 장애 처리 | LLM 실패 응답 | RAG 실패 시 비RAG 판단 폴백 |

현재 RAG 프롬프트를 그대로 v0.2-D에 붙이지 않는다. 입력 분포, 오류 코드, 출력 계약과 길이가 다르기 때문이다.

## 3. 전체 처리 흐름

```text
Request(text, context, learner_level)
  ↓
L0 Input Gate
  ├─ 빈 입력·잡음·타 언어·누락 → insufficient_evidence 후보
  └─ 처리 가능
       ↓
L1 Morphological Feature Extraction
  - 표면형, 기본형, 품사, 활용형, 조사, 시간 표현
       ↓
L2 Linguistic Relation Extraction
  - 조사–명사–동사, 수식–피수식, 시제–서술어 관계
       ↓
L3 Candidate Retrieval
  - 문법 규칙, 오류 패턴, 정상 최소대립 근거
       ↓
L4 Evidence Scoring
  - 특징 일치, 관계 일치, 규칙 구체성, 수준·문맥 일치
  - 정상 근거 충돌 페널티, 중복 페널티
       ↓
L5 Evidence Selection & Compression
  ├─ high 근거 1~2개 → 판단모델에 전달
  ├─ medium 근거 → trace에만 저장
  └─ 근거 없음·충돌 → 비RAG 판단
       ↓
Judgment v0.2-D
       ↓
Contract Validator + Unicode Diff
       ↓
Judgment + RAG Trace 저장
       ↓
비동기 Feedback Audit
```

## 4. 입력 계약과 정규화

### 4.1 API 입력

```json
{
  "text": "明日は電車で病院を行きます。",
  "context": null,
  "learner_level": "N5"
}
```

| 필드 | 타입 | 필수 | 규칙 |
|---|---|---:|---|
| `text` | string | 예 | 원본 발화 snapshot, 공백 문자열 금지 |
| `context` | string 또는 null | 아니오 | 질문·대화 문맥, 검색 규칙보다 우선하지 않음 |
| `learner_level` | enum | 아니오 | `N5`, `N4`; 기본값 `N5` |

### 4.2 정규화 원칙

- 원본 `text`는 변경하지 않고 snapshot으로 보존한다.
- 검색용 별도 `normalized_text`를 만든다.
- 앞뒤 공백과 반복되는 비의미 공백만 정리한다.
- 일본어 문장부호는 의미에 영향이 없을 때만 통일한다.
- `は/わ`, `を/お`를 임의 교정하지 않는다.
- 한자와 가나를 일괄 변환하지 않는다.
- 정규화 전후 문자열과 정규화 버전을 trace에 남긴다.

## 5. L0 입력 관문

L0는 문법을 판단하지 않는다. RAG와 판단모델이 처리할 수 있는 입력인지 분류한다.

| 조건 | 처리 |
|---|---|
| 빈 문자열 | 모델 미호출, API 400 |
| 침묵·잡음 placeholder만 존재 | RAG 미실행, `insufficient_evidence` 후보 |
| `[聞き取れない]` 등 누락 표식 | 누락 부분을 채우지 않고 보류 후보 |
| 일본어 이외 언어가 전체 입력 | 범위 밖 입력으로 보류 후보 |
| 일본어에 필러 포함 | 필러를 삭제하지 않고 계속 처리 |
| 미완성 문장 | 검색 결과로 서술어를 추측하지 않고 보류 후보 |
| 인사·짧은 대답 | 문장 길이만으로 오류 처리하지 않고 계속 판단 |

L0가 보류 후보를 만들더라도 최종 `decision`은 계약을 따르는 판단 서비스가 생성한다. 명백한 빈 입력처럼 API 수준에서 거부해야 하는 경우만 모델을 호출하지 않는다.

## 6. L1 형태·활용 특징 추출

### 6.1 목표 특징

```json
{
  "tokens": [
    {"surface": "病院", "lemma": "病院", "pos": "NOUN"},
    {"surface": "を", "lemma": "を", "pos": "PARTICLE"},
    {"surface": "行き", "lemma": "行く", "pos": "VERB", "conjugation": "連用形"}
  ],
  "particles": ["を"],
  "predicates": ["行く"],
  "time_expressions": ["明日"],
  "politeness": "polite",
  "tense_hint": "future_or_nonpast"
}
```

### 6.2 추출 방법

- 목표 구현은 SudachiPy를 형태소 분석 port로 사용한다.
- SudachiPy 장애나 사전 미설치 시 현재 규칙 기반 추출기로 폴백할 수 있다.
- 분석기 결과는 정답이 아니라 검색 후보를 좁히는 soft feature다.
- 분석기 버전, 사전 버전, split mode를 trace에 기록한다.
- 고유명사나 합성명사는 원문 표면형을 보존한다.

### 6.3 결정론적 보조 특징

형태소 분석 결과와 별도로 다음 특징은 정규식·사전 lookup으로 보강한다.

- `昨日`, `先週`, `さっき`: 과거 시점 후보
- `明日`, `来週`: 미래·비과거 시점 후보
- `あります`, `います`: 존재 서술어 후보
- `行く`, `来る`, `帰る`: 이동 동사 후보
- `です/ます`와 보통체 종결: 문체 특징
- 누락·잡음 placeholder: 판단 불충분 특징

## 7. L2 언어 관계 추출

단순히 조사와 동사가 문장에 존재한다는 이유만으로 같은 문법 관계라고 보지 않는다. 토큰 거리와 구문 패턴을 이용해 관계 후보를 만든다.

```json
{
  "relation_type": "destination_particle_predicate",
  "noun": "病院",
  "particle": "を",
  "predicate": "行く",
  "token_distance": 1,
  "relation_confidence": "high"
}
```

주요 관계 유형은 다음과 같다.

| 관계 | 예 | 사용 목적 |
|---|---|---|
| 목적지–조사–이동동사 | `病院を行く` | `に/へ` 규칙 후보 검색 |
| 장소–조사–동작동사 | `食堂を食べる` | 동작 장소 `で` 후보 검색 |
| 존재 장소–조사–존재동사 | `冷蔵庫であります` | 존재 장소 `に` 후보 검색 |
| 명사–조사–명사 | `姉を自転車` | 명사 연결 `の` 후보 검색 |
| 시간 표현–서술어 시제 | `昨日...食べます` | 시제 불일치 후보 검색 |
| 형용사 활용–종결 | `熱いかった` | 형용사 활용 규칙 검색 |
| 수식어–명사 | `きれい部屋` | な형용사 연결 규칙 검색 |

관계 추출이 불확실하면 검색 범위를 넓히지 않고 점수를 낮춘다.

## 8. L3 후보 검색

### 8.1 초기 검색 대상

초기 판단 통합에서는 다음 두 종류를 우선한다.

1. 문법 규칙
2. 오류 패턴과 대응 정상 패턴

단어 자료와 일반 유사 예문은 초기 프롬프트에 전달하지 않는다. 검색량과 과교정 위험을 줄이기 위해서다. 추후 A/B에서 실익이 확인된 경우에만 explanation 단계 또는 후처리 단계에 추가한다.

### 8.2 문법 규칙 metadata

```json
{
  "rule_id": "particle_destination_iku_01",
  "rule_version": "1.0.0",
  "jlpt_level": "N5",
  "category": "particle_misuse",
  "relation_type": "destination_particle_predicate",
  "particle_observed": "を",
  "predicate_lemmas": ["行く", "来る", "帰る"],
  "recommended_particles": ["に", "へ"],
  "rule_ko": "이동 동사의 목적지에는 に 또는 へ를 사용한다.",
  "status": "active",
  "source_status": "generated_validated"
}
```

### 8.3 검색 순서

1. `status=active`와 학습자 수준 범위로 1차 필터링한다.
2. `relation_type`으로 문법 범위를 좁힌다.
3. 조사·동사 기본형·활용형 metadata를 비교한다.
4. 원문과 규칙 설명의 텍스트 관련도를 보조 점수로 계산한다.
5. 정상 최소대립 규칙도 함께 검색해 오류 규칙과 충돌하는지 확인한다.
6. 후보를 최대 5개까지 L4 점수기로 전달한다.

metadata 필터가 없는 전체 dense vector 검색만으로 문법 규칙을 선택하지 않는다. 정상문과 조사 오용문은 의미 임베딩에서 지나치게 가깝기 때문이다.

## 9. L4 근거 점수 계산

### 9.1 점수 구성

아래 식은 구현을 시작하기 위한 초기 제안이다. 개발셋 A/B 전에 운영 상수로 고정하지 않는다.

```text
base_score =
    0.30 × linguistic_match
  + 0.25 × relation_match
  + 0.15 × rule_specificity
  + 0.10 × level_match
  + 0.10 × lexical_similarity
  + 0.10 × context_alignment

combined_score = clamp(
    base_score
  - contradiction_penalty
  - duplicate_penalty,
  0.0,
  1.0
)
```

| 요소 | 범위 | 설명 |
|---|---:|---|
| `linguistic_match` | 0~1 | 조사·동사·활용 특징 일치 |
| `relation_match` | 0~1 | 해당 토큰들이 실제 관계를 이루는지 |
| `rule_specificity` | 0~1 | 현재 문형을 직접 설명하는 규칙인지 |
| `level_match` | 0~1 | N5/N4 범위와 규칙 수준 일치 |
| `lexical_similarity` | 0~1 | 원문과 규칙·예시의 보조 텍스트 유사도 |
| `context_alignment` | 0~1 | 질문·대화 문맥과 모순되지 않는지 |
| `contradiction_penalty` | 0~0.5 | 정상 규칙 또는 다른 확정 근거와 충돌 |
| `duplicate_penalty` | 0~0.2 | 사실상 같은 근거가 중복 검색됨 |

### 9.2 초기 등급 제안

| 점수 | 등급 | 초기 동작 |
|---:|---|---|
| 0.80 이상 | `high` | 판단모델 전달 후보 |
| 0.65 이상 0.80 미만 | `medium` | trace에 저장, 초기에는 미전달 |
| 0.65 미만 | `low` | 제외 |

이 임계값은 실험용 기본값이다. 최종값은 정상 문장 과교정률과 교정 탐지 정밀도를 우선해 조정한다.

### 9.3 충돌 처리

- 같은 문장에 오류 규칙과 정상 규칙이 모두 강하게 일치하면 오류 근거를 바로 전달하지 않는다.
- 상위 후보 간 점수 차이가 작은 경우 `ambiguous`로 기록한다.
- 문맥이 없으면 문맥을 추측해 점수를 올리지 않는다.
- 정상 경로 조사 `を`처럼 표면 조사만으로 오류로 보면 안 되는 문형에는 정상 규칙을 우선 검색한다.
- 충돌이 해소되지 않으면 `retrieval_evidence=[]`로 모델을 호출한다.

## 10. L5 근거 선택과 압축

### 10.1 선택 규칙

- `high` 등급만 판단모델 전달 대상으로 삼는다.
- 동일 오류 유형에서는 가장 구체적인 근거 하나를 선택한다.
- 서로 다른 오류 유형은 최대 두 개까지 허용한다.
- 전체 근거 문자열은 400~600자 이하를 목표로 한다.
- 규칙 전문, 장문의 예문, 학습자 점수는 전달하지 않는다.
- 현재 판단모델이 출력할 수 없는 오류 유형은 전달하지 않는다.

### 10.2 오류 유형 정규화

| 기존 RAG 코드 | 판단 계약 코드 | 처리 |
|---|---|---|
| `particle_misuse` | `particle_misuse` | 전달 가능 |
| `verb_conjugation_error` | `verb_conjugation` | 명시적 mapping 후 전달 |
| `tense_error` | `tense_mismatch` | 명시적 mapping 후 전달 |
| 형용사 활용 규칙 | `adjective_conjugation` | 검증된 규칙만 전달 |
| copula 활용 규칙 | `copula_conjugation` | 검증된 규칙만 전달 |
| 수식 연결 규칙 | `modifier_connection` | 검증된 규칙만 전달 |
| `particle_omission` | 없음 | 초기 전달 제외 |
| `word_choice_error` | 없음 | 초기 전달 제외 |
| `unnatural_expression` | 없음 | 초기 전달 제외 |

지원하지 않는 코드를 비슷해 보이는 코드로 임의 변환하지 않는다.

### 10.3 판단모델 전달 형식

```json
{
  "text": "明日は電車で病院を行きます。",
  "context": null,
  "learner_level": "N5",
  "retrieval_evidence": [
    {
      "rule_id": "particle_destination_iku_01",
      "evidence_type": "grammar_rule",
      "relevance_level": "high",
      "content": "이동 동사 行く의 목적지에는 に 또는 へ를 사용한다."
    }
  ]
}
```

점수 원본과 세부 특징은 DB trace에 저장하고 모델에는 관련도 등급과 짧은 근거만 전달한다.

## 11. 판단 호출과 후처리

### 11.1 판단 규칙

판단모델의 출력 계약은 기존 `judgment-v0.2` 네 필드를 유지한다.

```json
{
  "decision": "needs_correction",
  "corrected_text": "明日は電車で病院に行きます。",
  "error_types": ["particle_misuse"],
  "reason_ko": "이동 목적지에는 조사 に 또는 へ가 필요합니다."
}
```

검색 근거 사용 규칙은 system prompt에 다음처럼 제한한다.

```text
검색 근거는 참고 자료이며 정답이 아니다.
입력 문장과 직접 일치할 때만 근거를 사용한다.
검색 근거 때문에 정상 문장을 교정하지 않는다.
근거가 충돌하거나 불충분하면 원문과 문맥을 우선한다.
허용 오류 유형 밖의 새 코드를 생성하지 않는다.
```

### 11.2 백엔드 검증

- 출력 필드는 정확히 `decision`, `corrected_text`, `error_types`, `reason_ko`여야 한다.
- `acceptable`과 `insufficient_evidence`는 원문을 보존해야 한다.
- 비교정 판단의 `error_types`는 빈 배열이어야 한다.
- `needs_correction`은 원문과 다른 비어 있지 않은 교정문이 필요하다.
- 허용 오류 유형만 사용하고 중복을 허용하지 않는다.
- 수정 위치는 모델이 아니라 백엔드가 Unicode diff로 계산한다.
- RAG 근거와 모델 판단이 다르다는 이유만으로 모델 결과를 백엔드가 바꾸지 않는다.

## 12. 폴백 처리

| 상황 | 처리 | API 영향 |
|---|---|---|
| 형태소 분석 실패 | 결정론적 특징만 사용 | 판단 계속 |
| RAG corpus 로드 실패 | 비RAG v0.2-D 호출 | 판단 계속, trace에 실패 기록 |
| 검색 결과 0건 | 빈 근거로 모델 호출 | 정상 처리 |
| 모든 점수가 낮음 | 빈 근거로 모델 호출 | 정상 처리 |
| 근거 간 충돌 | 근거 미전달 | 정상 처리 |
| 판단모델 전송 실패 | 판단 저장 금지 | HTTP 503 |
| 판단 계약 실패 | 제한된 계약 재시도 | 재실패 시 HTTP 503 |
| trace 저장 실패 | 판단과 trace 원자성 정책에 따라 rollback | 부분 저장 금지 |

RAG 장애를 `insufficient_evidence`로 위장하지 않는다. `insufficient_evidence`는 문장 자체의 근거가 부족할 때만 사용한다.

## 13. RAG trace 저장 계약

```json
{
  "judgment_id": 123,
  "rag_contract_version": "linguistic-rag-v0.1",
  "normalized_text_sha256": "...",
  "analyzer": {
    "name": "sudachipy",
    "version": "...",
    "dictionary_version": "...",
    "feature_hash": "..."
  },
  "corpus": {
    "version": "grammar-corpus-v0.1",
    "sha256": "..."
  },
  "candidates": [
    {
      "rule_id": "particle_destination_iku_01",
      "combined_score": 0.95,
      "grade": "high",
      "selected": true,
      "selection_reason": "top_relation_match"
    }
  ],
  "fallback_used": false,
  "latency_ms": 18.4
}
```

개인 식별자, 원시 음성, 불필요한 사용자 정보는 trace에 저장하지 않는다.

## 14. 대표 처리 예시

### 14.1 목적지 조사 오류

입력:

```text
明日は電車で病院を行きます。
```

처리:

1. L1이 `病院/を/行く`를 추출한다.
2. L2가 목적지–조사–이동동사 관계 후보를 만든다.
3. L3가 목적지 조사 규칙을 검색한다.
4. 관계와 기본형이 모두 일치해 `high` 근거가 된다.
5. 판단모델이 `病院に行きます`로 최소 교정한다.

### 14.2 정상 경로 조사 `を`

입력:

```text
公園をゆっくり散歩しました。
```

처리:

1. `公園/を/散歩する`를 추출한다.
2. 목적지가 아니라 이동 경로 관계로 분류한다.
3. 경로 조사 `を` 정상 규칙이 검색된다.
4. 목적지 조사 오류 규칙에는 충돌 페널티가 적용된다.
5. 모델은 `acceptable`로 판단하고 원문을 유지한다.

### 14.3 미완성 문장

입력:

```text
私は昨日、病院に……
```

처리:

1. L0가 미완성·생략 표식을 감지한다.
2. `病院に` 뒤에 `行きました`를 임의 생성하지 않는다.
3. 검색 결과가 있더라도 완성 문장 근거로 사용하지 않는다.
4. 판단모델은 원문을 유지한 `insufficient_evidence`를 반환한다.

### 14.4 자연스러운 필러

입력:

```text
あのう、来週は大阪に行きます。
```

처리:

1. 필러를 삭제하지 않는다.
2. 필러 자체를 문법 오류 근거로 검색하지 않는다.
3. 이동 목적지 조사가 정상임을 확인한다.
4. 문체 개선을 강제하지 않고 `acceptable`로 판단한다.

## 15. 캐시와 버전 관리

### 15.1 캐시 키

```text
normalized_text_sha256
+ context_sha256
+ learner_level
+ analyzer_version
+ corpus_sha256
+ scorer_version
+ compressor_version
```

corpus 또는 점수기가 바뀌면 기존 캐시를 재사용하지 않는다.

### 15.2 버전 대상

- 입력 정규화 버전
- 형태소 분석기·사전 버전
- 관계 추출기 버전
- grammar/error corpus 해시
- score formula 버전
- 임계값 세트 버전
- 근거 압축 버전
- 판단 prompt·contract 버전

## 16. 관측 지표

| 영역 | 지표 |
|---|---|
| 검색 | 후보 0건 비율, high/medium/low 비율, 평균 후보 수 |
| 근거 | 모델 전달률, 충돌률, 폴백률, 오류 유형별 선택률 |
| 품질 | 과교정률, 탐지 정밀도·재현율, 허용 교정문, 보류 정확도 |
| 계약 | JSON 성공률, 원문 보존 위반, 허용 코드 위반 |
| 성능 | L1~L5별 p50/p95, 판단 포함 총 p95 |
| 피드백 | RAG 관련 disagreement, 모델 관련 disagreement, unreviewable |
| 재현성 | corpus·feature·prompt 해시 누락 건수 |

RAG가 적용된 문장과 비RAG 문장을 구분해 지표를 집계한다.

## 17. A/B 검증 절차

```text
A: 기존 Qwen3-4B v0.2-D, RAG 없음
B: 동일 모델·동일 생성 설정, 계층형 RAG 근거 있음
```

두 조건에서 모델, temperature 0, max token, 입력 순서와 채점기를 동일하게 유지한다.

### 17.1 필수 비교 지표

- JSON/구조 성공률
- 판단 정확도
- 정상 문장 과교정률
- 교정 탐지 정밀도·재현율
- 올바른 보류율
- 허용 최소 교정문
- 복합 오류 완전 교정
- RAG 근거 적중률
- RAG 관련 신규 오답 수
- 전체 p50/p95 지연시간

### 17.2 초기 채택 조건

- 과교정률 2% 이하
- 교정 탐지 정밀도 95% 이상
- JSON/구조 성공률 99% 이상
- 기존 v0.2-D보다 허용 교정문 성능이 감소하지 않을 것
- 보류 문장을 RAG가 임의 완성하는 사례 0건
- RAG가 없는 경우 기존 v0.2-D와 동등한 동작을 보일 것

기존 개발셋 결과는 회귀 분석에 사용한다. 최종 성능 주장은 새로 봉인한 미사용 평가셋에서만 한다.

## 18. 피드백모델과의 연결

피드백모델에는 RAG 점수나 GPU/Pi 출처를 직접 보여주지 않는다. 원문, 문맥, 학습자 수준과 판단모델의 결과만 전달해 특정 검색 근거에 편향되지 않게 한다.

피드백이 `disagree`이면 백엔드는 당시 RAG trace를 조회하고 다음 세 조건으로 재실행한다.

1. 당시 근거 재현
2. 검증된 정답 근거 강제
3. RAG 미사용

| 재실행 결과 | 개선 후보 |
|---|---|
| 정답 근거에서 회복 | `rag_fix` |
| 정답 근거에서도 실패 | `model_fix` |
| RAG 제거 시 회복 | `rag_poisoning_fix` |
| 양쪽 모두 문제 | `combined_fix` |
| 입력 자체가 불충분 | `input_issue` |

이 분류 결과가 admission 기준을 통과할 때만 학습 또는 corpus 수정 후보로 materialize한다.

## 19. 구현 의사코드

```python
def judge_with_linguistic_rag(request):
    snapshot = validate_and_normalize(request)
    gate = inspect_input(snapshot)

    features = extract_features(snapshot.normalized_text)
    relations = extract_relations(features, snapshot.context)

    candidates = retrieve_candidates(
        text=snapshot.normalized_text,
        relations=relations,
        learner_level=snapshot.learner_level,
        limit=5,
    )
    scored = score_candidates(candidates, features, relations, snapshot.context)
    evidence = compress_evidence(scored, max_items=2, max_chars=600)

    judgment = call_v02d(
        text=snapshot.original_text,
        context=snapshot.context,
        learner_level=snapshot.learner_level,
        retrieval_evidence=evidence,
    )
    validated = validate_contract(judgment, snapshot.original_text)
    edits = build_unicode_diff(snapshot.original_text, validated.corrected_text)

    with database.transaction():
        judgment_id = save_judgment(validated, edits)
        save_rag_trace(judgment_id, features, candidates, scored, evidence)
        enqueue_feedback_audit(judgment_id)

    return public_response(validated, edits)
```

실제 구현에서는 각 단계에 timeout, 버전, 해시와 관측 지표를 추가한다.

## 20. 구현 순서

1. 기존 grammar/error corpus에 안정적인 `rule_id`와 metadata를 부여한다.
2. 판단모델 여섯 오류 유형과 corpus 코드를 정규화한다.
3. 형태 특징과 관계 특징의 내부 schema를 고정한다.
4. metadata gate 기반 후보 검색기를 만든다.
5. 분해 가능한 점수기와 충돌 페널티를 구현한다.
6. 최대 두 근거를 만드는 압축기를 구현한다.
7. RAG trace 저장 구조와 해시를 추가한다.
8. `judgment-v0.3-rag` 입력 계약을 별도 버전으로 만든다.
9. 개발셋 A/B를 수행하고 과교정 회귀를 확인한다.
10. 필요할 때만 RAG 입력을 포함한 LoRA 보강 학습을 실시한다.
11. 새 미사용 holdout에서 단일 최종 평가를 수행한다.
12. 통과한 경우에만 기능 플래그 아래 staging에 연결한다.

## 21. 최종 원칙

- RAG는 판단기가 아니라 근거 공급자다.
- RAG 점수는 문법 정답 확률이 아니라 관련도다.
- 형태소 분석 결과도 확정 정답으로 사용하지 않는다.
- 근거는 많을수록 좋은 것이 아니라 직접 관련된 1~2개가 좋다.
- 검색 결과가 없으면 기존 판단모델이 정상적으로 동작해야 한다.
- 정상 최소대립 근거로 조사 표면형 기반 과교정을 막는다.
- RAG 오류 코드를 판단 계약 코드로 임의 왜곡하지 않는다.
- 모델 결과를 백엔드가 RAG 규칙으로 강제 변경하지 않는다.
- 판단과 RAG trace를 함께 저장해 모든 결과를 재현 가능하게 한다.
- 피드백 불일치 후 반사실 재실행으로 RAG와 모델의 책임을 분리한다.
- 자동 개선 후보 생성은 허용하지만 운영 반영은 관리자 승인 사항이다.

## 22. 발표용 요약

**계층형 RAG는 일본어 문장을 형태·관계·문법 규칙 순으로 분석하고, 관련도와 충돌 검사를 통과한 근거만 소형 판단모델에 전달한다. 판단 결과와 검색 trace를 함께 저장하며, 독립 피드백모델의 불일치가 발생하면 RAG 유무와 정답 근거를 사용한 반사실 재실행으로 검색 문제와 모델 문제를 구분한다.**
