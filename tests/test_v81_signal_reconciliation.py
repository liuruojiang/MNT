"""Check V8.1 holdings, event legs and error reporting at public query boundaries."""
from io import BytesIO

import pandas as pd
import pytest
from openpyxl import load_workbook

from test_v81_abc_portfolio import v81
from test_v80_reporting_repairs_20261015 import Capture


@pytest.mark.parametrize("query_kind", ["signal", "live_signal", "params", "live_params"])
def test_c_initial_allocation_is_read_from_config(v81, monkeypatch, query_kind):
    monkeypatch.setitem(v81.COMBINED_WEIGHTS, "Sub-C", .43)
    cap = Capture()
    v81._write_v80_subc_overview(cap.write, query_kind=query_kind)
    assert "C策略总览｜组合初始权重43%" in cap.text
    v81._write_subc_param_summary(cap.write)
    assert "10ETF策略（组合初始权重43%）" in cap.text


def test_execution_ledger_keeps_small_fills_and_accurate_quote_identity(v81):
    day = pd.Timestamp("2024-10-25")
    ledger = pd.DataFrame({
        "subb_model_execution": [True],
        "subb_execution_before_w_QQQ": [.20],
        "subb_execution_after_w_QQQ": [.19997],
        "subb_execution_before_w_GLD": [.10],
        "subb_execution_after_w_GLD": [.10003],
        "subb_execution_before_w_BIL": [.70],
        "subb_execution_after_w_BIL": [.70 + 1e-16],
    }, index=[day])
    opens = {"QQQ": pd.Series([492.], index=[day]), "GLDM": pd.Series([54.], index=[day])}
    records = v81._v80_subb_account_rebalance_records(ledger, us_open=opens)
    assert len(records) == 1
    record = records[0]
    assert record["卖出"] == "QQQM 20.000%->19.997%"
    assert record["买入"] == "GLDM 10.000%->10.003%"
    assert record["卖出价格"] is None  # QQQ is a spliced model series on this date.
    assert record["买入价格"] == "GLDM $54.00开"
    assert v81._v80_subb_account_rebalance_records(ledger, us_open=pd.DataFrame(opens)) == records
    xlsx = v81.generate_signal_excel("20241025", {}, records)
    workbook = load_workbook(BytesIO(xlsx), read_only=True, data_only=True)
    row = list(workbook["调仓记录"].values)[1]
    assert list(row[3:7]) == [record[key] for key in ("卖出", "卖出价格", "买入", "买入价格")]
    workbook.close()
    # A closing mark on the same date is not evidence for an opening fill.
    assert v81._v80_subb_account_rebalance_records(
        ledger, pd.DataFrame({"QQQM": [191.]}, index=[day]), {}
    )[0]["卖出价格"] is None


def test_subdisplay_pending_weight_change_remains_actionable(v81):
    day = pd.Timestamp("2024-10-24")
    data = pd.DataFrame({
        "subb_pending_model_rebalance": [True], "w_QQQ": [.2],
        "execution_target_w_QQQ": [.20003],
    }, index=[day])
    rows = v81._v80_subb_variant_rows(data)
    assert v81._v80_subb_execution_state(data, rows, "B7.9", True)["model_action"]
    assert not v81._v80_subb_execution_state(data, rows, "B7.9", False)["actionable"]


def test_history_uses_confirmed_a_scales_and_exposes_c_failure(v81, monkeypatch):
    # Model states and missing quote are fixed diagnostic fixtures. The full
    # real-data replay separately checks all account rows through 2026-12-04.
    day = pd.Timestamp("2024-10-08")
    index = pd.to_datetime(["2024-09-30", day, "2024-10-09"])
    cn = pd.DataFrame({"0.399006": [2300., 2420., 2380.]}, index=index)
    cn_result = pd.DataFrame({"holding": "0.399006", "weight": [1.0399, .6108, .6108],
                              "is_signal": False}, index=index)
    cn_result.attrs["suba_production_mode"] = "old_a_only_simplified"
    bot, cap = v81.CombinedStrategyV81(), Capture()
    monkeypatch.setattr(v81, "_sm", lambda: cap)
    monkeypatch.setattr(bot, "_cached_fetch_data", lambda *args, **kwargs: (cn, cn, cn))
    monkeypatch.setattr(bot, "_cached_run_strategies", lambda *args, **kwargs:
                        (cn_result, None, None, cn, None, None, None))
    monkeypatch.setattr(v81, "_v80_extract_subb_rebalances", lambda *args, **kwargs: [])
    def missing_open(prices, *args, **kwargs):
        assert prices.index.max() == day
        assert kwargs["strict_open_execution"]
        raise ValueError("missing VTI adjusted open on 2024-10-08")
    monkeypatch.setattr(v81, "_compute_subc_production_snapshot", missing_open)
    bot._handle_signal_history("信号", _forced_range=(day, day))
    assert "杠杆 1.0399x" in cap.text and "杠杆 0.6108x (创业板)" in cap.text
    c_view = cap.text.split("### Sub-C")[-1]
    assert "VTI adjusted open on 2024-10-08" in c_view and "记录不完整" in c_view
    assert "无可核验调仓记录" not in c_view


