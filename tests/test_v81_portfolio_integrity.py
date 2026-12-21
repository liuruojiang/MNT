"""Session integrity and independent funding dates in V8.1 public reports."""

import numpy as np
import pandas as pd
import pytest

from test_v81_abc_portfolio import ARCHIVE, archive, v81


def evaluate(v81, a, b78, b79, c, start, end):
    account = b79.to_frame("return")
    account.attrs["v80_b78"] = b78.to_frame("return")
    return v81._performance_return_sets(
        a, account, c, start_date=pd.Timestamp(start), end_date=pd.Timestamp(end)
    )


@pytest.mark.parametrize("fault", ["missing", "nan", "non_session"])
def test_historical_b_gap_only_invalidates_accounts_funded_before_gap(v81, archive, fault):
    _, a, _, us = archive
    # The archived rows are real. Restrict A/C to a later inception so the B-only
    # fault predates both PV funding and the independently funded one-day query.
    a = a.loc["2025-03-07":]
    c = us["Sub-C"].loc["2025-03-07":]
    b78, b79 = us["B7.8"], us["B7.9"]
    start = end = "2025-03-10"
    if fault == "non_session":
        # Saturday must precede PV inception. Give both B accounts a real
        # earlier observation from the archive, dated on its actual session.
        prior = pd.read_csv(
            ARCHIVE / "repair_20260930/bc_floor_daily.csv.gz",
            index_col="date", parse_dates=["date"], usecols=["date", "formal_B7.8", "formal_B7.9"]
        ).loc["2025-02-28":"2025-03-03"]
        b78 = pd.concat([prior["formal_B7.8"], b78])
        b79 = pd.concat([prior["formal_B7.9"], b79])
    good_full, good_query = evaluate(v81, a, b78, b79, c, start, end)
    damaged = b78.copy()
    day = pd.Timestamp("2025-03-05" if fault != "non_session" else "2025-03-01")
    if fault == "missing":
        damaged = damaged.drop(day)
    elif fault == "nan":
        damaged.loc[day] = np.nan
    else:
        damaged.loc[day] = b78.iloc[0]
        damaged = damaged.sort_index()
    full, query = evaluate(v81, a, damaged, b79, c, start, end)
    assert full["Sub-B"].empty
    rows = v81._performance_standard_window_rows(full, pd.Timestamp(end))
    assert all(str(day.date()) in row["metrics"]["Sub-B"]["reason"] for row in rows)
    pd.testing.assert_series_equal(full["Combined"], good_full["Combined"])
    for name in query:
        pd.testing.assert_series_equal(query[name], good_query[name])


@pytest.mark.parametrize("missing_name", ["Sub-A", "B7.8", "B7.9", "Sub-C", "all"])
def test_covered_query_missing_final_session_refuses_partial_return(v81, archive, missing_name):
    _, a, _, us = archive
    sources = {"Sub-A": a, **{name: us[name] for name in us}}
    for name in sources:
        if missing_name in (name, "all"):
            sources[name] = sources[name].iloc[:-1]
    with pytest.raises(ValueError, match="missing market-session return at 2025-03-10"):
        evaluate(v81, *sources.values(), "2025-03-10", "2025-03-10")


@pytest.mark.parametrize("name", ["Sub-A", "B7.8", "B7.9", "Sub-C"])
def test_query_rejects_non_session_even_if_other_sleeves_have_no_return(v81, archive, name):
    _, a, _, us = archive
    sources = {"Sub-A": a, **{key: us[key] for key in us}}
    spurious = pd.Timestamp("2025-03-08")
    bad = sources[name].copy()
    bad.loc[spurious] = bad.iloc[-2]
    sources[name] = bad.sort_index()
    with pytest.raises(ValueError, match="non-market-session return at 2025-03-08"):
        evaluate(v81, *sources.values(), "2025-03-08", "2025-03-10")


