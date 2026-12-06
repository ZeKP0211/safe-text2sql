# Trace-driven cost-sensitive policy

- n=55, folds=5, cost_weight=0.01

| strategy | correct | accuracy | 95% CI | avg cost | cost/correct | actions |
|---|---:|---:|---|---:|---:|---|

> Router: depth=2, thresholds per fold=[0.1, 0.1, 0.1, 0.1, 0.1], features=['schema_tables', 'schema_columns', 'sql_tables', 'sql_joins', 'sql_group_by', 'sql_aggregates', 'agreement', 'initial_valid', 'row_count', 'contract_violations']
| policy | 33/55 | 0.6 | [0.4681, 0.7188] | 7220.16 | 12033.61 | {'accept': 23, 'escalate': 32} |
| weak | 29/55 | 0.5273 | [0.3979, 0.6531] | 878.33 | 1665.79 | {'accept': 55} |
| strong | 33/55 | 0.6 | [0.4681, 0.7188] | 8768.05 | 14613.42 | {'escalate': 53, 'accept': 2} |
| fixed_repair | 29/55 | 0.5273 | [0.3979, 0.6531] | 878.33 | 1665.79 | {'accept': 55} |
| resample | 29/55 | 0.5273 | [0.3979, 0.6531] | 2585.53 | 4903.59 | {'resample': 53, 'accept': 2} |
| escalate | 33/55 | 0.6 | [0.4681, 0.7188] | 10473.07 | 17455.12 | {'escalate': 53, 'accept': 2} |
| oracle | 37/55 | 0.6727 | [0.541, 0.7819] | 3381.98 | 5027.27 | {'accept': 47, 'escalate': 8} |
