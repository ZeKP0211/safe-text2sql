# Demo-domain router dataset

115 Chinese business questions over `data/dev_fixture.db` (4 departments, 8 employees,
12 sales records), grouped into 22 question templates.

## Gold provenance

- Questions and gold SQL are **AI/GPT-generated**, then executed against the frozen demo
  database and checked against hand-computed rows. They are **not** human-annotated.
- The weak (`deepseek-v4.1-flash-1017`) and strong (`qwen4-max`) models being judged never
  see the gold SQL; labels come from comparing executed result sets.
- One calibration pass (43 questions) made the requested columns explicit
  (`是多少` → one column; entity+metric questions say `返回X和Y`). This was based on the
  question wording, but it was informed by observed mismatches and should be disclosed.
- Remaining risk is semantic interpretation of the wording. Treat this as a self-built,
  execution-verified demo set, not an official benchmark; a human spot-check is recommended.

## Reproduce

```bash
python -m backend.tests.eval.domain_router.verify_gold      # execute all gold SQL
python -m backend.tests.eval.domain_router.run_dataset --tiers weak,strong
python -m backend.tests.eval.domain_router.rejudge          # re-judge stored outputs
python -m backend.tests.eval.domain_router.train            # GroupKFold + deploy artifact
```

`run_dataset` needs `USE_MOCK_PIPELINE=false` and `OPENAI_API_KEY` in the repo `.env`
(git-ignored). Raw model outputs are stored in `data/runtime/router_dataset.jsonl`
(git-ignored); the trained artifact is `backend/config/router_model.json`.

## Evaluation protocol

- Label: `weak_wrong = not weak_correct`, where correctness is column-count + value match
  against gold (order-sensitive only for ordering/top-N questions).
- 5-fold `GroupKFold` by template; threshold chosen inside each training fold with
  `correct - 0.005 * cost / mean_weak_tokens`; the test fold only applies it.
- Deployed model is an L2 logistic regression exported as JSON (pure-Python inference);
  a shallow RF is kept as a comparison row only.
