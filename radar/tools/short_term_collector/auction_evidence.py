"""Verify locally observed Tencent index auctions and their independent previous closes."""

from datetime import datetime, time, timedelta
from decimal import Decimal, DecimalException
from hashlib import sha256
import json
import math
import re
import sys

from market_calendar import calendar_data, is_session
from .market import BJ, prior_session, tencent_id


INDICES = {tencent_id('000001.SH'): '上证指数', tencent_id('399006.SZ'): '创业板指'}
CLOSE_SYMBOLS = {'000001.SH': 'sh000001', '399006.SZ': 'sz399006'}
SLOTS = ((25, 42), (50, 51))
NO_TIMESTAMP_STATUSES = {'missing', 'duplicate', 'identity_or_shape_mismatch', 'invalid_security_timestamp'}
TIMED_RECORD_KEYS = {'status', 'securityTime', 'securityCode', 'indexName',
                     'previousClose', 'open', 'current', 'volume6', 'volume36', 'amountWanCny'}


def beijing_timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed.astimezone(BJ) if parsed.utcoffset() is not None else None


def receipt_timestamp(value, milliseconds=False):
    fractional = r'\.\d{3}' if milliseconds else ''
    if not isinstance(value, str) or not re.fullmatch(
            rf'\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}:\d{{2}}:\d{{2}}{fractional}\+08:00',value):
        return None
    return beijing_timestamp(value)