def test_all_sleeves_unavailable_does_not_invent_nav(v81):
    empty = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    full, query = evaluate(v81, empty, empty, empty, empty, "2025-03-10", "2025-03-10")
    assert all(series.empty for series in (*full.values(), *query.values()))
    with pytest.raises(ValueError, match="没有可用策略收益"):
        v81._finalize_performance_report_context({}, query)



def test_performance_markdown_uses_one_delimiter_per_financial_column(v81, monkeypatch):
    from test_v80_reporting_repairs_20261015 import Capture

    bot = v81.CombinedStrategyV81()
    for name in ("extract_v78_suba_rebalances", "_v80_extract_subb_rebalances",
                 "extract_prod_rebalances", "extract_subc_vs_rebalances"):
        monkeypatch.setattr(v81, name, lambda *args, **kwargs: [])
    view = Capture()
    monkeypatch.setattr(v81, "_sm", lambda: view)
    monkeypatch.setattr(v81, "_render_performance_nav", lambda *args: None)
    # Three actual months of public output enable the annual-returns table too.
    start_date, end_date = "2024-12-01", "2025-03-31"
    returns = pd.read_csv(
        ARCHIVE / "l5/cn_a_daily_rebalance.csv", index_col="date", parse_dates=["date"],
        usecols=["date", "model_return"]
    )["model_return"].loc[start_date:end_date]
    us_returns = pd.read_csv(
        ARCHIVE / "repair_20260930/bc_floor_daily.csv.gz", index_col="date", parse_dates=["date"],
        usecols=["date", "formal_B7.8", "formal_B7.9", "formal_Sub-C"]
    ).loc[start_date:end_date]
    us_returns = us_returns.dropna(how="all")
    bundle = us_returns["formal_B7.9"].to_frame("return")
    bundle.attrs["v80_b78"] = us_returns["formal_B7.8"].to_frame("return")
    start, end = returns.index[0], us_returns.index[-1]
    full, query = v81._performance_return_sets(returns, bundle, us_returns["formal_Sub-C"],
                                              start_date=start, end_date=end)
    source_dates = pd.DatetimeIndex([start-pd.Timedelta(days=3), *returns.index])
    populated_frames = (pd.DataFrame(index=source_dates),)*3
    results = (returns.to_frame("return"), bundle, None, object(), None, None, None)
    context = dict(requested_start=start, requested_end=end, actual_start=start, actual_end=end,
                   generated_at="2025-03-31", run_id="table", sleeve_asof={}, omit_us=False)
    monkeypatch.setattr(bot, "_load_performance_data", lambda *args: (populated_frames, results, context, full, query))
    bot._handle_performance("", _forced_range=(start, end))
    lines = view.text.splitlines()
    for prefix in ("| Window |", "| 指标 |", "| 年份 |"):
        i = next(i for i,line in enumerate(lines) if line.startswith(prefix))
        assert lines[i].count("|") == lines[i+1].count("|") == 6


@pytest.mark.parametrize("fault", ["extra_sunday", "missing_prior", "nan_prior", "duplicate_prior"])
def test_standard_window_annualization_uses_previous_market_close(v81, fault):
    a = pd.read_csv(
        ARCHIVE / "l5/cn_a_daily_rebalance.csv", index_col="date", parse_dates=["date"],
        usecols=["date", "model_return"],
    )["model_return"].loc["2025-01":"2025-07"]
    start, end = pd.Timestamp("2025-03-10"), a.index[-1]
    prior = pd.Timestamp("2025-03-07")
    expected = (((1 + a.loc[start:end]).prod() ** (365.25 / (end - prior).days)) - 1) * 100
    modified = a.copy()
    if fault == "extra_sunday":
        modified.loc[pd.Timestamp("2025-03-09")] = 0.0
    elif fault == "missing_prior":
        modified = modified.drop(prior)
    elif fault == "nan_prior":
        modified.loc[prior] = np.nan
    else:
        modified = pd.concat([modified, modified.loc[[prior]]])
    metric = v81._performance_daily_window_metric(modified.sort_index(), start, end, name="Sub-A")
    assert metric["reason"] is None
    assert metric["annual"] == pytest.approx(expected, abs=1e-10)


