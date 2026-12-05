import assert from 'node:assert/strict';
import {test} from 'node:test';
import {runInNewContext} from 'node:vm';
import {approvedHotAuthor, discoverWorks, datedReview, extractComments, readPlatforms, thsDiscussionCards, xueqiuSearchReady}
  from '../../../../tools/short_term_collector/ego_reader.mjs';

const date = '2026-11-24';
const xhsWorks = ['/explore/1234567890abcdef','/explore/abcdef1234567890'];
const freshXhsWork = '/explore/aaabbbcccddd1234';
const xqWorks = ['/123456/789012','/345678/901234'];
const xqSearchWorks = ['/100/101','/100/102','/100/103','/100/104'];
const xqSearchInput = 'loc=css:input[placeholder="搜索该股票相关信息"]';
const thsFeed = 'https://t.10jqka.com.cn/m/guba/1A0001/';
const thsArticle = 'https://mp.10jqka.com.cn/lgt/article_detail/index.html';
const platforms = {
  em: {seeds: ['https://guba.eastmoney.com/list,zssh000001.html']},
  xq: {seeds: ['https://xueqiu.com/S/SH000001']},
  ths: {seeds: ['https://t.10jqka.com.cn/']},
  dy: {kol: ['https://www.douyin.com/user/offline'], tags: ['A股复盘']},
  xhs: {kol: ['https://www.xiaohongshu.com/user/profile/offline'], tags: ['A股复盘']},
};

class FakePage {
  constructor({fail, challenge, clock, latency = () => 0, forumWork = null,
    delayedForum = false, delayedHot = false, delayedCommentPlatform = null, stalledLoad = false,
    xhsReloadDelay = null, changedXhsResults = false, fixedXueqiu = false, thsTargets = null,
    xqSearch = null}) {
    this.fail = fail;
    this.challenge = challenge;
    this.clock = clock;
    this.latency = latency;
    this.forumWork = forumWork;
    this.forumReady = !delayedForum;
    this.delayedHot = delayedHot;
    this.delayedCommentPlatform = delayedCommentPlatform;
    this.commentsReady = false;
    this.stalledLoad = stalledLoad;
    this.hotReady = !delayedHot;
    this.xhsReloadDelay = xhsReloadDelay;
    this.xhsReloadReady = false;
    this.changedXhsResults = changedXhsResults;
    this.fixedXueqiu = fixedXueqiu;
    this.xqSearch = xqSearch;
    this.xqResultsReady = xqSearch !== 'delayed_results';
    this.xqSearchActions = [];
    this.thsTargets = thsTargets;
    this.thsReady = false;
    this.thsOpened = [];
    this.xueqiuDiscoveredAt = [];
    this.opened = [];
    this.address = 'about:blank';
    this.navigations = new Map();
  }

  async goto(address, {timeout,waitUntil}) {
    const calls = this.navigations.get(address) || [];
    this.navigations.set(address, calls);
    calls.push(timeout);
    const duration = this.latency(address);
    if (this.fail(address, calls.length) || duration > timeout) {
      this.clock.value += timeout;
      throw Object.assign(new Error('Navigation timed out'), {code: 'EGO_NAVIGATION_TIMEOUT'});
    }
    this.clock.value += duration;
    this.address = address;
    if (this.stalledLoad && waitUntil !== 'commit') {
      this.clock.value += timeout-duration;
      throw Object.assign(new Error('Navigation timed out after document commit'), {
        code: 'EGO_NAVIGATION_TIMEOUT', committed: true,
      });
    }
  }

  async url() { return this.address; }

  async waitForSelector(selector, options) {
    assert.equal(selector,xqSearchInput);
    assert.equal(options.state,'visible');
    assert.equal(this.address,platforms.xq.seeds[0]);
    if (!this.xqSearch) throw Error('Search input timed out');
    this.xqSearchActions.push('visible');
  }

