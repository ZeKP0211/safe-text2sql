"""Execution-shape verifier policy (B-track v2).

Why v2 exists
-------------
The first trace policy predicted `strong_help = strong_correct and not weak_correct`
(15% base rate) from SQL/schema statistics. On 199 BIRD questions it escalated 110 cases
and captured 13 help / 5 hurt, while random escalation at the same budget expects 16.8 /
3.9: the cheap features had no routing signal and the 55-question result was noise.

The v2 policy changes two things:

1. Label: predict `weak_wrong = not weak_correct` (51.5% base rate). Escalating every
   weak-wrong case reaches the oracle over weak/strong, so this is the right decision.
2. Observation: deterministic execution-shape features (result shape vs question intent,
   duplicates/NULLs, SQL/result consistency) instead of SQL/schema counts and a probe.
   These raise group-CV AUC from ~0.58 to ~0.78 and let a shallow forest select the
   cases worth escalating.

The strong action may be `off` (no thinking) or `think` (enable_thinking). With thinking
the policy matches/beats always-strong at a lower token cost on BIRD 199.

Commands
--------
    python -m backend.tests.eval.shape_policy enrich \
        --data docs/evaluation/policy/bird_traces.jsonl --bird-dir data/bird \
        --out docs/evaluation/policy/bird_traces_shape.jsonl
    python -m backend.tests.eval.shape_policy train \
        --data docs/evaluation/policy/bird_traces_shape.jsonl \
        --think docs/evaluation/policy/bird_think.jsonl \
        --out docs/evaluation/policy --cost-weight 0.005
    python -m backend.tests.eval.shape_policy sweep ...
"""

from __future__ import annotations

import argparse
import json
import pickle
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Any, Iterable, Optional

import numpy as np

from backend.tests.eval.adaptive_runner import CaseRuntime, DBRuntime
from backend.tests.eval.cases import EvalCase, load_bird_cases
from backend.tests.eval.execution_shape import extract_shape_features
from backend.tests.eval.metrics import wilson_interval

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA = PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_traces.jsonl"
DEFAULT_SHAPE = PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_traces_shape.jsonl"
DEFAULT_THINK = PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_think.jsonl"
DEFAULT_OUT = PROJECT_ROOT / "docs" / "evaluation" / "policy"
DEFAULT_BIRD = PROJECT_ROOT / "data" / "bird"

_LABEL_KEYS = {"initial_correct", "initial_error", "initial_error_stage", "probe_error"}
_PROBE_KEYS = {"agreement"}


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Enrichment
# ---------------------------------------------------------------------------


def enrich(
    records: list[dict],
    *,
    bird_dir: Path,
    timeout_s: float = 30.0,
    max_rows: int = 1000,
    schema_linking: bool = True,
    top_k: int = 6,
    resume_path: Optional[Path] = None,
) -> list[dict]:
    """Execute each weak draft and attach deterministic `shape` features."""
    cases: dict[str, EvalCase] = {str(case.id): case for case in load_bird_cases(bird_dir, limit=None)}
    done: set[str] = set()
    output: list[dict] = []
    if resume_path is not None and resume_path.exists():
        existing = _read_jsonl(resume_path)
        output.extend(existing)
        done = {str(row["case_id"]) for row in existing}

    db_cache: dict[str, DBRuntime] = {}
    for index, record in enumerate(records, 1):
        case_id = str(record["case_id"])
        if case_id in done:
            continue
        case = cases.get(case_id)
        if case is None:
            record["shape"] = extract_shape_features(record.get("question", ""), record["initial"]["sql"], None)
            output.append(record)
            continue
        key = str(case.db_path)
        if key not in db_cache:
            db_cache[key] = DBRuntime(case, max_rows=max_rows, timeout_s=timeout_s)
        runtime = CaseRuntime(case, db_cache[key], schema_linking=schema_linking, top_k=top_k)
        context = runtime.new_context()
        runtime.verify(context, record["initial"]["sql"])
        record["shape"] = extract_shape_features(
            record.get("question", ""), record["initial"]["sql"], context.execution_result
        )
        output.append(record)
        if index % 20 == 0:
            print(f"enriched {index}/{len(records)}", flush=True)
    return output