def test_initial_return_needs_the_actual_previous_market_close(v81, archive):
    _, a, _, _ = archive
    correct = pd.Timestamp("2025-03-03")
    assert a.index[0] == pd.Timestamp("2025-03-04")
    with pytest.raises(ValueError, match="must match the market session 2025-03-03"):
        v81._performance_annualized_pct(a, a, "Sub-A", first_period_start="2025-03-02")
    actual = v81._performance_annualized_pct(a, a, "Sub-A", first_period_start=correct)
    expected = ((1 + a).prod() ** (365.25 / (a.index[-1] - correct).days) - 1) * 100
    assert actual == pytest.approx(expected, abs=1e-10)

@pytest.fixture
def gap_bars():
    # Unit masks for availability and zero/positive volume, not market prices.
    days = pd.date_range("2026-11-16", periods=4)
    return pd.DataFrame(1., index=days, columns=["open", "close", "volume"])


@pytest.mark.parametrize("symbol", ["SPY", None])
def test_pre_cutover_nasdaq_gap_requires_same_symbol(v81, gap_bars, monkeypatch, symbol):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": {"symbol": symbol}}

    gap_bars.loc[gap_bars.index[2], "open"] = np.nan
    monkeypatch.setattr(v81._session, "get", lambda *a, **k: Response())
    with pytest.raises(v81.DataSchemaError, match="symbol identity"):
        v81._repair_us_yahoo_internal_gaps_with_nasdaq("QQQM", gap_bars)


@pytest.mark.parametrize("partial", [False, True])
@pytest.mark.parametrize("first, second, accepted", [(0, 1, False), (1, 0, False), (0, 0, True), (1, 2, True)])
def test_yahoo_gap_retry_respects_native_liquidity(v81, gap_bars, monkeypatch, partial, first, second, accepted):
    gap = gap_bars.index[2]
    retry = gap_bars.iloc[int(partial):].copy()
    gap_bars.loc[gap, ["open", "volume"]] = [np.nan, first]
    retry.loc[gap, "volume"] = second
    raw = {"QQQM": gap_bars}
    monkeypatch.setattr(v81, "fetch_yahoo", lambda *a, **k: (retry, "Yahoo"))
    v81._retry_incomplete_us_price_history(raw, {"QQQM": "Yahoo"}, ["QQQM"])
    assert (gap in v81._valid_us_ohlc_index(raw["QQQM"])) == accepted
    assert (raw["QQQM"].at[gap, "volume"] > 0) == (first > 0)


@pytest.mark.parametrize("first, second", [(0, 1), (1, 0)])
def test_nasdaq_conflict_not_erased_by_later_yahoo_retry(v81, gap_bars, monkeypatch, first, second):
    gap, other = gap_bars.index[1:3]
    backup = gap_bars.copy()
    backup.at[gap, "volume"] = second
    gap_bars.loc[gap, ["open", "volume"]] = [np.nan, first]
    gap_bars.at[other, "open"] = np.nan
    partial, count = v81._merge_same_ticker_gap_prices(gap_bars, backup, [gap], "QQQM")
    assert count == 0 and partial.at[gap, "volume"] == first
    assert partial.attrs["nasdaq_gap_repair_evidence"][-1]["volume_status"] == "conflicting_native_liquidity"
    raw = {"QQQM": partial}
    monkeypatch.setattr(v81, "fetch_yahoo", lambda *a, **k: (backup, "Yahoo"))
    v81._retry_incomplete_us_price_history(raw, {"QQQM": "Yahoo"}, ["QQQM"])
    assert gap not in v81._valid_us_ohlc_index(raw["QQQM"])
    assert raw["QQQM"].at[gap, "volume"] == first