  async fill(selector,text) {
    assert.equal(selector,xqSearchInput);
    assert.equal(text,'复盘');
    this.xqSearchActions.push(text);
  }

  async press(selector,key) {
    assert.equal(selector,xqSearchInput);
    assert.equal(key,'Enter');
    this.xqSearchActions.push(key);
    if (this.xqSearch === 'press_timeout') throw Error('Search submission timed out');
  }

  async evaluate(fn, args) {
    if (fn === xueqiuSearchReady) return this.xqSearch !== 'no_marker';
    if (fn === thsDiscussionCards) {
      assert.equal(this.address,thsFeed);
      return this.thsTargets.map((_,index)=>index);
    }
    if (fn === extractComments) {
      if (this.challenge?.platform === args.platform) {
        return {status: this.challenge.status, comments: []};
      }
      if (args.platform === 'xq' && this.xqSearch) {
        const path = new URL(this.address).pathname;
        if (path === xqSearchWorks[0] || path === xqWorks[1]) {
          return {status:'ok',counts:{rows:1,dated:1,inWindow:1},
            comments:[{text:'详情页复盘评论 '+path,track:'community',date,time:'18:10'}]};
        }
        return {status:'empty',counts:{rows:0,dated:0,inWindow:0},comments:[]};
      }
      if (args.platform === 'em' && this.forumWork && !this.address.endsWith(this.forumWork)) {
        return {status: 'ok', comments: []};
      }
      if (args.platform === this.delayedCommentPlatform && !this.commentsReady) {
        return {status: 'ok', comments: []};
      }
      if (args.platform === 'xq' && this.fixedXueqiu && !this.address.endsWith(xqWorks[1])) {
        return {status:'ok',counts:{rows:2,dated:2,inWindow:0,beforeSessionDate:2},comments:[]};
      }
      if (args.platform === 'ths' && this.thsTargets) {
        if (this.address === thsFeed) {
          return {status:'ok',comments:[{text:'列表预览不得记入',track:args.track,date,time:'17:00'}]};
        }
        if (!this.thsReady) return {status:'empty',comments:[]};
        const id = new URL(this.address).searchParams.get('contentId');
        return {status:'ok',counts:{rows:1,dated:1,inWindow:1},
          comments:[{text:'离线同花顺讨论 '+id,track:args.track,date,time:'19:20'}]};
      }
      return {status: 'ok', counts: {rows: 1, dated: 1, inWindow: 1},
        comments: [{text: '离线复盘评论 ' + args.track, track: args.track, date, time: '19:20'}]};
    }
    if (fn === discoverWorks) {
      if (args.platform === 'xq' && this.xqSearch) {
        if (args.query === undefined) return this.xqSearch === 'empty_timeline' ? [] : xqWorks;
        assert.equal(args.query,'复盘');
        this.xqSearchActions.push('filtered_links');
        if (this.xqSearch === 'unchanged' || !this.xqResultsReady) return [];
        if (this.xqSearch === 'empty_timeline') return xqSearchWorks.slice(0,2);
        assert.deepEqual(args.excludePaths,xqWorks);
        return xqSearchWorks;
      }
      if (args.platform === 'xhs' && args.track === 'hot' && this.xhsReloadDelay !== null) {
        if (!args.targetPath) {
          const reloaded = this.navigations.get(this.address)?.length > 1;
          return this.changedXhsResults && reloaded ? [xhsWorks[0],freshXhsWork] : xhsWorks;
        }
        if (args.targetPath === xhsWorks[1]) return this.xhsReloadReady ? 2 : -1;
        return 0;
      }
      if (args.targetPath) return 0;
      if (args.platform === 'em' && this.forumWork) return this.forumReady ? [this.forumWork] : [];
      if (args.platform === 'xq' && this.fixedXueqiu) {
        this.xueqiuDiscoveredAt.push(this.address);
        return [xqWorks[0]+'/',xqWorks[1]];
      }
      if (args.platform === 'xq') return [xqWorks[0]];
      if (args.platform === 'dy' && args.track === 'hot' && !this.hotReady) return [];
      return args.platform === 'dy' ? ['/video/123456'] : [xhsWorks[0]];
    }
    if (fn === datedReview) return this.xhsReloadDelay === null || !this.address.endsWith(xhsWorks[0]);
    if (fn === approvedHotAuthor) return args.authors.length > 0;
    if ((this.forumWork || this.delayedCommentPlatform || this.fixedXueqiu || this.thsTargets || this.xqSearch) &&
        args === '[aria-label="展开评论"]') return false;
    assert.fail('Unexpected evaluation in navigation replay');
  }

