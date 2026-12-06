# Trace-driven cost-sensitive policy

- n=199, folds=5, cost_weight=0.01

| strategy | correct | accuracy | 95% CI | avg cost | cost/correct | actions |
|---|---:|---:|---|---:|---:|---|

> Router: depth=2, thresholds per fold=[0.2, 0.4, 0.45, 0.4, 0.1], features=['schema_tables', 'schema_columns', 'sql_tables', 'sql_joins', 'sql_group_by', 'sql_aggregates', 'agreement', 'initial_valid', 'row_count', 'contract_violations']
| policy | 103/199 | 0.5176 | [0.4485, 0.586] | 6990.7 | 13506.31 | {'escalate': 110, 'accept': 89} |
| weak | 95/199 | 0.4774 | [0.4091, 0.5466] | 883.02 | 1849.69 | {'accept': 199} |
| strong | 118/199 | 0.593 | [0.5236, 0.6588] | 8991.38 | 15163.42 | {'escalate': 196, 'accept': 3} |
| fixed_repair | 96/199 | 0.4824 | [0.414, 0.5515] | 889.99 | 1844.88 | {'accept': 196, 'repair': 3} |
| resample | 94/199 | 0.4724 | [0.4042, 0.5416] | 2629.28 | 5566.23 | {'resample': 196, 'accept': 3} |
| escalate | 118/199 | 0.593 | [0.5236, 0.6588] | 10737.39 | 18107.97 | {'escalate': 196, 'accept': 3} |
| oracle | 125/199 | 0.6281 | [0.5592, 0.6923] | 3083.1 | 4908.29 | {'accept': 168, 'escalate': 28, 'repair': 2, 'resample': 1} |