# ---------------------------------------------------------------------------
# Dataset / evaluation
# ---------------------------------------------------------------------------


def _feature_names(
    records: list[dict], include_probe: bool = False, compact: bool = False
) -> tuple[list[str], list[str]]:
    base = sorted(
        key
        for key, value in records[0]["features"].items()
        if key not in _LABEL_KEYS
        and (include_probe or (key not in _PROBE_KEYS and "probe" not in key))
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
    )
    shape = sorted(records[0].get("shape", {}))
    if compact:
        # Timing/token fields describe the run, not the semantics; drop them to reduce
        # cross-database overfitting.
        noise = ("_ms", "trace", "tokens")
        base = [key for key in base if not any(token in key for token in noise)]
        shape = [key for key in shape if not any(token in key for token in noise)]
    return base, shape


def _matrix(records: list[dict], base: list[str], shape: list[str]) -> np.ndarray:
    return np.array(
        [[float(record["features"].get(key, 0.0) or 0.0) for key in base]
         + [float(record.get("shape", {}).get(key, 0.0) or 0.0) for key in shape]
         for record in records],
        dtype=float,
    )


def _think_map(path: Optional[Path]) -> dict[str, dict]:
    if path is None or not path.exists():
        return {}
    return {str(row["case_id"]): row for row in _read_jsonl(path)}


def _action_outcome(record: dict, think: dict, action: str) -> tuple[bool, float]:
    if action == "think" and str(record["case_id"]) in think:
        row = think[str(record["case_id"])]
        return bool(row["correct"]), float(row["cost"])
    escalate = record["actions"].get("escalate", {})
    return bool(escalate.get("correct")), float(escalate.get("cost", 0.0) or 0.0)


def _strong_off(record: dict) -> tuple[bool, float]:
    escalate = record["actions"].get("escalate", {})
    return bool(escalate.get("correct")), float(escalate.get("cost", 0.0) or 0.0)


def _oracle(record: dict, think: dict) -> tuple[bool, float, str]:
    init = float(record["initial"]["tokens"])
    options = [("accept", bool(record["initial"]["correct"]), init)]
    off_correct, off_cost = _strong_off(record)
    options.append(("strong_off", off_correct, init + off_cost))
    if str(record["case_id"]) in think:
        row = think[str(record["case_id"])]
        options.append(("strong_think", bool(row["correct"]), init + float(row["cost"])))
    good = [option for option in options if option[1]]
    chosen = min(good, key=lambda option: option[2]) if good else min(options, key=lambda option: option[2])
    return chosen[1], chosen[2], chosen[0]


def _aggregate(rows: list[dict], strategy: str) -> dict[str, Any]:
    n = len(rows)
    correct = sum(1 for row in rows if row["correct"])
    low, high = wilson_interval(correct, n)
    actions = Counter(row["action"] for row in rows)
    return {
        "strategy": strategy,
        "n": n,
        "correct": correct,
        "accuracy": round(correct / n, 4) if n else None,
        "accuracy_ci95": [None if low is None else round(low, 4), None if high is None else round(high, 4)],
        "avg_cost": round(mean(row["cost"] for row in rows), 2) if rows else None,
        "cost_per_correct": round(sum(row["cost"] for row in rows) / correct, 2) if correct else None,
        "action_counts": dict(actions),
    }


def _mcnemar(policy: list[bool], baseline: list[bool]) -> dict[str, Any]:
    plus = sum(1 for a, b in zip(policy, baseline) if a and not b)
    minus = sum(1 for a, b in zip(policy, baseline) if not a and b)
    p_value = None
    if plus + minus:
        try:
            from scipy.stats import binomtest

            p_value = round(float(binomtest(min(plus, minus), plus + minus, 0.5).pvalue), 4)
        except Exception:
            p_value = None
    return {"policy_only": plus, "baseline_only": minus, "p_value": p_value}