  async click(selector) {
    const title = selector.match(/^loc=css:\.common_post \.title\.title__normal >> nth=(\d+)$/);
    if (title) {
      assert.equal(this.address,thsFeed);
      const target = this.thsTargets[Number(title[1])];
      assert.ok(target);
      this.address = target;
      this.thsOpened.push(target);
      this.thsReady = false;
      return {};
    }
    const path = selector.match(/a\[href\*="([^"]+)"\]/)?.[1];
    assert.ok(path, 'Only the selected synthetic work may be opened');
    if (this.xhsReloadDelay !== null && path === xhsWorks[1]) {
      assert.ok(this.xhsReloadReady);
      assert.ok(selector.endsWith('nth=2'));
    }
    this.opened.push(path);
    this.address = new URL(path, this.address).href;
    return {};
  }

  async waitForFunction(fn,args,opts) {
    if (fn === discoverWorks && args.platform === 'xq' && args.query) {
      assert.equal(args.readyOnly,true);
      assert.ok(opts.timeout > 0 && opts.timeout <= 2800);
      assert.deepEqual(args.excludePaths,xqWorks);
      this.xqSearchActions.push('wait_for_new_links');
      if (this.xqSearch === 'unchanged') {
        this.clock.value += opts.timeout;
        throw Error('Search results timed out');
      }
      this.clock.value += 1000;
      this.xqResultsReady = true;
      return true;
    }
    if (fn === discoverWorks && args.platform === 'xq' && this.xqSearch === 'empty_timeline') {
      assert.equal(args.readyOnly,true);
      assert.ok(opts.timeout > 0 && opts.timeout <= 6500);
      this.xqSearchActions.push('wait_for_timeline');
      this.clock.value += opts.timeout;
      throw Error('Empty stock timeline timed out');
    }
    if (fn === xueqiuSearchReady) {
      assert.equal(args.query,'复盘');
      this.xqSearchActions.push('await_results');
      if (this.xqSearch === 'no_marker') throw Error('Search confirmation timed out');
      return true;
    }
    if (this.thsTargets && (args === thsArticle || this.address.startsWith(thsArticle))) {
      if (args === thsArticle) {
        assert.ok(opts.timeout <= 3200);
        const location = new URL(this.address);
        const result = runInNewContext(`(${fn.toString()})(args)`,{location,args});
        if (!result) throw Error('Article navigation timed out');
      } else if (args === undefined) {
        assert.ok(opts.timeout >= 4500 && opts.timeout <= 6500);
        this.clock.value += 4500;
        this.thsReady = true;
      }
    }
    if (fn === discoverWorks && args.targetPath === xhsWorks[1] && this.xhsReloadDelay !== null) {
      assert.equal(args.readyOnly,true);
      assert.ok(opts.timeout <= 6500);
      if (this.xhsReloadDelay > opts.timeout) {
        this.clock.value += opts.timeout;
        throw Error('Matching work link timed out');
      }
      this.clock.value += this.xhsReloadDelay;
      this.xhsReloadReady = true;
    }
    if (!this.forumReady && fn === discoverWorks && args.platform === 'em') {
      assert.equal(args.readyOnly,true);
      assert.ok(opts.timeout >= 17000 && opts.timeout <= 22000);
      this.clock.value += 17000;
      this.forumReady = true;
    }
    if (this.delayedHot && fn === discoverWorks && args.platform === 'dy' && args.track === 'hot') {
      assert.equal(args.readyOnly,true);
      assert.ok(opts.timeout >= 4500);
      this.clock.value += 4500;
      this.hotReady = true;
    }
    const delayedWork = this.delayedCommentPlatform === 'xq' ? xqWorks[0] : this.forumWork;
    if (this.delayedCommentPlatform && args === undefined && this.address.endsWith(delayedWork)) {
      assert.ok(opts.timeout >= 4500);
      this.clock.value += 4500;
      this.commentsReady = true;
    }
    return true;
  }
}

