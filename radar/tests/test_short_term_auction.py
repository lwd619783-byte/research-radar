"""Bind synthetic 09:25 observations to the previous trading session, entirely offline."""
from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

RADAR = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RADAR / 'scripts'), str(RADAR / 'tools')]
from short_term_collector.auction_evidence import supplement_index_auction


DAY = date(2026, 11, 30)  # Monday; previous close is Friday, not Sunday.
PRIOR = date(2026, 11, 27)
SH, SZ = 'sh000001', 'sz399006'
NAMES = {SH: '上证指数', SZ: '创业板指'}


def quote(symbol, previous, opening):
    return dict(status='exact_minute_observed', securityTime=f'{DAY}T09:25:18+08:00',
                securityCode=symbol[2:], indexName=NAMES[symbol], previousClose=previous,
                open=opening, current=opening, volume6=25, volume36=25, amountWanCny=12.5)


def receipt():
    read = dict(requestedAt=f'{DAY}T09:25:25.100+08:00', receivedAt=f'{DAY}T09:25:26.300+08:00',
                status='response', indices={SH: quote(SH, 100, 101), SZ: quote(SZ, 200, 196)})
    return dict(date=str(DAY), zone='Asia/Shanghai', source='Tencent index quote', researchOnly=True,
                productionEligible=False, reads=[read], observedSymbols=[SH, SZ],
                unresolvedSymbols=[], conflictingSymbols=[], outcome='both_observed')


def reference():
    rows = [dict(symbol=ticker, status='match', securityTime=f'{PRIOR}T15:56:03+08:00',
                 decimalPlaces=2, close=close, sinaUnrounded=sina)
            for ticker, close, sina in [('000001.SH', '100.00', '100.0034'),
                                        ('399006.SZ', '200.00', '199.9962')]]
    return dict(closingDay=str(PRIOR), source='Tencent full quotes after close versus dated Sina quotes',
                researchOnly=True, requestedAt=f'{PRIOR}T15:57:01.124000+08:00',
                finishedAt=f'{PRIOR}T15:57:02.641000+08:00', indices=rows)


def point(symbol, pct, **changes):
    return {**dict(name=NAMES[symbol], date=str(DAY), time='09:25', pct=pct, auctionConfirmed=True),
            **changes}


def save(path, payload):
    content = json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8')
    path.write_bytes(content)
    return sha256(content).hexdigest()


class IndexAuctionEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.morning = self.directory / f'auction-tencent-0925-{DAY}.json'
        self.close = self.directory / f'index-prev-close-precision-{PRIOR}.json'
        self.board = dict(date=str(DAY), name='电网设备', code='BK0428', time='09:25',
                          pct=.031, auctionConfirmed=True)
        self.later = dict(date=str(DAY), name=NAMES[SH], time='10:30', pct=-.003)
        self.raw = dict(date=str(DAY), intraday=[self.board, self.later])
        for target in ('socket.getaddrinfo', 'socket.socket.connect'):
            block = patch(target, side_effect=AssertionError('unexpected network access'))
            mock = block.start()
            self.addCleanup(block.stop)
            self.addCleanup(mock.assert_not_called)

    def supplement(self):
        return supplement_index_auction(DAY, self.raw, self.directory)

    def assert_unmodified(self, status):
        before = deepcopy(self.raw)
        result = self.supplement()
        self.assertEqual(result['status'], status)
        self.assertEqual((result['added'], result['conflicts']), ([], []))
        self.assertEqual(self.raw, before)
        return result

    def test_both_hashes_prices_prior_session_and_repeat_import(self):
        morning_hash = save(self.morning, receipt())
        close_hash = save(self.close, reference())
        result = self.supplement()
        self.assertEqual((result['status'], result['added'], result['conflicts']), ('matched', [SH, SZ], []))
        self.assertEqual((result['receiptSHA256'], result['referenceSHA256']), (morning_hash, close_hash))
        self.assertIn(self.board, self.raw['intraday'])
        self.assertIn(self.later, self.raw['intraday'])
        self.assertEqual(len(self.raw['intraday']), 4)
        for symbol, expected in [(SH, .01), (SZ, -.02)]:
            points = [p for p in self.raw['intraday'] if p['name'] == NAMES[symbol] and p['time'] == '09:25']
            self.assertEqual(len(points), 1)
            self.assertEqual((points[0]['date'], points[0]['auctionConfirmed']), (str(DAY), True))
            self.assertAlmostEqual(points[0]['pct'], expected)
            self.assertAlmostEqual(result['percentages'][symbol], expected)
        self.assert_unmodified('matched')

    def test_missing_or_wrongly_named_reference_never_supplies_an_auction(self):
        for missing in ('both', 'morning', 'close'):
            with self.subTest(missing=missing):
                self.morning.unlink(missing_ok=True)
                self.close.unlink(missing_ok=True)
                if missing == 'morning':
                    save(self.close, reference())
                if missing == 'close':
                    save(self.morning, receipt())
                    save(self.directory / 'index-prev-close-precision-2026-11-29.json', reference())
                result = self.assert_unmodified('missing')
                self.assertFalse(result.get('receiptSHA256'))
                self.assertFalse(result.get('referenceSHA256'))

    def test_invalid_files_or_tampered_observations_do_not_displace_any_point(self):
        for defect in ('broken_json', 'duplicate_field', 'receipt_date', 'security_date',
                       'late_request', 'no_executed_volume', 'wrong_code', 'reference_date',
                       'unrounded_disagreement'):
            with self.subTest(defect=defect):
                morning, close = receipt(), reference()
                read = morning['reads'][0]
                record = read['indices'][SH]
                if defect == 'receipt_date':
                    morning['date'] = str(PRIOR)
                elif defect == 'security_date':
                    record['securityTime'] = f'{PRIOR}T09:25:18+08:00'
                elif defect == 'late_request':
                    read.update(requestedAt=f'{DAY}T09:26:00.000+08:00', receivedAt=f'{DAY}T09:26:01.000+08:00')
                elif defect == 'no_executed_volume':
                    record['volume6'] = record['volume36'] = 0
                elif defect == 'wrong_code':
                    record['securityCode'] = SZ[2:]
                elif defect == 'reference_date':
                    close['closingDay'] = str(DAY)
                elif defect == 'unrounded_disagreement':
                    close['indices'][0]['sinaUnrounded'] = '100.09'
                save(self.morning, morning)
                save(self.close, close)
                if defect == 'broken_json':
                    self.close.write_bytes(b'{')
                elif defect == 'duplicate_field':
                    duplicate = self.morning.read_bytes().replace(b'"open": 101,', b'"open": 101, "open": 101,', 1)
                    self.morning.write_bytes(duplicate)
                result = self.assert_unmodified('invalid')
                self.assertFalse(result.get('receiptSHA256'))
                self.assertFalse(result.get('referenceSHA256'))

    def test_one_index_can_qualify_without_admitting_another(self):
        for reason in ('zero_amount', 'different_prior_close', 'unavailable_reference'):
            with self.subTest(reason=reason):
                morning, close = receipt(), reference()
                record = morning['reads'][0]['indices'][SZ]
                if reason == 'zero_amount':
                    record.update(amountWanCny=0, status='no_positive_price_volume_or_amount')
                    morning.update(observedSymbols=[SH], unresolvedSymbols=[SZ], outcome='partially_observed')
                elif reason == 'different_prior_close':
                    record['previousClose'] = 199
                else:
                    close['indices'][1]['status'] = 'missing'
                save(self.morning, morning)
                save(self.close, close)
                self.raw['intraday'] = [self.board, self.later]
                result = self.supplement()
                self.assertEqual((result['status'], result['added'], result['conflicts']), ('partial', [SH], []))
                self.assertEqual(set(result['percentages']), {SH})
                self.assertFalse(any(p['name'] == NAMES[SZ] for p in self.raw['intraday']))

    def test_no_independently_matching_previous_close_returns_unverified(self):
        morning = receipt()
        for record in morning['reads'][0]['indices'].values():
            record['previousClose'] += 1
        save(self.morning, morning)
        save(self.close, reference())
        result = self.assert_unmodified('unverified')
        self.assertEqual(result['percentages'], {})

    def test_missed_window_is_a_valid_receipt_without_a_quote(self):
        missed = receipt()
        missed.update(reads=[], observedSymbols=[], unresolvedSymbols=[SH, SZ], outcome='window_missed')
        morning_hash = save(self.morning, missed)
        reference_hash = save(self.close, reference())
        result = self.assert_unmodified('unverified')
        self.assertEqual((result['receiptSHA256'], result['referenceSHA256']), (morning_hash, reference_hash))
        self.assertEqual(result['percentages'], {})

    def test_existing_point_compares_at_display_precision_and_is_never_overwritten(self):
        save(self.morning, receipt())
        save(self.close, reference())
        # +1.00002% and +1.00% have the same two-decimal page value.
        self.raw['intraday'].extend([point(SH, .0100002, code=SH), point(SZ, -.0202, code='399006.SZ')])
        before = deepcopy(self.raw['intraday'])
        result = self.supplement()
        self.assertEqual((result['status'], result['added'], result['conflicts']), ('partial', [], [SZ]))
        self.assertAlmostEqual(result['percentages'][SZ], -.02)
        self.assertEqual(self.raw['intraday'], before)

    def test_existing_conflict_does_not_block_supplementing_other_index(self):
        save(self.morning, receipt())
        save(self.close, reference())
        existing = point(SH, .08, code='000001')
        self.raw['intraday'].append(existing)
        result = self.supplement()
        self.assertEqual((result['status'], result['added'], result['conflicts']), ('partial', [SZ], [SH]))
        self.assertIn(existing, self.raw['intraday'])
        self.assertAlmostEqual(result['percentages'][SH], .01)
        self.assertEqual(len(self.raw['intraday']), 4)

    def test_stale_unconfirmed_and_similarly_named_board_do_not_mask_an_index(self):
        save(self.morning, receipt())
        save(self.close, reference())
        board = point(SH, .08, code='BK1234')
        self.raw['intraday'].extend([point(SH, .08, date=str(PRIOR)),
                                    point(SZ, .08, auctionConfirmed=False), board])
        result = self.supplement()
        self.assertEqual((result['status'], result['added'], result['conflicts']), ('matched', [SH, SZ], []))
        self.assertIn(board, self.raw['intraday'])
        self.assertIn(self.board, self.raw['intraday'])
        self.assertIn(self.later, self.raw['intraday'])
        for symbol, expected in [(SH, .01), (SZ, -.02)]:
            accepted = [p for p in self.raw['intraday'] if p['name'] == NAMES[symbol] and p != board
                        and p['time'] == '09:25' and p['date'] == str(DAY) and p.get('auctionConfirmed') is True]
            self.assertEqual(len(accepted), 1)
            self.assertAlmostEqual(accepted[0]['pct'], expected)