@pytest.mark.parametrize(("asset", "live", "proxy", "last_proxy_open", "first_live_open"), [
    ("EMXC", "EMXC", "EEM", "2017-08-01", "2017-08-02"),
    ("BTC-USD", "IBIT", "BTC-USD", "2024-01-11", "2024-01-12"),
    ("QQQ", "QQQM", "QQQ", "2020-10-13", "2020-10-14"),
])
def test_proxy_open_continues_through_splice_close(v81, asset, live, proxy, last_proxy_open, first_live_open):
    days = pd.to_datetime([last_proxy_open, first_live_open])
    ledger = pd.DataFrame({"subb_model_execution": True, "subb_execution_before_w_" + asset: .25,
                           "subb_execution_after_w_" + asset: .26}, index=days)
    native = pd.Series([50., 52.], index=days)
    model = pd.Series([100., 102.], index=days)
    opens = {asset: model, live: native, proxy: model}
    if asset == "EMXC":
        opens["EMXC_native_open"] = native
    ledger.attrs["v80_b78"] = ledger.copy()
    records = [r for r in v81._v80_extract_subb_rebalances(ledger, us_open=opens) if r["策略"] == "B7.9"]
    assert len(records) == 2
    assert records[0]["买入"].startswith(f"{proxy}（{live}历史代理）")
    assert records[0]["买入价格"].startswith(f"{proxy} $100.00")
    assert records[1]["买入"].startswith(live + " ")
    assert records[1]["买入价格"].startswith(f"{live} $52.00")


@pytest.mark.parametrize("symbol", ["QQQM", "EMXC", "IBIT", "VGIT", "BIL"])
@pytest.mark.parametrize("bad", [float("nan"), 0, -1, 1.5])
def test_b_live_rejects_incomplete_or_nontradable_native_volume(v81, symbol, bad):
    dates = pd.to_datetime(["2026-12-17", "2026-12-18"])
    bars = pd.DataFrame({"open": 10., "close": 10., "volume": [2., bad]}, index=dates)
    confirmed = {symbol: bars.iloc[:1]}
    status = {}
    assert v81._v80_us_live_panel(confirmed, {symbol: bars}, [symbol], dates[-1], status, None) is confirmed
    assert not status["intraday_snapshot"] and symbol in status["reason"]
    assert status["status"] == "partial_intraday"


def test_b_full_inventory_and_partial_price_volume(v81, monkeypatch):
    dates = pd.to_datetime(["2026-12-17", "2026-12-18"])
    day = dates[-1]
    bars = pd.DataFrame({"open": 10., "close": 10., "volume": [2., 5.]}, index=dates)
    frames = {s: bars.copy() for s in [*v81.SUBB_REQUIRED_LIVE_PRICE_TICKERS, "BIL", "QQQ"]}
    frames["QQQ"].at[day, "volume"] = 0
    assert not v81._b_current_volume_faults(frames, day)
    frames["QQQM"].at[day, "volume"] = 0
    del frames["BIL"]
    assert v81._b_current_volume_faults(frames, day) == ["BIL", "QQQM"]
    partial = bars.copy()
    partial.at[day, "open"] = float("nan")
    partial.attrs["yahoo_partial_raw"] = {"2026-12-18": {"close": 10.}}
    def supplement(panel, tickers):
        panel["QQQM"] = bars.drop(columns="volume")
    monkeypatch.setattr(v81, "_supplement_us_today_close", supplement)
    status = {}
    panel = v81._v80_us_live_panel({"QQQM": bars.iloc[:1]}, {"QQQM": partial}, ["QQQM"], day, status, None)
    assert status["intraday_snapshot"] and panel["QQQM"].at[day, "volume"] == 5


def test_b_blocked_close_cannot_publish_pending_order(v81):
    row = dict(subb_execution_blocked=True, subb_model_deferred=True,
               subb_pending_model_rebalance=True, subb_pending_volreg_transition=True,
               volreg_ratio=10., volreg_defense=False)
    frame = pd.DataFrame([row], index=[pd.Timestamp("2026-12-18")])
    state = v81._v80_subb_execution_state(frame, [{"asset":"QQQ", "delta":.02}], "B7.9", False)
    assert state["changed"] and not state["actionable"]
    assert not state["model_action"] and not state["risk_action"]