async function replay(options, configuredPlatforms=platforms) {
  const clock = {value: Date.parse(date + 'T20:30:00+08:00')};
  const page = new FakePage({...options, clock});
  const task = {
    handoffs: 0, finishes: 0,
    page(label) { assert.equal(label, 'p1'); return page; },
    async handOff() { this.handoffs++; },
    async finish(args) { assert.deepEqual(args, {keep: []}); this.finishes++; },
  };
  const originals = {clock: Date.now, spaces: globalThis.listTaskSpaces, task: globalThis.taskSpace, fetch: globalThis.fetch};
  try {
    Date.now = () => clock.value;
    globalThis.listTaskSpaces = async () => [];
    globalThis.taskSpace = async () => task;
    globalThis.fetch = async () => assert.fail('Offline navigation replay attempted a network request');
    const result = await readPlatforms({date, platforms:configuredPlatforms});
    return {result, page, task};
  } finally {
    Date.now = originals.clock;
    globalThis.listTaskSpaces = originals.spaces;
    globalThis.taskSpace = originals.task;
    globalThis.fetch = originals.fetch;
  }
}

test('all seven tracks retry the same seed with bounded time and survive an earlier platform timeout', async () => {
  const discussion = new URL(xqWorks[0],platforms.xq.seeds[0]).href;
  const {result, page, task} = await replay({
    fail: (address, attempt) => address !== discussion && (attempt === 1 || address === platforms.em.seeds[0]),
  });
  const seedVisits = new Map(page.navigations);
  assert.deepEqual(seedVisits.get(discussion),[15000]);
  seedVisits.delete(discussion);
  assert.equal(seedVisits.size, 7);
  const community = new Set([...platforms.em.seeds, ...platforms.xq.seeds, ...platforms.ths.seeds]);
  for (const [seed, calls] of seedVisits) assert.deepEqual(calls, [community.has(seed) ? 20000 : 8500, 14000], seed);
  assert.equal(result.em.status, 'timeout');
  assert.equal(result.em.trackDetails.community.stage, 'seed_navigation');
  for (const [platform, report] of Object.entries(result)) {
    for (const detail of Object.values(report.trackDetails)) assert.equal(detail.navigationRetries, 1);
    if (platform !== 'em') {
      assert.equal(report.status, 'ok', platform);
      assert.ok(report.comments.length > 0, platform);
    }
  }
  assert.equal(task.handoffs, 0);
  assert.equal(task.finishes, 1);
});

test('a slow community entrance can finish one navigation and reach comments', async () => {
  const seed = platforms.em.seeds[0];
  const {result, page} = await replay({fail: () => false, latency: address => address === seed ? 17500 : 0});
  assert.deepEqual(page.navigations.get(seed), [20000]);
  assert.equal(result.em.status, 'ok');
  assert.equal(result.em.trackDetails.community.navigationRetries, 0);
  assert.equal(result.em.trackDetails.community.inWindow, 1);
});

test('a social search waits for matching work cards within its track deadline', async () => {
  const {result} = await replay({fail: () => false, delayedHot:true});
  assert.equal(result.dy.trackStatus.hot,'ok');
  assert.equal(result.dy.trackDetails.hot.links,1);
  assert.ok(result.dy.comments.some(comment=>comment.track === 'hot'));
});

