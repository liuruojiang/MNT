"""Regression coverage for the V8.1 portfolio and its public report contract."""

from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
from pathlib import Path
import sys

import numpy as np
from openpyxl import load_workbook
import pandas as pd
import pytest

from test_v80_reporting_repairs_20261015 import Capture


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "outputs" / "v80_recert_20260926"
START = pd.Timestamp("2025-03-04")
END = pd.Timestamp("2025-03-10")
SLEEVES = ("Sub-A", "Sub-B", "Sub-C", "Combined")


@pytest.fixture(scope="module")
def v81():
    spec = spec_from_file_location("v81_release_candidate", ROOT / "mnt_bot V 8.1 plus.py")
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


@pytest.fixture
def archive():
    def read(path, *columns):
        return pd.read_csv(path, index_col="date", parse_dates=["date"], usecols=["date", *columns])

    a = read(ARCHIVE / "l5/cn_a_daily_rebalance.csv", "model_return")["model_return"].loc[START:END]
    us_names = ("B7.8", "B7.9", "Sub-C")
    us = read(ARCHIVE / "repair_20260930/bc_floor_daily.csv.gz", *("formal_" + name for name in us_names))
    us = us.loc[START:END].rename(columns=lambda name: name.removeprefix("formal_"))
    b79 = us["B7.9"].to_frame("return")
    b79.attrs["v80_b78"] = us["B7.8"].to_frame("return")
    cn_prices = read(ROOT / "mnt_strategy_data_cn.csv", "0.399006").loc["2025-03-03":END]
    us_prices = read(ROOT / "mnt_strategy_data_us.csv", "BIL").loc["2025-03-03":END]
    return (cn_prices, us_prices, us_prices), a, b79, us


def test_two_b_accounts_drift_and_portfolio_resets_at_query_start(v81, archive):
    _, a, b79, us = archive
    start = pd.Timestamp("2025-03-06")
    full, period = v81._performance_return_sets(a, b79, us["Sub-C"], start_date=start, end_date=END)

    components = pd.DataFrame({"Sub-A": a, **{name: us[name] for name in us}})
    assert tuple(full) == tuple(period) == SLEEVES
    for reported, observed in ((full, components), (period, components.loc[start:])):
        nav = (1 + observed).cumprod()
        expected_b = (nav["B7.8"] + nav["B7.9"]) / 2
        expected_pv = (nav["Sub-A"] + nav["B7.8"] + nav["B7.9"] + 2 * nav["Sub-C"]) / 5
        np.testing.assert_allclose((1 + reported["Sub-B"]).cumprod(), expected_b, rtol=0, atol=1e-12)
        np.testing.assert_allclose((1 + reported["Combined"]).cumprod(), expected_pv, rtol=0, atol=1e-12)
    assert not np.allclose(full["Combined"].loc[start:], period["Combined"], rtol=0, atol=1e-8)


def test_missing_component_and_missing_session_are_distinct(v81, archive):
    _, a, b79, us = archive
    full, period = v81._performance_return_sets(a, None, us["Sub-C"].iloc[:0], start_date=START, end_date=END)
    assert len(full["Sub-A"]) == len(a)
    assert all(period[name].empty for name in ("Sub-B", "Sub-C", "Combined"))

    b79.attrs["v80_b78"] = b79.attrs["v80_b78"].drop(pd.Timestamp("2025-03-06"))
    with pytest.raises(ValueError, match="missing market-session return"):
        v81._performance_return_sets(a, b79, us["Sub-C"], start_date=START, end_date=END)


@pytest.mark.parametrize("end", [START, END])
def test_performance_and_nav_publish_only_abc_and_portfolio(v81, archive, monkeypatch, end):
    frames, a, b79, us = archive
    bot = v81.CombinedStrategyV81()
    monkeypatch.setattr(bot, "_cached_fetch_data", lambda *args, **kwargs: frames)
    monkeypatch.setattr(bot, "_cached_run_strategies", lambda *args, **kwargs: (
        a.to_frame("return"), b79, None, object(), None, None, None,
    ))
    monkeypatch.setattr(v81, "_get_subc_daily_ret", lambda *args, **kwargs: us["Sub-C"])
    for extractor in ("extract_v78_suba_rebalances", "_v80_extract_subb_rebalances",
                      "extract_prod_rebalances", "extract_subc_vs_rebalances"):
        monkeypatch.setattr(v81, extractor, lambda *args, **kwargs: [])

    expected_components = pd.DataFrame({"Sub-A": a, **{name: us[name] for name in us}}).loc[:end]
    expected_nav = (1 + expected_components).cumprod()
    combined = (expected_nav["Sub-A"] + expected_nav["B7.8"] + expected_nav["B7.9"] + 2 * expected_nav["Sub-C"]) / 5
    observed_navs = []
    render = v81._render_nav_drawdown_chart

    def capture_chart(nav, *args):
        assert tuple(nav) == SLEEVES
        np.testing.assert_allclose(nav["Combined"], combined, rtol=0, atol=1e-12)
        observed_navs.append(nav["Combined"])
        return render(nav, *args)

    monkeypatch.setattr(v81, "_render_nav_drawdown_chart", capture_chart)
    for handler in (bot._handle_performance, bot._handle_nav_chart):
        capture = Capture()
        monkeypatch.setattr(v81, "_sm", lambda: capture)
        handler("", _forced_range=(START, end))
        assert "20/40/40" in capture.text
        assert "ADK" not in capture.text and "A-DK" not in capture.text
        assert any(attachment["contents"].startswith(b"\x89PNG") for attachment in capture.attachments)
        for attachment in capture.attachments:
            if not attachment["name"].endswith(".xlsx"):
                continue
            workbook = load_workbook(BytesIO(attachment["contents"]), read_only=True, data_only=True)
            for sheet in ("绩效概览", "月度收益", "标准窗口指标"):
                assert next(workbook[sheet].values)[1:] == (*SLEEVES[:3], "PV组合(20/40/40)")
            rows = dict((row[0], row[1:]) for row in workbook["绩效概览"].values)
            assert rows["累计收益"][-1] == pytest.approx(combined.iloc[-1] - 1)
            assert rows["最大回撤"][-1] == pytest.approx((combined / combined.cummax().clip(lower=1) - 1).min())
            workbook.close()
    assert len(observed_navs) == 2
