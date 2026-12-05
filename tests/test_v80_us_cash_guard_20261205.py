"""Frozen PDBC failure and counterexamples for the production US cash guard."""
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from test_v80_reporting_repairs_20261015 import ROOT, Capture, v80


FIXTURE = ROOT / 'tests/fixtures/v80_pdbc_20261203.json'
EX = pd.Timestamp('2026-12-03')
PRIOR = pd.Timestamp('2026-12-02')
NEXT = pd.Timestamp('2026-12-04')
CASH = 4.48708


@pytest.fixture
def case(v80, monkeypatch):
    bot = v80
    info = json.loads(FIXTURE.read_text(encoding='utf8'))
    dates = pd.DatetimeIndex(info['dates'])
    quotes = {field: info[field] for field in ('open', 'close')}
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-12-05 08:00').to_pydatetime())
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {EX: CASH})
    def unavailable(*args):
        raise bot.DataSchemaError('No verified supplementary quotes in this case')
    monkeypatch.setattr(bot, '_us_verified_tail_sources', unavailable)
    monkeypatch.setattr(bot, '_US_CASH_ORDINARY_MOVES', set())
    monkeypatch.setattr(bot, '_US_CASH_EXCHANGE_HISTORY', {})
    return bot, info, dates, quotes


def drive(case, ticker='PDBC', adjusted=None, events=None, provisional_day=None):
    bot, info, dates, quotes = case
    return bot._guard_us_etf_cash(
        ticker, dates, quotes, info['adjclose'] if adjusted is None else adjusted,
        info['events'] if events is None else events, provisional_day)


def test_actual_yahoo_parser_repairs_pdbc_open_and_close(case, monkeypatch):
    bot, info, dates, quotes = case
    timestamps = [int(d.tz_localize('America/New_York').timestamp()) + 9*3600 + 30*60 for d in dates]
    payload = {'chart': {'result': [{
        'meta': {'symbol': 'PDBC'},
        'timestamp': timestamps,
        'indicators': {'quote': [quotes], 'adjclose': [{'adjclose': info['adjclose']}]},
        'events': info['events'],
    }]}}
    def get(url, **kwargs):
        assert 'includeAdjustedClose=true' in url and 'events=div' in url
        return SimpleNamespace(status_code=200, json=lambda: payload)
    monkeypatch.setattr(bot._session, 'get', get)
    frame = bot._fetch_us_yahoo('PDBC')
    factor = (quotes['close'][1] - CASH) / quotes['close'][1]
    assert frame.at[PRIOR, 'close'] == pytest.approx(quotes['close'][1] * factor)
    assert frame.at[PRIOR, 'open'] == pytest.approx(quotes['open'][1] * factor)
    assert frame.at[EX, 'open'] == pytest.approx(quotes['open'][2])
    assert frame.at[EX, 'close'] / frame.at[PRIOR, 'close'] - 1 == pytest.approx(-0.006159187145095557)
    assert frame.at[NEXT, 'close'] == info['adjclose'][3]
    assert frame.attrs['us_cash_audit']['repairs'][0]['cash'] == CASH
    assert quotes['close'][1] == info['adjclose'][1]


def test_complete_upstream_adjustment_is_preserved(case):
    first, audit = drive(case)
    second, verified = drive(case, adjusted=first)
    assert first == second
    assert len(audit['repairs']) == 1
    assert verified['repairs'] == [] and 'issue' not in verified


def test_frozen_anchor_survives_reference_outage(case, monkeypatch):
    bot, *_ = case
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: None)
    adjusted, audit = drive(case)
    assert audit['nasdaq_status'] == 'unavailable'
    assert audit['repairs'][0]['cash'] == CASH
    assert adjusted[1] == pytest.approx(13.462920762939453)


def test_new_symbol_can_only_repair_with_independent_price_anchors(case, monkeypatch):
    bot, _, _, quotes = case
    reference = pd.DataFrame({key: values[1:3] for key, values in quotes.items()},
                             index=pd.DatetimeIndex([PRIOR, EX], name='date'))
    def nasdaq(ticker, start, end, *, require_identity):
        assert (ticker, start, end, require_identity) == ('DBMF', PRIOR, EX, True)
        return reference
    monkeypatch.setattr(bot, '_fetch_us_nasdaq_history', nasdaq)
    _, audit = drive(case, ticker='DBMF')
    assert audit['repairs'][0]['cash'] == CASH
    reference.loc[EX, 'close'] += 0.1
    _, audit = drive(case, ticker='DBMF')
    assert audit['issue'][0] == EX
    assert audit['repairs'] == []


def test_unpublished_cash_and_large_raw_drop_is_quarantined(case, monkeypatch):
    bot, _, _, _ = case
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {})
    _, audit = drive(case, ticker='DBMF')
    assert audit['issue'][0] == EX
    assert audit['repairs'] == []