test('a reloaded XHS search waits for the previously selected card and uses its visible link', async () => {
  const {result, page} = await replay({fail: () => false, xhsReloadDelay:4300});
  const hot = result.xhs.trackDetails.hot;
  assert.equal(hot.works,2);
  assert.equal(hot.workDateRejected,1);
  assert.equal(hot.inWindow,1);
  assert.equal(hot.workLinkTimeouts,0);
  assert.ok(page.opened.includes(xhsWorks[1]));
});

test('a missing XHS card is never opened and retains the previous work rejection', async () => {
  const {result, page} = await replay({fail: () => false, xhsReloadDelay:9000});
  const hot = result.xhs.trackDetails.hot;
  assert.equal(result.xhs.trackStatus.hot,'timeout');
  assert.equal(hot.stage,'work_link');
  assert.equal(hot.works,1);
  assert.equal(hot.workDateRejected,1);
  assert.equal(hot.workLinkTimeouts,1);
  assert.ok(!page.opened.includes(xhsWorks[1]));
});

test('a replaced XHS card can use an unvisited work from the same approved search', async () => {
  const {result,page} = await replay({fail:() => false,xhsReloadDelay:9000,changedXhsResults:true});
  const hot = result.xhs.trackDetails.hot;
  assert.equal(result.xhs.trackStatus.hot,'ok');
  assert.equal(hot.works,2);
  assert.equal(hot.inWindow,1);
  assert.equal(hot.workDateRejected,1);
  assert.equal(hot.workLinkTimeouts,1);
  assert.equal(hot.workLinkReplacements,1);
  assert.ok(!page.opened.includes(xhsWorks[1]));
  assert.equal(page.opened.filter(path => path === freshXhsWork).length,1);
});

test('a selected social path prefers a visible first-party work over hidden and misleading matches', () => {
  const host = 'https://www.xiaohongshu.com';
  const path = xhsWorks[1];
  const card = {innerText:'A股复盘',querySelector:()=>null};
  const anchor = (href,visible=true) => ({href,getClientRects:()=>visible?[1]:[],
    closest: selector => selector.startsWith('[hidden]') ? null : card, querySelector:()=>null});
  const anchors = [anchor(host+path,false),anchor('https://example.invalid'+path),
    anchor(host+'/redirect?target='+path),anchor(host+path+'?synthetic=1')];
  const result = runInNewContext(`(${discoverWorks.toString()})(args)`, {
    URL,location:new URL(host),args:{platform:'xhs',track:'hot',targetPath:path},
    document:{querySelectorAll: selector => { assert.equal(selector,'a[href*="'+path+'"]'); return anchors; }},
  });
  assert.equal(result,3);
});

test('a discovered public community article can open with its own navigation budget', async () => {
  const forumWork = '/news,zssh000001,123456.html';
  const destination = new URL(forumWork, platforms.em.seeds[0]).href;
  const {result, page} = await replay({fail: () => false, forumWork,
    latency: address => address === destination ? 7000 : 0});
  assert.deepEqual(page.navigations.get(destination), [15000]);
  assert.equal(result.em.status, 'ok');
  assert.equal(result.em.trackDetails.community.works, 1);
  assert.equal(result.em.comments.length, 1);
});

test('a committed document can provide links and comments while embedded resources stall', async () => {
  const {result, page} = await replay({fail: () => false, stalledLoad:true, delayedForum:true,
    forumWork:'/news,zssh000001,123456.html'});
  assert.equal(page.navigations.get(platforms.em.seeds[0]).length, 1);
  assert.equal(result.em.trackDetails.community.works, 1);
  assert.equal(result.em.trackDetails.community.inWindow, 1);
  assert.equal(result.dy.trackDetails.hot.inWindow, 1);
  assert.equal(result.xhs.trackDetails.kol.inWindow, 1);
});

