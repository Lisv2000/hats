"""6A.4.1 finalization patch: actual-market risk equity (no stop-price substitution), evaluate risk
AFTER protective exits, harness fixes."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def rep(path: str, old: str, new: str, count: int = 1) -> None:
    p = ROOT / path
    s = p.read_text(encoding="utf-8")
    if old not in s:
        raise SystemExit(f"NOT FOUND in {path}: {old[:100]!r}")
    p.write_text(s.replace(old, new, count), encoding="utf-8")


PAPER_HELPER = '''        equity = self._ledger.equity(last_close)
        self._store.add_equity(now, equity, "paper_loop")
        emergency = control.emergency_close or self._kill.tripped

        def _apply_risk(eq_now: Decimal) -> RiskState:
            """Evaluate risk on ACTUAL market equity (never on an assumed stop price)."""
            self._refresh_anchors(now, eq_now)
            st_r = self._risk.evaluate(equity=eq_now, peak=Decimal(str(st["peak_equity"])),
                                       day_start=Decimal(str(st["day_start_equity"])),
                                       week_start=Decimal(str(st["week_start_equity"])), emergency=emergency, ts=now)
            if st_r is RiskState.EMERGENCY and not emergency:
                st_r = self._risk.clear_emergency(now, approved=True)
            if st_r in (RiskState.RESTRICTED, RiskState.HALT) and not emergency:
                st_r = self._risk.request_recovery(now, conditions_ok=not bool(st.get("reconcile_required")))
            return st_r

        qty = int(self._ledger.qty)'''

LIVE_HELPER = '''        equity = self._ledger.equity(bar_close)
        control = self._control.read() if self._control is not None else ControlState()
        emergency = control.emergency_close or self._kill.tripped

        def _apply_risk(eq_now: Decimal) -> RiskState:
            """Evaluate risk on ACTUAL market equity (never on an assumed stop price)."""
            self._refresh_anchors(now, eq_now)
            st_r = self._risk.evaluate(equity=eq_now, peak=Decimal(str(st["peak_equity"])),
                                       day_start=Decimal(str(st["day_start_equity"])),
                                       week_start=Decimal(str(st["week_start_equity"])), emergency=emergency, ts=now)
            if st_r in (RiskState.RESTRICTED, RiskState.HALT) and not emergency:
                st_r = self._risk.request_recovery(
                    now, conditions_ok=not self._risk.has_critical_restriction())
            return st_r'''

LIVE_OLD = '''        equity = self._ledger.equity(risk_px)
        control = self._control.read() if self._control is not None else ControlState()'''


def main() -> int:
    # ---------------- paper loop
    P = "src/hats/app/paper_loop.py"
    rep(P, '''        # risk equity is valued at the protective stop level when the close is beyond it (no phantom loss)
        risk_px = last_close
        _stop = self._state.get("stop")
        if self._ledger.qty != 0 and _stop:
            _sv = Decimal(str(_stop))
            if (self._ledger.qty > 0 and last_close < _sv) or (self._ledger.qty < 0 and last_close > _sv):
                risk_px = _sv
        equity = self._ledger.equity(risk_px)
        self._store.add_equity(now, equity, "paper_loop")
        self._refresh_anchors(now, equity)
        emergency = control.emergency_close or self._kill.tripped
        risk_state = self._risk.evaluate(equity=equity, peak=Decimal(str(st["peak_equity"])),
                                         day_start=Decimal(str(st["day_start_equity"])),
                                         week_start=Decimal(str(st["week_start_equity"])), emergency=emergency,
                                         ts=now)
        if risk_state is RiskState.EMERGENCY and not emergency:
            # the operator has reset the kill switch / emergency flag: explicit manual release
            risk_state = self._risk.clear_emergency(now, approved=True)
        if risk_state in (RiskState.RESTRICTED, RiskState.HALT) and not emergency:
            risk_state = self._risk.request_recovery(now, conditions_ok=not bool(st.get("reconcile_required")))
        qty = int(self._ledger.qty)''', PAPER_HELPER)
    # exits: re-evaluate after the protective exit (actual realised equity)
    rep(P, '''            fill = await self._execute(dec, None, now)
            self._reset_position(now)
            self._persist()
            return {"action": "emergency_exit"''', '''            fill = await self._execute(dec, None, now)
            self._reset_position(now)
            _apply_risk(self._ledger.equity(last_close))
            self._persist()
            return {"action": "emergency_exit"''')
    rep(P, '''                    fill = await self._execute(dec, px, now)
                    self._reset_position(now)
                    self._persist()
                    return {"action": "exit_stop"''', '''                    fill = await self._execute(dec, px, now)
                    self._reset_position(now)
                    _apply_risk(self._ledger.equity(last_close))
                    self._persist()
                    return {"action": "exit_stop"''')
    rep(P, '''                    fill = await self._execute(dec, None, now)
                    self._reset_position(now)
                    self._persist()
                    return {"action": "exit_opposite"''', '''                    fill = await self._execute(dec, None, now)
                    self._reset_position(now)
                    _apply_risk(self._ledger.equity(last_close))
                    self._persist()
                    return {"action": "exit_opposite"''')
    rep(P, '''            st["stop"] = str(stop)
            self._persist()
            return {"action": "hold", "side": side, "qty": abs(qty), "stop": str(stop), "equity": str(equity),
                    "risk_state": risk_state.value}''', '''            st["stop"] = str(stop)
            risk_state = _apply_risk(self._ledger.equity(last_close))
            self._persist()
            return {"action": "hold", "side": side, "qty": abs(qty), "stop": str(stop), "equity": str(equity),
                    "risk_state": risk_state.value}''')
    rep(P, '''        # --- flat: risk gates -> cooldown -> entry
        if not self._risk.allows_entry():''', '''        # --- flat: risk gates -> cooldown -> entry
        risk_state = _apply_risk(self._ledger.equity(last_close))
        if not self._risk.allows_entry():''')

    # ---------------- live loop
    L = "src/hats/app/live_loop.py"
    rep(L, '''        risk_px = bar_close
        _stop = st.get("stop")
        if self._ledger.qty != 0 and _stop:
            _sv = Decimal(str(_stop))
            if (self._ledger.qty > 0 and bar_close < _sv) or (self._ledger.qty < 0 and bar_close > _sv):
                risk_px = _sv
        equity = self._ledger.equity(risk_px)
        control = self._control.read() if self._control is not None else ControlState()
        emergency = control.emergency_close or self._kill.tripped
        self._refresh_anchors(now, equity)
        risk_state = self._risk.evaluate(equity=equity, peak=Decimal(str(st["peak_equity"])),
                                         day_start=Decimal(str(st["day_start_equity"])),
                                         week_start=Decimal(str(st["week_start_equity"])), emergency=emergency,
                                         ts=now)
        if risk_state in (RiskState.RESTRICTED, RiskState.HALT) and not emergency:
            risk_state = self._risk.request_recovery(now, conditions_ok=not self._risk.has_critical_restriction())
        qty = int(self._ledger.qty)''', LIVE_HELPER + "\n        qty = int(self._ledger.qty)")
    rep(L, '''            await self._send(dec, "EXIT", now)
            self._after_close(now)
            self._persist()
            return {"action": "emergency_exit"''', '''            await self._send(dec, "EXIT", now)
            self._after_close(now)
            _apply_risk(self._ledger.equity(bar_close))
            self._persist()
            return {"action": "emergency_exit"''')
    rep(L, '''                    await self._send(dec, "EXIT", now, price=px)
                    self._after_close(now)
                    self._persist()
                    return {"action": "exit_stop"''', '''                    await self._send(dec, "EXIT", now, price=px)
                    self._after_close(now)
                    _apply_risk(self._ledger.equity(bar_close))
                    self._persist()
                    return {"action": "exit_stop"''')
    rep(L, '''                    await self._send(dec, "EXIT", now)
                    self._after_close(now)
                    self._persist()
                    return {"action": "exit_opposite"''', '''                    await self._send(dec, "EXIT", now)
                    self._after_close(now)
                    _apply_risk(self._ledger.equity(bar_close))
                    self._persist()
                    return {"action": "exit_opposite"''')
    rep(L, '''            self._persist()
            return {"action": "hold", "side": side, "qty": abs(qty), "stop": st["stop"], "equity": str(equity),
                    "risk_state": risk_state.value}''', '''            risk_state = _apply_risk(self._ledger.equity(bar_close))
            self._persist()
            return {"action": "hold", "side": side, "qty": abs(qty), "stop": st["stop"], "equity": str(equity),
                    "risk_state": risk_state.value}''')
    rep(L, '''        # 5) flat: gates
        if not self._risk.allows_entry():''', '''        # 5) flat: gates
        risk_state = _apply_risk(self._ledger.equity(bar_close))
        if not self._risk.allows_entry():''')

    # ---------------- tests: harness settings
    T = "tests/test_phase6a4_1_risk_loop_parity.py"
    rep(T, '''                     settings=LoopSettings(starting_equity=Decimal("400000"), max_quantity=40,
                                           cooldown_minutes=0, bars_window=60, min_bars=3),''',
        '''                     settings=LoopSettings(starting_equity=Decimal("400000"), max_quantity=40,
                                           cooldown_minutes=0, bars_window=60, min_bars=1),''')
    rep(T, '''                    settings=LiveSettings(mode="SANDBOX", starting_equity=Decimal("400000"), max_quantity=40,
                                          cooldown_minutes=0, tick_stop=False, max_data_age_min=1e9,
                                          max_go_age_min=1e9, max_account_age_min=1e9, bars_window=60, min_bars=3),''',
        '''                    settings=LiveSettings(mode="SANDBOX", starting_equity=Decimal("400000"), max_quantity=40,
                                          cooldown_minutes=0, tick_stop=False, max_data_age_min=1e9,
                                          max_go_age_min=1e9, max_account_age_min=1e9, bars_window=60, min_bars=1),''')
    rep(T, '''                     settings=LoopSettings(starting_equity=Decimal("400000"), max_quantity=40, cooldown_minutes=0,
                                           bars_window=60, min_bars=3),''',
        '''                     settings=LoopSettings(starting_equity=Decimal("400000"), max_quantity=40, cooldown_minutes=0,
                                           bars_window=60, min_bars=1),''')
    rep(T, '''                                          max_go_age_min=1e9, max_account_age_min=1e9),
                    signal_fn=_sig_time, m15_score_fn=lambda _df: (0.0, 0.0), state_path=tmp / "st.json")
    broker.set_price("IMOEXF", Decimal(str(bars[2].close)))''',
        '''                                          max_go_age_min=1e9, max_account_age_min=1e9, bars_window=60,
                                          min_bars=1),
                    signal_fn=_sig_time, m15_score_fn=lambda _df: (0.0, 0.0), state_path=tmp / "st.json")
    broker.set_price("IMOEXF", Decimal(str(bars[2].close)))''')
    # recovery completion test: force a daily-loss RESTRICTED, then reset the day anchor after entering RECOVERY
    rep(T, '''    pol = RiskPolicy(max_daily_loss_pct=100.0, max_weekly_loss_pct=100.0)
    m = RiskStateMachine(pol)
    m.evaluate(equity=Decimal("100000"), ts=T0)
    m.evaluate(equity=Decimal("97500"), ts=T0 + timedelta(minutes=1))
    m.restricted_since = T0 - timedelta(hours=2)
    assert m.request_recovery(T0, conditions_ok=True) is RiskState.RECOVERY''',
        '''    pol = RiskPolicy()
    m = RiskStateMachine(pol)
    m.evaluate(equity=Decimal("100000"), ts=T0)
    m.evaluate(equity=Decimal("97500"), ts=T0 + timedelta(minutes=1))  # day loss 2.5% -> RESTRICTED
    m.restricted_since = T0 - timedelta(hours=2)
    assert m.request_recovery(T0, conditions_ok=True) is RiskState.RECOVERY
    m.day_start = m.equity  # the day anchor has rolled: no daily-limit cause inside RECOVERY''')
    rep(T, '''    m2 = RiskStateMachine(pol)
    m2.evaluate(equity=Decimal("100000"), ts=T0)
    m2.evaluate(equity=Decimal("97500"), ts=T0 + timedelta(minutes=1))
    m2.restricted_since = T0 - timedelta(hours=2)
    m2.request_recovery(T0, conditions_ok=True)''',
        '''    m2 = RiskStateMachine(pol)
    m2.evaluate(equity=Decimal("100000"), ts=T0)
    m2.evaluate(equity=Decimal("97500"), ts=T0 + timedelta(minutes=1))
    m2.restricted_since = T0 - timedelta(hours=2)
    m2.request_recovery(T0, conditions_ok=True)
    m2.day_start = m2.equity''')
    print("patch 6a4.1 final applied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