def test_real_large_market_move_passes_only_when_independent_sources_agree(case, monkeypatch):
    bot, info, _, quotes = case
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {})
    tiingo = []
    trades = []
    for i, day in enumerate((PRIOR, EX), start=1):
        opening, close = quotes['open'][i], quotes['close'][i]
        tiingo.append({'date': day.date().isoformat() + 'T00:00:00Z',
                       'open': opening, 'close': close, 'adjOpen': opening, 'adjClose': close,
                       'splitFactor': 1, 'divCash': 0})
        trades.append({'date': day.strftime('%m/%d/%Y'), 'open': opening, 'close': close})
    nasdaq = {'symbol': 'DBMF', 'tradesTable': {'rows': trades}}
    monkeypatch.setattr(bot, '_us_verified_tail_sources', lambda ticker, dates: (tiingo, nasdaq))
    tiingo[-1]['divCash'] = .5
    _, audit = drive(case, ticker='DBMF')
    assert audit['issue'][0] == EX
    tiingo[-1]['divCash'] = 0
    adjusted, audit = drive(case, ticker='DBMF')
    assert adjusted == info['adjclose']
    assert 'issue' not in audit and not audit['repairs']


def test_verified_ibit_real_drop_passes_only_for_unchanged_anchors(case, monkeypatch):
    bot, _, dates, _ = case
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {})
    dates = dates[1:3]
    raw = {'open': [33.61000061, 29.83499908], 'close': [33.72000122, 29.67000008]}
    result, audit = bot._guard_us_etf_cash('IBIT', dates, raw, raw['close'], {})
    assert result == raw['close'] and 'issue' not in audit
    raw['close'][1] -= .1
    _, audit = bot._guard_us_etf_cash('IBIT', dates, raw, raw['close'], {})
    assert audit['issue'][0] == EX


def test_partial_adjustment_is_not_applied_a_second_time(case):
    _, info, _, _ = case
    old = [*info['adjclose']]
    old[:2] = [x * .9 for x in old[:2]]
    actual, audit = drive(case, adjusted=old)
    assert actual == old
    assert audit['issue'][0] == EX
    assert audit['repairs'] == []


def test_later_missing_action_preserves_earlier_verified_repair(case, monkeypatch):
    bot, _, _, _ = case
    missing = pd.Timestamp('2026-12-07')
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-12-08 08:00').to_pydatetime())
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {EX: CASH, missing: .5})
    adjusted, audit = drive(case)
    assert audit['issue'][0] == missing
    assert adjusted[1] == pytest.approx(13.462920762939453)
    assert audit['repairs'][0]['date'] == '2026-12-03'


def test_cash_event_with_rounded_yahoo_amount_and_verified_factor(case):
    stamp = int(EX.tz_localize('America/New_York').timestamp()) + 9*3600 + 30*60
    adjusted, _ = drive(case)
    actual, audit = drive(case, adjusted=adjusted, events={'dividends': {'a': {'date': stamp, 'amount': 4.487}}})
    assert actual == adjusted
    assert audit['repairs'] == [] and 'issue' not in audit


def test_provisional_ex_day_does_not_apply_confirmed_repair(case):
    _, audit = drive(case, provisional_day='2026-12-03')
    assert audit['issue'][0] == EX
    assert audit['repairs'] == []


def test_cash_issue_caps_common_prefix_and_never_uses_tail_backup(case, monkeypatch):
    bot, _, _, _ = case
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {'PDBC': PRIOR.isoformat()})
    monkeypatch.setattr(bot, '_repair_us_verified_tiingo_tail',
                        lambda *args: pytest.fail('Cash issue entered the ordinary missing-tail backup'))
    frame = pd.DataFrame({'open': [18.01, 13.372, 13.22], 'close': [17.95, 13.38, 13.25]},
                         index=pd.DatetimeIndex([PRIOR, EX, NEXT]))
    frame.attrs['us_cash_audit'] = {'issue': (EX, 'Unverified cash'), 'repairs': []}
    confirmed, status = bot._v80_us_confirmed_prefix({'PDBC': frame}, {'PDBC': 'Yahoo'},
                                                    NEXT, ['PDBC'], Capture())
    assert confirmed['PDBC'].index.tolist() == [PRIOR]
    assert status['status'] == 'historical'
    assert status['asof'] == PRIOR and 'PDBC' in status['reason']


def test_pending_cash_blocks_live_only(case, monkeypatch):
    bot, _, _, _ = case
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {'PDBC': PRIOR.isoformat()})
    frame = pd.DataFrame({'open': [18.01], 'close': [17.95]}, index=pd.DatetimeIndex([PRIOR]))
    frame.attrs['us_cash_audit'] = {'issue': (EX, 'Unverified cash'), 'repairs': []}
    raw = {'PDBC': frame}
    confirmed, status = bot._v80_us_confirmed_prefix(raw, {'PDBC': 'Yahoo'}, PRIOR, ['PDBC'], Capture())
    assert status['status'] == 'current'
    panel = bot._v80_us_live_panel(confirmed, raw, ['PDBC'], EX, status, Capture())
    assert panel['PDBC'].index.tolist() == [PRIOR]
    assert status['status'] == 'partial_intraday'