for (const platform of ['xq','em']) {
  test('a selected ' + platform + ' discussion waits for delayed comment rows', async () => {
    const {result} = await replay({fail: () => false, delayedCommentPlatform:platform,
      forumWork:platform === 'em' ? '/news,zssh000001,123456.html' : null});
    assert.equal(result[platform].trackDetails.community.works, 1);
    assert.equal(result[platform].trackDetails.community.inWindow, 1);
  });
}

test('a fixed Xueqiu post does not seed a crawl or repeat in the stock timeline', async () => {
  const fixed = 'https://xueqiu.com'+xqWorks[0];
  const list = platforms.xq.seeds[0];
  const {result,page} = await replay({fail:() => false,fixedXueqiu:true}, {
    ...platforms,xq:{seeds:[fixed,list]},
  });
  assert.deepEqual(page.xueqiuDiscoveredAt,[list]);
  assert.equal(page.navigations.get(fixed).length,1);
  assert.ok(!page.navigations.has(fixed+'/'));
  assert.ok(page.navigations.has(new URL(xqWorks[1],list).href));
  assert.equal(result.xq.trackDetails.community.works,2);
  assert.equal(result.xq.trackDetails.community.inWindow,1);
  assert.equal(result.xq.trackDetails.community.beforeSessionDate,2);
});

test('confirmed Xueqiu search prioritizes up to three new posts and still reads original discussions', async () => {
  const {result,page} = await replay({fail:() => false,xqSearch:'changed'});
  const track = result.xq.trackDetails.community;
  assert.deepEqual(page.xqSearchActions,['visible','复盘','Enter','await_results','filtered_links']);
  const visits = [...page.navigations].filter(([address]) =>
    new URL(address).hostname === 'xueqiu.com' && /^\/\d+\/\d+$/.test(new URL(address).pathname));
  assert.deepEqual(visits.map(([address]) => new URL(address).pathname),[...xqSearchWorks.slice(0,3),...xqWorks]);
  assert.ok(visits.every(([,calls]) => calls.length === 1));
  assert.equal(track.searchCandidates,4);
  assert.equal(track.inWindow,1);
  assert.deepEqual(result.xq.comments.map(row => row.text),
    [xqSearchWorks[0],xqWorks[1]].map(path => '详情页复盘评论 '+path));
});

test('an empty Xueqiu timeline leaves enough time for the confirmed native search', async () => {
  const {result,page} = await replay({fail:() => false,xqSearch:'empty_timeline',
    latency:address => address === platforms.xq.seeds[0] ? 8000 : 0});
  assert.deepEqual(page.xqSearchActions,['wait_for_timeline','visible','复盘','Enter','await_results','filtered_links']);
  const track = result.xq.trackDetails.community;
  assert.equal(track.searchCandidates,2);
  assert.equal(track.works,2);
  assert.equal(track.inWindow,1);
  assert.deepEqual(result.xq.comments.map(row=>row.text),['详情页复盘评论 '+xqSearchWorks[0]]);
});

test('Xueqiu waits for new discussion links after the search marker appears', async () => {
  const {result,page} = await replay({fail:() => false,xqSearch:'delayed_results'});
  assert.deepEqual(page.xqSearchActions,
    ['visible','复盘','Enter','await_results','filtered_links','wait_for_new_links','filtered_links']);
  assert.equal(result.xq.trackDetails.community.searchCandidates,4);
  assert.ok(page.navigations.has(new URL(xqSearchWorks[0],platforms.xq.seeds[0]).href));
  assert.equal(result.xq.comments[0].text,'详情页复盘评论 '+xqSearchWorks[0]);
});

for (const state of ['no_marker','press_timeout','unchanged']) {
  test('Xueqiu preserves the stock timeline when search returns '+state, async () => {
    const {page,result} = await replay({fail:() => false,xqSearch:state});
    const track = result.xq.trackDetails.community;
    assert.equal(track.searchCandidates ?? 0,0);
    assert.equal(result.xq.trackStatus.community,'ok');
    assert.equal(track.works,2);
    assert.deepEqual(result.xq.comments.map(row=>row.text),['详情页复盘评论 '+xqWorks[1]]);
    assert.ok(xqSearchWorks.every(path => !page.navigations.has(new URL(path,platforms.xq.seeds[0]).href)));
    assert.deepEqual(page.xqSearchActions.slice(0,3),['visible','复盘','Enter']);
    assert.equal(page.xqSearchActions.includes('filtered_links'),state === 'unchanged');
  });
}

