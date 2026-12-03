import copy
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, time, timedelta
import io
import json
from pathlib import Path
import ssl
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

RADAR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADAR / 'tools'))
import collect_short_term as collector
from short_term_collector.http_client import PublicHttp, RequestWindowClosed


class ShortTermCollectorTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(collector.RAW_FIXTURE.read_bytes())
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'review.json'
        self.day = date.fromisoformat(self.fixture['date'])
        self.clock = datetime.combine(self.day, time(20, 30), collector.BJ)

    def snapshot(self, raw=None, previous=None):
        return collector.assemble(raw or self.fixture['market'], self.fixture['radar'], previous,
                                  self.day, self.clock, offline=True)

    def test_observe_keeps_industry_calendar_horizon_and_counts_displayed_sources(self):
        eastmoney = '东方财富会议日历'
        ths = '同花顺投资日历'
        notion = 'Notion 催化事件日历'
        calendar = {
            eastmoney: dict(status='forward_events', inputRows=3, datedRows=3, firstObservedDate='2026-11-24',
                            lastObservedDate='2027-01-08', forwardDatedRows=3, eligibleForwardRows=1,
                            queryStart='2026-11-24', queryEnd='2027-01-08', pagesRead=1, reportedPages=1,
                            paginationComplete=True),
            ths: dict(status='forward_events', inputRows=4, datedRows=4, firstObservedDate='2026-11-23',
                      lastObservedDate='2026-11-27', forwardDatedRows=3, eligibleForwardRows=2),
        }
        raw = {'date': str(self.day), 'industryCalendarCoverage': copy.deepcopy(calendar), 'events': [
            {'id': 'shared', 'source': eastmoney}, {'id': 'shared', 'source': ths},
            {'id': 'ths-event', 'source': ths},
        ]}
        day = {'date': str(self.day), 'industries': {'up': []}, 'concepts': {'up': []}}
        result = {'days': [day], 'meta': {'isStale': False}, 'catalysts': [
            {'id': 'shared', 'source': notion}, {'id': 'ths-event', 'source': ths},
        ]}

        observed = collector.observe(raw, result)

        self.assertEqual(observed['industryCalendarCoverage'], calendar)
        self.assertEqual(observed['catalystSourceRows'], {notion: 1, ths: 1})
        self.assertEqual(observed['catalystRows'], 2)

    def test_receipt_reads_pinned_linked_worktree_when_git_declines(self):
        root = Path(self.tmp.name)
        checkout = root / 'shadow checkout'
        (checkout / 'radar').mkdir(parents=True)
        admin = root / 'main/.git/worktrees/shadow'
        admin.mkdir(parents=True)
        pointer = checkout / '.git'
        (admin / 'gitdir').write_text(str(pointer) + '\n', encoding='utf-8')
        (admin / 'commondir').write_text('../..\n', encoding='ascii')
        commit = '1234567890abcdef' * 2 + '12345678'
        (admin / 'HEAD').write_text(commit + '\n', encoding='ascii')
        denied = collector.subprocess.CalledProcessError(128, ['git', 'rev-parse', 'HEAD'])
        with (patch.object(collector, 'RADAR', checkout / 'radar'),
              patch.object(collector.subprocess, 'check_output', side_effect=denied)):
            for target in (str(admin), '../main/.git/worktrees/shadow'):
                with self.subTest(target=target):
                    pointer.write_text(f'gitdir: {target}\n', encoding='utf-8')
                    self.assertEqual(collector.source_commit(), commit)
            for content in (f'gitdir {admin}\n', f'gitdir: {admin}\nextra\n', 'gitdir: ../absent\n'):
                with self.subTest(pointer=content):
                    pointer.write_text(content, encoding='utf-8')
                    self.assertIsNone(collector.source_commit())
            pointer.write_text(f'gitdir: {admin}\n', encoding='utf-8')
            for head in ('ref: refs/heads/main\n', 'f' * 39 + '\n'):
                with self.subTest(head=head):
                    (admin / 'HEAD').write_text(head, encoding='ascii')
                    self.assertIsNone(collector.source_commit())

    def test_serial_limiter_applies_after_failures_across_all_eastmoney_hosts(self):
        elapsed, calls = [0.0], []
        def nap(delay):
            elapsed[0] += delay
        def request(req, timeout):
            calls.append((req.host, elapsed[0]))
            if len(calls) <= 2:
                raise TimeoutError()
            body = io.BytesIO(b'{}')
            body.headers = {}
            return body
        http = PublicHttp(clock=lambda: elapsed[0], sleep=nap, open_request=request)
        with self.assertRaises(TimeoutError):
            http.get_json('https://push2.eastmoney.com/test')
        http.get_json('https://qt.gtimg.cn/test')
        http.get_json('https://datacenter-web.eastmoney.com/test')
        http.get_json('https://push2his.eastmoney.com/test')
        self.assertEqual([stamp for _, stamp in calls], [0, 1.5, 1.5, 3, 4.5])

    def test_eastmoney_window_is_checked_after_cross_host_throttle(self):
        now = 0.0
        starts = []

        def sleep(seconds):
            nonlocal now
            now += seconds

        def open_request(request, timeout):
            starts.append((request.host, now))
            response = io.BytesIO(b'{}')
            response.headers = {}
            return response

        http = PublicHttp(clock=lambda: now, sleep=sleep, open_request=open_request)
        http.get_json('https://push2.eastmoney.com/quotes')
        with self.assertRaises(RequestWindowClosed):
            http.get_text('https://push2his.eastmoney.com/series', can_start=lambda: now < 1.5)
        self.assertEqual(starts, [('push2.eastmoney.com', 0.0)])
        # The blocked read must not reserve an extra interval for an unrelated disclosure.
        self.assertEqual(http.get_json('https://datacenter-web.eastmoney.com/announcement'), {})
        self.assertEqual(starts[-1], ('datacenter-web.eastmoney.com', 1.5))

    def test_expired_retries_do_not_send_or_consume_the_next_retry(self):
        scenarios = [
            ('https://push2his.eastmoney.com/series',
             'https://datacenter-web.eastmoney.com/announcement', 20.1, 20.0, 1.5),
            ('https://qt.gtimg.cn/index', 'https://qt.gtimg.cn/close', 0.0, 0.5, 1.0),
        ]
        for bounded, unrestricted, first_duration, cutoff, interval in scenarios:
            with self.subTest(source=bounded):
                now = 0.0
                starts = []

                def sleep(seconds):
                    nonlocal now
                    now += seconds

                def open_request(request, timeout):
                    nonlocal now
                    starts.append((request.full_url, now))
                    if len(starts) == 1:
                        now += first_duration
                        raise TimeoutError('first request failed')
                    if len(starts) == 2:
                        raise TimeoutError('subsequent request needs its one retry')
                    response = io.BytesIO(b'{"ok":true}')
                    response.headers = {}
                    return response

                http = PublicHttp(clock=lambda: now, sleep=sleep, open_request=open_request)
                http.MAX_RETRIES_PER_ORIGIN = 1
                with self.assertRaises(RequestWindowClosed):
                    http.get_json(bounded, can_start=lambda: now < cutoff)
                self.assertEqual(starts, [(bounded, 0.0)])
                if not first_duration:
                    self.assertEqual(now, 1.0)  # The ordinary backoff crossed the cutoff.
                self.assertEqual(http.get_json(unrestricted), {'ok': True})
                self.assertEqual([url for url, _ in starts], [bounded, unrestricted, unrestricted])
                self.assertAlmostEqual(starts[2][1] - starts[1][1], interval)

    def test_cninfo_form_post_can_retry_while_eastmoney_lane_is_unavailable(self):
        from short_term_collector.events import CNINFO
        now = 0.0
        starts = []

        def sleep(seconds):
            nonlocal now
            now += seconds

        def open_request(request, timeout):
            starts.append((request.full_url, request.get_method(), now))
            if len(starts) == 1:
                raise TimeoutError('transient disclosure timeout')
            response = io.BytesIO(b'{"announcements":[]}')
            response.headers = {}
            return response

        http = PublicHttp(clock=lambda: now, sleep=sleep, open_request=open_request)
        with patch.object(http, 'lock') as eastmoney_lane:
            eastmoney_lane.__enter__.side_effect = AssertionError('CNInfo entered the Eastmoney lane')
            result = http.post_form_json(CNINFO, {'pageNum': 1}, can_start=lambda: now < 8)
        self.assertEqual(result, {'announcements': []})
        self.assertEqual(starts, [(CNINFO, 'POST', 0.0), (CNINFO, 'POST', 1.0)])

    def test_transient_read_retries_but_provider_limits_and_invalid_payloads_do_not(self):
        url = 'https://qt.gtimg.cn/test'
        sleep = []
        results = [URLError(ssl.SSLEOFError(8, 'EOF')), b'{"verified":true}']

        def request(req, timeout):
            response = results.pop(0)
            if isinstance(response, Exception):
                raise response
            body = io.BytesIO(response)
            body.headers = {}
            return body

        http = PublicHttp(sleep=sleep.append, open_request=request)
        self.assertEqual(http.get_json(url), {'verified': True})
        self.assertEqual(sleep, [1])
        for response in (HTTPError(url, 403, '', {}, None), HTTPError(url, 429, '', {}, None),
                         HTTPError(url, 503, '', {'Retry-After': '600'}, None),
                         URLError(ssl.SSLCertVerificationError()), b'not-json'):
            results[:] = [response, b'{}']
            with self.assertRaises((URLError, ValueError)):
                http.get_json(url)
            self.assertEqual(results, [b'{}'])

        http.MAX_RETRIES_PER_ORIGIN = 1
        results[:] = [TimeoutError(), b'{}']
        with self.assertRaises(TimeoutError):
            http.get_json(url)
        self.assertEqual(results, [b'{}'])

    def test_cli_dry_run_and_real_atomic_file_round_trip_are_identical(self):
        command = ['--offline-fixture', '--output', str(self.path), '--date', self.day.isoformat()]
        buffer = io.StringIO()
        with patch('socket.socket', side_effect=AssertionError('Network forbidden')), redirect_stdout(buffer):
            self.assertEqual(collector.main([*command, '--dry-run']), 0)
            self.assertFalse(self.path.exists())
            dry = json.loads(buffer.getvalue())
            self.assertEqual(collector.main(command), 0)
            self.assertEqual(collector.main(command), 0)
        self.assertTrue(dry['meta']['reviewOnly'])
        self.assertEqual(json.loads(self.path.read_bytes()), dry)
        self.assertEqual(dry['days'][0]['stocks']['market']['up'][0]['name'], '样本甲')

    def test_failed_replace_and_concurrent_writer_preserve_exact_last_good(self):
        snapshot = self.snapshot()
        self.path.write_bytes(b'original')
        with patch.object(collector.os, 'replace', side_effect=PermissionError), self.assertRaises(PermissionError):
            collector.atomic_write(self.path, snapshot)
        self.assertEqual(self.path.read_bytes(), b'original')
        self.assertFalse(list(self.path.parent.glob('*.tmp')))
        with collector.writer_lock(self.path), self.assertRaises(collector.CollectionError):
            with collector.writer_lock(self.path):
                self.fail('second writer acquired the same destination')

    def test_quiet_writer_preserves_receipt_snapshot_and_live_ci_guard(self):
        receipts = self.path.parent / 'receipts'
        command = ['--quiet', '--output', str(self.path), '--receipt-dir', str(receipts)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with (redirect_stdout(stdout), redirect_stderr(stderr),
              patch.dict(collector.os.environ, {'CI':'true', 'GITHUB_ACTIONS':'true'}),
              patch('socket.socket', side_effect=AssertionError('unexpected network'))):
            self.assertEqual(collector.main([*command, '--offline-fixture']), 0)
            original = self.path.read_bytes()
            live_path = self.path.with_name('live.json')
            with patch.object(collector, 'now_bj', return_value=self.clock), patch.object(collector, 'gather_local') as live:
                self.assertEqual(collector.main(['--quiet', '--output', str(live_path), '--receipt-dir', str(receipts)]), 1)
                live.assert_not_called()
            self.assertFalse(live_path.exists())
        self.assertEqual((stdout.getvalue(), stderr.getvalue()), ('', ''))
        self.assertEqual(self.path.read_bytes(), original)
        snapshot = json.loads(original)
        self.assertEqual(collector.normalize_history(snapshot), snapshot)
        (file,) = receipts.rglob('*.json')
        receipt = json.loads(file.read_bytes())
        self.assertEqual(receipt['outcome'], 'written')
        self.assertEqual(receipt['exitCode'], 0)
        self.assertEqual(receipt['dataSHA256'], collector.data_digest(snapshot))

    def test_quiet_rejects_explicit_and_implicit_dry_run(self):
        for switches in (['--dry-run'], ['--offline-fixture']):
            with self.subTest(switches=switches), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as rc:
                collector.main(['--quiet', *switches])
            self.assertEqual(rc.exception.code, 2)

    def test_offline_sentiment_and_skip_apply_to_the_same_hard_observations(self):
        command = ['--offline-fixture', '--dry-run']
        payloads = []
        with patch('socket.socket', side_effect=AssertionError('Network forbidden')):
            for switches in ([], ['--skip-ego']):
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(collector.main(command + switches), 0)
                snapshot = json.loads(output.getvalue())
                payloads.append(snapshot['days'][0])
                self.assertNotIn('@离线样本', output.getvalue())
        full, skipped = payloads
        self.assertEqual(len(full['ego']['platforms']), 5)
        self.assertTrue(0 <= full['sentimentScore'] <= 100)
        self.assertEqual(skipped['ego']['posts'], [])
        self.assertIsNone(skipped['sentimentScore'])
        for key in ('stocks', 'breadth', 'industries', 'concepts', 'anchors'):
            self.assertEqual(full[key], skipped[key])

    def test_cold_start_and_failed_run_preserve_observation_dates(self):
        with self.assertRaises(collector.CollectionError):
            self.snapshot({'date': self.day.isoformat(), 'stocks': []})
        previous = self.snapshot()
        stale = self.snapshot({'date': self.day.isoformat(), 'stocks': []}, previous)
        self.assertEqual(stale['generatedAt'], previous['generatedAt'])
        self.assertEqual(stale['days'], previous['days'])
        self.assertTrue(stale['meta']['isStale'])
        self.path.write_bytes(b'{corrupt')
        self.assertEqual(collector.main(['--offline-fixture', '--output', str(self.path)]), 1)
        self.assertEqual(self.path.read_bytes(), b'{corrupt')

    def test_same_day_partial_rerun_cannot_replace_existing_better_snapshot(self):
        command = ['--offline-fixture', '--output', str(self.path)]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(collector.main(command), 0)
        earlier_bytes = self.path.read_bytes()
        degraded = copy.deepcopy(self.fixture)
        degraded['market'].update(marketComplete=False, universeComplete=False, concepts=[])
        source = self.path.with_name('partial.json')
        source.write_text(json.dumps(degraded), 'utf-8')
        receipts = self.path.parent / 'receipts'
        self.assertEqual(collector.main(['--offline-fixture', str(source), '--output', str(self.path),
                                         '--receipt-dir', str(receipts)]), 3)
        self.assertEqual(self.path.read_bytes(), earlier_bytes)
        (receipt_file,) = receipts.rglob('*.json')
        receipt = json.loads(receipt_file.read_bytes())
        self.assertEqual(receipt['outcome'], 'kept_better_same_day')
        self.assertIn('breadth.turnover', receipt['keptEvidence'])

    def test_same_day_replacement_with_equal_counts_preserves_original_file(self):
        market = self.fixture['market']
        first = market['industries'][0]
        market['industries'].append({**first, 'code': 'B03', 'name': '样本行业丙',
                                    'pct': .02, 'amount': None})
        auction_index = len(market['intraday'])
        market['intraday'].append(dict(date=self.day.isoformat(), time='09:25', name='上证指数',
                                       pct=.002, auctionConfirmed=True))
        source = Path(self.tmp.name) / 'equal-count-fixture.json'
        source.write_text(json.dumps(self.fixture), encoding='utf-8')
        command = ['--offline-fixture', str(source), '--output']
        with (patch('socket.socket', side_effect=AssertionError('network in offline fixture')),
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
            self.assertEqual(collector.main([*command, str(self.path)]), 0)
            previous = self.path.read_bytes()
            cases = {
                'index-value': [('intraday', 0, {'pct': .010})],
                'index-name': [('intraday', 0, {'name': '创业板指'})],
                'auction-index': [('intraday', auction_index, {'name': '创业板指'})],
                'industry-code': [('industries', 0, {'code': 'B04'})],
                'concept-code': [('concepts', 0, {'code': 'C02'})],
                'industry-turnover': [('industries', 0, {'amount': None}),
                                      ('industries', 2, {'amount': first['amount']})],
            }
            for case, edits in cases.items():
                with self.subTest(case=case):
                    changed = copy.deepcopy(self.fixture)
                    for table, index, fields in edits:
                        changed['market'][table][index].update(fields)
                    source.write_text(json.dumps(changed), encoding='utf-8')
                    target = Path(self.tmp.name) / (case + '.json')
                    target.write_bytes(previous)
                    receipts = Path(self.tmp.name) / (case + '-receipts')
                    self.assertEqual(collector.main([*command, str(target),
                                                     '--receipt-dir', str(receipts)]), 3)
                    self.assertEqual(target.read_bytes(), previous)
                    receipt, = receipts.rglob('*.json')
                    recorded = json.loads(receipt.read_bytes())
                    self.assertEqual(recorded['outcome'], 'kept_better_same_day')
                    panel = 'timeline' if edits[0][0] == 'intraday' else edits[0][0]
                    self.assertTrue(any(label.startswith(panel + '.') for label in recorded['keptEvidence']))

    def test_same_day_can_add_evidence_while_retaining_displayed_facts(self):
        market = self.fixture['market']
        market['industries'][1]['amount'] = None
        previous = self.snapshot(market)
        prior_board = previous['days'][0]['industries']['down'][0]
        prior_board['turnover'] = 'X'
        prior_board['spark'] = prior_board['spark'][-2:]
        richer = copy.deepcopy(market)
        # The original 10:30 value still displays as +0.90% after the extra index.
        richer['intraday'][0]['pct'] = .009001
        richer['intraday'].insert(0, {**richer['intraday'][0], 'name': '创业板指', 'pct': .012})
        richer['industries'][1]['amount'] = 2_000_000_000
        richer['concepts'].append({**richer['concepts'][0], 'code': 'C02',
                                   'name': '样本新题材', 'pct': .031})
        richer['events'].append({**richer['events'][0], 'id': 'new-source-event',
                                 'title': '新增会议', 'source': '同花顺投资日历'})
        candidate = self.snapshot(richer)
        day = candidate['days'][0]
        at_1030 = next(node for node in day['timeline'] if node['time'] == '10:30')
        self.assertEqual(at_1030['detail'], '创业板指 +1.20%；上证指数 +0.90%')
        self.assertEqual(day['industries']['down'][0]['turnover'], '20.00 亿')
        self.assertGreater(len(day['industries']['down'][0]['spark']), len(prior_board['spark']))
        self.assertCountEqual([row['code'] for row in day['concepts']['up']], ['C01', 'C02'])
        self.assertEqual(collector.weaker_same_day(candidate, previous), [])

    def test_staged_evening_waits_for_sentiment_refresh_and_final_time(self):
        from short_term_collector.ego_sentiment import collect_sentiment
        when = datetime.combine(self.day, time(18, 15), collector.BJ)
        stages = []
        raw = copy.deepcopy(self.fixture['market'])
        calendar = {'status': 'no_forward_evidence', 'lastObservedDate': str(self.day), 'eligibleForwardRows': 0}
        raw['jin10Coverage'] = calendar
        recovered = {**raw, 'warnings': []}
        raw.update(concepts=[], warnings=['concept_boards_missing'])
        captured = collect_sentiment(self.day, captures=self.fixture['egoCaptures'])
        diagnostics = {
            'em': {'community': {'status': 'ok', 'stage': 'comment_sample', 'links': 1,
                                 'missingTimestamp': 2, 'beforeSessionDate': 1}},
            'xhs': {'hot': {'status': 'timeout', 'stage': 'work_link', 'works': 1,
                            'workLinkTimeouts': 2, 'workLinkReplacements': 1, 'workDateRejected': 1}},
        }
        captured['platformDiagnostics'] = diagnostics

        def wait(day, target):
            nonlocal when
            self.assertEqual(day, self.day)
            stages.append(target)
            when = datetime.combine(day, target, collector.BJ)

        receipts = self.path.parent / 'receipts'
        with (patch.dict(collector.os.environ, {}, clear=True),
              patch.object(collector, 'now_bj', lambda: when),
              patch.object(collector, 'gather_local', return_value=(raw, self.fixture['radar'])),
              patch.object(collector, 'wait_until', side_effect=wait),
              patch('short_term_collector.market.retry_missing_boards', return_value=recovered) as recover,
              patch.object(collector, 'refresh_disclosures') as refresh,
              patch('short_term_collector.ego_sentiment.collect_sentiment', return_value=captured),
              redirect_stdout(io.StringIO())):
            self.assertEqual(collector.main(['--evening', '--output', str(self.path),
                                             '--receipt-dir', str(receipts)]), 0)
        self.assertEqual(stages, [time(19,25), time(20,15), time(20,28), time(20,30)])
        recover.assert_called_once()
        refresh.assert_called_once()
        snapshot = json.loads(self.path.read_bytes())
        self.assertEqual(snapshot['generatedAt'], self.clock.isoformat(timespec='seconds'))
        self.assertNotIn('platformDiagnostics', snapshot['days'][0]['ego'])
        self.assertNotIn('jin10Coverage', snapshot)
        (receipt_file,) = receipts.rglob('*.json')
        receipt = json.loads(receipt_file.read_bytes())
        self.assertTrue(receipt['onTime'])
        self.assertNotIn('lateBoardRetryStartedAt', receipt)
        self.assertEqual(receipt['boardRetryCoverage']['conceptRows'], len(recovered['concepts']))
        self.assertGreater(receipt['boardRetryCoverage']['conceptRows'], 0)
        self.assertEqual(receipt['coverage']['egoCoverage'], 'complete')
        self.assertEqual(receipt['coverage']['egoTrackDiagnostics'], diagnostics)
        self.assertEqual(receipt['coverage']['jin10Coverage'], calendar)
        self.assertEqual(sum(receipt['coverage']['catalystSourceRows'].values()), len(snapshot['catalysts']))
        self.assertEqual(receipt['dataSHA256'], collector.data_digest(snapshot))

    def test_staged_hard_retry_recovers_stocks_and_preserves_first_market_observations(self):
        from short_term_collector import market
        from test_short_term_market import MarketHTTP, Tdx

        when = datetime.combine(self.day, time(18, 15), collector.BJ)
        receipts = self.path.parent / 'receipts'
        quote_rows, index_points = market.quote_rows, market.index_points
        boards = {'industries': ('SW801080', '电子'), 'concepts': ('BK0011', '样本题材')}

        def wait(day, target):
            nonlocal when
            when = datetime.combine(day, target, collector.BJ)

        def quotes(text, codes, day):
            return {} if tdx.call_count == 1 else quote_rows(text, codes, day)

        def indices(client, day, name, code):
            return index_points(client, day, name, code) if tdx.call_count == 1 else []

        def board(day, panel, http, warnings):
            if tdx.call_count > 1:
                return [], []
            code, name = boards[panel]
            row = dict(date=str(day), code=code, name=name, pct=.026, amount=2e9, netFlow=1e7,
                       spark=[98, 99, 100, 101, 102.6], price=102.6)
            point = dict(date=str(day), time='10:30', code=code, name=name, pct=.012,
                         source='样本板块源', basis='前收盘', interval='1分钟')
            return [row], [point]

        with (patch.dict(collector.os.environ, {}, clear=True),
              patch('socket.socket', side_effect=AssertionError('offline hard retry opened a socket')),
              patch.object(collector, 'now_bj', lambda: when), patch.object(collector, 'wait_until', wait),
              patch.object(collector.sleeper, 'sleep') as pause,
              patch.object(collector, 'PublicHttp', return_value=MarketHTTP()),
              patch.object(collector, 'read_radar', return_value=self.fixture['radar']) as read_radar,
              patch.object(market, 'open_tdx', side_effect=[Tdx(), Tdx()]) as tdx,
              patch.object(market, 'quote_rows', side_effect=quotes),
              patch.object(market, 'index_points', side_effect=indices),
              patch.object(market, 'tencent_index_points', return_value=[]),
              patch.object(market, 'em_session_points', return_value=[]),
              patch.object(market, '_load_board', side_effect=board),
              patch.object(market, 'boards_recovery_needed', return_value=False),
              patch('short_term_collector.events.collect_events', return_value={'events': [], 'warnings': []}),
              patch.object(collector, 'refresh_before_final', return_value=True)):
            self.assertEqual(collector.main(['--evening', '--skip-ego', '--quiet', '--output', str(self.path),
                                             '--receipt-dir', str(receipts)]), 0)
        pause.assert_called_once_with(60)
        self.assertEqual(tdx.call_count, 2)
        read_radar.assert_called_once()
        (receipt_file,) = receipts.rglob('*.json')
        receipt = json.loads(receipt_file.read_bytes())
        self.assertEqual(receipt['hardInitialCoverage']['datedStocks'], 0)
        self.assertFalse(receipt['hardInitialCoverage']['marketComplete'])
        self.assertGreater(receipt['hardRetryCoverage']['datedStocks'], 0)
        self.assertTrue(receipt['hardRetryCoverage']['marketComplete'])
        self.assertEqual(receipt['outcome'], 'written')
        snapshot = json.loads(self.path.read_bytes())
        self.assertEqual(receipt['dataSHA256'], collector.data_digest(snapshot))
        day = snapshot['days'][0]
        self.assertEqual(day['date'], self.fixture['date'])
        self.assertTrue(day['stocks']['market']['up'])
        timeline = {node['time']: node['detail'].split('；') for node in day['timeline']}
        self.assertCountEqual(timeline['10:30'], ['上证指数 +1.00%', '创业板指 +1.00%',
                                                  '电子 +1.20%', '样本题材 +1.20%'])
        for panel, (code, name) in boards.items():
            row, = day[panel]['up']
            self.assertEqual((row['code'], row['name'], row['turnover']), (code, name, '20.00 亿'))

    def test_hard_retry_reads_missing_radar_context_and_forwards_prior_market(self):
        prior = dict(date=str(self.day), stocks=[], intraday=self.fixture['market']['intraday'])
        radar = self.fixture['radar']
        http = object()
        with (patch.object(collector, 'read_radar', return_value=radar) as read,
              patch('short_term_collector.market.collect_market', return_value={'warnings': []}) as collect,
              patch('short_term_collector.events.collect_events', return_value={'events': [], 'warnings': []})):
            _, recovered = collector.gather_local(self.day, None, http, prior_market=prior, prior_radar={})
        read.assert_called_once_with(None, self.day, http)
        collect.assert_called_once_with(self.day, radar, http, prior_market=prior)
        self.assertEqual(recovered, radar)

    def test_staged_hard_retry_does_not_start_after_1940(self):
        when = datetime.combine(self.day, time(19, 39, 30), collector.BJ)
        raw = {'date': str(self.day), 'closeConfirmed': False, 'stocks': []}
        receipts = self.path.parent / 'receipts'
        with (patch.dict(collector.os.environ, {'CI': 'false', 'GITHUB_ACTIONS': 'false'}),
              patch('socket.socket', side_effect=AssertionError('offline hard retry opened a socket')),
              patch.object(collector.sleeper, 'sleep') as pause,
              patch.object(collector, 'now_bj', side_effect=lambda: when + timedelta(seconds=60 * pause.call_count)),
              patch.object(collector, 'wait_until'),
              patch.object(collector, 'gather_local', return_value=(raw, {})) as gather,
              patch('short_term_collector.market.boards_recovery_needed', return_value=False),
              patch.object(collector, 'refresh_before_final', return_value=True)):
            self.assertEqual(collector.main(['--evening', '--skip-ego', '--quiet', '--output', str(self.path),
                                             '--receipt-dir', str(receipts)]), 1)
        pause.assert_called_once_with(60)
        gather.assert_called_once()
        (receipt_file,) = receipts.rglob('*.json')
        receipt = json.loads(receipt_file.read_bytes())
        self.assertEqual(receipt['hardInitialCoverage']['datedStocks'], 0)
        self.assertNotIn('hardRetryStartedAt', receipt)
        self.assertNotIn('hardRetryCoverage', receipt)
        self.assertEqual(receipt['failure'], 'no_dated_market_snapshot')
        self.assertFalse(self.path.exists())

    def test_staged_auction_reaches_the_dated_page_without_exposing_evidence(self):
        from short_term_collector import auction_evidence

        shadow = self.path.parent / 'shadow'
        shadow.mkdir()
        output = shadow / 'history.json'
        receipt_dir = shadow / 'runs'
        preview_dir = shadow / 'pages'
        evidence_dir = shadow / 'auction-evidence'
        raw = copy.deepcopy(self.fixture['market'])
        when = datetime.combine(self.day, time(18, 15), collector.BJ)
        percentages = {'sh000001': .0134, 'sz399006': -.0056}
        proof = dict(status='matched', added=list(percentages), conflicts=[], percentages=percentages,
                     receiptSHA256='ab' * 32, referenceSHA256='cd' * 32)

        def wait(day, target):
            nonlocal when
            self.assertEqual(day, self.day)
            when = datetime.combine(day, target, collector.BJ)

        def supplement(day, market, source):
            self.assertEqual((day, source), (self.day, evidence_dir))
            self.assertEqual(when.time(), time(20, 28))
            refresh.assert_called_once()
            observe.assert_not_called()
            assemble.assert_not_called()
            market['intraday'].extend(
                dict(date=str(day), time='09:25', code=code, name=name, pct=percentages[symbol],
                     auctionConfirmed=True, source='腾讯指数实时快照', basis='经核对的上一交易日收盘',
                     interval='opening_auction')
                for symbol, code, name in (
                    ('sh000001', '000001.SH', '上证指数'),
                    ('sz399006', '399006.SZ', '创业板指'),
                )
            )
            return proof

        with (patch.dict(collector.os.environ, {}, clear=True),
              patch('socket.socket', side_effect=AssertionError('offline staged test opened a socket')),
              patch.object(collector, 'now_bj', side_effect=lambda: when),
              patch.object(collector, 'wait_until', side_effect=wait),
              patch.object(collector, 'gather_local', return_value=(raw, self.fixture['radar'])),
              patch.object(collector, 'retry_board_slot', return_value=raw),
              patch.object(collector, 'refresh_before_final', return_value=True) as refresh,
              patch.object(collector, 'observe', wraps=collector.observe) as observe,
              patch.object(collector, 'assemble', wraps=collector.assemble) as assemble,
              patch.object(auction_evidence, 'supplement_index_auction', side_effect=supplement) as admission,
              redirect_stdout(io.StringIO())):
            self.assertEqual(collector.main([
                '--evening', '--skip-ego', '--output', str(output), '--receipt-dir', str(receipt_dir),
                '--preview-dir', str(preview_dir), '--auction-evidence-dir', str(evidence_dir),
            ]), 0)
        admission.assert_called_once()
        (receipt_file,) = receipt_dir.rglob('*.json')
        receipt = json.loads(receipt_file.read_bytes())
        self.assertEqual(receipt['indexAuctionEvidence'], proof)
        self.assertEqual(receipt['localPreview'], 'scan_passed')
        self.assertTrue(receipt['onTime'])
        self.assertIn('09:25', receipt['coverage']['timelinePoints'])

        page = (preview_dir / str(self.day) / 'index.html').read_text(encoding='utf-8')
        short_term = collector.embedded_data(page)['shortTerm']
        self.assertEqual(short_term, json.loads(output.read_bytes()))
        self.assertEqual(receipt['dataSHA256'], collector.data_digest(short_term))
        (auction,) = [node for node in short_term['days'][0]['timeline'] if node['time'] == '09:25']
        self.assertEqual(auction['detail'], '上证指数 +1.34%；创业板指 -0.56%')
        for private in ('indexAuctionEvidence', proof['receiptSHA256'], proof['referenceSHA256']):
            self.assertNotIn(private, page)
            self.assertNotIn(private, output.read_text(encoding='utf-8'))

    def test_auction_input_requires_live_staging_and_isolated_output(self):
        shadow = self.path.parent / 'shadow'
        shadow.mkdir()
        command = [
            '--evening', '--receipt-dir', str(shadow / 'runs'),
            '--preview-dir', str(shadow / 'pages'),
            '--auction-evidence-dir', str(shadow / 'auction-evidence'),
        ]
        output = ['--output', str(shadow / 'history.json')]
        with (patch.dict(collector.os.environ, {}, clear=True),
              patch.object(collector, 'now_bj', return_value=self.clock),
              patch.object(collector, 'gather_local') as gather):
            for label, extra in (
                ('offline fixture', output + ['--offline-fixture']),
                ('dry run', output + ['--dry-run']),
                ('default output', []),
                ('preview outside shadow', output + ['--preview-dir', str(self.path.parent / 'other')]),
            ):
                with self.subTest(label=label), redirect_stderr(io.StringIO()):
                    self.assertEqual(collector.main(command + extra), 1)
        gather.assert_not_called()
        self.assertEqual(list(shadow.iterdir()), [])

    def test_missing_panel_rechecked_after_ego_without_moving_final_or_accepting_late_results(self):
        from short_term_collector.ego_sentiment import collect_sentiment
        skipped = collect_sentiment(self.day, skip=True)
        for outcome in ('ready', 'timeout', 'late_result', 'ego_ran_past_cutoff'):
            with self.subTest(outcome=outcome):
                folder = self.path.parent / outcome
                target = folder / 'history.json'
                raw = copy.deepcopy(self.fixture['market'])
                concepts = raw['concepts']
                raw.update(concepts=[], warnings=['concept_boards_missing'])
                when = datetime.combine(self.day, time(18, 15), collector.BJ)
                fetches = []

                def advance(clock):
                    nonlocal when
                    when = max(when, datetime.combine(self.day, clock, collector.BJ))

                def board(day, panel, http, warnings):
                    self.assertEqual((day, panel), (self.day, 'concepts'))
                    fetches.append(when.time())
                    return (concepts, []) if when.time() == time(20, 20) else ([], [])

                def bounded(deadline, work):
                    value = work()
                    if deadline.time() == time(20, 27):
                        advance(time(20, 20, 50) if outcome == 'ready' else time(20, 27))
                        if outcome == 'timeout':
                            return None
                    return value

                def ego(*args, **kwargs):
                    self.assertEqual(when.time(), time(20, 15))
                    if outcome == 'ego_ran_past_cutoff':
                        advance(time(20, 27, 5))
                    return skipped

                with (patch.dict(collector.os.environ, {}, clear=True),
                      patch.object(collector, 'now_bj', side_effect=lambda: when),
                      patch.object(collector, 'gather_local', return_value=(raw, self.fixture['radar'])) as hard,
                      patch.object(collector, 'wait_until', side_effect=lambda day, slot: advance(slot)) as waits,
                      patch.object(collector, 'before_deadline', side_effect=bounded),
                      patch('short_term_collector.market._load_board', side_effect=board),
                      patch('short_term_collector.ego_sentiment.collect_sentiment', side_effect=ego),
                      patch.object(collector, 'refresh_disclosures', return_value=True)):
                    self.assertEqual(collector.main(['--evening', '--quiet', '--output', str(target),
                                                     '--receipt-dir', str(folder / 'receipts')]), 0)
                hard.assert_called_once()
                attempted = outcome != 'ego_ran_past_cutoff'
                late = [time(20, 20)] if attempted else []
                self.assertEqual(fetches, [time(19, 25), *late])
                self.assertEqual([call.args[1] for call in waits.call_args_list],
                                 [time(19, 25), time(20, 15), *late, time(20, 28), time(20, 30)])
                (file,) = (folder / 'receipts').rglob('*.json')
                receipt = json.loads(file.read_bytes())
                snapshot = json.loads(target.read_bytes())
                ready = outcome == 'ready'
                count = len(concepts) if ready else 0
                self.assertEqual(receipt['boardRetryCoverage']['conceptRows'], 0)
                self.assertEqual(receipt['coverage']['conceptRows'], count)
                self.assertEqual(receipt['coverage']['industryRows'], len(raw['industries']))
                if attempted:
                    late_coverage = receipt['lateBoardRetryCoverage']
                    self.assertIs(late_coverage['returnedBeforeCutoff'],ready)
                    self.assertEqual(late_coverage['industryRows'],len(raw['industries']))
                    self.assertEqual(late_coverage['conceptRows'],count)
                    self.assertEqual(late_coverage['fieldsBefore']['concepts']['displayed'],0)
                    self.assertEqual(late_coverage['fieldsAfter']['concepts']['displayed'],count)
                else:
                    self.assertNotIn('lateBoardRetryStartedAt', receipt)
                self.assertEqual(bool(snapshot['days'][0]['concepts']['up']), ready)
                self.assertEqual('concept_boards_missing' in snapshot['meta']['coverageWarnings'], not ready)
                self.assertEqual(snapshot['generatedAt'], self.clock.isoformat(timespec='seconds'))
                self.assertTrue(receipt['onTime'])

    def test_present_board_details_are_retried_only_in_the_existing_windows(self):
        from short_term_collector import market

        raw = copy.deepcopy(self.fixture['market'])
        row = dict(raw['concepts'][0],code='BK0031',price=51.05,fiveDayReturn=.032,netFlow=None)
        raw['concepts'] = [row]
        raw['intraday'] = []
        points = [dict(date=str(self.day),code=row['code'],name=row['name'],time=clock,pct=row['pct'],
                       source='eastmoney_trends2',basis='eastmoney_previous_close',interval='1m')
                  for clock in sorted(market.BOARD_CLOSE_TIMES)]
        recovered = {**raw,'concepts':[{**row,'netFlow':80_000_000}],'intraday':points}
        stamp = lambda clock: datetime.combine(self.day,clock,collector.BJ)
        clock = stamp(time(19,0))
        early = stamp(collector.BOARD_RETRY_CUTOFF)
        late = stamp(collector.LATE_BOARD_RETRY_CUTOFF)
        phases = []
        receipt = {}

        def wait(_, slot):
            nonlocal clock
            clock = max(clock,stamp(slot))

        def read(day, original, http, *, can_read, can_start):
            self.assertEqual(day,self.day)
            self.assertIs(original,raw)
            self.assertTrue(can_read())
            self.assertTrue(can_start())
            return recovered

        def bounded(deadline, work):
            nonlocal clock
            answer = work()
            clock = deadline if deadline == early else stamp(time(20,21))
            return answer

        with (patch.object(collector,'now_bj',side_effect=lambda:clock),
              patch.object(collector,'wait_until',side_effect=wait) as waits,
              patch.object(collector,'before_deadline',side_effect=bounded),
              patch.object(market,'retry_missing_boards',side_effect=read) as retry):
            result = collector.retry_board_slot(self.day,raw,PublicHttp(),collector.BOARD_RETRY_TIME,early,
                                                'boardRetry',receipt,phases.append)
            self.assertIsNone(result['concepts'][0]['netFlow'])
            result = collector.retry_board_slot(self.day,raw,PublicHttp(),collector.LATE_BOARD_RETRY_TIME,late,
                                                'lateBoardRetry',receipt,phases.append)
            complete = collector.retry_board_slot(self.day,result,PublicHttp(),collector.LATE_BOARD_RETRY_TIME,late,
                                                  'lateBoardRetry',receipt,phases.append)
            self.assertIs(complete,result)
            self.assertEqual(retry.call_count,2)
            self.assertEqual([call.args[1] for call in waits.call_args_list],[time(19,25),time(20,20)])
        self.assertFalse(receipt['boardRetryCoverage']['returnedBeforeCutoff'])
        self.assertEqual(receipt['boardRetryCoverage']['fieldsAfter']['concepts']['netFlow'],0)
        self.assertTrue(receipt['lateBoardRetryCoverage']['returnedBeforeCutoff'])
        self.assertEqual(receipt['lateBoardRetryCoverage']['fieldsBefore']['concepts']['netFlow'],0)
        self.assertEqual(receipt['lateBoardRetryCoverage']['fieldsAfter']['concepts']['netFlow'],1)
        self.assertEqual(receipt['boardRetryCoverage']['fieldsAfter']['concepts']['minutePoints'],0)
        self.assertEqual(receipt['lateBoardRetryCoverage']['fieldsAfter']['concepts']['minutePoints'],3)
        self.assertIsNone(raw['concepts'][0]['netFlow'])

    def test_board_retry_does_not_start_if_wait_crosses_cutoff(self):
        from short_term_collector import market
        raw = {**self.fixture['market'],'concepts':[]}
        cutoff = datetime.combine(self.day,collector.BOARD_RETRY_CUTOFF,collector.BJ)
        receipt = {}
        phases = []
        with (patch.object(collector,'now_bj',side_effect=[cutoff-timedelta(minutes=1),cutoff]),
              patch.object(collector,'wait_until') as wait,
              patch.object(market,'retry_missing_boards') as retry):
            result = collector.retry_board_slot(self.day,raw,PublicHttp(),collector.BOARD_RETRY_TIME,cutoff,
                                                'boardRetry',receipt,phases.append)
        self.assertIs(result,raw)
        wait.assert_called_once_with(self.day,collector.BOARD_RETRY_TIME)
        retry.assert_not_called()
        self.assertEqual((receipt,phases),({},[]))

    def test_missing_sw_anchor_fetches_one_directory_within_budget_for_reconciliation_only(self):
        from short_term_collector import market
        thu, fri = date(2026,11,26), date(2026,11,27)
        clock = datetime.combine(fri,time(19,30),collector.BJ)
        cutoff = datetime.combine(fri,collector.BOARD_RETRY_CUTOFF,collector.BJ)
        anchor = dict(title='通信能否持平',rule=dict(claim='通信能否持平',
                       checks=[dict(metric='board:SW801770',minimum=0)]))
        ranked = dict(code='SW801770',name='通信',px='4217.84')
        prior = dict(date=str(thu),anchors=[anchor],industries={'up':[ranked]})
        raw = dict(date=str(fri),closeConfirmed=True,industries=[dict(code='BK1326',name='半导体设备',pct=.176)])
        point = dict(code='SW801770',name='通信',date=str(fri),pct=.12645097964835061)
        http = PublicHttp()
        with (patch.object(collector,'now_bj',return_value=clock),
              patch.object(market,'published_sw_industries',return_value=([point,dict(code='SW801760')],[])) as load):
            revised = dict(raw)
            collector.supplement_sw_anchors(fri,revised,prior,http,cutoff)
            load.assert_called_once_with(http,fri)
            self.assertEqual(revised,{**raw,'anchorBoardQuotes':[point]})
            load.reset_mock()
            for initial,history,end in [
                    (raw,None,cutoff),(raw,{**prior,'date':'2026-11-25'},cutoff),
                    (raw,{**prior,'anchors':[{**anchor,'title':'人工覆盖的新陈述'}]},cutoff),
                    (raw,{**prior,'industries':{'up':[]}},cutoff),
                    (raw,{**prior,'industries':{'up':[{**ranked,'px':None}]}},cutoff),
                    ({**raw,'industries':[point]},prior,cutoff),(raw,prior,clock)]:
                sample = dict(initial)
                collector.supplement_sw_anchors(fri,sample,history,http,end)
                self.assertEqual(sample,initial)
                load.assert_not_called()
            load.side_effect = OSError()
            collector.supplement_sw_anchors(fri,raw,prior,http,cutoff)
            self.assertNotIn('anchorBoardQuotes',raw)

    def test_late_announcement_fetch_does_not_delay_the_final_slot(self):
        final_clock = datetime.combine(self.day, time(20, 30), collector.BJ)
        mine = {'title': '减持计划窗口', 'detail': '同日已核候选窗口'}
        collected = {'mines': [mine], 'warnings': []}
        with (patch.object(collector, 'now_bj', return_value=final_clock),
              patch.object(collector, 'refresh_disclosures') as refresh):
            self.assertFalse(collector.refresh_before_final(self.day, collected, PublicHttp()))
        refresh.assert_not_called()
        self.assertEqual(collected['mines'], [mine])
        self.assertIn('巨潮晚间复核超时', collected['warnings'])

    def test_announcement_returning_at_or_after_final_preserves_prior_evidence(self):
        cutoff = datetime.combine(self.day, time(20, 30), collector.BJ)
        previous = {'title': '减持计划窗口', 'detail': '早段已核窗口'}
        additional = {'title': '异常波动公告', 'detail': '后段观察'}
        for offset in (-1, 0, 1):
            with self.subTest(seconds_from_cutoff=offset):
                clock = cutoff - timedelta(minutes=2)
                raw = {'mines': [previous], 'warnings': ['早段提示']}

                def read(day, revised, http, *, can_start=None):
                    nonlocal clock
                    self.assertIsInstance(http, PublicHttp)
                    self.assertTrue(callable(can_start))
                    clock = cutoff - timedelta(seconds=9)
                    self.assertTrue(can_start())
                    clock = cutoff - timedelta(seconds=8)
                    self.assertFalse(can_start())
                    revised['mines'].append(additional)
                    revised['warnings'].append('后段提示')
                    clock = cutoff + timedelta(seconds=offset)
                    return True

                with (patch.object(collector, 'now_bj', lambda: clock),
                      patch.object(collector, 'before_deadline', side_effect=lambda limit, work: work()),
                      patch.object(collector, 'refresh_disclosures', side_effect=read) as refresh):
                    accepted = collector.refresh_before_final(self.day, raw, PublicHttp())
                refresh.assert_called_once()
                self.assertEqual(accepted, offset < 0)
                self.assertEqual(raw['mines'], [previous, additional] if accepted else [previous])
                self.assertEqual(raw['warnings'], ['早段提示', '后段提示' if accepted else '巨潮晚间复核超时'])

    def test_dates_preserve_only_latest_ten_and_replace_repeated_session(self):
        history = None
        for stamp in ('2026-11-09','2026-11-10','2026-11-11','2026-11-12','2026-11-13',
                      '2026-11-16','2026-11-17','2026-11-18','2026-11-19','2026-11-20',
                      '2026-11-23','2026-11-24','2026-11-24'):
            self.day = date.fromisoformat(stamp)
            self.clock = datetime.combine(self.day, time(20, 30), collector.BJ)
            raw = copy.deepcopy(self.fixture['market'])
            raw['date'] = stamp
            for key in ('stocks', 'industries', 'concepts', 'intraday'):
                for row in raw[key]:
                    row['date'] = stamp
            history = self.snapshot(raw, history)
        dates = [day['date'] for day in history['days']]
        self.assertEqual(dates, sorted(set(dates), reverse=True))
        self.assertEqual((len(dates), dates[-1]), (10, '2026-11-11'))
        self.assertEqual(history['days'][0]['yesterdayReconcile']['targetDate'], '2026-11-23')