@pytest.mark.parametrize('opening,closing', [(13.372, 13.38), (24., 24.1)])
def test_supplemental_live_quotes_cannot_bypass_large_jump_check(case, monkeypatch, opening, closing):
    bot, _, _, _ = case
    frame = pd.DataFrame({'open': [18.01], 'close': [17.95]}, index=pd.DatetimeIndex([PRIOR]))
    frame.attrs['us_cash_audit'] = {'raw_close_tail': {PRIOR: 17.95}, 'nasdaq_status': 'no_listed_events'}
    raw = {'PDBC': frame}
    status = {'status': 'current', 'asof': PRIOR, 'intraday_snapshot': False}
    def supplement(frames, tickers):
        frames['PDBC'] = pd.concat([frames['PDBC'], pd.DataFrame(
            {'open': [opening], 'close': [closing]}, index=pd.DatetimeIndex([EX]))])
    monkeypatch.setattr(bot, '_supplement_us_today_close', supplement)
    panel = bot._v80_us_live_panel(raw, raw, ['PDBC'], EX, status, Capture())
    assert panel['PDBC'].index.tolist() == [PRIOR]
    assert status['status'] == 'partial_intraday'


def _yahoo_payload(dates, quotes, adjusted, events, ticker='PDBC'):
    timestamps = [int((day.tz_localize('America/New_York') + pd.Timedelta(hours=9, minutes=30)).timestamp())
                  for day in dates]
    return {'chart': {'result': [{'meta': {'symbol': ticker}, 'timestamp': timestamps,
                                 'indicators': {'quote': [quotes], 'adjclose': [{'adjclose': adjusted}]},
                                 'events': events}]}}


def _cash_event(day, amount):
    stamp = int((day.tz_localize('America/New_York') + pd.Timedelta(hours=9, minutes=30)).timestamp())
    return {'amount': amount, 'date': stamp}


def _parse_yahoo(bot, monkeypatch, payload, ticker='PDBC'):
    monkeypatch.setattr(bot._session, 'get',
                        lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: payload))
    return bot._fetch_us_yahoo(ticker)


def _common_close(bot, frame, end, ticker='PDBC'):
    return bot._v80_us_confirmed_prefix({ticker: frame}, {ticker: 'Yahoo'}, end, [ticker], Capture())


def test_partially_rebased_upstream_prefix_is_quarantined_at_earliest_false_return(case, monkeypatch):
    bot, info, dates, quotes = case
    fully_rebased, _ = drive(case)
    adjusted = [info['adjclose'][0], *fully_rebased[1:]]
    events = {'dividends': {'ex': _cash_event(EX, CASH)}}
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, adjusted, events))
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {'PDBC': str(dates[0].date())})
    accepted, status = _common_close(bot, frame, EX)
    assert frame.attrs['us_cash_audit']['issue'][0] == PRIOR
    assert status['status'] == 'historical' and status['asof'] == dates[0]
    assert accepted['PDBC'].index.tolist() == [dates[0]]


@pytest.mark.parametrize('field', ['open', 'close'])
def test_reconciled_dividend_still_requires_correct_exchange_open_and_close(case, monkeypatch, field):
    bot, _, dates, original = case
    adjusted, _ = drive(case)
    quotes = {key: values.copy() for key, values in original.items()}
    quotes[field][2] -= 3.0
    if field == 'close':
        adjusted[2] -= 3.0
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, adjusted, {}))
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {'PDBC': str(dates[0].date())})
    _, status = _common_close(bot, frame, EX)
    assert frame.attrs['us_cash_audit']['issue'][0] == EX
    assert status['status'] == 'historical' and status['asof'] == PRIOR


@pytest.mark.parametrize('independent', [None, {}])
def test_partly_reported_dividend_with_a_matching_yahoo_factor_is_not_enough(case, monkeypatch, independent):
    bot, info, dates, quotes = case
    reported = 1.
    factor = 1 - reported / quotes['close'][1]
    adjusted = [x * factor for x in info['adjclose'][:2]] + info['adjclose'][2:]
    events = {'dividends': {'ex': _cash_event(EX, reported)}}
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: independent)
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, adjusted, events, 'DBMF'), 'DBMF')
    assert frame.attrs['us_cash_audit']['issue'][0] == EX
    assert EX not in frame.index


@pytest.mark.parametrize('nasdaq_cash,mode', [
    (CASH, 'complete'), (CASH / 2, 'complete'), (CASH, 'mixed'),
    (CASH, 'still_nominal'), (CASH / 2, 'still_nominal'), (CASH, 'bad_prior'), (CASH, 'uncertified')])
