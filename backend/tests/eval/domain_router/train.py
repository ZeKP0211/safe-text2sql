"""Train the in-domain weak_wrong router on the demo dataset.

Usage:
    python -m backend.tests.eval.domain_router.train --data data/runtime/router_dataset.jsonl

Outputs:
- backend/config/router_model.json  (pure-Python friendly LR artifact for deployment)
- data/runtime/router_train_report.json
- docs/evaluation/router_demo.md

Evaluation protocol: 5-fold GroupKFold over question templates. The threshold is
chosen INSIDE each training fold with accuracy - lambda * cost; the held-out fold
only applies it. No template is shared between train and test.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from pathlib import Path
from statistics import mean, median
from typing import Any, Optional

import numpy as np

from backend.contracts import ExecutionResult
from backend.routing.features import extract_router_features
from backend.tests.eval.domain_router.questions import QUESTIONS
from backend.tests.eval.metrics import wilson_interval

PROJECT_ROOT = Path(__file__).resolve().parents[4]
DB_PATH = PROJECT_ROOT / "data" / "dev_fixture.db"
DEFAULT_DATA = PROJECT_ROOT / "data" / "runtime" / "router_dataset.jsonl"
DEFAULT_MODEL = PROJECT_ROOT / "backend" / "config" / "router_model.json"
DEFAULT_REPORT = PROJECT_ROOT / "data" / "runtime" / "router_train_report.json"
DEFAULT_MD = PROJECT_ROOT / "docs" / "evaluation" / "router_demo.md"

COST_WEIGHT = 0.005
THRESHOLD_GRID = np.round(np.arange(0.05, 0.96, 0.05), 2)


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _expected_groups() -> dict[str, int]:
    conn = sqlite3.connect(DB_PATH)
    try:
        groups = {
            "部门": conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0],
            "产品线": conn.execute("SELECT COUNT(DISTINCT product_line) FROM sales_records").fetchone()[0],
            "季度": conn.execute("SELECT COUNT(DISTINCT quarter) FROM sales_records").fetchone()[0],
        }
    finally:
        conn.close()
    return {key: int(value) for key, value in groups.items()}


def _result(row: dict) -> ExecutionResult:
    return ExecutionResult(
        columns=list(row.get("columns") or []),
        column_types=dict(row.get("column_types") or {}),
        rows=list(row.get("rows") or []),
        row_count=len(row.get("rows") or []),
        truncated=bool(row.get("truncated")),
    )


def _guard_escalate(question: str, response: dict, expected: dict[str, int]) -> tuple[bool, str]:
    """Deterministic guard baseline, mirroring backend/api/main.py."""
    status = response.get("status")
    if status == "blocked":
        return False, "security_blocked"
    if status != "success":
        return True, "weak_not_success"
    rows = len(response.get("rows") or [])
    sql = (response.get("sql") or "").upper()
    if "人均" in question and "EMPLOYEES" in sql and "SALES_RECORDS" in sql:
        return True, "fanout"
    for label, needles in (
        ("部门", ("每个部门", "各部门", "所有部门")),
        ("产品线", ("每个产品线", "各产品线", "所有产品线")),
        ("季度", ("每个季度", "各季度", "所有季度")),
    ):
        if any(needle in question for needle in needles):
            if rows < expected[label]:
                return True, f"coverage:{label}"
            break
    import re

    match = re.search(r"前\s*(\d+)|top\s*(\d+)", question, re.IGNORECASE)
    if match:
        want = int(match.group(1) or match.group(2))
        if rows < want:
            return True, "topn_short"
    if rows == 0 and any(token in question for token in ("列出", "哪些", "每个", "各", "前")):
        return True, "empty_list"
    return False, "pass"


def _wilson(correct: int, n: int) -> list[Optional[float]]:
    low, high = wilson_interval(correct, n)
    return [None if low is None else round(low, 4), None if high is None else round(high, 4)]


def _summary(rows: list[dict], strategy: str, decisions: list[bool]) -> dict[str, Any]:
    correct = [row["strong_correct"] if escalate else row["weak_correct"]
               for row, escalate in zip(rows, decisions)]
    cost = [row["weak_tokens"] + (row["strong_tokens"] if escalate else 0.0)
            for row, escalate in zip(rows, decisions)]
    hits = sum(correct)
    return {
        "strategy": strategy,
        "n": len(rows),
        "correct": hits,
        "accuracy": round(hits / len(rows), 4) if rows else None,
        "accuracy_ci95": _wilson(hits, len(rows)) if rows else [None, None],
        "avg_cost": round(mean(cost), 2) if rows else None,
        "cost_per_correct": round(sum(cost) / hits, 2) if hits else None,
        "escalations": int(sum(decisions)),
        "escalation_rate": round(sum(decisions) / len(rows), 4) if rows else None,
    }


def _mcnemar(a: list[bool], b: list[bool]) -> dict[str, Any]:
    plus = sum(1 for x, y in zip(a, b) if x and not y)
    minus = sum(1 for x, y in zip(a, b) if not x and y)
    p_value = None
    if plus + minus:
        from scipy.stats import binomtest

        p_value = round(float(binomtest(min(plus, minus), plus + minus, 0.5).pvalue), 4)
    return {"only_a": plus, "only_b": minus, "p_value": p_value}


def _build_rows(weak: list[dict], strong_by_id: dict[str, dict], expected: dict[str, int]) -> list[dict]:
    questions = {q["id"]: q for q in QUESTIONS}
    rows = []
    missing_strong = []
    for response in weak:
        qid = response["id"]
        strong = strong_by_id.get(qid)
        if strong is None:
            missing_strong.append(qid)
            continue
        features = extract_router_features(
            questions[qid]["question"], response.get("sql") or "", _result(response), expected
        )
        weak_tokens = float((response.get("tokens") or {}).get("total_tokens") or 0.0)
        strong_tokens = float((strong.get("tokens") or {}).get("total_tokens") or 0.0)
        rows.append({
            "id": qid,
            "template": questions[qid]["template"],
            "question": questions[qid]["question"],
            "sql": response.get("sql") or "",
            "features": features,
            "weak_row_count": len(response.get("rows") or []),
            "weak_status": response.get("status"),
            "weak_correct": bool(response.get("correct")),
            "strong_correct": bool(strong.get("correct")),
            "weak_tokens": weak_tokens,
            "strong_tokens": strong_tokens,
        })
    if missing_strong:
        raise SystemExit(f"strong tier missing for {len(missing_strong)} ids, e.g. {missing_strong[:5]}")
    return rows


def _matrix(rows: list[dict], names: list[str]) -> np.ndarray:
    return np.array([[float(row["features"].get(name, 0.0) or 0.0) for name in names] for row in rows], dtype=float)


def _fit_threshold(train_probs: np.ndarray, rows: list[dict], train_idx: np.ndarray, cost_weight: float, scale: float) -> float:
    best_score, best_threshold = -1e18, 0.5
    for candidate in THRESHOLD_GRID:
        selected = train_probs >= candidate
        correct = sum(
            (rows[i]["strong_correct"] if selected[pos] else rows[i]["weak_correct"])
            for pos, i in enumerate(train_idx)
        )
        cost = sum(
            rows[i]["weak_tokens"] + (rows[i]["strong_tokens"] if selected[pos] else 0.0)
            for pos, i in enumerate(train_idx)
        )
        score = correct - cost_weight * cost / scale
        if score > best_score:
            best_score, best_threshold = score, float(candidate)
    return best_threshold


def main(argv: Optional[list[str]] = None) -> None:
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import GroupKFold
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default=str(DEFAULT_DATA))
    parser.add_argument("--model-out", default=str(DEFAULT_MODEL))
    parser.add_argument("--report-out", default=str(DEFAULT_REPORT))
    parser.add_argument("--md-out", default=str(DEFAULT_MD))
    parser.add_argument("--cost-weight", type=float, default=COST_WEIGHT)
    parser.add_argument("--folds", type=int, default=5)
    args = parser.parse_args(argv)

    dataset = _read_jsonl(Path(args.data))
    weak = [row for row in dataset if row.get("tier") == "weak"]
    strong_by_id = {row["id"]: row for row in dataset if row.get("tier") == "strong"}
    expected = _expected_groups()
    rows = _build_rows(weak, strong_by_id, expected)
    rows.sort(key=lambda row: row["id"])

    feature_names = sorted(rows[0]["features"])
    X = _matrix(rows, feature_names)
    y = np.array([0 if row["weak_correct"] else 1 for row in rows])
    groups = np.array([row["template"] for row in rows])
    weak_correct = [row["weak_correct"] for row in rows]
    strong_correct = [row["strong_correct"] for row in rows]
    weak_tokens = np.array([row["weak_tokens"] for row in rows])
    scale = float(mean(weak_tokens)) or 1.0

    n_splits = min(args.folds, len(set(groups)))
    splitter = GroupKFold(n_splits=n_splits)

    model_specs = {
        "logreg": lambda: make_pipeline(
            StandardScaler(),
            LogisticRegression(C=0.5, class_weight="balanced", max_iter=4000, random_state=0),
        ),
        "rf": lambda: RandomForestClassifier(
            n_estimators=300, max_depth=3, min_samples_leaf=5,
            class_weight="balanced", random_state=0, n_jobs=-1,
        ),
    }
    results: dict[str, dict] = {}
    oof_probs: dict[str, np.ndarray] = {}
    thresholds_per_fold: dict[str, list[float]] = {}
    fold_of_row = np.zeros(len(rows), dtype=int)
    for name, factory in model_specs.items():
        probs = np.zeros(len(rows))
        thresholds: list[float] = []
        for fold_index, (train_idx, test_idx) in enumerate(splitter.split(X, y, groups)):
            model = factory()
            model.fit(X[train_idx], y[train_idx])
            train_probs = model.predict_proba(X[train_idx])[:, 1]
            threshold = _fit_threshold(train_probs, rows, train_idx, args.cost_weight, scale)
            probs[test_idx] = model.predict_proba(X[test_idx])[:, 1]
            thresholds.append(threshold)
            fold_of_row[test_idx] = fold_index
        decisions = [bool(probs[index] >= thresholds[fold_of_row[index]]) for index in range(len(rows))]
        results[name] = {
            "auc": round(float(roc_auc_score(y, probs)), 4),
            "thresholds": thresholds,
            "summary": _summary(rows, name, decisions),
            "decisions": decisions,
            "probs": probs,
        }
        oof_probs[name] = probs
        thresholds_per_fold[name] = thresholds

    # Baselines on the same out-of-fold rows.
    guard_decisions = []
    guard_reasons = []
    for row in rows:
        pseudo_response = {
            "status": row["weak_status"],
            "rows": [None] * row["weak_row_count"],
            "sql": row["sql"],
        }
        escalate, reason = _guard_escalate(row["question"], pseudo_response, expected)
        guard_decisions.append(escalate)
        guard_reasons.append(reason)
    baselines = {
        "weak": _summary(rows, "weak", [False] * len(rows)),
        "strong": _summary(rows, "strong", [True] * len(rows)),
        "rules": _summary(rows, "rules", guard_decisions),
        "oracle": _summary(rows, "oracle", [
            (not row["weak_correct"]) and row["strong_correct"] for row in rows
        ]),
    }

    paired = {}
    for name in results:
        decisions = results[name]["decisions"]
        correct = [row["strong_correct"] if escalate else row["weak_correct"]
                   for row, escalate in zip(rows, decisions)]
        paired[name] = {
            "vs_weak": _mcnemar(correct, weak_correct),
            "vs_strong": _mcnemar(correct, strong_correct),
            "vs_rules": _mcnemar(correct, [row["strong_correct"] if escalate else row["weak_correct"]
                                           for row, escalate in zip(rows, guard_decisions)]),
        }

    winner = max(results, key=lambda name: (results[name]["auc"], results[name]["summary"]["correct"]))
    if not (0 < y.sum() < len(y)):
        raise SystemExit("label has a single class; need both weak-correct and weak-wrong rows")
    report = {
        "n": len(rows),
        "positive_weak_wrong": int(y.sum()),
        "positive_rate": round(float(y.mean()), 4),
        "templates": len(set(groups)),
        "features": len(feature_names),
        "folds": n_splits,
        "cost_weight": args.cost_weight,
        "guard_reason_counts": {reason: guard_reasons.count(reason) for reason in sorted(set(guard_reasons))},
        "models": {name: {k: v for k, v in payload.items() if k not in ("probs", "decisions")}
                   for name, payload in results.items()},
        "baselines": baselines,
        "paired": paired,
        "winner": winner,
    }

    # Final deployable artifact: logistic regression coefficients (pure Python inference).
    # RF remains a comparison row in the report; LR keeps deployment dependency-free.
    deploy_kind = "logreg"
    final_model = model_specs[deploy_kind]()
    final_model.fit(X, y)
    scaler = final_model.named_steps["standardscaler"]
    clf = final_model.named_steps["logisticregression"]
    scaler_mean = [float(v) for v in scaler.mean_]
    scaler_scale = [float(v) if v else 1.0 for v in scaler.scale_]
    coef = [float(v) for v in clf.coef_[0]]
    intercept = float(clf.intercept_[0])
    deploy_threshold = float(median(thresholds_per_fold[deploy_kind]))
    artifact = {
        "version": 1,
        "kind": deploy_kind,
        "label": "weak_wrong",
        "threshold": deploy_threshold,
        "features": feature_names,
        "scaler_mean": scaler_mean,
        "scaler_scale": scaler_scale,
        "coef": coef,
        "intercept": intercept,
        "meta": {
            "n": len(rows),
            "templates": len(set(groups)),
            "auc_oof": results[deploy_kind]["auc"],
            "positive_rate": round(float(y.mean()), 4),
            "cost_weight": args.cost_weight,
            "database": "data/dev_fixture.db",
        },
    }
    Path(args.model_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.model_out).write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")

    report["deploy"] = {"model": deploy_kind, "threshold": deploy_threshold,
                        "decision_rule": "escalate if p(weak_wrong) >= threshold",
                        "best_model_by_auc": winner}
    report["per_template"] = [
        {
            "id": row["id"], "template": row["template"], "question": row["question"],
            "weak_correct": row["weak_correct"], "strong_correct": row["strong_correct"],
            "prob": round(float(results[deploy_kind]["probs"][index]), 4),
            "escalate": bool(results[deploy_kind]["decisions"][index]),
            "guard": guard_reasons[index],
        }
        for index, row in enumerate(rows)
    ]
    Path(args.report_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# Demo-domain weak_wrong router",
        "",
        "> Gold provenance: questions and gold SQL are **AI/GPT-generated and execution-verified**,",
        "> not human-annotated. weak/strong models are independent of the gold. Treat this as a",
        "> self-built demo-domain set, not an official benchmark.",
        "",
        f"- n={len(rows)}, templates={len(set(groups))}, positives={int(y.sum())} ({y.mean():.1%}), folds={n_splits}",
        f"- features={len(feature_names)}, cost_weight={args.cost_weight}, winner={winner}",
        f"- deploy threshold (median of fold thresholds) = {deploy_threshold}",
        "",
        "| strategy | correct | accuracy | 95% CI | avg cost | cost/correct | escalations |",
        "|---|---:|---:|---|---:|---:|---:|",
    ]
    for key in ("weak", "strong", "rules"):
        item = baselines[key]
        lines.append(f"| {key} | {item['correct']}/{item['n']} | {item['accuracy']} | {item['accuracy_ci95']} | "
                     f"{item['avg_cost']} | {item['cost_per_correct']} | {item['escalations']} |")
    for name, payload in results.items():
        item = payload["summary"]
        lines.append(f"| {name} (OOF) | {item['correct']}/{item['n']} | {item['accuracy']} | {item['accuracy_ci95']} | "
                     f"{item['avg_cost']} | {item['cost_per_correct']} | {item['escalations']} |")
    item = baselines["oracle"]
    lines.append(f"| oracle | {item['correct']}/{item['n']} | {item['accuracy']} | {item['accuracy_ci95']} | "
                 f"{item['avg_cost']} | {item['cost_per_correct']} | {item['escalations']} |")
    auc_line = ", ".join(f"{name}={payload['auc']}" for name, payload in results.items())
    lines += ["", f"- AUC: {auc_line}",
              f"- deployed model: {deploy_kind} (best by AUC: {winner})",
              f"- paired vs weak: {paired[deploy_kind]['vs_weak']}",
              f"- paired vs strong: {paired[deploy_kind]['vs_strong']}",
              f"- paired vs rules: {paired[deploy_kind]['vs_rules']}",
              f"- guard reasons: {report['guard_reason_counts']}",
              "", "## Per-question decisions", "",
              "| id | template | weak | strong | p | escalate | guard |",
              "|---|---|---:|---:|---:|---|---|"]
    for row in report["per_template"]:
        lines.append(f"| {row['id']} | {row['template']} | {int(row['weak_correct'])} | {int(row['strong_correct'])} | "
                     f"{row['prob']} | {int(row['escalate'])} | {row['guard']} |")
    Path(args.md_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.md_out).write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({
        "n": len(rows), "positives": int(y.sum()), "best_by_auc": winner,
        "deployed": deploy_kind, "auc": results[deploy_kind]["auc"], "threshold": deploy_threshold,
        "weak": baselines["weak"], "strong": baselines["strong"], "rules": baselines["rules"],
        "oracle": baselines["oracle"], "model": results[deploy_kind]["summary"],
        "rf_auc": results["rf"]["auc"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
