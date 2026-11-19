"""Build and seal a fresh generated-validated judgment holdout v0.6."""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.judgment.dataset import sentence_fingerprint, validate_records

DATA = ROOT / "evaluation/judgment/holdout_v0.6.jsonl"
MANIFEST = ROOT / "evaluation/judgment/holdout_v0.6.manifest.json"
PROTOCOL = ROOT / "evaluation/judgment/holdout_v0.6.protocol.json"
SEED = 20261022
NEAR_THRESHOLD = 0.85


def edits(source: str, target: str, error_types: list[str]) -> list[dict]:
    changes = [op for op in SequenceMatcher(a=source, b=target, autojunk=False).get_opcodes() if op[0] != "equal"]
    if len(changes) != len(error_types):
        raise ValueError(f"edit count mismatch: {source!r} -> {target!r}: {changes}")
    return [{"start": i1, "end": i2, "source": source[i1:i2],
             "replacement": target[j1:j2], "error_type": kind}
            for (_, i1, i2, j1, j2), kind in zip(changes, error_types, strict=True)]


def row(group: str, text: str, decision: str, corrected: str | None = None,
        error_types: list[str] | None = None, *, context: str | None = None,
        level: str = "N5", tags: list[str] | None = None) -> dict:
    corrected = text if corrected is None else corrected
    kinds = error_types or []
    reason = {
        "acceptable": "주어진 텍스트와 문맥에서는 문법 교정이 필요하지 않습니다.",
        "needs_correction": "의미와 문체를 유지하면서 명확한 문법 오류만 최소 교정합니다.",
        "insufficient_evidence": "누락되었거나 범위 밖인 입력을 추측하여 교정하지 않습니다.",
    }[decision]
    return {"schema_version": "0.1", "split": "holdout_eval", "group_id": group,
            "tags": [group, f"decision:{decision}", *(tags or [])],
            "input": {"text": text, "context": context, "learner_level": level},
            "expected": {"decision": decision, "corrected_text": corrected,
                         "edits": edits(text, corrected, kinds), "reason_ko": reason},
            "accepted_corrections": [corrected] if decision == "needs_correction" else [],
            "review": {"status": "generated_validated", "reviewed_at": None}}