def test_verified_pdbc_distribution_survives_a_later_two_for_one_split(case, monkeypatch, nasdaq_cash, mode):
    bot, _, original_dates, original = case
    split = pd.Timestamp('2026-12-07')
    base, _ = drive(case)
    dates = original_dates.append(pd.DatetimeIndex([split]))
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-12-08 08:00').to_pydatetime())
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {EX: nasdaq_cash})
    nominal = {key: [*values, values[-1] / 2] for key, values in original.items()}
    quotes = {key: [*(v / 2 for v in values), values[-1] / 2] for key, values in original.items()}
    adjusted = [x / 2 for x in [*base, base[-1]]]
    yahoo_cash = CASH / 2
    fault = None
    if mode == 'mixed':
        quotes['close'][0] *= 2
        quotes['open'][0] *= 2
        adjusted[0] *= 2
        fault = dates[0]
    elif mode == 'still_nominal':
        quotes = nominal
        adjusted = [*base, base[-1] / 2]
        yahoo_cash = CASH
        fault = split
    elif mode == 'bad_prior':
        quotes['open'][3] *= 1.07
        quotes['close'][3] *= 1.07
        adjusted[3] *= 1.07
        fault = NEXT
    elif mode == 'uncertified':
        fault = dates[0]
    events = {'dividends': {'ex': _cash_event(EX, yahoo_cash)}, 'splits': {'s': {
        'date': _cash_event(split, 0.)['date'], 'numerator': 2., 'denominator': 1.}}}
    def nasdaq(ticker, before, today, *, require_identity):
        assert (ticker, before, today, require_identity) == ('PDBC', dates[0], split, True)
        return pd.DataFrame(nominal, index=dates)
    def split_proof(ticker, proof_dates):
        assert (ticker, proof_dates.tolist()) == ('PDBC', [NEXT, split])
        return ([{'date': NEXT.tz_localize('UTC').isoformat(), 'splitFactor': 1.},
                 {'date': split.tz_localize('UTC').isoformat(), 'splitFactor': 1. if mode == 'uncertified' else 2.}], {})
    monkeypatch.setattr(bot, '_fetch_us_nasdaq_history', nasdaq)
    monkeypatch.setattr(bot, '_us_verified_tail_sources', split_proof)
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, adjusted, events))
    if fault is None:
        assert 'issue' not in frame.attrs['us_cash_audit']
        assert frame['close'].loc[EX] / frame['close'].loc[PRIOR] - 1 == pytest.approx(-0.006159187145095557)
        assert frame['close'].loc[split] / frame['close'].loc[NEXT] == pytest.approx(1.)
    else:
        assert frame.attrs['us_cash_audit']['issue'][0] == fault
        assert fault not in frame.index
        if mode == 'still_nominal':
            assert frame.index[-1] == NEXT
            assert frame.at[EX, 'close'] == pytest.approx(base[2])


@pytest.mark.parametrize('gap_open,gap_close,reject', [
    (13.5, 13.4, True), (13.5, 18., True), (21., 21., True), (36., 36., True), (18.01, 18.02, False)])
def test_nasdaq_historical_gap_is_checked_before_common_close(case, monkeypatch, gap_open, gap_close, reject):
    bot, _, _, _ = case
    ticker = 'DBMF'
    prior, gap, resumed = pd.to_datetime(['2026-12-04', '2026-12-07', '2026-12-08'])
    quotes = {'open': [18., 18.], 'close': [18., 18.]}
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-12-09 08:00').to_pydatetime())
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {})
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {ticker: str(prior.date())})
    fallback = pd.DataFrame({'open': [18., gap_open, 18.], 'close': [18., gap_close, 18.]},
                            index=pd.DatetimeIndex([prior, gap, resumed]))
    def nasa(*args, require_identity):
        assert require_identity
        return fallback
    monkeypatch.setattr(bot, '_fetch_us_nasdaq_history', nasa)
    base = _parse_yahoo(bot, monkeypatch, _yahoo_payload(pd.DatetimeIndex([prior, resumed]),
                                                        quotes, quotes['close'], {}, ticker), ticker)
    repaired, added, remaining = bot._repair_us_yahoo_internal_gaps_with_nasdaq(ticker, base)
    accepted, status = _common_close(bot, repaired, resumed, ticker)
    if reject:
        assert added == 0 and remaining > 0
        assert status['status'] == 'historical' and status['asof'] == prior
        assert repaired.attrs['us_cash_audit']['issue'][0] == gap
        assert accepted[ticker].index.tolist() == [prior]
    else:
        assert added == 1 and remaining == 0
        assert status['status'] == 'current' and accepted[ticker].loc[gap, 'close'] == pytest.approx(gap_close)


def test_retry_cash_issue_preserves_verified_history_and_fills_consistent_older_gap(case, monkeypatch):
    bot, _, _, _ = case
    ticker = 'DBMF'
    start = pd.Timestamp('2019-05-08')
    gap = pd.Timestamp('2025-12-01')
    issue, last = pd.to_datetime(['2026-12-07', '2026-12-08'])
    sessions = bot._expected_us_ohlc_index(start, last)
    best = pd.DataFrame({'open': 18., 'close': 18.}, index=sessions.drop(gap))
    retry = pd.DataFrame({'open': 18., 'close': 18.},
                         index=sessions[(sessions >= gap - pd.Timedelta(days=400)) & (sessions < issue)])
    retry.attrs['us_cash_audit'] = {'issue': (issue, 'unverified cash')}
    def fetch(symbol, start_date=None):
        return (None, 'FAILED') if start_date is None else (retry, 'Yahoo')
    monkeypatch.setattr(bot, 'fetch_yahoo', fetch)
    raw, sources = {ticker: best}, {ticker: 'Yahoo'}
    bot._retry_incomplete_us_price_history(raw, sources, [ticker])
    accepted, status = _common_close(bot, raw[ticker], last, ticker)
    assert status['status'] == 'historical' and status['asof'] == NEXT
    assert accepted[ticker].index[0] == start and gap in accepted[ticker].index
    assert raw[ticker].attrs['us_cash_audit']['issue'][0] == issue


