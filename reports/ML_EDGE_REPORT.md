# ML EDGE REPORT (target: forward net return h=24, cost 0.098%)

Train 2024 → validation 2025 → retrospective 2026. Признаки: 21 стандартизованный признак (M5/M15/H1/H4/D1); volume_imbalance и cvd_slope исключены: в 2024 году volumeBuy/volumeSell нулевые (см. DATA_COVERAGE_REPORT).
Примечание: LightGBM недоступен: ModuleNotFoundError.

| Модель | Период | N | IC | Top-decile net EV % | Baseline net EV % |
|---|---|---|---|---|---|
| Ridge(alpha=10) | 2024 train | 38309 | 0.1543 | 0.0644 | -0.0894 |
| Ridge(alpha=10) | 2025 validation | 47428 | 0.0590 | 0.0000 | -0.0863 |
| Ridge(alpha=10) | 2026 retrospective | 56558 | 0.0442 | -0.0451 | -0.0996 |
| Logistic(l2=1) | 2024 train | 38309 | 0.1308 | 0.0426 | -0.0894 |
| Logistic(l2=1) | 2025 validation | 47428 | 0.0568 | -0.0161 | -0.0863 |
| Logistic(l2=1) | 2026 retrospective | 56558 | 0.0541 | -0.0552 | -0.0996 |
| Quantile(tau=0.5) | 2024 train | 38309 | 0.1426 | 0.0592 | -0.0894 |
| Quantile(tau=0.5) | 2025 validation | 47428 | 0.0619 | -0.0184 | -0.0863 |
| Quantile(tau=0.5) | 2026 retrospective | 56558 | 0.0638 | -0.0386 | -0.0996 |

Вывод: NO EDGE FOUND — ни одна модель не даёт устойчиво положительного top-decile net EV вне train.
