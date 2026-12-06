# Execution-shape verifier policy (B-track v2)

- n=196, folds=5, dbs=11, label=weak_wrong, action=think, cost_weight=0.005
- observation: initial weak SQL only (no probe); deterministic execution-shape features; compact=True
- model: {'type': 'RandomForestClassifier', 'depth': 4, 'min_samples_leaf': 6, 'n_estimators': 500, 'class_weight': 'balanced'}
- thresholds per fold: [0.55, 0.45, 0.45, 0.5, 0.5]

| strategy | correct | accuracy | 95% CI | avg cost | cost/correct | actions |
|---|---:|---:|---|---:|---:|---|
| policy | 119/196 | 0.6071 | [0.5373, 0.6728] | 6173.05 | 10167.37 | {'think': 83, 'accept': 113} |
| weak | 95/196 | 0.4847 | [0.4157, 0.5543] | 885.49 | 1826.92 | {'accept': 196} |
| strong_off | 118/196 | 0.602 | [0.5322, 0.668] | 9117.96 | 15145.08 | {'strong_off': 196} |
| strong_think | 121/196 | 0.6173 | [0.5477, 0.6825] | 10881.28 | 17625.87 | {'strong_think': 196} |
| oracle | 131/196 | 0.6684 | [0.5998, 0.7305] | 2738.66 | 4097.53 | {'accept': 160, 'strong_think': 6, 'strong_off': 30} |

## Paired comparisons

- vs strong_off: {'policy_only': 12, 'baseline_only': 11, 'p_value': 1.0}
- vs strong_think: {'policy_only': 4, 'baseline_only': 6, 'p_value': 0.7539}

## Top features

- `shape_res_first_unique`: 0.5498
- `sql_select_exprs`: 0.3154
- `col_count`: 0.3117
- `shape_res_dup`: 0.3038
- `shape_res_cols`: 0.2969
- `shape_res_null`: 0.2072
- `shape_sql_order_by`: 0.1806
- `question_chars`: 0.1707
- `sql_order_by`: 0.1699
- `shape_res_rows`: 0.1676
- `row_count`: 0.1646
- `schema_columns`: 0.1568
- `question_words`: 0.1415
- `schema_tables`: 0.1312
- `schema_fks`: 0.1133
- `shape_res_col_q_cov`: 0.1078
- `shape_res_str_frac`: 0.1041
- `shape_res_numeric_frac`: 0.1021
- `full_tables`: 0.0978
- `shape_res_num_cols`: 0.0856