@pytest.mark.parametrize('nasdaq_status,approved', [('no_listed_events', True), ('unavailable', False)])
def test_live_supplement_uses_proven_prior_factor_or_falls_back(case, monkeypatch, nasdaq_status, approved):
    bot, _, _, _ = case
    frame = pd.DataFrame({'open': [9.5], 'close': [9.5]}, index=pd.DatetimeIndex([PRIOR]))
    frame.attrs['us_cash_audit'] = {'raw_close_tail': {PRIOR: 10.}, 'nasdaq_status': nasdaq_status}
    raw = {'DBMF': frame}
    status = {'status': 'current', 'asof': PRIOR, 'intraday_snapshot': False}
    def supplement(frames, tickers):
        frames['DBMF'] = pd.concat([frames['DBMF'],
                                  pd.DataFrame({'open': [10.], 'close': [10.]}, index=[EX])])
    monkeypatch.setattr(bot, '_supplement_us_today_close', supplement)
    panel = bot._v80_us_live_panel(raw, raw, ['DBMF'], EX, status, Capture())
    assert status['intraday_snapshot'] is approved
    if approved:
        assert panel['DBMF'].at[EX, 'open'] == panel['DBMF'].at[EX, 'close'] == pytest.approx(9.5)
    else:
        assert status['status'] == 'partial_intraday' and EX not in panel['DBMF'].index


def test_new_verified_kmlm_cash_reaches_generic_guard_after_legacy_checks(case, monkeypatch):
    bot, _, _, _ = case
    payload = json.loads((ROOT / 'tests/fixtures/v80_verified_data_20261025/yahoo_kmlm.json').read_text(encoding='utf8'))
    result = payload['chart']['result'][0]
    prices = result['indicators']['quote'][0]
    adj = result['indicators']['adjclose'][0]
    old_close = prices['close'][-1]
    payout = 1.
    values = [old_close, old_close - payout]
    prices['open'] += values
    prices['close'] += values
    scale = 1 - payout / old_close
    adj['adjclose'] = [float(a) * scale for a in adj['adjclose']] + [old_close - payout] * 2
    result['timestamp'] += [_cash_event(day, payout)['date'] for day in (PRIOR, EX)]
    result['events'] = {'dividends': {'ex': _cash_event(EX, payout)}}
    result['meta']['regularMarketTime'] = _cash_event(EX, payout)['date'] + int(6.5 * 3600)
    nasdaq = pd.DataFrame({'open': values, 'close': values}, index=pd.DatetimeIndex([PRIOR, EX]))
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {EX: payout})
    monkeypatch.setattr(bot, '_fetch_us_nasdaq_history', lambda *a, **kw: nasdaq)
    frame = _parse_yahoo(bot, monkeypatch, payload, 'KMLM')
    assert 'issue' not in frame.attrs['us_cash_audit']
    assert frame.attrs['verified_ca_repair'].startswith('KMLM-20221228')
    assert frame.at[PRIOR, 'close'] == frame.at[EX, 'close'] == pytest.approx(old_close - payout)


@pytest.mark.parametrize('independent,cutoff', [(1., EX), (CASH, None)])
def test_cash_and_capital_gains_reconcile_to_independent_total(case, monkeypatch, independent, cutoff):
    bot, info, dates, quotes = case
    reported_cash = 1.
    scale = 1 - independent / quotes['close'][1]
    adjusted = [value * scale for value in info['adjclose'][:2]] + info['adjclose'][2:]
    events = {'dividends': {'cash': _cash_event(EX, reported_cash)},
              'capitalGains': {'gain': _cash_event(EX, CASH - reported_cash)}}
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {EX: independent})
    exchange = pd.DataFrame({key: values[1:3] for key, values in quotes.items()}, index=[PRIOR, EX])
    monkeypatch.setattr(bot, '_fetch_us_nasdaq_history', lambda *a, **kw: exchange)
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, adjusted, events, 'DBMF'), 'DBMF')
    if cutoff is None:
        assert 'issue' not in frame.attrs['us_cash_audit']
        assert frame.at[EX, 'close'] / frame.at[PRIOR, 'close'] - 1 == pytest.approx(-0.006159187145095557)
    else:
        assert frame.attrs['us_cash_audit']['issue'][0] == cutoff
        assert cutoff not in frame.index