test('Xueqiu search requires the visible native result marker, original stock and submitted text', () => {
  const field = {value:'复盘',getClientRects:()=>[1],closest:()=>null};
  const marker = {innerText:'返回查看全部',getClientRects:()=>[1],closest:()=>null};
  const context = {options:{query:'复盘'},location:new URL(platforms.xq.seeds[0]),
    getComputedStyle:node=>({visibility:node.visibility || 'visible'}),
    document:{querySelector:s=>s === xqSearchInput.slice(8) ? field : null,
      querySelectorAll:s=>s === 'a' ? [marker] : []}};
  const ready = () => runInNewContext(`(${xueqiuSearchReady.toString()})(options)`,context);
  assert.equal(ready(),true);
  field.value = '其他';
  assert.equal(ready(),false);
  field.value = '复盘';
  marker.innerText = '查看全部讨论';
  assert.equal(ready(),false);
  marker.innerText = '返回查看全部';
  marker.visibility = 'hidden';
  assert.equal(ready(),false);
  marker.visibility = 'visible';
  context.location = new URL('https://xueqiu.com/S/SZ399006');
  assert.equal(ready(),false);
});

test('Xueqiu search admits only visible first-party time links owned by matching discussion cards', () => {
  const origin = 'https://xueqiu.com';
  const candidates = [
    {title:'今日复盘'}, {title:'无关题目'}, {title:'未链接的复盘',ownTime:false}, {title:'复盘',noCard:true},
    {title:'复盘',hostname:'example.invalid'}, {title:'复盘',ariaHidden:true}, {title:'复盘',visibility:'hidden'},
  ];
  const anchors = candidates.map(({title,ownTime=true,noCard,hostname,ariaHidden,visibility},index) => {
    const card = {innerText:title,querySelectorAll:()=>[]};
    return {href:(hostname ? 'https://'+hostname : origin)+'/123/'+(450+index),getClientRects:()=>[1],
      closest:selector => selector === '.timeline__item' ? (noCard ? null : card) :
        (selector.includes('aria-hidden') && ariaHidden ? card : null),
      matches:selector => selector === 'a.date-and-source' && ownTime,visibility};
  });
  const options = {platform:'xq',track:'community',query:'复盘',date,now:Date.parse(date+'T20:15:00+08:00')};
  const context = {options,URL,location:new URL(platforms.xq.seeds[0]),document:{querySelectorAll:()=>anchors},
    getComputedStyle:node=>({visibility:node.visibility || 'visible'})};
  const paths = runInNewContext(`(${discoverWorks.toString()})(options)`,context);
  assert.deepEqual(Array.from(paths),['/123/450']);
  const waiting = {...context,options:{...options,excludePaths:['/123/450/'],readyOnly:true}};
  assert.equal(runInNewContext(`(${discoverWorks.toString()})(options)`,waiting),false);
});

test('stock bar reply counts prioritize readable discussions without discarding unknown rows', () => {
  const counts = [null, '0', '3', '0', '2', '0', '0', '0', '1'];
  const origin = 'https://guba.eastmoney.com';
  const stockBarPath = i => `/news,zssh000001,${i + 1}.html`;
  const anchors = counts.map((count, i) => ({
    href: origin + stockBarPath(i), getClientRects: () => [1],
    closest: selector => selector === 'tr.listitem' && count !== null
      ? {querySelector: name => name === '.reply' ? {textContent: count} : null} : null,
  }));
  const selected = runInNewContext(`(${discoverWorks.toString()})({platform:'em',track:'community'})`, {
    URL, location: new URL(origin), document: {querySelectorAll: () => anchors},
  });
  assert.deepEqual(Array.from(selected), [2, 4, 8, 0, 1, 3].map(stockBarPath));
});

