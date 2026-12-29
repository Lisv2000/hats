# FORWARD OOS PROTOCOL (2027 data, immutable)

- **Research cutoff**: 2026-12-29. История 2023–2026 — исследовательская (in-sample).
- **Git commit**: `n/a (no git)`
- **Data hashes (sha256)**:
  - IMOEXF_15m.parquet: `7f33fe64f8949d9a22904ed41397fb1551ffcd87f2edafb1608a2a69ec4763c8`
  - IMOEXF_1h.parquet: `4325fe5e788029c6545eb9cad54c62eb7352efd6d05d54f9f173aaa26709f6a1`
  - IMOEXF_5m.parquet: `aaa41ab9622986179ed47d8f5a3f6003349a4d63a819ecd1e36575e7a6e8d1c2`
- **Feature definitions**: `src/hats/research/features.py` (build_features), версия — по коммиту выше.
- **Hypothesis registry**: `reports/HYPOTHESIS_REGISTRY_V4.json` (H01–H23, статусы).
- **Model parameters**: Ridge alpha=10, Logistic l2=1, Quantile tau=0.5 (numpy IRLS), features — 21 шт. (`scripts/ml_edge.py`).
- **Cost model**: комиссия 0.025%/сторона + слиппедж 1 тик/сторона (0.5) + спред N/A; модель `hats.research.cost_model`.
- **Statistical testing plan**: односторонний t-тест (H0: EV ≤ 0), block bootstrap по дням (300 бутстрэп), BH FDR 5%,
  минимальный объём выборки 100 независимых событий, обязательная проверка 2027 OOS без изменения параметров.
- **Acceptance criteria**: net EV > 0 и p_bh < 0.05 на 2027 OOS, знак сохраняется в ≥60% месяцев, maxDD ≤ 10% в симуляции,
  и только после этого — отдельное решение о LIVE (LIVE_GATE остаётся закрыт).
- **Правило**: новые тестовые данные нельзя использовать для повторной настройки той же версии модели; любое изменение
  параметров = новый зарегистрированный эксперимент (новая запись в реестре гипотез) с новой отсечкой данных.