def test_future_ambiguous_nasdaq_cash_rows_preserve_nearer_verified_event(v80, monkeypatch):
    bot = v80
    info = json.loads(FIXTURE.read_text(encoding='utf8'))
    dates = pd.DatetimeIndex(info['dates'][:3])
    quotes = {key: info[key][:3] for key in ('open', 'close')}
    monkeypatch.setattr(bot, '_US_CASH_ACTION_CACHE', {})
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-12-04 08:00').to_pydatetime())
    rows = [info['nasdaq_dividend'], {**info['nasdaq_dividend'], 'exOrEffDate': '12/07/2026', 'amount': '$0.10'},
            {**info['nasdaq_dividend'], 'exOrEffDate': '12/07/2026', 'amount': '$0.20'}]
    monkeypatch.setattr(bot.requests, 'get', lambda *a, **kw: SimpleNamespace(
        status_code=200, json=lambda: {'status': {'rCode': 200}, 'data': {'dividends': {'rows': rows}}}))
    assert bot._nasdaq_etf_cash_history('PDBC') == {EX: CASH, pd.Timestamp('2026-12-07'): None}
    parsed = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, quotes['close'], {}))
    assert parsed.at[EX, 'close'] / parsed.at[PRIOR, 'close'] - 1 == pytest.approx(-0.006159187145095557)
    assert 'issue' not in parsed.attrs['us_cash_audit']


def test_wrong_dividend_prior_anchor_is_excluded_from_confirmed_prefix(case, monkeypatch):
    bot, _, dates, original = case
    adjusted, _ = drive(case)
    quotes = {key: values.copy() for key, values in original.items()}
    original_close = quotes['close'][1]
    quotes['close'][1] -= 4.
    quotes['open'][1] -= 4.
    adjusted[1] *= quotes['close'][1] / original_close
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, adjusted, {}))
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {'PDBC': str(dates[0].date())})
    accepted, status = _common_close(bot, frame, EX)
    assert frame.attrs['us_cash_audit']['issue'][0] == PRIOR
    assert status['status'] == 'historical'
    assert accepted['PDBC'].index.tolist() == [dates[0]]


def test_corrupt_late_price_only_cuts_its_own_date(case, monkeypatch):
    bot, _, dates, original = case
    dates = dates.append(pd.to_datetime(['2026-12-07', '2026-12-08']))
    quotes = {key: [*days, days[-1], days[-1]] for key, days in original.items()}
    quotes['open'][-1] = 'bad'
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-12-09 08:00').to_pydatetime())
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, quotes['close'], {}))
    assert frame.attrs['us_cash_audit']['issue'][0] == dates[-1]
    assert frame.index[-1] == dates[-2]
    assert frame.at[EX, 'close'] / frame.at[PRIOR, 'close'] - 1 == pytest.approx(-0.006159187145095557)


def test_nasdaq_gap_does_not_treat_disagreeing_close_as_share_conversion(case, monkeypatch):
    bot, _, _, _ = case
    ticker = 'DBMF'
    prior, gap, resumed = pd.to_datetime(['2026-12-04', '2026-12-07', '2026-12-08'])
    dates = pd.DatetimeIndex([prior, gap, resumed])
    quotes = {'open': [18., None, 18.], 'close': [18.] * 3}
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-12-09 08:00').to_pydatetime())
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {})
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {ticker: str(prior.date())})
    fallback = pd.DataFrame({'open': [18.] * 3, 'close': [18., 19., 18.]}, index=dates)
    monkeypatch.setattr(bot, '_fetch_us_nasdaq_history', lambda *a, **kw: fallback)
    base = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, quotes['close'], {}, ticker), ticker)
    repaired, added, remaining = bot._repair_us_yahoo_internal_gaps_with_nasdaq(ticker, base)
    accepted, status = _common_close(bot, repaired, resumed, ticker)
    assert (added, remaining) == (0, 1)
    assert status['status'] == 'historical' and status['asof'] == prior
    assert accepted[ticker].index.tolist() == [prior]


@pytest.mark.parametrize('partial', [False, True])
def test_split_only_still_validates_entire_adjustment_prefix(case, monkeypatch, partial):
    bot, _, dates, _ = case
    split = pd.Timestamp('2026-12-07')
    dates = dates.append(pd.DatetimeIndex([split]))
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-12-08 08:00').to_pydatetime())
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {})
    nominal = pd.DataFrame({'open': [18.] * 4 + [9.], 'close': [18.] * 4 + [9.]}, index=dates)
    monkeypatch.setattr(bot, '_fetch_us_nasdaq_history', lambda *a, **kw: nominal)
    monkeypatch.setattr(bot, '_independent_split_ratio', lambda *a: .5)
    quotes = {'open': [9.] * 5, 'close': [9.] * 5}
    adjusted = [18. if partial else 9., 9., 9., 9., 9.]
    events = {'splits': {'new': {'date': _cash_event(split, 0.)['date'], 'numerator': 2., 'denominator': 1.}}}
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, adjusted, events, 'DBMF'), 'DBMF')
    audit = frame.attrs['us_cash_audit']
    if partial:
        assert audit['issue'][0] == PRIOR
        assert PRIOR not in frame.index
    else:
        assert 'issue' not in audit
        assert frame['close'].tolist() == [9.] * 5