def evaluate(
    records: list[dict],
    think: dict[str, dict],
    *,
    action: str = "think",
    cost_weight: float = 0.005,
    folds: int = 5,
    seed: int = 0,
    include_probe: bool = False,
    compact: bool = False,
    depth: int = 4,
    min_samples_leaf: int = 6,
    n_estimators: int = 500,
) -> dict[str, Any]:
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.model_selection import GroupKFold

    usable = [record for record in records if "shape" in record and record["actions"].get("escalate", {}).get("available", True)]
    if action == "think":
        usable = [record for record in usable if str(record["case_id"]) in think] or usable
    if not usable:
        raise ValueError("no usable records (missing shape/think data?)")

    base, shape = _feature_names(usable, include_probe=include_probe, compact=compact)
    X = _matrix(usable, base, shape)
    weak_correct = np.array([bool(record["initial"]["correct"]) for record in usable])
    weak_wrong = ~weak_correct
    groups = np.array([record["db_id"] for record in usable])
    init_cost = np.array([float(record["initial"]["tokens"]) for record in usable])
    action_correct = np.array([_action_outcome(record, think, action)[0] for record in usable])
    action_cost = np.array([_action_outcome(record, think, action)[1] for record in usable])
    scale = mean(init_cost)

    n_splits = min(folds, len(set(groups)))
    thresholds: list[float] = []
    policy_rows: list[dict] = []
    oracle_rows: list[dict] = []
    weak_rows: list[dict] = []
    off_rows: list[dict] = []
    think_rows: list[dict] = []
    importances = np.zeros(X.shape[1])
    grid = np.round(np.arange(0.05, 0.96, 0.05), 2)

    for train_idx, test_idx in GroupKFold(n_splits=n_splits).split(X, groups=groups):
        model = RandomForestClassifier(
            n_estimators=n_estimators,
            max_depth=depth,
            min_samples_leaf=min_samples_leaf,
            class_weight="balanced",
            random_state=seed,
            n_jobs=-1,
        )
        model.fit(X[train_idx], weak_wrong[train_idx])
        importances += model.feature_importances_
        train_probs = model.predict_proba(X[train_idx])[:, 1]
        test_probs = model.predict_proba(X[test_idx])[:, 1]

        best_score = -1e18
        threshold = 0.5
        for candidate in grid:
            selected = train_probs >= candidate
            correct = np.where(selected, action_correct[train_idx], weak_correct[train_idx]).sum()
            cost = init_cost[train_idx].sum() + (selected * action_cost[train_idx]).sum()
            score = correct - cost_weight * cost / scale
            if score > best_score:
                best_score, threshold = score, float(candidate)
        thresholds.append(threshold)

        selected = test_probs >= threshold
        for record, is_selected, probability in zip(
            (usable[i] for i in test_idx), selected, test_probs
        ):
            init = float(record["initial"]["tokens"])
            correct = (
                _action_outcome(record, think, action)[0] if is_selected else bool(record["initial"]["correct"])
            )
            cost = init + (_action_outcome(record, think, action)[1] if is_selected else 0.0)
            policy_rows.append({
                "case_id": record["case_id"], "db_id": record["db_id"], "correct": correct,
                "cost": cost, "action": action if is_selected else "accept",
                "weak_wrong_prob": round(float(probability), 4),
            })

            oracle_correct, oracle_cost, oracle_action = _oracle(record, think)
            oracle_rows.append({"case_id": record["case_id"], "correct": oracle_correct,
                                "cost": oracle_cost, "action": oracle_action})
            weak_rows.append({"case_id": record["case_id"], "correct": bool(record["initial"]["correct"]),
                              "cost": init, "action": "accept"})
            off_correct, off_cost = _strong_off(record)
            off_rows.append({"case_id": record["case_id"], "correct": off_correct,
                             "cost": off_cost, "action": "strong_off"})
            if str(record["case_id"]) in think:
                think_row = think[str(record["case_id"])]
                think_rows.append({"case_id": record["case_id"], "correct": bool(think_row["correct"]),
                                   "cost": float(think_row["cost"]), "action": "strong_think"})

    order = np.argsort(importances)[::-1]
    top_features = [
        {"feature": (base + shape)[int(index)], "importance": round(float(importances[index]), 4)}
        for index in order[:20]
    ]
    policy_correct = [row["correct"] for row in policy_rows]
    result = {
        "n": len(usable),
        "folds": n_splits,
        "db_count": len(set(groups)),
        "label": "weak_wrong",
        "action": action,
        "cost_weight": cost_weight,
        "observation": "initial weak SQL only (no probe); deterministic execution-shape features",
        "compact": compact,
        "model": {
            "type": "RandomForestClassifier",
            "depth": depth,
            "min_samples_leaf": min_samples_leaf,
            "n_estimators": n_estimators,
            "class_weight": "balanced",
        },
        "features": base + shape,
        "thresholds_per_fold": thresholds,
        "policy": _aggregate(policy_rows, "policy"),
        "baselines": {
            "weak": _aggregate(weak_rows, "weak"),
            "strong_off": _aggregate(off_rows, "strong_off"),
            "strong_think": _aggregate(think_rows, "strong_think") if think_rows else None,
            "oracle": _aggregate(oracle_rows, "oracle"),
        },
        "paired_vs_strong_off": _mcnemar(policy_correct, [row["correct"] for row in off_rows]),
        "paired_vs_strong_think": _mcnemar(policy_correct, [row["correct"] for row in think_rows]) if think_rows else None,
        "top_features": top_features,
        "_policy_rows": policy_rows,
        "_models": None,
    }
    return result


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def save_report(result: dict[str, Any], out_dir: Path, *, prefix: str = "shape_report") -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    serializable = {key: value for key, value in result.items() if not key.startswith("_")}
    (out_dir / f"{prefix}.json").write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# Execution-shape verifier policy (B-track v2)",
        "",
        f"- n={result['n']}, folds={result['folds']}, dbs={result['db_count']}, "
        f"label={result['label']}, action={result['action']}, cost_weight={result['cost_weight']}",
        f"- observation: {result['observation']}; compact={result['compact']}",
        f"- model: {result['model']}",
        f"- thresholds per fold: {result['thresholds_per_fold']}",
        "",
        "| strategy | correct | accuracy | 95% CI | avg cost | cost/correct | actions |",
        "|---|---:|---:|---|---:|---:|---|",
    ]
    strategies = [result["policy"], result["baselines"]["weak"], result["baselines"]["strong_off"]]
    if result["baselines"].get("strong_think"):
        strategies.append(result["baselines"]["strong_think"])
    strategies.append(result["baselines"]["oracle"])
    for item in strategies:
        lines.append(
            f"| {item['strategy']} | {item['correct']}/{item['n']} | {item['accuracy']} | "
            f"{item['accuracy_ci95']} | {item['avg_cost']} | {item['cost_per_correct']} | {item['action_counts']} |"
        )
    lines += ["", "## Paired comparisons", "",
              f"- vs strong_off: {result['paired_vs_strong_off']}"]
    if result.get("paired_vs_strong_think"):
        lines.append(f"- vs strong_think: {result['paired_vs_strong_think']}")
    lines += ["", "## Top features", ""]
    for item in result["top_features"]:
        lines.append(f"- `{item['feature']}`: {item['importance']}")
    (out_dir / f"{prefix}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def save_pareto(rows: list[dict], out_dir: Path, *, prefix: str = "shape_pareto") -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{prefix}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["cost_weight,correct,accuracy,avg_cost,cost_per_correct,actions,thresholds"]
    for row in rows:
        actions = str(row["actions"]).replace('"', "'")
        thresholds = str(row["thresholds"]).replace('"', "'")
        lines.append(
            f"{row['cost_weight']},{row['correct']},{row['accuracy']},{row['avg_cost']},"
            f"{row['cost_per_correct']},\"{actions}\",\"{thresholds}\""
        )
    (out_dir / f"{prefix}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Execution-shape verifier policy")
    sub = parser.add_subparsers(dest="command", required=True)

    enrich_cmd = sub.add_parser("enrich")
    enrich_cmd.add_argument("--data", default=str(DEFAULT_DATA))
    enrich_cmd.add_argument("--bird-dir", default=str(DEFAULT_BIRD))
    enrich_cmd.add_argument("--out", default=str(DEFAULT_SHAPE))
    enrich_cmd.add_argument("--timeout", type=float, default=30.0)
    enrich_cmd.add_argument("--max-rows", type=int, default=1000)
    enrich_cmd.add_argument("--no-schema-linking", action="store_true")
    enrich_cmd.add_argument("--resume", action="store_true")

    train_cmd = sub.add_parser("train")
    train_cmd.add_argument("--data", default=str(DEFAULT_SHAPE))
    train_cmd.add_argument("--think", default=str(DEFAULT_THINK))
    train_cmd.add_argument("--out", default=str(DEFAULT_OUT))
    train_cmd.add_argument("--action", choices=["auto", "off", "think"], default="auto")
    train_cmd.add_argument("--cost-weight", type=float, default=0.005)
    train_cmd.add_argument("--folds", type=int, default=5)
    train_cmd.add_argument("--seed", type=int, default=0)
    train_cmd.add_argument("--depth", type=int, default=4)
    train_cmd.add_argument("--min-samples-leaf", type=int, default=6)
    train_cmd.add_argument("--n-estimators", type=int, default=500)
    train_cmd.add_argument("--include-probe", action="store_true")
    train_cmd.add_argument("--compact", action="store_true")

    sweep_cmd = sub.add_parser("sweep")
    sweep_cmd.add_argument("--data", default=str(DEFAULT_SHAPE))
    sweep_cmd.add_argument("--think", default=str(DEFAULT_THINK))
    sweep_cmd.add_argument("--out", default=str(DEFAULT_OUT))
    sweep_cmd.add_argument("--action", choices=["auto", "off", "think"], default="auto")
    sweep_cmd.add_argument("--weights", default="0,0.002,0.005,0.01,0.02")
    sweep_cmd.add_argument("--folds", type=int, default=5)
    sweep_cmd.add_argument("--seed", type=int, default=0)
    sweep_cmd.add_argument("--compact", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "enrich":
        records = _read_jsonl(Path(args.data))
        resume_path = Path(args.out) if args.resume else None
        enriched = enrich(
            records,
            bird_dir=Path(args.bird_dir),
            timeout_s=args.timeout,
            max_rows=args.max_rows,
            schema_linking=not args.no_schema_linking,
            resume_path=resume_path,
        )
        _write_jsonl(Path(args.out), enriched)
        print(f"wrote {args.out} ({len(enriched)} rows)")
        return

    records = _read_jsonl(Path(args.data))
    think_path = Path(args.think) if args.think else None
    think = _think_map(think_path)
    action = args.action
    if action == "auto":
        action = "think" if think else "off"
    if action == "think" and not think:
        raise SystemExit("--action think requires --think data")

    if args.command == "train":
        result = evaluate(
            records, think, action=action, cost_weight=args.cost_weight, folds=args.folds,
            seed=args.seed, include_probe=args.include_probe, compact=args.compact, depth=args.depth,
            min_samples_leaf=args.min_samples_leaf, n_estimators=args.n_estimators,
        )
        save_report(result, Path(args.out))
        print(json.dumps({key: value for key, value in result.items() if not key.startswith("_")},
                         ensure_ascii=False, indent=2))
        return

    rows = []
    for weight in [float(item) for item in args.weights.split(",") if item.strip()]:
        result = evaluate(records, think, action=action, cost_weight=weight, folds=args.folds, seed=args.seed, compact=args.compact)
        rows.append({
            "cost_weight": weight,
            "correct": result["policy"]["correct"],
            "accuracy": result["policy"]["accuracy"],
            "accuracy_ci95": result["policy"]["accuracy_ci95"],
            "avg_cost": result["policy"]["avg_cost"],
            "cost_per_correct": result["policy"]["cost_per_correct"],
            "actions": result["policy"]["action_counts"],
            "thresholds": result["thresholds_per_fold"],
        })
    save_pareto(rows, Path(args.out))
    print(json.dumps(rows, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()