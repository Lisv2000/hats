"""Deterministic accounting and event-order tests for the research simulator."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import r8_3_trailing as r  # noqa: E402


def simulate(bars, side='long', conf=None, trail=None, events=(0,)):
    o, h, lo, c = np.array(bars, dtype=float).T
    if conf is None:
        conf = np.zeros(len(o), dtype=bool)
    return r.run(events, side, conf, o, h, lo, c, len(o), None, trail)


@pytest.mark.parametrize('side,d', [('long', 1), ('short', -1)])
@pytest.mark.parametrize('qty', [8, 16])
def test_exact_breakeven(side, d, qty):
    avg = 3000.0
    paid = avg * r.PV * qty * r.RATE
    stop = r.breakeven(avg, qty, paid, side)
    fill = stop - d * r.TICK
    net = d * (fill - avg) * r.PV * qty - paid - fill * r.PV * qty * r.RATE
    assert net >= 0
    assert net < r.PV * qty * r.TICK * 1.001


@pytest.mark.parametrize('side', ['long', 'short'])
def test_protected_exit_and_add(side):
    bars = [(3000, 3000, 3000, 3000), (3000, 3009, 2999, 3008),
            (3010, 3012, 3009, 3011), (3010, 3011, 2999, 3000)]
    if side == 'short':
        bars = [(6000-o, 6000-lo, 6000-h, 6000-c) for o,h,lo,c in bars]
    tr, eq = simulate(bars, side, np.ones(4, dtype=bool))
    t = tr[0]
    assert t['added'] and t['qty'] == 16 and t['add_i'] == 2
    assert t['reason'] == 'stop_after_add' and t['net'] >= 0
    assert eq[-1] == pytest.approx(r.CAPITAL + t['net'])
    assert t['gross'] - t['fees'] == pytest.approx(t['net'])
    assert r.stats(tr, eq)['wins'] == 1


def test_first_stop_priority_and_mtm():
    tr, eq = simulate([(3000,3000,3000,3000), (3000,3009,2980,3000)])
    assert tr[0]['reason'] == 'stop' and not tr[0]['reached']
    tr, eq = simulate([(3000,3000,3000,3000), (3000,3002,2990,2990),
                       (3000,3001,2999,3000)])
    assert eq[1] < eq[-1]
    assert r.stats(tr, eq)['maxdd_pct'] < -0.2


def test_no_add_if_price_retraces_at_execution():
    tr, _ = simulate([(3000,3000,3000,3000), (3000,3009,2999,3008),
                      (3004,3005,3003,3004), (3004,3005,3000,3001)],
                     conf=np.ones(4,dtype=bool))
    assert not tr[0]['added'] and tr[0]['reason'] == 'be_before_add'
    assert tr[0]['net'] >= 0


def test_gap_can_lose_even_at_breakeven():
    tr, _ = simulate([(3000,3000,3000,3000), (3000,3009,2999,3008),
                      (2990,2991,2989,2990)])
    assert tr[0]['gap'] and tr[0]['net'] < 0
    assert tr[0]['exit_px'] == 2989.5


def test_zero_trades_row():
    tr, eq = simulate([(3000,3000,3000,3000)] * 3, events=())
    assert r.stats(tr, eq)['trades'] == 0
    assert r.stats(tr, eq)['net'] == 0


def test_trailing_starts_from_add_not_pre_add_peak():
    bars = [(3000, 3000, 3000, 3000), (3000, 3090, 2999, 3008),
            (3010, 3012, 3009, 3011), (3012, 3014, 3010, 3013)]
    tr, _ = simulate(bars, conf=np.ones(4, dtype=bool), trail=0.005)
    assert tr[0]['reason'] == 'end_of_partition'
    assert tr[0]['mfe'] < 0.2


def test_go_cap_resizes_after_loss():
    bars = [(3000, 3000, 3000, 3000), (3000, 3001, 2980, 2981),
            (3000, 3001, 2980, 2981)]
    tr, _ = simulate(bars, events=(0, 1))
    assert [t['qty'] for t in tr] == [8, 7]


def test_boundary_exit_reported_separately():
    tr, eq = simulate([(3000, 3000, 3000, 3000), (3000, 3002, 2999, 3001)])
    s = r.stats(tr, eq)
    assert s['boundary_exits'] == 1 and s['closed_expectancy'] is None
    assert s['closed_net'] == 0