def test_split_checks_confirmed_bars_after_the_split_day(case, monkeypatch):
    bot, _, dates, _ = case
    split, after = pd.to_datetime(['2026-12-07', '2026-12-08'])
    dates = dates.append(pd.DatetimeIndex([split, after]))
    ticker = 'DBMF'
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-12-09 08:00').to_pydatetime())
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {})
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {ticker: str(dates[0].date())})
    nominal = pd.DataFrame({'open': [18.] * 4 + [9., 9.], 'close': [18.] * 4 + [9., 9.]}, index=dates)
    requests = []
    def historical(asset, start, end, *, require_identity):
        assert asset == ticker and require_identity
        requests.append(end)
        return nominal.loc[start:end]
    monkeypatch.setattr(bot, '_fetch_us_nasdaq_history', historical)
    monkeypatch.setattr(bot, '_independent_split_ratio', lambda *a: .5)
    quotes = {'open': [9.] * 5 + [18.], 'close': [9.] * 5 + [18.]}
    events = {'splits': {'new': {'date': _cash_event(split, 0.)['date'], 'numerator': 2., 'denominator': 1.}}}
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, quotes['close'], events, ticker), ticker)
    confirmed, status = _common_close(bot, frame, after, ticker)
    assert requests == [after]
    assert frame.attrs['us_cash_audit']['issue'][0] == after
    assert status['status'] == 'historical' and status['asof'] == split
    assert confirmed[ticker].at[split, 'close'] == 9.


def test_dated_bad_later_yahoo_cash_record_preserves_earlier_verified_distribution(case, monkeypatch):
    bot, _, dates, original = case
    late = pd.Timestamp('2026-12-07')
    dates = dates.append(pd.DatetimeIndex([late]))
    quotes = {key: [*values, values[-1]] for key, values in original.items()}
    events = {'dividends': {'early': _cash_event(EX, CASH), 'late': _cash_event(late, 'bad amount')}}
    monkeypatch.setattr(bot, 'beijing_now', lambda: pd.Timestamp('2026-12-08 08:00').to_pydatetime())
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {'PDBC': str(dates[0].date())})
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, quotes['close'], events))
    confirmed, status = _common_close(bot, frame, late)
    assert frame.attrs['us_cash_audit']['issue'][0] == late
    assert status['status'] == 'historical' and status['asof'] == NEXT
    assert confirmed['PDBC'].at[EX, 'close'] / confirmed['PDBC'].at[PRIOR, 'close'] - 1 == pytest.approx(-0.006159187145095557)


@pytest.mark.parametrize('mode', ['bad_ratio', 'duplicate_ratio', 'missing_bar', 'missing_bar_before_open',
                                 'announced_split',
                                 'undated', 'bad_container',
                                 'false_container', 'zero_container', 'empty_container', 'list_container',
                                 'null_container'])
@pytest.mark.parametrize('corrupt_prefix', [False, True])
def test_unknown_split_requires_proof_before_retaining_any_older_prices(case, monkeypatch, mode, corrupt_prefix):
    bot, _, dates, original = case
    corrected, _ = drive(case)
    split = pd.Timestamp('2026-12-07')
    before_open = mode == 'missing_bar_before_open'
    announced = mode == 'announced_split'
    clock = pd.Timestamp({'missing_bar_before_open': '2026-12-07 21:59',
                          'announced_split': '2026-12-06 08:00'}.get(mode, '2026-12-08 08:00'))
    monkeypatch.setattr(bot, 'beijing_now', lambda: clock.to_pydatetime())
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {'PDBC': str(dates[0].date())})
    independent = pd.DataFrame(original, index=dates)
    calls = []
    def fetch(ticker, start, end, *, require_identity):
        assert (ticker, start, end, require_identity) == ('PDBC', dates[0], NEXT, True)
        calls.append(end)
        return independent
    monkeypatch.setattr(bot, '_fetch_us_nasdaq_history', fetch)
    ratio = {'date': _cash_event(split, 0.)['date'], 'numerator': 2., 'denominator': 1.}
    events = {'splits': {'a': ratio}}
    if mode == 'bad_ratio':
        ratio['denominator'] = 'broken'
    elif mode == 'duplicate_ratio':
        events['splits']['b'] = {**ratio, 'numerator': 3.}
    elif mode == 'undated':
        del ratio['date']
    elif mode.endswith('_container'):
        events['splits'] = {'bad_container': 'broken', 'false_container': False, 'zero_container': 0,
                            'empty_container': '', 'list_container': [], 'null_container': None}[mode]
    quotes = {field: values.copy() for field, values in original.items()}
    if corrupt_prefix:
        quotes['open'][0] /= 2
        quotes['close'][0] /= 2
        corrected[0] /= 2
    stamped = dates
    if not (mode.startswith('missing_bar') or announced):
        stamped = dates.append(pd.DatetimeIndex([split]))
        quotes = {field: [*values, values[-1]] for field, values in quotes.items()}
        corrected = [*corrected, corrected[-1]]
    raw = _parse_yahoo(bot, monkeypatch, _yahoo_payload(stamped, quotes, corrected, events))
    required_close = bot._latest_us_required_close_date()
    assert required_close == (NEXT if before_open or announced else split)
    confirmed, status = _common_close(bot, raw, required_close)
    assert calls == [NEXT]
    issue = raw.attrs['us_cash_audit'].get('issue')
    if corrupt_prefix:
        assert issue[0] == dates[0]
        assert raw.empty and status['status'] == 'unavailable' and not confirmed
    else:
        assert (issue[0] if issue else None) == (None if announced else split)
        assert status['status'] == ('current' if before_open or announced else 'historical') and status['asof'] == NEXT
        assert confirmed['PDBC'].at[EX, 'close'] / confirmed['PDBC'].at[PRIOR, 'close'] - 1 == pytest.approx(-0.006159187145095557)