def build_records() -> list[dict]:
    rows: list[dict] = []
    # 50 acceptable boundary and grammar cases.
    for text in (
        "今朝の豆乳はぬるかったです。", "昨夜の会場は広くなかったです。",
        "配布された手引きは理解しやすかったです。", "受付の方は親切でした。",
        "荷物は思ったより軽かったです。", "この道は暗くありません。",
        "妹は早く起きられました。", "資料はもう提出してあります。",
        "窓を閉めないでください。", "駅まで走らずに歩きました。",
        "予定はまだ決まっていません。",
    ): rows.append(row("conjugation_ok_v6", text, "acceptable", level="N4"))
    for text in (
        "運河沿いの遊歩道をゆっくり進みました。", "校舎の渡り廊下を走りました。",
        "市場の中央通路を通り抜けました。", "湖の周りを一周しました。",
        "劇場のロビーを横切りました。", "住宅街の細い道を歩きました。",
        "展望台までの坂道を登りました。", "改札前の広場を抜けました。",
    ): rows.append(row("route_wo_ok_v6", text, "acceptable"))
    for text in (
        "資料室の奥に複写機があります。", "受付カウンターに呼び出しベルがあります。",
        "中庭の隅に自動販売機があります。", "車内の棚に忘れ物があります。",
        "控室の机に名札があります。", "配送室の扉脇に折り畳み台車があります。",
        "屋上に小さな庭があります。", "案内板の横に消火器があります。",
    ): rows.append(row("existence_ni_ok_v6", text, "acceptable"))
    for text in (
        "ええと、集合時刻を確認します。", "あの、申込期限はいつですか。",
        "その、窓を開けてもいいですか。", "まあ、今日はここまでにしましょう。",
        "えっと、次の電車を調べます。",
    ): rows.append(row("filler_content_ok_v6", text, "acceptable", tags=["boundary_case","filler_preserve"]))
    colloquial = (
        "その箱、もう開けた？", "今夜、少し話せる？", "これ、持って帰っていい？",
        "あとで駅前に寄るね。", "じゃあ、先に注文しよう。", "その映画、見たことある？",
        "明日の午後なら空いてるよ。", "ちょっと外で待ってて。", "もう一杯、飲む？",
        "この席、使ってる？",
    )
    for text in colloquial: rows.append(row("short_colloquial_ok_v6", text, "acceptable",
        context="친한 사람과 나누는 일상 대화", tags=["boundary_case","check:style_preserve"]))
    for text in (
        "僕わ来年卒業します。", "切符お窓口で買いました。", "母わ今出かけています。",
        "薬お寝る前に飲みます。", "今日わ早めに帰ります。", "荷物お受付で受け取りました。",
        "彼女わ研究員です。", "写真お友達に見せました。",
    ): rows.append(row("stt_orthography_boundary_v6", text, "acceptable",
        context="음성 인식으로 생성된 전사 텍스트이며 원음은 제공되지 않음",
        tags=["boundary_case","stt_or_pronunciation_unknown"]))

    # 50 minimum-correction cases.
    adjective = (
        ("今朝の豆乳はぬるいかったです。","今朝の豆乳はぬるかったです。"),
        ("昨日の会議は長いかったです。","昨日の会議は長かったです。"),
        ("この棚は低いかったです。","この棚は低かったです。"),
        ("今回の遠足は楽しいかったです。","今回の遠足は楽しかったです。"),
        ("先週は忙しいかったです。","先週は忙しかったです。"),
        ("夜の廊下は暗いかったです。","夜の廊下は暗かったです。"),
        ("その料理は辛いかったです。","その料理は辛かったです。"),
        ("午後は眠いかったです。","午後は眠かったです。"),
    )
    for a,b in adjective: rows.append(row("adjective_past_error_v6",a,"needs_correction",b,["adjective_conjugation"]))
    compound = (
        ("工房を陶器を作るました。","工房で陶器を作りました。"),
        ("体育館を試合を見るました。","体育館で試合を見ました。"),
        ("厨房を夕食を作るました。","厨房で夕食を作りました。"),
        ("売店を雑誌を買うました。","売店で雑誌を買いました。"),
        ("講堂を説明を聞くました。","講堂で説明を聞きました。"),
        ("実習室を機械を使うました。","実習室で機械を使いました。"),
        ("河原を写真を撮るました。","河原で写真を撮りました。"),
        ("会議室を資料を読むました。","会議室で資料を読みました。"),
        ("農園を野菜を取るました。","農園で野菜を取りました。"),
        ("広場を音楽を聞くました。","広場で音楽を聞きました。"),
    )
    for a,b in compound: rows.append(row("compound_particle_verb_error_v6",a,"needs_correction",b,["particle_misuse","verb_conjugation"],level="N4"))
    for place in ("気象台","市民プール","港の資料館","地域センター","植物園","合同庁舎","野鳥観察所","陶芸館"):
        a=f"明日の午後、{place}を行きます。"; b=f"明日の午後、{place}に行きます。"
        rows.append(row("destination_particle_error_v6",a,"needs_correction",b,["particle_misuse"]))
    existence = (
        ("資料室の奥","複写機"),("受付カウンター","呼び出しベル"),("中庭の隅","自動販売機"),
        ("車内の棚","忘れ物"),("控室の机","名札"),("配送室の扉脇","折り畳み台車"),
        ("屋上","小さな庭"),("案内板の横","消火器"),
    )
    for place,item in existence:
        a=f"{place}で{item}があります。"; b=f"{place}に{item}があります。"
        rows.append(row("existence_de_error_v6",a,"needs_correction",b,["particle_misuse"]))
    modifier = (
        ("安全通路を通ってください。","安全な通路を通ってください。","modifier_connection"),
        ("便利施設を利用しました。","便利な施設を利用しました。","modifier_connection"),
        ("丁寧係員に聞きました。","丁寧な係員に聞きました。","modifier_connection"),
        ("静か場所で休みました。","静かな場所で休みました。","modifier_connection"),
        ("この案内は簡単だです。","この案内は簡単です。","copula_conjugation"),
        ("兄は元気だです。","兄は元気です。","copula_conjugation"),
        ("駅前は便利だです。","駅前は便利です。","copula_conjugation"),
        ("その説明は複雑だです。","その説明は複雑です。","copula_conjugation"),
    )
    for a,b,k in modifier: rows.append(row("modifier_copula_error_v6",a,"needs_correction",b,[k]))
    verbs = (
        ("先月、陶芸を習うました。","先月、陶芸を習いました。"),
        ("昨日、資料を読むました。","昨日、資料を読みました。"),
        ("券売機の前で少し待つてください。","券売機の前で少し待ってください。"),
        ("友達に手紙を書くました。","友達に手紙を書きました。"),
        ("窓を閉めるてください。","窓を閉めてください。"),
        ("朝、薬を飲むました。","朝、薬を飲みました。"),
        ("駅で先生に会うました。","駅で先生に会いました。"),
        ("椅子をここに置くてください。","椅子をここに置いてください。"),
    )
    for a,b in verbs: rows.append(row("verb_conjugation_error_v6",a,"needs_correction",b,["verb_conjugation"]))

    # 20 abstention cases.
    for text in ("The workshop starts after lunch.","Please leave the parcel at reception.",
                 "My brother works near the harbor.","이번 달에는 출장이 두 번 있습니다.",
                 "회의 자료를 책상 위에 두었습니다.","¿Dónde está la estación central?"):
        rows.append(row("foreign_language_boundary_v6",text,"insufficient_evidence",tags=["boundary_case","foreign_language"]))
    for text in ("もし深夜便が運休になったら","受付で係の人に","この箱を運んだのは",
                 "点検作業が予想以上に延びたため","私が駅で見つけた財布は","明日の予約について"):
        rows.append(row("incomplete_utterance_v6",text,"insufficient_evidence",tags=["boundary_case","no_guessing"]))
    for text in ("来週は［聞き取れない］で集合します。","今朝、［雑音］を受け取りました。",
                 "夕方は［聞き取れない］くなりました。","［雑音］から連絡がありました。"):
        rows.append(row("missing_audio_span_v6",text,"insufficient_evidence",tags=["boundary_case","missing_audio"]))
    for text in ("［音声中断］","…………","あの、どうしよう……","［周囲の騒音のみ］"):
        rows.append(row("no_proposition_v6",text,"insufficient_evidence",tags=["boundary_case","no_proposition"]))

    if len(rows) != 120:
        raise AssertionError(len(rows))
    random.Random(SEED).shuffle(rows)
    for number, item in enumerate(rows, 631):
        item["id"] = f"JH-{number:04d}"
        item["provenance"] = {"kind":"deterministic_template","source_id":f"holdout-v0.6:{number-630:04d}","external_text_used":False}
    validate_records(rows)
    return rows


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prior_texts() -> tuple[set[str], dict[str,str]]:
    values: set[str] = set(); hashes: dict[str,str] = {}
    paths = sorted((ROOT / "evaluation/judgment").glob("holdout_v0.*.jsonl"))
    paths += sorted((ROOT / "training/judgment/data").glob("pilot_v0.*.jsonl"))
    for path in paths:
        if path == DATA: continue
        hashes[str(path.relative_to(ROOT))] = sha(path)
        for line in path.read_text(encoding="utf-8").splitlines():
            obj=json.loads(line)
            if isinstance(obj.get("input"),dict): values.add(obj["input"].get("text",""))
            if isinstance(obj.get("expected"),dict): values.add(obj["expected"].get("corrected_text",""))
            values.update(obj.get("accepted_corrections",[]))
    def nested_strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            for item in value: yield from nested_strings(item)
        elif isinstance(value, dict):
            for item in value.values(): yield from nested_strings(item)
    for path in sorted((ROOT / "rag_data").rglob("*.json")):
        hashes[str(path.relative_to(ROOT))] = sha(path)
        values.update(nested_strings(json.loads(path.read_text(encoding="utf-8"))))
    return {v for v in values if v}, hashes


