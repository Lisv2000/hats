"""Phase 6A.4.1 patch: hard-limit lock, recovery attempt budgets, recovery completion criteria,
restart_pending gate, restriction audit events, LiveLoop restriction integration."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def rep(path: str, old: str, new: str, count: int = 1) -> None:
    p = ROOT / path
    s = p.read_text(encoding="utf-8")
    if old not in s:
        raise SystemExit(f"NOT FOUND in {path}: {old[:90]!r}")
    p.write_text(s.replace(old, new, count), encoding="utf-8")


def main() -> int:
    R = "src/hats/risk/risk_states.py"

    # ---------------- policy fields
    rep(R, "    recovery_exit_day_loss_pct: float = 1.0",
        "    recovery_exit_day_loss_pct: float = 1.0\n"
        "    recovery_progress_min_pct: float = 0.25  # evidence of recovery: equity must improve this much\n"
        "    max_recovery_attempts_lifetime: int = 6  # experimental, never reset by a new epoch\n"
        "    max_recovery_attempts_period: int = 3  # experimental, per UTC day\n"
        "    manual_epoch_can_override_hard_limit: bool = False  # experimental, default: NO")

    # ---------------- machine fields
    rep(R,
        "        self.recovery_since: datetime | None = None\n"
        "        self.recovery_start_equity: Decimal | None = None\n"
        "        self.recovery_attempts: int = 0",
        "        self.recovery_since: datetime | None = None\n"
        "        self.recovery_start_equity: Decimal | None = None\n"
        "        self.recovery_peak_equity: Decimal | None = None\n"
        "        self.recovery_kind: str = \"FINANCIAL\"\n"
        "        self.recovery_attempts: int = 0  # per epoch (kept for backward compatibility)\n"
        "        self.recovery_attempts_lifetime: int = 0\n"
        "        self.recovery_attempts_period: int = 0\n"
        "        self.period_day: str | None = None\n"
        "        self.restart_pending: bool = False")

    # ---------------- recovery progress metric
    rep(R,
        "    def recovery_loss_pct(self) -> float:\n"
        "        if self.recovery_start_equity is None:\n"
        "            return 0.0\n"
        "        return _pct(self.recovery_start_equity, self.equity)",
        "    def recovery_loss_pct(self) -> float:\n"
        "        if self.recovery_start_equity is None:\n"
        "            return 0.0\n"
        "        return _pct(self.recovery_start_equity, self.equity)\n"
        "\n"
        "    def recovery_progress_pct(self) -> float:\n"
        "        if self.recovery_start_equity is None or self.recovery_start_equity <= 0:\n"
        "            return 0.0\n"
        "        peak = self.recovery_peak_equity or self.recovery_start_equity\n"
        "        return float((peak - self.recovery_start_equity) / self.recovery_start_equity * Decimal(\"100\"))")

    # ---------------- metrics dataclass: add attempt counters
    rep(R,
        "    recovery_attempts: int\n"
        "    recovery_loss_pct: float\n"
        "    active_restrictions: list[str] = field(default_factory=list)",
        "    recovery_attempts: int\n"
        "    recovery_loss_pct: float\n"
        "    active_restrictions: list[str] = field(default_factory=list)\n"
        "    recovery_attempts_lifetime: int = 0\n"
        "    recovery_attempts_period: int = 0\n"
        "    recovery_kind: str = \"FINANCIAL\"\n"
        "    recovery_progress_pct: float = 0.0\n"
        "    restart_pending: bool = False\n"
        "    hard_limit_lock: bool = False")

    rep(R,
        "            recovery_attempts=self.recovery_attempts, recovery_loss_pct=round(self.recovery_loss_pct(), 6),\n"
        "            active_restrictions=self.active_restrictions())",
        "            recovery_attempts=self.recovery_attempts, recovery_loss_pct=round(self.recovery_loss_pct(), 6),\n"
        "            active_restrictions=self.active_restrictions(),\n"
        "            recovery_attempts_lifetime=self.recovery_attempts_lifetime,\n"
        "            recovery_attempts_period=self.recovery_attempts_period, recovery_kind=self.recovery_kind,\n"
        "            recovery_progress_pct=round(self.recovery_progress_pct(), 6),\n"
        "            restart_pending=self.restart_pending, hard_limit_lock=self.hard_limit_lock())")

    # ---------------- restriction events
    rep(R,
        "    def set_restriction(self, code: str, detail: str = \"\", *, source: str = \"OPERATIONAL\",\n"
        "                        ts: datetime | None = None) -> None:\n"
        "        if code not in self.restrictions:\n"
        "            self.restrictions[code] = Restriction(code=code, source=source, since=_iso(ts) or \"\", detail=detail)\n"
        "\n"
        "    def clear_restriction(self, code: str) -> None:\n"
        "        self.restrictions.pop(code, None)",
        "    def set_restriction(self, code: str, detail: str = \"\", *, source: str = \"OPERATIONAL\",\n"
        "                        ts: datetime | None = None) -> None:\n"
        "        if code not in self.restrictions:\n"
        "            self.restrictions[code] = Restriction(code=code, source=source, since=_iso(ts) or \"\", detail=detail)\n"
        "            self._emit(self._event(f\"restriction_added:{code}\", self.state, self.state))\n"
        "\n"
        "    def clear_restriction(self, code: str) -> None:\n"
        "        if self.restrictions.pop(code, None) is not None:\n"
        "            self._emit(self._event(f\"restriction_removed:{code}\", self.state, self.state))")

    # ---------------- event helper + refactor _transition to use it
    rep(R,
        "    def _transition(self, new: RiskState, reason: str, ts: datetime | None = None) -> RiskState:\n"
        "        if new is self.state:\n"
        "            return self.state\n"
        "        prev = self.state",
        "    def _event(self, reason: str, prev: RiskState, new: RiskState) -> RiskEvent:\n"
        "        return RiskEvent(event_id=uuid.uuid4().hex, timestamp=\"\", previous_state=prev.value,\n"
        "                         new_state=new.value, reason_code=reason,\n"
        "                         active_restrictions=self.active_restrictions(), equity=str(self.equity),\n"
        "                         drawdown=str(round(self.lifetime_drawdown_pct(), 6)),\n"
        "                         daily_loss=str(round(self.daily_loss_pct(), 6)),\n"
        "                         weekly_loss=str(round(self.weekly_loss_pct(), 6)), risk_epoch_id=self.epoch_id,\n"
        "                         allowed_actions=self._allowed_actions(), recovery_attempts=self.recovery_attempts)\n"
        "\n"
        "    def _transition(self, new: RiskState, reason: str, ts: datetime | None = None) -> RiskState:\n"
        "        if new is self.state:\n"
        "            return self.state\n"
        "        prev = self.state")

    rep(R,
        "        ev = RiskEvent(event_id=uuid.uuid4().hex, timestamp=_iso(ts) or \"\",\n"
        "                       previous_state=prev.value, new_state=new.value, reason_code=reason,\n"
        "                       active_restrictions=self.active_restrictions(), equity=str(self.equity),\n"
        "                       drawdown=str(round(self.lifetime_drawdown_pct(), 6)),\n"
        "                       daily_loss=str(round(self.daily_loss_pct(), 6)),\n"
        "                       weekly_loss=str(round(self.weekly_loss_pct(), 6)), risk_epoch_id=self.epoch_id,\n"
        "                       allowed_actions=self._allowed_actions(), recovery_attempts=self.recovery_attempts)\n"
        "        self._emit(ev)\n"
        "        return self.state",
        "        ev = self._event(reason, prev, new)\n"
        "        ev.timestamp = _iso(ts) or \"\"\n"
        "        ev.prev_state = prev.value\n"
        "        ev.next_state = new.value\n"
        "        self._emit(ev)\n"
        "        return self.state\n"
        "\n"
        "    def hard_limit_lock(self) -> bool:\n"
        "        \"\"\"True while the lifetime hard drawdown limit is in force (manual epochs can not lift it).\"\"\"\n"
        "        return self.policy.max_dd_pct > 0 and self.lifetime_drawdown_pct() >= self.policy.max_dd_pct")

    # ---------------- evaluate: period rollover + recovery_peak + completion criteria
    rep(R,
        "        if ts is not None:\n"
        "            today = ts.date().isoformat()\n"
        "            iso = ts.isocalendar()\n"
        "            week = f\"{iso[0]}-{iso[1]:02d}\"",
        "        if ts is not None:\n"
        "            today = ts.date().isoformat()\n"
        "            if self.period_day != today:\n"
        "                self.period_day = today\n"
        "                self.recovery_attempts_period = 0\n"
        "            iso = ts.isocalendar()\n"
        "            week = f\"{iso[0]}-{iso[1]:02d}\"")

    rep(R,
        "        if self.state is RiskState.RECOVERY:\n"
        "            if halt_cause:",
        "        if self.state is RiskState.RECOVERY:\n"
        "            if self.recovery_start_equity is not None and (self.recovery_peak_equity is None\n"
        "                                                            or equity > self.recovery_peak_equity):\n"
        "                self.recovery_peak_equity = equity\n"
        "            if halt_cause:")

    rep(R,
        "            if (ts is not None and self.recovery_since is not None\n"
        "                    and dd_epoch <= self.policy.recovery_exit_dd_pct\n"
        "                    and day_loss < self.policy.recovery_exit_day_loss_pct\n"
        "                    and (ts - self.recovery_since) >= timedelta(minutes=self.policy.recovery_min_minutes)):\n"
        "                return self._transition(RiskState.NORMAL, \"recovery_complete\", ts)",
        "            # completion needs evidence of recovery, not only elapsed time:\n"
        "            # equity must have improved by recovery_progress_min_pct since the recovery start,\n"
        "            # OR the lifetime drawdown itself must be back below the exit threshold\n"
        "            progress_ok = (self.recovery_progress_pct() >= self.policy.recovery_progress_min_pct\n"
        "                           or self.lifetime_drawdown_pct() <= self.policy.recovery_exit_dd_pct)\n"
        "            if (ts is not None and self.recovery_since is not None\n"
        "                    and dd_epoch <= self.policy.recovery_exit_dd_pct\n"
        "                    and day_loss < self.policy.recovery_exit_day_loss_pct\n"
        "                    and progress_ok\n"
        "                    and (ts - self.recovery_since) >= timedelta(minutes=self.policy.recovery_min_minutes)):\n"
        "                return self._transition(RiskState.NORMAL, \"recovery_complete\", ts)")

    # ---------------- request_recovery: budgets + hard-limit lock
    rep(R,
        "        dd_cause = (self.epoch_drawdown_pct() >= self.policy.restricted_dd_pct\n"
        "                    or self.lifetime_drawdown_pct() >= self.policy.restricted_dd_pct)\n"
        "        hard = self.lifetime_drawdown_pct() >= self.policy.max_dd_pct\n"
        "        if not conditions_ok:\n"
        "            return self.state\n"
        "        if (dd_cause or hard) and not manual_epoch_approved:\n"
        "            return self.state  # lifetime/epoch drawdown can not be bypassed automatically\n"
        "        since = self.halt_since or self.restricted_since\n"
        "        if since is not None and (now - since) < timedelta(minutes=self.policy.recovery_cooldown_min):\n"
        "            return self.state\n"
        "        if self.recovery_attempts >= self.policy.max_recovery_attempts and not manual_epoch_approved:\n"
        "            return self.state\n"
        "        if manual_epoch_approved and (dd_cause or hard):\n"
        "            self.grant_risk_epoch(now, self.equity)\n"
        "        self.restored_block = False\n"
        "        self.recovery_attempts += 1\n"
        "        self.recovery_since = now\n"
        "        self.recovery_start_equity = self.equity\n"
        "        return self._transition(RiskState.RECOVERY, \"recovery_granted\", now)",
        "        dd_cause = (self.epoch_drawdown_pct() >= self.policy.restricted_dd_pct\n"
        "                    or self.lifetime_drawdown_pct() >= self.policy.restricted_dd_pct)\n"
        "        hard = self.lifetime_drawdown_pct() >= self.policy.max_dd_pct\n"
        "        if not conditions_ok:\n"
        "            return self.state\n"
        "        if hard:\n"
        "            # HATS-RISK-001: the lifetime hard limit is never lifted by a manual epoch\n"
        "            if not self.policy.manual_epoch_can_override_hard_limit:\n"
        "                return self.state\n"
        "            if not manual_epoch_approved:\n"
        "                return self.state\n"
        "        elif dd_cause and not manual_epoch_approved:\n"
        "            return self.state  # epoch drawdown can not be bypassed automatically\n"
        "        since = self.halt_since or self.restricted_since\n"
        "        if since is not None and (now - since) < timedelta(minutes=self.policy.recovery_cooldown_min):\n"
        "            return self.state\n"
        "        if self.recovery_attempts >= self.policy.max_recovery_attempts:\n"
        "            return self.state\n"
        "        if self.recovery_attempts_lifetime >= self.policy.max_recovery_attempts_lifetime:\n"
        "            return self.state\n"
        "        if self.recovery_attempts_period >= self.policy.max_recovery_attempts_period:\n"
        "            return self.state\n"
        "        if manual_epoch_approved and (dd_cause or hard):\n"
        "            self.grant_risk_epoch(now, self.equity)\n"
        "        self.restored_block = False\n"
        "        self.recovery_attempts += 1\n"
        "        self.recovery_attempts_lifetime += 1\n"
        "        self.recovery_attempts_period += 1\n"
        "        self.recovery_since = now\n"
        "        self.recovery_start_equity = self.equity\n"
        "        self.recovery_peak_equity = self.equity\n"
        "        self.recovery_kind = \"FINANCIAL\"\n"
        "        return self._transition(RiskState.RECOVERY, \"recovery_granted\", now)")

    # ---------------- grant_risk_epoch: only the epoch counter is reset
    rep(R,
        "        self.epoch_id += 1\n"
        "        self.epoch_start = self.equity\n"
        "        self.epoch_peak = self.equity\n"
        "        self.recovery_attempts = 0",
        "        self.epoch_id += 1\n"
        "        self.epoch_start = self.equity\n"
        "        self.epoch_peak = self.equity\n"
        "        self.recovery_attempts = 0  # epoch counter only; lifetime/period budgets are kept")

    # ---------------- operational recovery completion + reconciliation gate + protective cancel
    rep(R,
        "    def clear_emergency(self, now: datetime, *, approved: bool = False) -> RiskState:",
        "    def complete_operational_recovery(self, now: datetime, *, approved: bool = False) -> RiskState:\n"
        "        \"\"\"Operator-driven operational exit from RECOVERY (does not claim financial recovery).\"\"\"\n"
        "        if self.state is not RiskState.RECOVERY or not approved:\n"
        "            return self.state\n"
        "        if self.has_critical_restriction() or self.hard_limit_lock():\n"
        "            return self.state\n"
        "        self.recovery_kind = \"OPERATIONAL\"\n"
        "        return self._transition(RiskState.NORMAL, \"recovery_operational_manual\", now)\n"
        "\n"
        "    def confirm_reconciliation(self) -> None:\n"
        "        \"\"\"Called by a loop after a successful broker reconciliation (startup gate).\"\"\"\n"
        "        self.restart_pending = False\n"
        "\n"
        "    def allows_protective_cancel(self, *, safe_replacement_in_place: bool = False) -> bool:\n"
        "        \"\"\"Active protection may be cancelled only when a safe replacement already exists.\"\"\"\n"
        "        return bool(safe_replacement_in_place)\n"
        "\n"
        "    def clear_emergency(self, now: datetime, *, approved: bool = False) -> RiskState:")

    # ---------------- authorization: restart gate + cancel risk orders
    rep(R,
        "    def allows_entry(self) -> bool:\n"
        "        return self.state in (RiskState.NORMAL, RiskState.RECOVERY) and not self.has_critical_restriction()",
        "    def allows_entry(self) -> bool:\n"
        "        return (self.state in (RiskState.NORMAL, RiskState.RECOVERY)\n"
        "                and not self.has_critical_restriction() and not self.restart_pending\n"
        "                and not self.hard_limit_lock())")
    rep(R,
        "    def allows_add(self) -> bool:\n"
        "        return self.state is RiskState.NORMAL and not self.has_critical_restriction()",
        "    def allows_add(self) -> bool:\n"
        "        return (self.state is RiskState.NORMAL and not self.has_critical_restriction()\n"
        "                and not self.restart_pending and not self.hard_limit_lock())\n"
        "\n"
        "    def allows_cancel_risk_order(self) -> bool:\n"
        "        \"\"\"Cancelling an order that increases risk is always allowed (it reduces exposure).\"\"\"\n"
        "        return True")
    rep(R,
        "    def effective_size_multiplier(self) -> float:\n"
        "        if self.has_critical_restriction():\n"
        "            return 0.0",
        "    def effective_size_multiplier(self) -> float:\n"
        "        if self.has_critical_restriction() or self.restart_pending or self.hard_limit_lock():\n"
        "            return 0.0")

    # ---------------- persistence
    rep(R,
        "            \"recovery_attempts\": self.recovery_attempts, \"restored_block\": self.restored_block,",
        "            \"recovery_attempts\": self.recovery_attempts, \"restored_block\": self.restored_block,\n"
        "            \"recovery_attempts_lifetime\": self.recovery_attempts_lifetime,\n"
        "            \"recovery_attempts_period\": self.recovery_attempts_period, \"period_day\": self.period_day,\n"
        "            \"recovery_kind\": self.recovery_kind,\n"
        "            \"recovery_peak_equity\": None if self.recovery_peak_equity is None\n"
        "            else str(self.recovery_peak_equity),")
    rep(R,
        "        self.recovery_attempts = int(str(data.get(\"recovery_attempts\", 0)))",
        "        self.recovery_attempts = int(str(data.get(\"recovery_attempts\", 0)))\n"
        "        self.recovery_attempts_lifetime = int(str(data.get(\"recovery_attempts_lifetime\", 0)))\n"
        "        self.recovery_attempts_period = int(str(data.get(\"recovery_attempts_period\", 0)))\n"
        "        self.period_day = None if data.get(\"period_day\") is None else str(data.get(\"period_day\"))\n"
        "        self.recovery_kind = str(data.get(\"recovery_kind\", \"FINANCIAL\"))\n"
        "        raw_rp = data.get(\"recovery_peak_equity\")\n"
        "        self.recovery_peak_equity = None if raw_rp is None else Decimal(str(raw_rp))")

    # restore(): startup gate (restart_pending) for any restored state
    rep(R,
        "        self.restored_block = bool(data.get(\"restored_block\", False)) or self.state is not RiskState.NORMAL\n"
        "        try:",
        "        self.restored_block = bool(data.get(\"restored_block\", False)) or self.state is not RiskState.NORMAL\n"
        "        self.restart_pending = True  # no trading until a loop confirms reconciliation\n"
        "        try:")

    # ---------------- engine trace: expose risk metrics for loop parity
    rep("src/hats/backtesting/engine.py",
        "                              \"free_margin\": fin[\"free_margin\"]})",
        "                              \"free_margin\": fin[\"free_margin\"],\n"
        "                              \"restrictions\": \",\".join(risk.active_restrictions()),\n"
        "                              \"multiplier\": str(risk.effective_size_multiplier()),\n"
        "                              \"lifetime_dd\": str(round(risk.lifetime_drawdown_pct(), 6)),\n"
        "                              \"epoch_dd\": str(round(risk.epoch_drawdown_pct(), 6)),\n"
        "                              \"daily_loss\": str(round(risk.daily_loss_pct(), 6)),\n"
        "                              \"weekly_loss\": str(round(risk.weekly_loss_pct(), 6)),\n"
        "                              \"recovery_attempts\": str(risk.recovery_attempts),\n"
        "                              \"recovery_loss\": str(round(risk.recovery_loss_pct(), 6))})")

    # ---------------- paper loop: reconciliation gate
    rep("src/hats/app/paper_loop.py",
        "        if st.get(\"reconcile_required\"):\n"
        "            self._persist()\n"
        "            return {\"action\": \"reconcile_required\", \"broker_qty\": broker_qty, \"ledger_qty\": int(self._ledger.qty)}",
        "        if st.get(\"reconcile_required\"):\n"
        "            self._persist()\n"
        "            return {\"action\": \"reconcile_required\", \"broker_qty\": broker_qty, \"ledger_qty\": int(self._ledger.qty)}\n"
        "        self._risk.confirm_reconciliation()")

    # paper snapshot: add risk metrics
    rep("src/hats/app/paper_loop.py",
        "        out = {\"psm\": self._psm.state.value, \"risk\": self._risk.state.value, \"qty\": str(self._ledger.qty),\n"
        "               \"avg\": str(self._ledger.avg_price), \"realized\": str(self._ledger.realized),\n"
        "               \"fees\": str(self._ledger.fees), \"stop\": str(self._state.get(\"stop\") or \"\")}",
        "        met = self._risk.metrics()\n"
        "        out = {\"psm\": self._psm.state.value, \"risk\": self._risk.state.value, \"qty\": str(self._ledger.qty),\n"
        "               \"avg\": str(self._ledger.avg_price), \"realized\": str(self._ledger.realized),\n"
        "               \"fees\": str(self._ledger.fees), \"stop\": str(self._state.get(\"stop\") or \"\"),\n"
        "               \"restrictions\": \",\".join(met.active_restrictions),\n"
        "               \"multiplier\": str(self._risk.effective_size_multiplier()),\n"
        "               \"lifetime_dd\": str(round(met.lifetime_drawdown_pct, 6)),\n"
        "               \"epoch_dd\": str(round(met.risk_epoch_drawdown_pct, 6)),\n"
        "               \"daily_loss\": str(round(met.daily_loss_pct, 6)),\n"
        "               \"weekly_loss\": str(round(met.weekly_loss_pct, 6)),\n"
        "               \"recovery_attempts\": str(met.recovery_attempts),\n"
        "               \"recovery_loss\": str(round(met.recovery_loss_pct, 6))}")

    # ---------------- live loop: centralized operational restrictions
    rep("src/hats/app/live_loop.py",
        "        except BrokerUnavailableError as exc:\n"
        "            self._persist()\n"
        "            return {\"action\": \"broker_unavailable\", \"error\": str(exc)}\n"
        "        closed = sorted((c for c in candles if c.is_complete), key=lambda c: c.open_time)",
        "        except BrokerUnavailableError as exc:\n"
        "            self._risk.set_restriction(\"BROKER_UNAVAILABLE\", str(exc), ts=now)\n"
        "            self._persist()\n"
        "            return {\"action\": \"broker_unavailable\", \"error\": str(exc)}\n"
        "        self._risk.clear_restriction(\"BROKER_UNAVAILABLE\")\n"
        "        closed = sorted((c for c in candles if c.is_complete), key=lambda c: c.open_time)")
    rep("src/hats/app/live_loop.py",
        "        if broker_qty != int(self._ledger.qty):\n"
        "            st[\"reconcile_required\"] = True\n"
        "        else:\n"
        "            st[\"reconcile_required\"] = False",
        "        if broker_qty != int(self._ledger.qty):\n"
        "            st[\"reconcile_required\"] = True\n"
        "            self._risk.set_restriction(\"RECONCILE_REQUIRED\", \"ledger/broker mismatch\", ts=now)\n"
        "            self._risk.set_restriction(\"LEDGER_MISMATCH\", \"ledger/broker mismatch\", ts=now)\n"
        "        else:\n"
        "            st[\"reconcile_required\"] = False\n"
        "            self._risk.clear_restriction(\"RECONCILE_REQUIRED\")\n"
        "            self._risk.clear_restriction(\"LEDGER_MISMATCH\")\n"
        "            self._risk.confirm_reconciliation()")
    rep("src/hats/app/live_loop.py",
        "        if self._unresolved():\n"
        "            self._persist()\n"
        "            return {\"action\": \"order_unresolved\"}\n"
        "        if not fresh:\n"
        "            self._persist()\n"
        "            return {\"action\": \"stale_data\", \"age_min\": round(data_age_min, 2)}",
        "        if self._unresolved():\n"
        "            self._risk.set_restriction(\"UNRESOLVED_ORDER\", \"order state unknown\", ts=now)\n"
        "            self._persist()\n"
        "            return {\"action\": \"order_unresolved\"}\n"
        "        self._risk.clear_restriction(\"UNRESOLVED_ORDER\")\n"
        "        if not fresh:\n"
        "            self._risk.set_restriction(\"STALE_DATA\", f\"age {data_age_min:.1f} min\", ts=now)\n"
        "            self._persist()\n"
        "            return {\"action\": \"stale_data\", \"age_min\": round(data_age_min, 2)}\n"
        "        self._risk.clear_restriction(\"STALE_DATA\")\n"
        "        if go_ok:\n"
        "            self._risk.clear_restriction(\"GO_UNKNOWN\")\n"
        "        else:\n"
        "            self._risk.set_restriction(\"GO_UNKNOWN\", \"initial margin unknown/stale\", ts=now)")
    # protective missing restriction after protective sync
    rep("src/hats/app/live_loop.py",
        "        else:\n"
        "            prot[\"qty\"] = qty\n"
        "            prot[\"stop\"] = str(stop)",
        "        else:\n"
        "            prot[\"qty\"] = qty\n"
        "            prot[\"stop\"] = str(stop)\n"
        "        if self._settings.protective_stop and (not isinstance(prot, dict)\n"
        "                                              or prot.get(\"state\") != \"ACTIVE\"):\n"
        "            self._risk.set_restriction(\"PROTECTIVE_MISSING\", \"no active protective stop\")\n"
        "        else:\n"
        "            self._risk.clear_restriction(\"PROTECTIVE_MISSING\")")

    # live snapshot: add risk metrics
    rep("src/hats/app/live_loop.py",
        "        out = {\"psm\": self._psm.state.value, \"risk\": self._risk.state.value, \"qty\": str(self._ledger.qty),\n"
        "               \"avg\": str(self._ledger.avg_price), \"realized\": str(self._ledger.realized),\n"
        "               \"fees\": str(self._ledger.fees), \"stop\": str(self._state.get(\"stop\") or \"\")}",
        "        met = self._risk.metrics()\n"
        "        out = {\"psm\": self._psm.state.value, \"risk\": self._risk.state.value, \"qty\": str(self._ledger.qty),\n"
        "               \"avg\": str(self._ledger.avg_price), \"realized\": str(self._ledger.realized),\n"
        "               \"fees\": str(self._ledger.fees), \"stop\": str(self._state.get(\"stop\") or \"\"),\n"
        "               \"restrictions\": \",\".join(met.active_restrictions),\n"
        "               \"multiplier\": str(self._risk.effective_size_multiplier()),\n"
        "               \"lifetime_dd\": str(round(met.lifetime_drawdown_pct, 6)),\n"
        "               \"epoch_dd\": str(round(met.risk_epoch_drawdown_pct, 6)),\n"
        "               \"daily_loss\": str(round(met.daily_loss_pct, 6)),\n"
        "               \"weekly_loss\": str(round(met.weekly_loss_pct, 6)),\n"
        "               \"recovery_attempts\": str(met.recovery_attempts),\n"
        "               \"recovery_loss\": str(round(met.recovery_loss_pct, 6))}")

    print("patch 6a4.1 applied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
