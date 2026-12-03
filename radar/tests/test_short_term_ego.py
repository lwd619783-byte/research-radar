"""Offline V4 comment aggregation. Run this file with --html for real DOM replay."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

RADAR = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RADAR / 'scripts'), str(RADAR / 'tools')]
from short_term_collector import ego_sentiment as ego
from output_scan import UI_WORDS
from short_term_merge import contract

FIX = RADAR / 'tests/fixtures/short_term_v4/ego'
DAY = date(2026, 11, 24)


def captures():
    return json.loads((FIX / 'captures.json').read_bytes())


class SentimentTests(unittest.TestCase):
    def test_all_platform_json_and_metric_sample_share(self):
        raw = captures()
        raw['xq'].update(trackStatus={'community': 'ok'},
                         trackDetails={'community': {'stage': 'comment_sample', 'rows': 8}})
        data = ego.collect_sentiment(DAY, captures=raw)
        self.assertEqual(data['platformDiagnostics'], {'xq': {'community': {
            'status': 'ok', 'stage': 'comment_sample', 'rows': 8}}})
        self.assertEqual((data['coverage'], data['sampleCount']), ('complete', 7))
        self.assertEqual(len(data['platforms']), 5)
        # Per-platform scores are 100, 50, 100, 25 and 75; all five are equally weighted.
        self.assertEqual(data['score'], 70)
        self.assertEqual(data['circleSpread'], -41.7)
        self.assertTrue(all(row['volume'] == '—' for row in data['platforms']))
        self.assertTrue(all(row['author'] == '匿名用户' for row in data['posts']))
        self.assertTrue(all(row['bull']+row['bear']+row['flat']==100 for row in data['platforms']))

    def test_zero_sample_track_diagnostics_allow_only_reported_counts_and_enums(self):
        private = 'https://example.test/profile/@private'
        raw = {
            'em': {'status': 'timeout', 'trackStatus': {'community': 'timeout', private: 'ok'},
                   'trackDetails': {'community': {'stage': 'seed_navigation', 'navigationRetries': 1,
                        'links': 0, 'rows': 0, 'works': False, 'inWindow': 10**20, 'dated': -1,
                        'missingTimestamp': 2, 'beforeSessionDate': 3, 'beforeWindow': 1,
                        'afterWindow': private, 'overlapsWindow': False, 'url': private},
                        'hot': {'stage': 'hot_author'}}},
            'xhs': {'status': 'empty', 'trackStatus': {'kol': 'unconfigured', 'hot': private},
                    'trackDetails': {'hot': {'stage': 'work_link', 'navigationRetries': True, 'links': '0',
                                             'workLinkTimeouts': 2, 'workLinkReplacements': 1, 'workDateRejected': 1,
                                             'hotAuthorRejected': 19, 'href': private}}},
            'dy': {'trackStatus': [], 'trackDetails': {'kol': [private]}},
            private: {'trackStatus': {'community': 'ok'}}}
        data = ego.collect_sentiment(DAY, captures=raw)
        self.assertEqual(data['sampleCount'], 0)
        self.assertIsNone(data['score'])
        self.assertEqual(data['platformDiagnostics'], {
            'em': {'community': {'status': 'timeout', 'stage': 'seed_navigation', 'navigationRetries': 1,
                                 'links': 0, 'rows': 0, 'missingTimestamp': 2,
                                 'beforeSessionDate': 3, 'beforeWindow': 1}},
            'xhs': {'kol': {'status': 'unconfigured'}, 'hot': {
                'stage': 'work_link', 'workLinkTimeouts': 2, 'workLinkReplacements': 1, 'workDateRejected': 1}}})
        self.assertNotIn(private, json.dumps(data))
        self.assertEqual(ego.collect_sentiment(DAY, skip=True)['platformDiagnostics'], {})

    def test_before_writing_scrub_identifiers_and_all_scan_words(self):
        words = list(contract()['ego_sanitization']['banned_word_mask_map']) + list(UI_WORDS)
        muted = ego._clean_comment({'text': '回复 某个用户: @网名，今天盘后讨论 ' + '、'.join(words)})
        self.assertIsInstance(muted, str)
        self.assertTrue(all(term not in muted for term in words))
        self.assertNotIn('某个用户', muted)
        self.assertNotIn('网名', muted)
        self.assertIn('匿名用户', muted)
        self.assertNotIn('真实昵称', ego._clean_comment({'text':'真实昵称表达了对板块的谨慎看法。','author':'真实昵称'}))
        for dirty in ('盘后讨论，获利联系v－信 demo9', '复盘交流群，ＶＸ：abc789',
                      '盘后交流一三号，请打 138 1234 5678', '下午观点，联系 foo@example.com',
                      '讨论区详细内容 www.test.cn', '完整盘面 https://test.com/u/3',
                      '今天进\u200b群看指数', '哈哈哈哈', '打卡打卡打卡'):
            self.assertIsNone(ego._clean_comment({'text': dirty}), dirty)

    def test_unknown_timestamp_stale_future_and_repeat_drop(self):
        raw = captures()
        row = raw['dy']['comments'][0]
        raw['dy']['comments'] += [{**row, 'id': str(i), 'text': '另一条有意义的盘后观察', **extra}
                                 for i, extra in enumerate(({'date':None}, {'time':'17:59'},
                                                            {'time':'20:16'}, {'track':'unknown'}))]
        raw['dy']['comments'] += [row, {**row, 'id':'else'}]
        result = ego.collect_sentiment(DAY, captures=raw)
        self.assertEqual(next(p for p in result['platforms'] if p['id']=='dy')['sampleCount'], 2)

    def test_same_previous_session_and_sampling_method_only(self):
        raw = captures()
        old = ego.collect_sentiment(DAY, captures=raw)
        previous = {'date':'2026-11-23', 'ego':old}
        raw['em']['comments'].append(dict(text='午后承接较强，交易量也有所回升。',
            date=str(DAY), time='19:42', track='forum'))
        def volume():
            return ego.collect_sentiment(DAY, previous=previous, captures=raw)['platforms'][0]['volume']
        self.assertEqual(volume(), '+100%')
        raw['em']['truncated'] = True
        self.assertEqual(volume(), '—')
        del raw['em']['truncated']
        previous['date'] = '2026-11-20'
        self.assertEqual(volume(), '—')
        previous['date'] = '2026-11-23'
        old['platforms'][0]['sampleMethod'] = 'different'
        self.assertEqual(volume(), '—')

    def test_single_track_one_source_failure_and_empty_are_explicit(self):
        raw = captures()
        raw['xhs']['comments'] = [r for r in raw['xhs']['comments'] if r['track']=='hot']
        raw['dy'] = {'status':'captcha_required','comments':[]}
        result = ego.collect_sentiment(DAY, captures=raw)
        self.assertEqual(result['platformStatus']['dy'], 'captcha')
        self.assertEqual(result['platformStatus']['xhs'], 'partial')
        self.assertEqual(result['coverage'], 'partial')
        self.assertIsNotNone(result['score'])
        failure = ego.collect_sentiment(DAY, captures={'dy':{'status':'login_required'},
            'xhs':{'status':'arbitrary upstream text not safe'}})
        self.assertIsNone(failure['score'])
        self.assertEqual(failure['platformStatus']['dy'], 'login_required')
        self.assertNotIn('arbitrary', str(failure))

    def test_skip_or_ci_never_launches_ego(self):
        with patch.object(ego, '_live', side_effect=AssertionError('browser contacted')):
            self.assertIsNone(ego.collect_sentiment(DAY, skip=True, captures=captures())['score'])
            with patch.dict(os.environ, {'GITHUB_ACTIONS':'true'}, clear=True):
                self.assertIsNone(ego.collect_sentiment(DAY)['score'])

    def test_counterpoint_uses_actual_breadth_and_adequate_anonymous_samples(self):
        rows = [dict(text=f'今天继续看多，承接力度观察样本 {i}', date=str(DAY), time='19:00', track='community')
                for i in range(5)]
        dataset = {'em': {'status': 'ok', 'comments': rows}}
        compared = ego.collect_sentiment(DAY, captures=dataset, breadth={'up': 100, 'down': 300})
        self.assertIn('75% 下跌，两者方向背离', compared['posts'][0]['aiDiag'])
        self.assertIn('待核', ego.collect_sentiment(DAY, captures=dataset)['posts'][0]['aiDiag'])
        dataset['em']['comments'].pop()
        small = ego.collect_sentiment(DAY, captures=dataset, breadth={'up': 100, 'down': 300})
        self.assertIn('待核', small['posts'][0]['aiDiag'])

    def test_bundled_config_and_safe_esm_entry(self):
        with patch.dict(os.environ, {}, clear=True):
            config = ego._validated_config()
        self.assertEqual(set(config), set(ego.NAMES))
        def fake_run(command, **kw):
            self.assertEqual(command[:3], ['ego-browser', 'nodejs', '-e'])
            self.assertTrue(command[3].startswith("await import('file:///"))
            import urllib.request
            runner = Path(urllib.request.url2pathname(command[3][len("await import('file:"):-2]))
            script = runner.read_text('utf-8')
            self.assertIn('readSentiment', script)
            self.assertIn('ego_reader.mjs', script)
            self.assertNotIn('process.env', script)
            self.assertEqual(kw['stdout'], subprocess.PIPE)
            self.assertEqual(kw['stderr'], subprocess.STDOUT)
            stream = 'Ego diagnostic\r\n' + ego.MARK + '{"em":{"status":"ok"}}\r\n'
            return subprocess.CompletedProcess(command, 0, stream.encode())
        with patch.dict(os.environ, {'SHORT_TERM_EGO_BROWSER':'ego-browser'}), patch.object(subprocess, 'run', side_effect=fake_run):
            self.assertEqual(ego._live(DAY, config), {'em':{'status':'ok'}})


def replay_html():
    """Execute the shipped extractComments function in real Chromium, entirely offline."""
    from playwright.sync_api import sync_playwright
    reader = (RADAR / 'tools/short_term_collector/ego_reader.mjs').as_uri()
    program = (f'import {{extractComments,discoverWorks,approvedHotAuthor,datedReview,thsDiscussionCards,douyinCommentButton}} from {json.dumps(reader)};'
               'process.stdout.write(JSON.stringify([extractComments,discoverWorks,approvedHotAuthor,datedReview,thsDiscussionCards,douyinCommentButton]'
               '.map(f=>f.toString())))')
    extractor, discovery, author_check, work_date_check, ths_cards, douyin_button = json.loads(subprocess.check_output(
        ['node', '--input-type=module', '-e', program], encoding='utf-8'))
    raw = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.route('**/*', lambda route: route.abort())
        for platform in ego.NAMES:
            page.set_content((FIX / f'{platform}.html').read_text('utf-8'))
            result = page.evaluate('(' + extractor + ')', dict(platform=platform, date=str(DAY),
                now='2026-11-24T20:30:00+08:00', track='hot' if platform in ego.SOCIAL else 'community'))
            assert result['status'] == 'ok', (platform,result['status'])
            assert len(result['comments']) == 2, (platform,'same-day source dates')
            assert all('测试昵称乙' not in r['text'] and r['date']==str(DAY) for r in result['comments'])
            raw[platform] = result
        page.set_content('''<div class="comment-item"><div class="comment-content">有效正文但发生在窗口外</div>
          <time datetime="2026-11-24T20:16:00+08:00">2分钟前</time></div>''')
        result = page.evaluate('(' + extractor + ')', dict(platform='xhs', date=str(DAY),
            now='2026-11-24T20:17:00+08:00', track='hot'))
        assert result['comments'] == [] and result['counts']['afterWindow'] == 1
        page.set_content('''
          <div class="reply_item"><div class="reply_title_span">盘后评论内容位于已验证窗口</div>
            <span class="pubtime">发表于 11-24 19:17:11</span></div>
          <div class="reply_item"><div class="reply_title_span">晚间评论在截止时间之后</div>
            <span class="pubtime">发表于 11-24 21:28:06</span></div>''')
        result = page.evaluate('(' + extractor + ')', dict(platform='em', date=str(DAY),
            now='2026-11-24T23:40:00+08:00', track='community'))
        assert result['counts'] == {'rows':2,'dated':2,'inWindow':1,'missingTimestamp':0,
            'beforeSessionDate':0,'beforeWindow':0,'afterWindow':1,'overlapsWindow':0}
        assert [comment['time'] for comment in result['comments']] == ['19:17']
        ths_options = dict(platform='ths', date=str(DAY), now='2026-11-24T20:30:00+08:00',
                           track='community')
        page.set_content('''
          <article class="common_post">
            <div class="title title__normal">盘后讨论预览</div>
            <span class="operate__time">11-24 18:01</span>
            <div class="comments__item">
              <span class="nickname">预览昵称</span>
              <span class="comment__text--content">预览留言没有自己的评论时间</span>
            </div>
          </article>''')
        result = page.evaluate('(' + extractor + ')', ths_options)
        assert result['status'] == 'empty' and result['comments'] == []
        assert result['counts']['rows'] == 0
        page.set_content('''
          <article>
            <span class="operate__time">11-24 18:01</span>
            <div class="discuss_card comment_list-card">
              <div class="discuss_card__right">
                <div class="content-contain"><div class="content"><div class="text">列表外的讨论卡片</div></div></div>
                <span class="operate__time">11-24 16:50</span>
              </div>
            </div>
            <section class="comment_domestic">
              <div class="discuss_card comment_list-card">
                <div class="discuss_card__right">
                  <span class="nickname">详情昵称</span>
                  <div class="content-contain">
                    <span class="comment__text--content">嵌入回复没有自己的时间</span>
                    <div class="content"><div class="text">@测试网名，盘后承接力度较强。</div></div>
                  </div>
                  <span class="operate__time">11-24 17:20</span>
                </div>
              </div>
              <div class="discuss_card">
                <div class="discuss_card__right">
                  <div class="content-contain"><div class="content"><div class="text">父评论无独立时间</div></div></div>
                </div>
                <div class="discuss_card">
                  <div class="discuss_card__right">
                    <span class="nickname">子评论昵称</span>
                    <div class="content-contain"><div class="content">
                      <div class="text">子评论有自己的明确时间。</div>
                    </div></div>
                    <span class="operate__time">11-24 19:17</span>
                  </div>
                </div>
              </div>
              <div class="discuss_card" data-time="2026-11-24T19:22:00+08:00">
                <div class="discuss_card__right">
                  <div class="content-contain"><div class="content">
                    <div class="text">这条留言只有卡片和主帖时间</div>
                  </div></div>
                </div>
              </div>
              <div class="discuss_card">
                <div class="discuss_card__right">
                  <div class="content-contain"><div class="content"><div class="text">前一日评论</div></div></div>
                  <span class="operate__time">11-23 19:17</span>
                </div>
              </div>
              <div class="discuss_card">
                <div class="discuss_card__right">
                  <div class="content-contain"><div class="content"><div class="text">超出窗口的评论</div></div></div>
                  <span class="operate__time">11-24 20:16</span>
                </div>
              </div>
              <div class="discuss_card">
                <div class="discuss_card__right">
                  <div class="content-contain"><span class="comment__text--content">只有无日期回复预览</span></div>
                  <span class="operate__time">11-24 17:50</span>
                </div>
              </div>
            </section>
          </article>''')
        result = page.evaluate('(' + extractor + ')', ths_options)
        assert result['status'] == 'ok'
        assert result['counts'] == {'rows':7,'dated':4,'inWindow':2,'missingTimestamp':2,
            'beforeSessionDate':1,'beforeWindow':0,'afterWindow':1,'overlapsWindow':0}
        assert result['comments'] == [
            {'text':'匿名用户，盘后承接力度较强。','date':str(DAY),'time':'17:20','track':'community'},
            {'text':'子评论有自己的明确时间。','date':str(DAY),'time':'19:17','track':'community'},
        ]
        page.set_content(''.join(f'<div class="comment-item"><p class="comment-content">样本复盘讨论</p>{label}</div>'
            for label in ('', '<time>昨天 18:30</time>', '<time>今天 14:59</time>', '<time>今天 20:16</time>',
                          '<time>14分钟前</time>', '<time>今天 18:30</time>')))
        result = page.evaluate('(' + extractor + ')', dict(platform='xq', date=str(DAY),
            now='2026-11-24T20:30:30+08:00', track='community'))
        assert result['counts'] == {'rows':6,'dated':5,'inWindow':1,'missingTimestamp':1,
            'beforeSessionDate':1,'beforeWindow':1,'afterWindow':1,'overlapsWindow':1}
        assert [comment['time'] for comment in result['comments']] == ['18:30']
        titles = [
            ('今天 20:59', True, ''), ('今天 16:09', True, ''),
            ('今天 17:32', False, ''), ('昨天 17:04', True, ''), ('今天 15:10', True, 'hidden'),
        ]
        page.set_content(''.join(f'<div class="common_post" {hidden}><span class="user-introduce">{clock}</span>'
                                 '<div class="title title__normal">同花顺讨论</div>'
                                 + ('<p class="comments__item">不可直接采集的预览</p>' if preview else '')+'</div>'
                                 for clock,preview,hidden in titles))
        assert page.evaluate('('+ths_cards+')',dict(selector='.common_post .title.title__normal')) == [1,3,2,0]
        for platform, detail in (
                ('dy', '<div class="video-info-detail"><h1>盘后复盘样本</h1>{}</div>'),
                ('xhs', '<div id="noteContainer"><h1 id="detail-title">盘后复盘样本</h1>'
                        '<div class="note-content">{}</div></div>')):
            for label, expected, now in (
                    ('<time datetime="2026-11-23T19:40:00+08:00">编辑于 今天 19:41</time>', False, None),
                    ('<time datetime="2026-11-24T19:40:00+08:00" title="2026-11-24">编辑于 今天</time>', False, None),
                    ('<time title="发布时间：11-24">编辑于 今天 19:41</time>', True, None),
                    ('<time title="发布于 昨天 19:40">编辑于 今天 19:41</time>', False, None),
                    ('<time>发布时间：11-24</time><time>编辑于 今天 19:41</time>', True, None),
                    ('<time>发布于 昨天 19:40</time><time>今天 19:41</time>', False, None),
                    ('<time datetime="2026-11-24T17:00:00Z"></time>', False, None),
                    ('<time datetime="2026-11-23T23:10:00Z">发布时间：11-24</time>', True, None),
                    ('<time>发布于 今天 23:59</time>', False, None),
                    ('<time>发布于 2026-11-24 23:59</time>', False, None),
                    ('<time>发布于 2026-11-24</time>', True, None),
                    ('<time>发布于 今天 19:41</time>', True, None),
                    ('<time>3分钟前</time>', True, None),
                    ('<time>22小时前</time>', False, None),
                    ('<time>刚刚</time>', False, '2026-11-24T00:00:30+08:00'),
                    ('<time datetime="2026-11-24T00:00:05+08:00">刚刚</time>', True, '2026-11-24T00:00:30+08:00'),
                    ('<div class="sub-comment-item"><time>发布于 今天 19:41</time></div>', False, None)):
                page.set_content(detail.format(label))
                actual = page.evaluate('(' + work_date_check + ')', dict(
                    platform=platform, date=str(DAY), now=now or '2026-11-24T20:20:00+08:00'))
                assert actual is expected, (platform, label, expected, actual)
        url = 'https://xueqiu.com/S/SH000001'
        page.route(url, lambda route: route.fulfill(content_type='text/html', body='''
            <a href="https://www.xueqiu.com/123/456">收盘讨论</a>
            <a href="https://example.com/987/654">外站链接</a>
            <a href="http://xueqiu.com/456/789">无 HTTPS</a>'''))
        page.goto(url)
        assert page.evaluate('(' + discovery + ')', dict(platform='xq',track='community')) == ['/123/456']
        creator = '/user/profile/' + 'a' * 24
        nested_note = creator + '/' + 'b' * 24
        foreign_note = '/user/profile/' + 'c' * 24 + '/' + 'd' * 24
        other_topic = creator + '/' + 'e' * 24
        canonical_note = '/explore/' + 'f' * 24
        xhs_profile = 'https://www.xiaohongshu.com' + creator
        page.route(xhs_profile, lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=f'''
            <main class="search-page">
              <div id="userPostedFeeds" class="feeds-container">
                <section class="note-item"><a href="{nested_note}/extra">A股复盘</a></section>
                <section class="note-item"><a href="https://example.test{nested_note}">A股复盘</a></section>
                <section class="note-item"><a href="{nested_note}?xsec_token=fixture-only&amp;xsec_source=pc_user">
                  今日A股收盘复盘
                </a></section>
                <section class="note-item"><a href="{foreign_note}">另一作者的大盘复盘</a></section>
                <section class="note-item"><a href="{other_topic}">春季家常菜做法</a></section>
                <section class="note-item"><a href="{creator}">复盘作者主页</a></section>
              </div>
              <section class="note-item"><a href="{canonical_note}">收盘复盘笔记</a></section>
            </main>'''))
        page.goto(xhs_profile)
        xhs_kol = dict(platform='xhs', track='kol')
        xhs_hot = dict(platform='xhs', track='hot')
        assert page.evaluate('(' + discovery + ')', xhs_kol) == [nested_note]
        assert page.evaluate('(' + discovery + ')', xhs_hot) == [canonical_note]
        assert page.evaluate('(' + discovery + ')', dict(xhs_kol,targetPath=nested_note)) == 2
        assert page.evaluate('(' + discovery + ')', dict(xhs_hot,targetPath=nested_note)) == -1
        for invalid_path in (foreign_note, other_topic, creator, nested_note+'?xsec_token=fixture-only'):
            assert page.evaluate('(' + discovery + ')', dict(xhs_kol,targetPath=invalid_path)) == -1
        media_url = 'https://www.douyin.com/video/42'
        page.route(media_url, lambda route: route.fulfill(content_type='text/html; charset=utf-8', body='''
            <style>
              body { margin: 0; overflow: hidden; }
              .slider-video { position: absolute; left: 0; top: 0; width: 100vw; height: 100vh; }
              #previous-video { top: -100vh; }
              #next-video { top: 100vh; }
            </style>
            <section class="slider-video" id="previous-video">
              <div class="video-info-detail">
                <h1>前一条A股收盘复盘</h1>
                <time>· 11-23 19:00</time>
                <div data-e2e="video-author-name"><a href="/user/OFFSCREEN">前一条作品作者</a></div>
              </div>
              <button data-e2e="video-player-comment">前一条评论</button>
            </section>
            <section class="slider-video" id="active-video">
              <div class="video-info-detail">
                <h1>当前视频盘后复盘</h1>
                <time>· 11小时前</time>
                <div data-e2e="video-author-name"><a href="/user/ACTUAL">作品作者</a></div>
              </div>
              <button data-e2e="feed-comment-icon">当前作品评论</button>
            </section>
            <section class="slider-video" id="next-video">
              <div class="video-info-detail">
                <h1>下一条A股收盘复盘</h1>
                <time>· 11-25 05:00</time>
                <div data-e2e="video-author-name"><a href="/user/NEXT">下一条作品作者</a></div>
              </div>
              <button data-e2e="feed-comment-icon">下一条评论</button>
            </section>
            <a href="/user/OTHER">相关推荐</a>'''))
        page.goto(media_url)
        dy_clock = dict(platform='dy', date=str(DAY), now='2026-11-25T06:30:00+08:00')
        assert page.evaluate('(' + work_date_check + ')', dy_clock) is True
        assert page.evaluate('(' + work_date_check + ')', dict(dy_clock,date='2026-11-25')) is False
        page.locator('#active-video h1').evaluate("node => { node.textContent = '厨房菜单'; }")
        assert page.evaluate('(' + work_date_check + ')', dy_clock) is False
        observed = page.evaluate('(' + author_check + ')', dict(platform='dy', authors=['https://www.douyin.com/user/ACTUAL']))
        unrelated = page.evaluate('(' + author_check + ')', dict(platform='dy', authors=['https://www.douyin.com/user/OTHER']))
        offscreen = page.evaluate('(' + author_check + ')', dict(platform='dy', authors=[
            'https://www.douyin.com/user/OFFSCREEN','https://www.douyin.com/user/NEXT']))
        assert observed and not unrelated and not offscreen
        control = '[data-e2e="video-player-comment"],[data-e2e="feed-comment-icon"]'
        assert page.evaluate('('+douyin_button+')',control) == 1
        page.locator('#active-video').evaluate('node=>node.insertAdjacentHTML("beforeend",'
            "'<button id=second-control data-e2e=feed-comment-icon>重复按钮</button>')")
        assert page.evaluate('('+douyin_button+')',control) == -1
        page.locator('#second-control').evaluate('node=>node.remove()')
        comment = ('<div data-e2e="comment-item"><span data-e2e="comment-content">{}</span>'
                   '<time datetime="2026-11-24T19:00:00+08:00">今天 19:00</time></div>')
        for slide, body in (('previous','屏幕外前一条的评论正文'),('active','当前作品可纳入的评论正文'),
                            ('next','屏幕外后一条的评论正文')):
            page.locator(f'#{slide}-video').evaluate('(node,html)=>node.insertAdjacentHTML("beforeend",html)',
                                                   comment.format(body))
        assert page.evaluate('('+douyin_button+')',control) == -1
        assert page.evaluate('('+extractor+')',dict(dy_clock,gateOnly=True))['comments'] == []
        current = page.evaluate('('+extractor+')',dy_clock)
        assert [item['text'] for item in current['comments']] == ['当前作品可纳入的评论正文']
        browser.close()
    result = ego.collect_sentiment(DAY, captures=raw)
    assert len(result['platforms']) == len(result['posts']) == result['sampleCount'] == 5
    assert all(p['likes']=='12 赞' for p in result['posts'])
    assert all('demo12345' not in p['quote'] for p in result['posts'])
    print('PASS: five native HTML DOMs -> 10 same-day comments -> 5 anonymous clean samples')


if __name__ == '__main__':
    if sys.argv[1:] == ['--html']:
        replay_html()
    else:
        unittest.main()