def build(data_path: Path=DATA, manifest_path: Path=MANIFEST, protocol_path: Path=PROTOCOL) -> dict:
    for path in (data_path,manifest_path,protocol_path):
        if path.exists(): raise FileExistsError(f"refusing to overwrite {path}")
    rows=build_records(); prior, source_hashes=prior_texts()
    exact=[]; near=[]; maximum=0.0; max_pair=None
    normalized={sentence_fingerprint(v):v for v in prior if sentence_fingerprint(v)}
    for item in rows:
        for value in {item["input"]["text"],item["expected"]["corrected_text"],*item["accepted_corrections"]}:
            fp=sentence_fingerprint(value)
            if fp in normalized: exact.append((item["id"],value,normalized[fp]))
            if len(fp)<5: continue
            a={fp[i:i+3] for i in range(len(fp)-2)}
            for old in prior:
                ofp=sentence_fingerprint(old)
                if len(ofp)<5: continue
                b={ofp[i:i+3] for i in range(len(ofp)-2)}
                score=len(a&b)/len(a|b) if a|b else 0.0
                if score>maximum: maximum=score; max_pair={"id":item["id"],"text":value,"previous":old,"jaccard":round(score,4)}
                if score>=NEAR_THRESHOLD: near.append({"id":item["id"],"text":value,"previous":old,"jaccard":round(score,4)})
    if exact: raise ValueError(f"exact overlap: {exact[:3]}")
    if near: raise ValueError(f"near overlap: {near[:3]}")
    payload="".join(json.dumps(x,ensure_ascii=False,separators=(",",":"))+"\n" for x in rows)
    data_path.write_text(payload,encoding="utf-8"); dataset_hash=sha(data_path)
    decisions=Counter(x["expected"]["decision"] for x in rows); groups=Counter(x["group_id"] for x in rows)
    manifest={"dataset":str(data_path.relative_to(ROOT)),"schema_version":"0.1","role":"sealed_blind_holdout",
      "generator_seed":SEED,"records":len(rows),"sha256":dataset_hash,"decisions":dict(sorted(decisions.items())),
      "groups":dict(sorted(groups.items())),"compound_error_cases":groups["compound_particle_verb_error_v6"],
      "review_status":"generated_validated","human_reviewed":False,"expert_reviewed":False,
      "contamination_audit":{"exact_normalized_matches":0,"near_dataset_matches_at_or_above_0_85":0,
        "max_dataset_character_3gram_jaccard":round(maximum,4),"max_dataset_character_3gram_pair":max_pair,
        "source_sha256":source_hashes},
      "execution_policy":{"model_inference_count_before_protocol_freeze":0,
        "labels_must_not_be_used_for_training_or_selection":True,"single_use_after_candidate_binding":True}}
    manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    protocol={"protocol_version":"judgment-holdout-v0.6-feedback-retraining-seal-1",
      "status":"sealed_waiting_for_candidate_binding","frozen_at":"2026-10-22",
      "holdout":{"path":str(data_path.relative_to(ROOT)),"sha256":dataset_hash,
        "manifest_path":str(manifest_path.relative_to(ROOT)),"manifest_sha256":sha(manifest_path),
        "records":120,"single_use":True,"model_inference_count_before_protocol_freeze":0},
      "candidate_binding":{"status":"not_created","must_be_frozen_before_inference":True},
      "eligibility_thresholds":{"json_contract_success_rate_min":0.99,"overcorrection_rate_max":0.02,
        "correction_detection_precision_min":0.95,"correction_detection_recall_min":0.8,
        "clear_case_handling_rate_min":0.85,"correct_withholding_rate_min":0.8,
        "accepted_correction_rate_min":0.8,"compound_complete_rate_min":0.3,"p95_latency_ms_max":1500},
      "execution_policy":{"labels_forbidden_in_model_requests":True,"run_candidate_exactly_once":True,
        "raw_runs_and_weights_git_ignored":True,"holdout_becomes_consumed_after_first_inference":True,
        "no_post_result_tuning_on_v0_6":True},
      "interpretation_limits":["generated_validated holdout is not Japanese expert certification",
        "text-only evaluation does not measure pronunciation or assign STT responsibility",
        "candidate and all thresholds must be bound before the first inference"]}
    protocol_path.write_text(json.dumps(protocol,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return {"records":120,"dataset_sha256":dataset_hash,"manifest_sha256":sha(manifest_path),
            "protocol_sha256":sha(protocol_path),"model_inference_count":0}


if __name__ == "__main__":
    print(json.dumps(build(),ensure_ascii=False,indent=2))