@pytest.mark.parametrize('partial', [False, True])
@pytest.mark.parametrize('ambiguous', [False, True])
@pytest.mark.parametrize('when', ['after_close', 'before_open', 'weekend'])
def test_due_cash_without_a_bar_still_validates_prior_factor_series(case, monkeypatch, partial, ambiguous, when):
    bot, _, dates, _ = case
    ticker = 'DBMF'
    day = pd.Timestamp('2026-12-07')
    clock = pd.Timestamp({'after_close': '2026-12-08 08:00', 'before_open': '2026-12-07 21:59',
                          'weekend': '2026-12-06 08:00'}[when])
    monkeypatch.setattr(bot, 'beijing_now', lambda: clock.to_pydatetime())
    monkeypatch.setattr(bot, '_nasdaq_etf_cash_history', lambda ticker: {day: None if ambiguous else 1.})
    monkeypatch.setattr(bot, '_US_VERIFIED_HISTORY_STARTS', {ticker: str(dates[0].date())})
    quotes = {'open': [18.] * len(dates), 'close': [18.] * len(dates)}
    adjusted = [9. if partial else 18.] + [18.] * (len(dates)-1)
    events = {} if ambiguous or when == 'weekend' else {'dividends': {'cash': _cash_event(day, 1.)}}
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, adjusted, events, ticker), ticker)
    accepted, status = _common_close(bot, frame, bot._latest_us_required_close_date(), ticker)
    assert status['status'] == ('current' if when != 'after_close' and not partial else 'historical')
    if partial:
        assert frame.attrs['us_cash_audit']['issue'][0] == PRIOR
        assert status['asof'] == dates[0]
    else:
        issue = frame.attrs['us_cash_audit'].get('issue')
        assert (issue[0] if issue else None) == (None if when == 'weekend' else day)
        assert status['asof'] == NEXT
    assert (accepted[ticker]['close'].pct_change().dropna() == 0).all()


@pytest.mark.parametrize('events', [False, 0, '', [], None])
def test_falsey_top_level_yahoo_action_payload_is_not_valid_empty_history(case, monkeypatch, events):
    bot, _, dates, original = case
    corrected, _ = drive(case)
    quotes = {field: values.copy() for field, values in original.items()}
    quotes['open'][0] /= 2
    quotes['close'][0] /= 2
    corrected[0] /= 2
    frame = _parse_yahoo(bot, monkeypatch, _yahoo_payload(dates, quotes, corrected, events))
    accepted, status = _common_close(bot, frame, NEXT)
    assert frame.attrs['us_cash_audit']['issue'][0] == dates[0]
    assert status['status'] == 'unavailable' and not accepted


@pytest.mark.parametrize('extra_record', ['absent', 'dated_bad_amount', 'undated'])
def test_malformed_nasdaq_row_cannot_erase_a_valid_small_cash_event(v80, monkeypatch, extra_record):
    ticker = 'DBMF'
    before, ex_day, later = dates = pd.to_datetime(['2026-12-04', '2026-12-07', '2026-12-08'])
    raw = [18., 17., 17.]
    quote = {'open': raw, 'close': raw}
    rows = [{'exOrEffDate': '12/07/2026', 'type': 'Cash', 'currency': 'USD', 'amount': '$1.00'}]
    if extra_record == 'dated_bad_amount':
        rows.append({**rows[0], 'exOrEffDate': '12/08/2026', 'amount': 'bad'})
    elif extra_record == 'undated':
        rows.append({**rows[0], 'exOrEffDate': 'N/A'})
    body = {'status': {'rCode': 200}, 'data': {'symbol': ticker, 'dividends': {'rows': rows}}}
    monkeypatch.setattr(v80, 'beijing_now', lambda: pd.Timestamp('2026-12-09 08:00').to_pydatetime())
    monkeypatch.setattr(v80, '_US_CASH_ACTION_CACHE', {})
    monkeypatch.setattr(v80, '_US_VERIFIED_HISTORY_STARTS', {ticker: str(before.date())})
    monkeypatch.setattr(v80.requests, 'get', lambda *a, **kw: SimpleNamespace(status_code=200, json=lambda: body))
    monkeypatch.setattr(v80, '_fetch_us_nasdaq_history',
                        lambda *a, **kw: pd.DataFrame(quote, index=dates))
    assert v80._nasdaq_etf_cash_history(ticker)[ex_day] == 1.
    frame = _parse_yahoo(v80, monkeypatch, _yahoo_payload(dates, quote, raw, {}, ticker), ticker)
    accepted, status = _common_close(v80, frame, later, ticker)
    if extra_record == 'undated':
        assert frame.attrs['us_cash_audit']['issue'][0] == before
        assert status['status'] == 'unavailable' and not accepted
    else:
        assert status['asof'] == (later if extra_record == 'absent' else ex_day)
        assert accepted[ticker]['close'].pct_change().at[ex_day] == 0.
