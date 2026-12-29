"""Hypothesis registry: formalised event, minimal params and economic rationale (fixed before testing)."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Hypothesis:
    id: str
    name: str
    sides: tuple[str, ...]
    params: dict[str, float | str]
    event: str
    rationale: str


HYPOTHESES: tuple[Hypothesis, ...] = (
    Hypothesis("H01", "VWAP Mean Reversion", ("LONG", "SHORT"), {"vwap_z": 2.0, "confirm_bar": 1},
               "vwap_z < -2 (LONG) / > +2 (SHORT) and close reverts against the deviation",
               "Краткосрочный отрыв цены от VWAP на 2σ — ликвидностный перекос; ожидается возврат к средней."),
    Hypothesis("H02", "Trend Pullback", ("LONG", "SHORT"), {"ema_slope_atr": 0.1, "rsi": 40, "trend_h1": 1},
               "v2: trend_h1 up & RSI14 < 40 (LONG); trend_h1 down & RSI14 > 60 (SHORT)",
               "Тренд H1 вверх, локальный откат (RSI<40) — вход по тренду на просадке."),
    Hypothesis("H03", "Donchian Breakout", ("LONG", "SHORT"), {"donchian": 20, "rvol": 1.5},
               "close > Donchian(20) high prev bar and rvol > 1.5 (LONG); mirror SHORT",
               "Пробой 20-барного экстремума с объёмом = продолжение движения."),
    Hypothesis("H04", "Volume Impulse", ("LONG", "SHORT"), {"rvol": 2.0, "ret_atr": 0.5},
               "rvol > 2 and |ret1| > 0.5*ATR, direction of the bar",
               "Аномальный объём + направленное движение — краткосрочная инерция."),
    Hypothesis("H05", "Impulse Exhaustion", ("LONG", "SHORT"), {"bars": 3, "rvol": 1.5, "vwap_z": 2.0},
               "3 same-direction bars, rvol > 1.5, |vwap_z| > 2 -> fade",
               "Истощение импульса после серии однонаправленных баров на растянутом VWAP."),
    Hypothesis("H06", "CVD Divergence", ("LONG", "SHORT"), {"lookback": 20, "cvd_slope": 0.05},
               "new 20-bar low with positive CVD slope (LONG); new high with negative CVD slope (SHORT)",
               "Дивергенция цены и потока ордеров (CVD) — скрытое накопление/распределение."),
    Hypothesis("H07", "Directional Volume Imbalance", ("LONG", "SHORT"), {"window": 20, "imbalance": 0.4},
               "volume_imbalance(20) > 0.4 (LONG) / < -0.4 (SHORT)",
               "Преобладание агрессивных покупок/продаж за 20 баров даёт направленный перевес."),
    Hypothesis("H08", "Opening Range Breakout", ("LONG", "SHORT"), {"or_bars": 3, "window_bars": 9},
               "break of the first 15-min range during bars 4..12 of the session",
               "Пробой диапазона открытия — классический внутридневной breakout-эффект."),
    Hypothesis("H09", "Gap Reversion", ("LONG", "SHORT"), {"gap_atr": 1.0},
               "first bar of the day: gap_atr < -1 (LONG) / > +1 (SHORT)",
               "Гэп против предыдущего закрытия без новостного продолжения возвращается."),
    Hypothesis("H10", "Volatility Compression", ("LONG", "SHORT"), {"atr_rank": 0.15, "donchian": 20},
               "atr_pct_rank < 0.15 and Donchian(20) break in a direction",
               "Сжатие волатильности перед расширением — вход в сторону расширения."),
    Hypothesis("H11", "Session Seasonality", ("LONG", "SHORT"), {"lookback_year": 2024, "top_frac": 0.10},
               "time-of-day buckets with the best/worst mean 24-bar return of the discovery year",
               "Внутридневная сезонность ликвидности/потоков (параметры заморожены на 2024)."),
    Hypothesis("H12", "Multi-Timeframe Alignment", ("LONG", "SHORT"), {"rsi": 45, "trend_h1": 1, "trend_m15": 1},
               "H1 trend and M15 trend agree and RSI14 is not extended against it",
               "Согласованность трендов H1/M15 + локальный откат M5 — вход по старшему тренду."),
    Hypothesis("H13", "Multi-Timeframe Volatility Expansion", ("LONG", "SHORT"),
               {"atr_rank_m15": 0.35, "session_utc": "07:00-15:00", "donchian": 20},
               "H4 regime + H1 direction + M15 volatility compression + M5 Donchian breakout + M15 confirmation + session filter",
               "Сжатие волатильности M15 в направлении старших трендов H4/H1, пробой M5 с подтверждением M15."),
)


def registry_json() -> list[dict[str, object]]:
    return [asdict(h) for h in HYPOTHESES]
