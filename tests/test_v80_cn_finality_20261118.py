"""Adversarial controls for the current-day CN price/amount confirmation gates."""
import importlib.util
import io
import sys
from pathlib import Path

import pandas as pd
import pytest


@pytest.fixture(scope='module')
def bot():
    spec = importlib.util.spec_from_file_location('v80_cn_finality', Path(__file__).resolve().parents[1] / 'mnt_bot V 8.0 plus.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


DAY = pd.Timestamp('2026-11-18')
PREV = pd.Timestamp('2026-11-17')


@pytest.mark.parametrize('fault', [None, 'early_stamp', 'future_stamp', 'last_missing', 'midday_hole', 'wrong_market', 'business_error'])
def test_final_session_requires_complete_minutes_and_postclose_timestamp(bot, monkeypatch, fault):
    clock = pd.Timestamp('2026-11-18 15:35').to_pydatetime()
    monkeypatch.setattr(bot, 'beijing_now', lambda: clock)
    dates = pd.date_range('2026-11-18 09:30', '2026-11-18 11:30', freq='min').append(
        pd.date_range('2026-11-18 13:01', '2026-11-18 15:00', freq='min'))
    if fault == 'last_missing':
        dates = dates[:-1]
    if fault == 'midday_hole':
        dates = dates.delete(145)
    stamp = {'early_stamp': '14:59:59', 'future_stamp': '15:36:00'}.get(fault, '15:00:01')
    data = {'code': '399006', 'market': 1 if fault == 'wrong_market' else 0,
            'time': int(pd.Timestamp(f'2026-11-18 {stamp}', tz='Asia/Shanghai').timestamp()),
            'trends': [f'{date:%Y-%m-%d %H:%M},100,105,105,100,1000,10000.00,101' for date in dates]}

    class QuoteResponse:
        def raise_for_status(self): pass
        def json(self): return {'rc': 42 if fault == 'business_error' else 0, 'data': data}

    monkeypatch.setattr(bot.requests, 'get', lambda *a, **k: QuoteResponse())
    proof = bot._fetch_cn_final_sessions('0.399006', [DAY], clock)
    assert proof == ({DAY: {'close': 105.0, 'amount_cny': 2410000.0}} if fault is None else {})


def test_alternate_host_can_complete_amount_only_against_matching_close(bot, monkeypatch):
    clock = pd.Timestamp('2026-11-18 15:35').to_pydatetime()
    monkeypatch.setattr(bot, 'beijing_now', lambda: clock)
    dates = pd.date_range('2026-11-18 09:30', '2026-11-18 11:30', freq='min').append(
        pd.date_range('2026-11-18 13:01', '2026-11-18 15:00', freq='min'))
    data = {'time': int(pd.Timestamp('2026-11-18 15:00:01', tz='Asia/Shanghai').timestamp())}

    def feed(secid, host, ndays):
        amount = 'bad' if host == 'push2his.eastmoney.com' else '10000'
        return data, [[f'{day:%Y-%m-%d %H:%M}', '101', '105', '105', '101', '100', amount] for day in dates]

    monkeypatch.setattr(bot, '_fetch_cn_trend_rows', feed)
    assert bot._fetch_cn_final_sessions('0.399006', [DAY], clock) == {
        DAY: {'close': 105.0, 'amount_cny': 2410000.0}
    }


@pytest.mark.parametrize('close', [None, 102.0, 105.0])
def test_waiting_for_final_price_never_emits_same_day_trading_target(bot, monkeypatch, close):
    clock = pd.Timestamp('2026-11-18 15:35').to_pydatetime()
    monkeypatch.setattr(bot, 'beijing_now', lambda: clock)
    code = bot.CN_ZZHL_INDEX_SECID
    raw = {code: pd.DataFrame({'close': [99., 100., 105.]}, index=[pd.Timestamp('2026-11-16'), PREV, DAY])}
    proof = {code: {'close': close}} if close is not None else {}
    panel, diagnostics = bot._prepare_cn_live_panel(raw, {code: code}, clock, DAY, PREV, io.StringIO(), 'Sub-A', final_sessions=proof)
    result = pd.DataFrame({'holding': ['cash', code], 'weight': [0.0, 1.25]}, index=panel[code].index[-2:])
    frame = panel[code]
    frame.attrs.update(diagnostics)
    for kind in ('signal', 'live_signal', 'params', 'live_params'):
        out = io.StringIO()
        status = bot._write_a_adk_query_overview(out.write, result, None, query_kind=kind, cn_price_frame=frame)
        assert status['Sub-A']['is_signal'] == (close == 105.0)
        assert ('历史收盘目标（非今日实时）' in out.getvalue()) == (close != 105.0)


def test_stale_primary_continues_to_fresh_exact_sources_and_never_uses_etf(bot, monkeypatch):
    dates = bot._expected_cn_sessions('2026-01-05', DAY)
    latest = pd.DataFrame({'close': 105.0}, index=dates)
    stale = latest.loc[:PREV]
    monkeypatch.setattr(bot, 'time', type('Clock', (), {'sleep': staticmethod(lambda *a: None)}))
    monkeypatch.setattr(bot, '_fetch_cn_sina', lambda *a: stale)
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney', lambda *a: latest)
    assert bot.fetch_cn_kline('0.399006', required_date=DAY)[1] == 'EastMoney'
    assert bot._fetch_cn_dk_price_index('399006', '0.399006', required_date=DAY)[1] == 'EastMoney'
    partial = latest.copy()
    partial.at[DAY, 'close'] = 103.0
    monkeypatch.setattr(bot, '_fetch_cn_sina', lambda *a: partial)
    assert bot.fetch_cn_kline('0.399006', required_date=DAY, verified_close=105.0)[1] == 'EastMoney'
    assert bot._fetch_cn_dk_price_index('399006', '0.399006', required_date=DAY, verified_close=105.0)[1] == 'EastMoney'
    monkeypatch.setattr(bot, '_fetch_cn_sina', lambda *a: latest.tail(55))
    assert bot.fetch_cn_kline('0.399006', required_date=DAY)[1] == 'EastMoney'
    assert bot._fetch_cn_dk_price_index('399006', '0.399006', required_date=DAY)[1] == 'EastMoney'
    monkeypatch.setattr(bot, '_fetch_cn_sina', lambda *a: latest.drop(index=PREV))
    assert bot.fetch_cn_kline('0.399006', required_date=DAY)[1] == 'EastMoney'
    assert bot._fetch_cn_dk_price_index('399006', '0.399006', required_date=DAY)[1] == 'EastMoney'
    monkeypatch.setattr(bot, '_fetch_cn_sina', lambda *a: stale)
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney', lambda *a: stale)
    monkeypatch.setattr(bot, '_load_cn_official_base_with_embedded', lambda *a: (stale, 'cache'))
    monkeypatch.setattr(bot, '_fetch_cn_csindex', lambda *a: latest)
    monkeypatch.setattr(bot, '_save_cn_official_cache', lambda *a: None)

    def forbidden(*args):
        raise AssertionError('ETF proxy must be excluded from formal index history')

    monkeypatch.setattr(bot, '_fetch_cn_price_index_proxy', forbidden)
    assert bot.fetch_cn_kline(bot.CN_ZZHL_INDEX_SECID, required_date=DAY)[1] == 'csindex:930955'


def test_hole_in_verified_historical_calendar_tries_complete_alternate(bot, monkeypatch):
    dates = bot._expected_cn_sessions('2024-01-01', DAY)
    complete = pd.DataFrame({'close': 105.0}, index=dates)
    incomplete = complete.drop(index=pd.Timestamp('2024-11-12'))
    monkeypatch.setattr(bot, '_fetch_cn_sina', lambda *args: incomplete)
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney', lambda *args: complete)
    assert bot.fetch_cn_kline('0.399006', required_date=DAY)[1] == 'EastMoney'
    assert bot._fetch_cn_dk_price_index('399006', '0.399006', required_date=DAY)[1] == 'EastMoney'


def test_daily_amount_requires_same_session_total_and_can_try_other_vendor(bot, monkeypatch):
    days = bot._expected_cn_sessions('2026-05-01', DAY)
    sohu = pd.DataFrame({'amount': 15_000_000.}, index=days)  # CNY 10,000
    eastmoney = pd.DataFrame({'amount': 341_433_093_442.59}, index=days)
    monkeypatch.setattr(bot, '_fetch_cn_sohu_amount', lambda *a, **k: sohu)
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney_amount', lambda *a, **k: eastmoney)
    proof = {'0.399006': 341_433_093_587.0}
    frame, source = bot._fetch_cn_amount_with_fallback('0.399006', 'CYB', expected_date=DAY, final_amounts=proof)
    assert source == 'EastMoney amount' and frame.at[DAY, 'amount'] == eastmoney.at[DAY, 'amount']
    with pytest.raises(bot.DataUnavailableError):
        bot._fetch_cn_amount_with_fallback('0.399006', 'CYB', expected_date=DAY, final_amounts={})


def test_daily_amount_skips_future_dated_source_missing_target_session(bot, monkeypatch):
    days = bot._expected_cn_sessions('2026-05-01', DAY)
    sohu_days = days[:-1].append(pd.DatetimeIndex([DAY + pd.Timedelta(days=1)]))
    sohu = pd.DataFrame({'amount': 34_143_309.3443}, index=sohu_days)
    eastmoney = pd.DataFrame({'amount': 341_433_093_442.59}, index=days)
    monkeypatch.setattr(bot, '_fetch_cn_sohu_amount', lambda *a, **k: sohu)
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney_amount', lambda *a, **k: eastmoney)
    frame, source = bot._fetch_cn_amount_with_fallback('0.399006', 'CYB', expected_date=DAY,
                                                      final_amounts={'0.399006': 341_433_093_443.0})
    assert source == 'EastMoney amount' and frame.index[-1] == DAY


def test_panel_does_not_merge_morning_snapshot_after_afternoon_reopens(bot, monkeypatch):
    clock = pd.Timestamp('2026-11-18 12:59:59').to_pydatetime()
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-11-18 13:01:01').to_pydatetime())
    raw = {code: pd.DataFrame({'close': [100.0]}, index=[PREV]) for code in ('0.399006', '1.000016')}

    def quote(frame, secid, day, msg, receipt):
        stamp = pd.Timestamp('2026-11-18 11:30' if secid == '0.399006' else '2026-11-18 13:01')
        receipt.update(time=stamp, source='fixture')
        return pd.DataFrame({'close': [100., 101.], 'is_live_bar': [False, True]}, index=[PREV, DAY])

    monkeypatch.setattr(bot, '_supplement_today_close', quote)
    panel, proof = bot._prepare_cn_live_panel(raw, {code: code for code in raw}, clock, PREV, PREV, io.StringIO(), 'Sub-A')
    assert all(frame.index[-1] == PREV for frame in panel.values())
    assert proof['cn_missing_live_inputs'] == (('创业板', '2026-11-17'),)


def test_rollover_cannot_bypass_latest_completed_price_proof(bot, monkeypatch):
    clock = pd.Timestamp('2026-11-19 00:10').to_pydatetime()
    monkeypatch.setattr(bot, 'beijing_now', lambda: clock)
    code = '0.399006'
    raw = {code: pd.DataFrame({'close': [100., 105.]}, index=[PREV, DAY])}
    for proof in ({}, {code: {'close': 100.0}}):
        with pytest.raises(bot.DataUnavailableError, match='2026-11-18'):
            bot._prepare_cn_live_panel(raw, {code: code}, clock, DAY, DAY, io.StringIO(), 'Sub-A', previous_sessions=proof)
    result, _ = bot._prepare_cn_live_panel(raw, {code: code}, clock, DAY, DAY, io.StringIO(), 'Sub-A',
                                           previous_sessions={code: {'close': 105.0}})
    assert result[code].at[DAY, 'close'] == 105.0


@pytest.mark.parametrize('fault', [None, 'preclose_clock', 'early_stamp', 'future_stamp', 'live', 'previous_date',
                                  'snapshot_price', 'missing_minute', 'invalid_price', 'wrong_symbol',
                                  'snapshot_amount', 'bool_snapshot_amount'])
def test_cnfin_primary_outage_keeps_same_day_close_and_amount_gates(bot, monkeypatch, fault):
    clock = pd.Timestamp('2026-11-18 14:59:59' if fault == 'preclose_clock' else '2026-11-18 18:41')
    monkeypatch.setattr(bot, 'beijing_now', lambda: clock)
    symbol = '932000.CSI'
    code = '2.932000'
    dates = pd.date_range('2026-11-18 09:31', '2026-11-18 11:30', freq='min').append(
        pd.date_range('2026-11-18 13:01', '2026-11-18 15:00', freq='min'))
    if fault == 'missing_minute':
        dates = dates.delete(20)
    rows = [[int(day.strftime('%Y%m%d%H%M')), 2562.74, 2000] for day in dates]
    if fault == 'invalid_price':
        rows[20][1] = True
    if fault == 'bool_snapshot_amount':
        for row in rows:
            row[2] = 0
        rows[-1][2] = 1
    candle = {'fields': ['min_time', 'close_px', 'business_balance'],
              '515100.SH' if fault == 'wrong_symbol' else symbol:
                  rows}
    snapshot = {'fields': ['data_timestamp', 'shares_per_hand', 'market_date', 'last_px', 'business_balance', 'trade_status'],
                symbol: [{'early_stamp': 145959999, 'future_stamp': 184100001}.get(fault, 150403000), 1,
                         20261117 if fault == 'previous_date' else 20261118,
                         2562.73 if fault == 'snapshot_price' else 2562.74,
                         {'snapshot_amount': 479999, 'bool_snapshot_amount': True}.get(fault, 480000),
                         'TRADE' if fault == 'live' else 'ENDTR']}

    class Response:
        def __init__(self, data):
            self.data = data
        def raise_for_status(self): pass
        def json(self): return {'data': self.data}

    def get(url, **kwargs):
        if 'eastmoney.com' in url:
            raise bot.requests.ConnectionError('primary minute feeds unavailable')
        if url.endswith('/kline'):
            assert kwargs['params']['prod_code'] == symbol
            assert kwargs['params']['start_date'] == kwargs['params']['end_date'] == '20261118'
            return Response({'candle': candle})
        assert url.endswith('/real')
        assert kwargs['params']['en_prod_code'] == symbol
        return Response({'snapshot': snapshot})

    monkeypatch.setattr(bot.requests, 'get', get)
    expected = ({DAY: {'close': 2562.74, 'amount_cny': 4_800_000_000.0}} if fault is None
                else {DAY: {'close': 2562.74}} if fault in {'snapshot_amount', 'bool_snapshot_amount'} else {})
    assert bot._fetch_cn_final_sessions(code, [DAY], clock) == expected


def test_cnfin_old_session_uses_exact_bond_minutes_and_requires_matching_daily_row(bot, monkeypatch):
    clock = pd.Timestamp('2026-11-18 15:20')
    monkeypatch.setattr(bot, 'beijing_now', lambda: clock)
    code = bot.CN_BOND_CODE
    calls = []

    def down(*args):
        raise bot.requests.ConnectionError('primary minute feeds unavailable')

    def candles(symbol, date, fields):
        assert symbol == '000012.SH' and fields == ['close_px']
        calls.append(date)
        dates = pd.date_range(date + pd.Timedelta('9h31m'), date + pd.Timedelta('11h30m'), freq='min').append(
            pd.date_range(date + pd.Timedelta('13h1m'), date + pd.Timedelta('15h30m'), freq='min'))
        return dates, [[int(day.strftime('%Y%m%d%H%M')), 232.19] for day in dates]

    monkeypatch.setattr(bot, '_fetch_cn_trend_rows', down)
    monkeypatch.setattr(bot, '_fetch_cnfin_candles', candles)
    monkeypatch.setattr(bot, '_fetch_cnfin_close_snapshot', lambda *a: pytest.fail('snapshot cannot prove a prior date'))
    proof = bot._fetch_cn_final_sessions(code, [PREV, DAY], clock)
    assert calls == [PREV] and proof == {PREV: {'close': 232.19}}
    raw = {code: pd.DataFrame({'close': [232.16, 232.30]}, index=[PREV, DAY])}
    with pytest.raises(bot.DataUnavailableError, match='日线缺失或与收盘凭据不一致'):
        bot._prepare_cn_live_panel(raw, {code: code}, clock, DAY, PREV, io.StringIO(), 'Sub-A',
                                   previous_sessions={code: proof[PREV]})


@pytest.mark.parametrize('fault', [None, 'mismatch', 'missing', 'duplicate', 'live', 'one_source'])
def test_historical_close_fallback_requires_two_exact_daily_sources(bot, monkeypatch, fault):
    clock = pd.Timestamp('2026-11-25 23:53')
    day = pd.Timestamp('2026-11-24')
    code = bot.CN_BOND_CODE
    monkeypatch.setattr(bot, 'beijing_now', lambda: clock)
    monkeypatch.setattr(bot, '_fetch_cn_trend_rows', lambda *a: (_ for _ in ()).throw(bot.requests.ConnectionError('down')))
    monkeypatch.setattr(bot, '_fetch_cnfin_final_session', lambda *a: None)
    first = pd.DataFrame({'close': [232.19]}, index=[day])
    second = first.copy()
    if fault == 'mismatch':
        second.at[day, 'close'] = 232.55
    elif fault == 'missing':
        second.index = [day - pd.Timedelta(days=1)]
    elif fault == 'duplicate':
        second = pd.concat([second, second])
    elif fault == 'live':
        second['is_live_bar'] = True
    # A mutation that permits same-day fallback must actually encounter valid
    # same-day rows, otherwise the negative control is vacuous.
    today = clock.normalize()
    first = pd.concat([first, pd.DataFrame({'close': [232.23]}, index=[today])])
    second = pd.concat([second, pd.DataFrame({'close': [232.23]}, index=[today])])
    monkeypatch.setattr(bot, '_fetch_cn_sina', lambda *a: first)
    def qq(*args, **kwargs):
        if fault == 'one_source':
            raise bot.requests.ConnectionError('QQ down')
        return second
    monkeypatch.setattr(bot, '_fetch_cn_qq_kline', qq)
    proof = bot._fetch_cn_final_sessions(code, [day, clock.normalize()], clock)
    assert clock.normalize() not in proof  # no same-date daily fallback, even late at night
    if fault is None:
        assert proof[day]['close'] == 232.19
        assert proof[day]['source'] == 'historical daily: Sina+QQ'
        raw = {code: first}
        panel, diagnostics = bot._prepare_cn_live_panel(raw, {code: code}, clock, day, day, io.StringIO(), 'Sub-A',
                                                        previous_sessions={code: proof[day]})
        assert panel[code].at[day, 'close'] == 232.19
        assert diagnostics['cn_confirmed_close'] == day
    else:
        assert day not in proof and proof.diagnostics[day]


@pytest.mark.parametrize('code,unit', [('0.399006', 1e4), ('2.932000', 1e8)])
@pytest.mark.parametrize('mismatch', [False, True])
def test_historical_amount_cross_check_requires_same_index_and_cny_units(bot, monkeypatch, code, unit, mismatch):
    day = pd.Timestamp('2026-11-24')
    clock = pd.Timestamp('2026-11-25 23:53')
    total = 321_400_000_000.0
    rounded = pd.DataFrame({'close': [1234.56], 'amount': [total / unit]}, index=[day])
    exact = pd.DataFrame({'close': [1234.56], 'amount': [total + (1e9 if mismatch else 123)]}, index=[day])
    monkeypatch.setattr(bot, '_fetch_cn_sohu_amount', lambda *a, **k: rounded)
    monkeypatch.setattr(bot, '_fetch_cn_csindex_amount', lambda *a, **k: rounded)
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney_amount', lambda *a, **k: exact)
    evidence, detail = bot._cn_historical_daily_receipt(code, day, clock, True)
    assert evidence['close'] == 1234.56
    if mismatch:
        assert 'amount_cny' not in evidence and 'mismatch' in detail
    else:
        assert evidence['amount_cny'] == total + 123


@pytest.mark.parametrize('fault', [None, 'wrong_date', 'not_final', 'wrong_price', 'early_time', 'wrong_amount'])
def test_nov25_outage_replay_all_eight_codes(bot, monkeypatch, fault):
    """Reproduce the observed 00:05 outage, not the earlier bond-only case.

    Numbers here are synthetic; the outage pattern is from the user's Poe log.
    CNFin quote parsing and all eight receipt decisions execute production code.
    """
    day = pd.Timestamp('2026-11-25')
    clock = pd.Timestamp('2026-11-26 00:05')
    codes = list(dict.fromkeys(bot.CN_ALL_CODES + [bot.CN_DK_HS300_SECID, bot.CN_SA_VOLUME_ZZ2000_SECID]))
    prices = {code: 1000.0 + i for i, code in enumerate(codes)}
    total = 321_400_000_000.
    amounts = {bot.CN_SA_VOLUME_CYB_SECID: 1e4, bot.CN_SA_VOLUME_ZZ2000_SECID: 1e8}
    minority = {bot.CN_ZZHL_INDEX_SECID, bot.CN_SA_VOLUME_ZZ2000_SECID}

    def down(*args, **kwargs):
        raise bot.requests.ConnectionError('EastMoney unavailable (observed outage)')

    def daily(code, **kwargs):
        return pd.DataFrame({'close': [prices[code]]}, index=[day])

    def sina_qq(code, **kwargs):
        if code in minority:
            raise bot.DataUnavailableError('same index not available')
        return daily(code)

    def csi_price(code, **kwargs):
        assert code == '930955'
        return daily(bot.CN_ZZHL_INDEX_SECID)

    def amount(code, **kwargs):
        assert code in amounts
        out = daily(code)
        out['amount'] = total / amounts[code]
        return out

    def sohu(code, **kwargs):
        if code != bot.CN_SA_VOLUME_CYB_SECID:
            raise bot.DataUnavailableError('candidate not available')
        return amount(code)

    class SnapshotResponse:
        def __init__(self, symbol):
            self.symbol = symbol
        def raise_for_status(self):
            pass
        def json(self):
            code = {'930955.CSI': bot.CN_ZZHL_INDEX_SECID, '932000.CSI': bot.CN_SA_VOLUME_ZZ2000_SECID,
                    '399006.SZ': bot.CN_SA_VOLUME_CYB_SECID}[self.symbol]
            price = prices[code] + (1.0 if fault == 'wrong_price' else 0)
            balance = total / (1e4 if code == bot.CN_SA_VOLUME_ZZ2000_SECID else 1)
            if fault == 'wrong_amount':
                balance *= 1.1
            return {'data': {'snapshot': {'fields': ['market_date', 'data_timestamp', 'last_px', 'business_balance', 'trade_status'],
                    self.symbol: [20261124 if fault == 'wrong_date' else 20261125,
                                  145959999 if fault == 'early_time' else 150001000, price, balance,
                                  'TRADE' if fault == 'not_final' else 'ENDTR']}}}

    monkeypatch.setattr(bot, 'beijing_now', lambda: clock)
    monkeypatch.setattr(bot, '_fetch_cn_trend_rows', down)
    monkeypatch.setattr(bot, '_fetch_cnfin_final_session', lambda *a: None)
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney', down)
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney_amount', down)
    monkeypatch.setattr(bot, '_fetch_cn_sina', sina_qq)
    monkeypatch.setattr(bot, '_fetch_cn_qq_kline', sina_qq)
    monkeypatch.setattr(bot, '_fetch_cn_csindex', csi_price)
    monkeypatch.setattr(bot, '_fetch_cn_csindex_amount', amount)
    monkeypatch.setattr(bot, '_fetch_cn_sohu_amount', sohu)
    monkeypatch.setattr(bot.requests, 'get', lambda url, **kw: SnapshotResponse(kw['params']['en_prod_code']))
    results = {code: bot._fetch_cn_final_sessions(code, [day], clock).get(day) for code in codes}
    assert len(results) == 8
    if fault in (None, 'wrong_amount'):
        assert all(results.values())
        assert all(r['close'] == prices[code] for code, r in results.items())
    else:
        assert results[bot.CN_ZZHL_INDEX_SECID] is None
        assert results[bot.CN_SA_VOLUME_ZZ2000_SECID] is None
    for code in amounts:
        if fault is None:
            assert results[code]['amount_cny'] == total
        else:
            assert results[code] is None or 'amount_cny' not in results[code]
    if fault is None:
        # Same receipts must survive the actual panel boundary, not merely exist.
        raw = {code: daily(code) for code in bot.CN_ALL_CODES}
        panel, diag = bot._prepare_cn_live_panel(raw, {code: code for code in raw}, clock, day, day,
                                                 io.StringIO(), 'Sub-A', previous_sessions=results)
        assert all(frame.index[-1] == day for frame in panel.values()) and diag['cn_confirmed_close'] == day


def test_historical_red_dividend_alias_is_fallback_not_second_vote(bot, monkeypatch):
    day = pd.Timestamp('2026-11-25')
    clock = pd.Timestamp('2026-11-26 00:05')
    frame = pd.DataFrame({'close': [1234.56]}, index=[day])
    calls = []
    def eastmoney(alias):
        calls.append(alias)
        return frame if alias == '1.930955' else frame.iloc[:0]
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney', eastmoney)
    monkeypatch.setattr(bot, '_fetch_cn_csindex', lambda *a: frame)
    evidence, detail = bot._cn_historical_daily_receipt(bot.CN_ZZHL_INDEX_SECID, day, clock, False)
    assert calls == ['2.930955', '1.930955']
    assert evidence == {'close': 1234.56, 'source': 'historical daily: CSIndex+EastMoney'}


@pytest.mark.parametrize('fault', ['short_row', 'wrong_symbol', 'business_error'])
def test_chinext_eastmoney_amount_rejects_malformed_raw_response(bot, monkeypatch, fault):
    payload = {'rc': 19 if fault == 'business_error' else 0, 'data': {
        'market': 0, 'code': '000001' if fault == 'wrong_symbol' else '399006',
        'klines': ['2026-11-25,100,101' if fault == 'short_row' else '2026-11-25,100,101,102,99,1000,1234000']}}
    class Response:
        def raise_for_status(self): pass
        def json(self): return payload
    monkeypatch.setattr(bot._session, 'get', lambda *a, **kw: Response())
    with pytest.raises(bot.DataSchemaError):
        bot._fetch_cn_eastmoney_amount(bot.CN_SA_VOLUME_CYB_SECID)


@pytest.mark.parametrize('fault', ['wrong_symbol', 'wrong_row', 'business_error', 'http_error'])
def test_csindex_amount_rejects_untrusted_raw_response(bot, monkeypatch, fault):
    payload = {'code': '500' if fault == 'business_error' else '200', 'success': fault != 'business_error',
               'data': [False if fault == 'wrong_row' else {'tradeDate': '20261125',
                        'indexCode': '930955' if fault == 'wrong_symbol' else '932000',
                        'close': 1000., 'tradingValue': 1234.5, 'tradingVol': 1000000}]}
    class Response:
        status_code = 403 if fault == 'http_error' else 200
        def raise_for_status(self):
            if fault == 'http_error':
                raise bot.requests.HTTPError('403')
        def json(self): return payload
    monkeypatch.setattr(bot.requests.sessions.Session, 'get', lambda *a, **kw: Response())
    with pytest.raises((bot.DataSchemaError, bot.requests.HTTPError)):
        bot._fetch_cn_csindex_amount(bot.CN_SA_VOLUME_ZZ2000_SECID, _max_retries=1)

@pytest.mark.parametrize('reference, accepted', [
    (509_191_384_172.0, True),
    (509_191_350_000.0, True),
    (509_191_349_000.0, False),
    (None, False),
])
def test_cyb_sohu_terminal_rounding_preserves_daily_amount(bot, monkeypatch, reference, accepted):
    days = bot._expected_cn_sessions('2026-05-01', DAY)
    sohu = pd.DataFrame({'amount': 50_919_140.0}, index=days)
    monkeypatch.setattr(bot, '_fetch_cn_sohu_amount', lambda *a, **k: sohu)
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney_amount', lambda *a, **k: pd.DataFrame())
    proof = {'0.399006': reference} if reference is not None else {}
    if accepted:
        frame, source = bot._fetch_cn_amount_with_fallback('0.399006', 'CYB', expected_date=DAY, final_amounts=proof)
        assert source == 'Sohu amount'
        pd.testing.assert_series_equal(frame['amount'], sohu['amount'])
    else:
        with pytest.raises(bot.DataUnavailableError, match='does not match the completed session'):
            bot._fetch_cn_amount_with_fallback('0.399006', 'CYB', expected_date=DAY, final_amounts=proof)


@pytest.mark.parametrize('gap_cny', [1_000.0, 16_000.0])
def test_cyb_terminal_rounding_cannot_resolve_disagreement_at_threshold(bot, monkeypatch, gap_cny):
    days = bot._expected_cn_sessions('2026-05-01', DAY)
    amount = pd.Series(48_000_000.0, index=days)
    amount.iloc[-2] = 46_800_000.0
    amount.iloc[-1] = 49_200_000.0
    # Sohu's 20-day ratio is exactly 102.5%; the terminal reference falls below it.
    assert bot._consecutive_below_amount(amount, 20, 1.025).iloc[-1] == 0
    monkeypatch.setattr(bot, '_fetch_cn_sohu_amount', lambda *a, **k: amount.to_frame('amount'))
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney_amount', lambda *a, **k: pd.DataFrame())
    with pytest.raises(bot.DataUnavailableError, match='does not match the completed session'):
        bot._fetch_cn_amount_with_fallback('0.399006', 'CYB', expected_date=DAY,
                                           final_amounts={'0.399006': 492_000_000_000.0 - gap_cny})


def test_cyb_eastmoney_keeps_its_existing_terminal_tolerance(bot, monkeypatch):
    days = bot._expected_cn_sessions('2026-05-01', DAY)
    monkeypatch.setattr(bot, '_fetch_cn_sohu_amount', lambda *a, **k: pd.DataFrame())
    eastmoney = pd.DataFrame({'amount': 509_191_400_000.0}, index=days)
    monkeypatch.setattr(bot, '_fetch_cn_eastmoney_amount', lambda *a, **k: eastmoney)
    with pytest.raises(bot.DataUnavailableError, match='EastMoney amount'):
        bot._fetch_cn_amount_with_fallback('0.399006', 'CYB', expected_date=DAY,
                                           final_amounts={'0.399006': 509_191_384_172.0})


@pytest.mark.parametrize('multiplier, divisor, threshold_days', [(4013, 100, 3), (7777778042, 10000, 4)])
def test_amount_streak_uses_exact_decimal_at_102_5_percent(bot, multiplier, divisor, threshold_days):
    sessions = bot._expected_cn_sessions('2026-05-01', DAY)[-23:]
    pattern = [40] * 3 + [42] + [40] * 15 + [39] * 3 + [41]
    amount = pd.Series([v * multiplier / divisor for v in pattern], index=sessions)
    for tick, triggers in ((-1, True), (0, False), (1, False)):
        values = amount.copy()
        values.iloc[-1] += tick / divisor
        outcome = bot._suba_amount_rule_frame(values, 20, threshold_days, ratio_threshold=1.025)
        assert bool(outcome['signal'].iloc[-1]) is triggers
