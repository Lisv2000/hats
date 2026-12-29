# SMART EXECUTION REPORT

- Spread distribution: DATA UNAVAILABLE (нет исторических bid/ask; snapshot есть только в реальном времени).
- Microprice / book imbalance / depth / market impact: только snapshot (рекордер готов, история начнётся с запуска).
- Fill probability / partial fills / adverse selection: без стакана — сценарные оценки (Phase 3: EXECUTION_MODEL_REPORT.md):
  MARKET (base), LIMIT touch (оптимистичный), LIMIT penetration ≥1 тик (консервативный), MARKETABLE_LIMIT, PARTIAL_FILL (ёмкость ×0.5),
  CANCEL_REPLACE (лаг 1 бар).
- Сравнение с рыночным исполнением на одинаковом наборе событий: выполнено для лучшего кандидата (H10 SHORT h=288);
  лимитные варианты — сценарные, не гарантия исполнения.
- Вывод: без записи стакана/сделок SMART EXECUTION остаётся сценарным.