def inspect_json(raw):
    def unique_fields(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError('duplicate_json_key')
        return fields

    def invalid_constant(_):
        raise ValueError('nonfinite_json_value')

    return json.loads(raw,object_pairs_hook=unique_fields,parse_constant=invalid_constant)


def observation_status(record, day, received):
    stamp = beijing_timestamp(record.get('securityTime'))
    if not stamp or stamp.date() != day or stamp.strftime('%H:%M') != '09:25':
        return 'wrong_security_date_or_minute'
    if received.date() != day or received.strftime('%H:%M') != '09:25' or stamp > received:
        return 'not_observed_live'
    current, previous, opening, volume6, volume36, amount = (record.get(key) for key in (
        'current', 'previousClose', 'open', 'volume6', 'volume36', 'amountWanCny'))
    if not all(type(v) in (int, float) and 0 < v <= sys.float_info.max
               for v in (current, previous, opening, volume36, amount)):
        return 'no_positive_price_volume_or_amount'
    if current != opening or (volume6 is not None and (type(volume6) not in (int, float) or volume6 != volume36)):
        return 'inconsistent_open_or_volume'
    return 'exact_minute_observed'


def summarize(samples, reads):
    observed = [symbol for symbol,values in samples.items() if len(values)==1]
    unresolved = [symbol for symbol in INDICES if symbol not in observed]
    return dict(observedSymbols=observed,unresolvedSymbols=unresolved,
                conflictingSymbols=[symbol for symbol,values in samples.items() if len(values)>1],
                outcome=('window_missed' if not reads else 'both_observed' if not unresolved else
                         'partially_observed' if observed else 'unverified'))


def verify_receipt(raw, day):
    """Independently verify the timed observation and return research candidates only."""
    obj = inspect_json(raw)
    if (not isinstance(obj, dict) or obj.get('date') != day.isoformat()
            or obj.get('zone') != 'Asia/Shanghai' or obj.get('source') != 'Tencent index quote'
            or obj.get('researchOnly') is not True or obj.get('productionEligible') is not False):
        raise ValueError('receipt_identity_mismatch')
    reads = obj.get('reads')
    if not isinstance(reads, list) or len(reads) > len(SLOTS):
        raise ValueError('unexpected_request_count')
    trading = all(is_session(calendar_data()['exchanges'][ex],day) for ex in ('XSHG','XSHE'))
    if not trading and reads:
        raise ValueError('reads_on_closed_session')
    candidates = {symbol: set() for symbol in INDICES}
    start = datetime.combine(day, time(9, 25), BJ)
    last = None
    last_slot = -1
    for read in reads:
        if not isinstance(read, dict) or all(len(values)==1 for values in candidates.values()):
            raise ValueError('invalid_request')
        sent = receipt_timestamp(read.get('requestedAt'),milliseconds=True)
        received = receipt_timestamp(read.get('receivedAt'),milliseconds=True)
        if sent is None or received is None or received < sent or (last is not None and last > sent):
            raise ValueError('invalid_request_window')
        slot = next((i for i, (due, latest) in enumerate(SLOTS)
                     if start + timedelta(seconds=due) <= sent < start + timedelta(seconds=latest+1)), None)
        if slot is None or slot <= last_slot:
            raise ValueError('invalid_request_window')
        last, last_slot = received, slot
        read_status = read.get('status')
        read_keys = {'requestedAt','receivedAt','status'}
        if read_status != 'response':
            if (read.keys() != read_keys or not isinstance(read_status,str)
                    or (read_status != 'transport_or_encoding_error' and not re.fullmatch(r'http_\d{3}',read_status))):
                raise ValueError('invalid_nonresponse_verdict')
            continue
        if read.keys() != read_keys | {'indices'}:
            raise ValueError('unexpected_response_fields')
        records = read.get('indices')
        if not isinstance(records, dict) or records.keys() != INDICES.keys():
            raise ValueError('missing_index_verdicts')
        for symbol, record in records.items():
            if not isinstance(record, dict):
                raise ValueError('invalid_index_verdict')
            status = record.get('status')
            if isinstance(status,str) and status in NO_TIMESTAMP_STATUSES and record.keys() == {'status'}:
                continue
            if (record.keys() != TIMED_RECORD_KEYS or receipt_timestamp(record.get('securityTime')) is None
                    or record.get('securityCode') != symbol[2:] or record.get('indexName') != INDICES[symbol]
                    or observation_status(record, day, received) != status):
                raise ValueError('index_observation_mismatch')
            if status == 'exact_minute_observed':
                candidates[symbol].add((record['previousClose'], record['open']))
    expected = summarize(candidates, reads)
    if not trading:
        expected['outcome'] = 'non_trading_day'
        expected.pop('conflictingSymbols')  # capture returns before trying either slot.
    if any(obj.get(key) != value for key,value in expected.items()):
        raise ValueError('declared_observations_mismatch')
    verified = expected['observedSymbols']
    quotes = {}
    for symbol in verified:
        previous, opening = next(iter(candidates[symbol]))
        pct = opening / previous - 1
        if not -1 <= pct <= sys.float_info.max:
            raise ValueError('nonfinite_observation_ratio')
        quotes[symbol] = {'name': INDICES[symbol], 'previousClose': previous,
                          'open': opening, 'pct': pct}
    return {'date': day.isoformat(), 'receiptSHA256': sha256(raw).hexdigest(), 'researchOnly': True,
            'productionEligible': False, 'verifiedSymbols': verified, 'candidateQuotes': quotes}


def compare_previous_close(checked, raw, day):
    """Bind morning reference prices to yesterday's independently checked close."""
    reference = inspect_json(raw)
    previous_day = prior_session(day)
    if (not isinstance(reference, dict) or reference.get('researchOnly') is not True
            or reference.get('closingDay') != previous_day.isoformat()
            or reference.get('source') != 'Tencent full quotes after close versus dated Sina quotes'):
        raise ValueError('close_reference_identity_mismatch')
    started = beijing_timestamp(reference.get('requestedAt'))
    finished = beijing_timestamp(reference.get('finishedAt'))
    if (started is None or finished is None or started > finished or started.date() != previous_day
            or finished.date() != previous_day or started.hour < 15):
        raise ValueError('close_reference_time_mismatch')
    rows = reference.get('indices')
    if not isinstance(rows, list):
        raise ValueError('invalid_close_reference')
    closes, seen = {}, set()
    for row in rows:
        symbol = CLOSE_SYMBOLS.get(row.get('symbol')) if isinstance(row, dict) else None
        if not symbol or symbol in seen:
            raise ValueError('invalid_close_reference_index')
        seen.add(symbol)
        if row.get('status') != 'match':
            continue
        ticker_close, independent_close = row.get('close'), row.get('sinaUnrounded')
        stamp = beijing_timestamp(row.get('securityTime'))
        if (not isinstance(ticker_close, str) or not re.fullmatch(r'\d+(?:\.\d+)?',ticker_close)
                or not isinstance(independent_close, str) or not re.fullmatch(r'\d+(?:\.\d+)?',independent_close)
                or stamp is None or stamp.date() != previous_day or stamp.hour < 15 or stamp > finished):
            raise ValueError('invalid_reference_close_value')
        precision = len(ticker_close.partition('.')[2])
        price, independent = Decimal(ticker_close), Decimal(independent_close)
        if (row.get('decimalPlaces') != precision or price <= 0 or independent <= 0
                or abs(price - independent) > Decimal('0.5').scaleb(-precision)):
            raise ValueError('reference_sources_disagree')
        closes[symbol] = price
    return {'closingDay': previous_day.isoformat(), 'referenceSHA256': sha256(raw).hexdigest(),
            'indices': {symbol: 'no_reference' if symbol not in closes else
                        'no_morning_quote' if symbol not in checked['candidateQuotes'] else
                        'match' if Decimal(str(checked['candidateQuotes'][symbol]['previousClose'])) == closes[symbol]
                        else 'mismatch' for symbol in INDICES}}


def read_evidence(path):
    with path.open('rb') as evidence_file:
        payload = evidence_file.read(32769)
    if len(payload) > 32768:
        raise ValueError('receipt_too_large')
    return payload


def supplement_index_auction(day, raw, directory):
    """Fill missing index points with same-session, independently matched quotes."""
    result = {'status': 'missing', 'added': [], 'conflicts': []}
    try:
        morning = read_evidence(directory / f'auction-tencent-0925-{day}.json')
        previous = read_evidence(directory / f'index-prev-close-precision-{prior_session(day)}.json')
        checked = verify_receipt(morning, day)
        matched = compare_previous_close(checked, previous, day)
    except FileNotFoundError:
        return result
    except (OSError, TypeError, ValueError, DecimalException):
        return {**result, 'status': 'invalid'}

    result.update(receiptSHA256=checked['receiptSHA256'], referenceSHA256=matched['referenceSHA256'])
    percentages = result['percentages'] = {
        symbol: checked['candidateQuotes'][symbol]['pct']
        for symbol, status in matched['indices'].items() if status == 'match'
    }
    if not percentages:
        return {**result, 'status': 'unverified'}
    points = list(raw.get('intraday') or [])
    additions = []
    confirmed = set()
    for symbol, name in INDICES.items():
        ext, code = symbol[:2].upper(), symbol[2:]
        existing = [point for point in points
                    if point.get('date') == day.isoformat() and point.get('time') == '09:25'
                    and point.get('auctionConfirmed') is True and point.get('name') == name
                    and point.get('code') in (None, code, symbol, f'{code}.{ext}')
                    and type(point.get('pct')) in (int, float) and math.isfinite(point['pct'])]
        pct = percentages.get(symbol)
        if existing:
            confirmed.add(symbol)
            if pct is not None and (len(existing) != 1 or f"{existing[0]['pct'] * 100:+.2f}" != f'{pct * 100:+.2f}'):
                result['conflicts'].append(symbol)
            continue
        if pct is not None:
            additions.append(dict(date=day.isoformat(), time='09:25', name=name, code=f'{code}.{ext}', pct=pct,
                                  auctionConfirmed=True, source='腾讯指数实时快照', basis='经核对的上一交易日收盘',
                                  interval='opening_auction'))
            result['added'].append(symbol)
            confirmed.add(symbol)
    if additions:
        raw['intraday'] = [*additions, *points]
    warnings = set(raw.get('warnings') or [])
    if confirmed == INDICES.keys():
        warnings.discard('auction_0925_missing')
    if result['conflicts']:
        warnings.add('auction_0925_evidence_conflict')
    if warnings or 'warnings' in raw:
        raw['warnings'] = sorted(warnings)
    result['status'] = 'matched' if percentages.keys() == INDICES.keys() and not result['conflicts'] else 'partial'
    return result
