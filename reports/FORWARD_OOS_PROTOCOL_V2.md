# FORWARD OOS PROTOCOL V2 (immutable)

- Research cutoff: 2026-12-29. История 2023–2026 — исследовательская.
- Git commit: `0e79c73fad4bbeb35734c40d24d6864d0f73a5ba`.
- Data sha256: {
 "BR_5m.parquet": "b500889647cb0b8e9c01142e1dd3ead0aaaacd9cae008d19e663786b2f2b2650",
 "GAZP_5m.parquet": "b8ec55861e8877321d3fc1e3ba358fd64499cd3d08eeb081347d92dc846f04fb",
 "IMOEX_15m.parquet": "a97bbb9ccc785c1472106d1b159bcf8c4d67c7e1f6ecd8bbe042478fe980cabe",
 "IMOEX_1h.parquet": "e7979e4df763a6c040071e68c0d496d153a92be1d2bfc831a5c1e6c07760e2b2",
 "IMOEX_5m.parquet": "96b6c0ed5a7e628fef1713d00b80cd7bd3ea7023c25c54cd3d8eb970e224c4b0",
 "IMOEXF_15m.parquet": "7f33fe64f8949d9a22904ed41397fb1551ffcd87f2edafb1608a2a69ec4763c8",
 "IMOEXF_1h.parquet": "4325fe5e788029c6545eb9cad54c62eb7352efd6d05d54f9f173aaa26709f6a1",
 "IMOEXF_5m.parquet": "aaa41ab9622986179ed47d8f5a3f6003349a4d63a819ecd1e36575e7a6e8d1c2",
 "LKOH_5m.parquet": "83d0fc608383c3702fda09afafeb635e9ed835757585a7b3d605a5afcc6d19fe",
 "SBER_5m.parquet": "e50dfc9a43b7b1e6b31ac02856946f15d8959fbb381e48943050fb01f3727e53"
}
- Гипотезы: H10, H11 (заморожены), H01–H13 (архив), H14/H15 (проверены, отрицательные), H19 — DATA UNAVAILABLE.
- Параметры: H10/H11 — как в registry; ML — Ridge(alpha=10), Logistic(l2=1), Quantile(tau=0.5), 21 признак.
- Cost model: 0.025%/сторона + 1 тик/сторона (0.098% круг), спред N/A; вход open[i+1]; выход close[i+h].
- Statistical plan: односторонний t-тест (H0: EV≤0), block bootstrap по дням (300), BH FDR 5%, non-overlapping events,
  min n=100; для H10/H11 отдельно проверять excess_vs_baseline.
- Power analysis (σ≈1.2% на сделку, α=0.05 односторонний, power 80%):
| n (независимых сделок) | MDE (σ=1.2%) |
|---|---|
| 100 | 0.298% |
| 200 | 0.211% |
| 500 | 0.133% |
| 1000 | 0.094% |
| 2000 | 0.067% |
| 5000 | 0.042% |
- Acceptance: net EV>0 & p_bh<0.05 на OOS 2027, ≥60% положительных месяцев, DD≤10% в симуляции.
- Промежуточный анализ: только по расписанию (раз в квартал), без повторной оптимизации; любое изменение параметров = новый эксперимент.