test('Xueqiu tries same-day publications before unknown posts without relying on edits or foreign links', () => {
  const origin = 'https://xueqiu.com';
  const path = i => `/123/${456+i}`;
  const labels = ['昨天 19:05','修改于今天 18:30','11-24 23:59','今天 16:30','今天 17:15',
    null,'11-24 17:30 · 来自网页','11-23 19:10','9分钟前'];
  const anchors = labels.map((label,i) => {
    const card = {querySelectorAll: () => label ? [timeLink] : []};
    const closest = selector => selector === '.timeline__item' ? card : null;
    const timeOrigin = i === 4 ? 'https://example.com' : origin;
    const timeLink = {href:timeOrigin + path(i === 3 ? i+10 : i),innerText:label,
      getClientRects:() => [1],closest};
    return {href:origin + path(i),getClientRects:() => [1],closest};
  });
  const options = {platform:'xq',track:'community',date:'2026-11-24',now:Date.parse('2026-11-24T20:15:00+08:00')};
  const context = {URL,location:new URL(origin),document:{querySelectorAll:() => anchors}};
  const selected = runInNewContext(`(${discoverWorks.toString()})(options)`,{...context,options});
  assert.deepEqual(Array.from(selected),[6,8,0,1,2,3].map(path));
  options.date = '2026-11-23';
  const historical = runInNewContext(`(${discoverWorks.toString()})(options)`,{...context,options});
  assert.deepEqual(Array.from(historical),[0,1,2,3,4,5].map(path));
});

test('THS follows visible cards to dated replies and skips duplicate details and off-site destinations', async () => {
  const first = thsArticle+'?contentId=offline_a';
  const second = thsArticle+'?contentId=offline_b';
  const targets = [first,first,'https://example.test/lgt/article_detail/index.html?contentId=offline_c',
    'https://mp.10jqka.com.cn/other?contentId=offline_d',second];
  const {result,page,task} = await replay({fail:()=>false,thsTargets:targets},
    {...platforms,ths:{seeds:[thsFeed]}});
  assert.deepEqual(page.thsOpened,targets);
  assert.equal(page.navigations.get(thsFeed).length,5);
  assert.equal(result.ths.status,'ok');
  assert.equal(result.ths.trackDetails.community.works,2);
  assert.deepEqual(result.ths.comments.map(item=>item.text),['离线同花顺讨论 offline_a','离线同花顺讨论 offline_b']);
  assert.equal(task.handoffs,0);
});

test('THS hands off if a visible discussion opens platform sign-in', async () => {
  const passport = 'https://passport.10jqka.com.cn/login';
  const {result,page,task} = await replay({fail:()=>false,thsTargets:[passport]},
    {...platforms,ths:{seeds:[thsFeed]}});
  assert.equal(result.ths.status,'login_required');
  assert.deepEqual(result.ths.comments,[]);
  assert.deepEqual(page.thsOpened,[passport]);
  assert.equal(task.handoffs,1);
  assert.equal(task.finishes,0);
});

for (const status of ['login_required', 'captcha_required']) {
  test(status + ' hands off without losing the preceding sample or visiting later platforms', async () => {
    const {result, page, task} = await replay({fail: () => false, challenge: {platform: 'xq', status}});
    assert.equal(result.em.status, 'ok');
    assert.equal(result.em.comments[0].time, '19:20');
    assert.equal(result.xq.status, status);
    assert.equal(result.xq.trackStatus.community, status);
    assert.deepEqual([...page.navigations.keys()], [platforms.em.seeds[0], platforms.xq.seeds[0]]);
    assert.equal(result.ths.status, 'unavailable');
    assert.equal(task.handoffs, 1);
    assert.equal(task.finishes, 0);
  });
}
