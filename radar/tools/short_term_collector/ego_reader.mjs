/* Local Ego Lite module. Only content links and the comment panel are opened. */
const HOSTS = {
  em: ['guba.eastmoney.com'], xq: ['xueqiu.com', 'www.xueqiu.com'],
  ths: ['t.10jqka.com.cn', 'tgb.10jqka.com.cn', 'bbs.10jqka.com.cn', 'stock.10jqka.com.cn'],
  dy: ['www.douyin.com', 'douyin.com'],
  xhs: ['www.xiaohongshu.com', 'xiaohongshu.com'],
};
const PLATFORMS = Object.keys(HOSTS);
const LIMIT_PER_TRACK = 2;
const MAX_COMMENTS = 20;
const COMMENT_COUNTS = ['rows','dated','inWindow','missingTimestamp','beforeSessionDate',
  'beforeWindow','afterWindow','overlapsWindow'];
const THS_FEED = 'https://t.10jqka.com.cn/m/guba/1A0001/';
const THS_ARTICLE = 'https://mp.10jqka.com.cn/lgt/article_detail/index.html';
const THS_TITLES = '.common_post .title.title__normal';
const DY_COMMENT_BUTTONS = '[data-e2e="video-player-comment"],[data-e2e="feed-comment-icon"]';

function safeUrl(platform, address) {
  try {
    const url = new URL(address);
    const thsArticle = platform === 'ths' && url.origin+url.pathname===THS_ARTICLE;
    return url.protocol === 'https:' && !url.username && !url.password && !url.port &&
      (HOSTS[platform].includes(url.hostname) || thsArticle) ? url : null;
  } catch {
    return null;
  }
}

// This complete function is evaluated inside the visible web page. The same
// export can be run on saved HTML without Ego, credentials or network access.
export function extractComments({platform, date, now = Date.now(), track = 'community', gateOnly = false}) {
  const profiles = {
    em: ['.reply_item,.reply-item,.replyListItem', '.reply_text,.reply-content,.reply_content,.shortntxt,.reply_title_span',
      'time,.reply_time,.reply-time,.publish_time,.pubtime', '.reply_like,.like_count,.likemodule'],
    xq: ['.comment__item,.comment-item', '.comment__item__main > p,.comment__item__text,.comment__text,.comment-content',
      'time,.comment__item__main__hd > .time,.comment__item__time,.comment__time,.comment__item__info .time',
      '.comment__item__like,.like-count'],
    ths: ['.comment-item,.comment_item,.reply-item,.cmt-item,.comment_domestic .discuss_card',
      '.comment-content,.reply-content,.cmt-text,.comment_text,.discuss_card__right > .content-contain .content > .text',
      'time,.comment-time,.cmt-time,.reply-time,.operate__time', '.like-count,.praise-count,.operate__likes'],
    dy: ['[data-e2e="comment-level-1"],[data-e2e="comment-level-2"],[data-e2e="comment-item"]',
      '[data-e2e="comment-content"],.comment-content,[class*="commentText"]',
      'time,[data-e2e="comment-time"],.comment-time,[class*="commentTime"]',
      '[data-e2e="comment-like-count"],[data-e2e="comment-like"]'],
    xhs: ['.comment-item,.sub-comment-item', '.content .note-text,.content .content-text,.comment-content',
      'time,.info .date,.date,.comment-time', '.like-wrapper .count,.like-count'],
  };
  const visible = e => !!(e && e.getClientRects().length && !e.closest('[hidden],[aria-hidden="true"]') &&
    getComputedStyle(e).visibility !== 'hidden');
  const challenge = Array.from(document.querySelectorAll(
    '[role="dialog"],.login-container,.login-mask,[class*="captcha"],[id*="captcha"],iframe[title],h1,title'
  )).filter(e => e.tagName === 'TITLE' || visible(e)).map(e =>
    (e.innerText || e.textContent || '') + ' ' + (e.getAttribute('title') || '')).join('\n');
  const gate = /验证码|安全验证|人机验证|滑块验证|完成验证后|请验证身份/.test(challenge) ? 'captcha_required' :
    /扫码登录|登录后查看|登录后继续|手机号登录|登录后可查看|请先登录/.test(challenge) ? 'login_required' : null;
  if (gate) return {status:gate, comments:[]};
  if (gateOnly) return {status:'empty',comments:[]};
  if (!profiles[platform]) return {status:'unavailable', comments:[]};
  const [rowSelector, bodySelector, timeSelector, likesSelector] = profiles[platform];
  const observed = typeof now === 'number' ? now : Date.parse(now);
  const inChina = ms => new Date(ms + 8 * 3600000).toISOString().slice(0, 16);
  const dateToday = inChina(observed).slice(0,10);
  const dayStart = Date.parse(date + 'T00:00:00+08:00');
  const start = Date.parse(date + (['dy','xhs'].includes(platform) ? 'T18:00:00+08:00' : 'T15:00:00+08:00'));
  const end = Math.min(observed, Date.parse(date + 'T20:15:59.999+08:00'));
  // Relative labels have rounding uncertainty. Accept only intervals entirely
  // within the requested research window, even near midnight or the cutoff.
  function moment(input) {
    const s = String(input || '').trim().replace(/^(?:发布时间|发布于|发表于|评论于|回复于)[\s:：]*/u,'');
    let lo, hi;
    if (/^\d{10}(?:\d{3})?$/.test(s)) {
      lo = hi = Number(s) * (s.length === 10 ? 1000 : 1);
    } else if (/^\d{4}-\d\d-\d\dT.*(?:Z|[+-]\d\d:?\d\d)$/i.test(s)) {
      lo = hi = Date.parse(s);
    } else {
      let match = s.match(/^(?:(\d{4})[-/.年])?(\d{1,2})[-/.月](\d{1,2})日?[T\s]+(\d{1,2}):(\d\d)(?::(\d\d))?/);
      if (match) {
        const [, year, month, day, h, m, sec = '00'] = match;
        const y = year || dateToday.slice(0,4);
        const literal = [y,month.padStart(2,'0'),day.padStart(2,'0')].join('-');
        lo = hi = Date.parse(literal + 'T' + h.padStart(2,'0') + ':' + m + ':' + sec + '+08:00');
        if (!Number.isFinite(lo) || inChina(lo).slice(0,10) !== literal) return null;
      } else if ((match = s.match(/^(今天|今日|昨天)\s*(\d{1,2}):(\d\d)/))) {
        const d = inChina(observed - (match[1] === '昨天' ? 86400000 : 0)).slice(0,10);
        lo = hi = Date.parse(d+'T'+match[2].padStart(2,'0')+':'+match[3]+':00+08:00');
      } else if ((match = s.match(/^(\d+)\s*(秒|分钟|小时)前/))) {
        const unit = {秒:1000, 分钟:60000, 小时:3600000}[match[2]];
        hi = observed - Number(match[1])*unit;
        lo = hi-unit+1;
      } else if (/^刚刚(?:\s|$)/.test(s)) {
        hi = observed; lo = hi - 60000 + 1;
      }
    }
    return Number.isFinite(lo) && Number.isFinite(hi) ? {lo,hi} : null;
  }
  const comments = [], seen = new Set();
  const counts = {rows:0, dated:0, inWindow:0, missingTimestamp:0, beforeSessionDate:0,
    beforeWindow:0, afterWindow:0, overlapsWindow:0};
  for (const row of document.querySelectorAll(rowSelector)) {
    if (!visible(row)) continue;
    const slide = platform === 'dy' ? row.closest('.slider-video') : null;
    if (slide) {
      const rect = slide.getBoundingClientRect();
      if (rect.top > innerHeight/2 || rect.bottom <= innerHeight/2 || rect.left > innerWidth/2 || rect.right <= innerWidth/2) continue;
    }
    counts.rows++;
    const own = selector => Array.from(row.querySelectorAll(selector)).find(
      el => visible(el) && el.closest(rowSelector) === row);
    const content = own(bodySelector);
    const clock = own(timeSelector);
    if (!content) continue;
    const rawTime = clock ? [clock.getAttribute('datetime'), clock.getAttribute('data-time'),
      clock.getAttribute('title'), clock.innerText].filter(Boolean) : [];
    const time = rawTime.map(moment).find(Boolean);
    if (!time) {
      counts.missingTimestamp++;
      continue;
    }
    counts.dated++;
    if (!(time.lo >= start && time.hi <= end)) {
      if (time.hi < dayStart) counts.beforeSessionDate++;
      else if (time.hi < start) counts.beforeWindow++;
      else if (time.lo > end) counts.afterWindow++;
      else counts.overlapsWindow++;
      continue;
    }
    counts.inWindow++;
    const stamp = inChina(time.hi);
    // Isolate the comment body. A nested author, handle or profile element
    // is never part of the returned observation.
    const clone = content.cloneNode(true);
    clone.querySelectorAll('script,style,time,.author,.username,.user-name,.nickname,.item_reuser,[data-e2e="comment-user-name"]')
      .forEach(node => node.remove());
    const text = (clone.textContent || '').trim().replace(/[@＠][^\s，。！？、；）)]+/gu, '匿名用户');
    if (!text || text.length > 600) continue;
    const key = stamp + '\n' + text;
    if (seen.has(key)) continue;
    seen.add(key);
    const item = {text, date:stamp.slice(0,10), time:stamp.slice(11,16), track};
    const like = own(likesSelector)?.innerText.trim().replaceAll(',','').match(/^(\d+(?:\.\d+)?)\s*(万)?(?:\s*赞)?$/);
    if (like) item.likes = Math.round(Number(like[1]) * (like[2] ? 10000 : 1));
    comments.push(item);
    if (comments.length >= 20) break;
  }
  return {status:comments.length ? 'ok' : 'empty', comments, counts, truncated:comments.length >= 20};
}

// A new comment on an old video is not evidence about tonight's review.
// Read the visible work's own publication date, outside all comment nodes.
export function datedReview({platform,date,now,readyOnly=false}) {
  const clock = typeof now === 'number' ? now : Date.parse(now);
  if (!Number.isFinite(clock)) return false;
  const chinaDate = ms => new Date(ms+8*3600000).toISOString().slice(0,10);
  const title = platform === 'dy' ? '[data-e2e="video-desc"],[data-e2e="detail-video-desc"],.video-info-detail h1' :
    '#noteContainer #detail-title,#noteContainer .note-content .desc,.note-detail-mask .note-content';
  const dates = platform === 'dy' ? '[data-e2e="video-publish-time"],[data-e2e="video-create-time"],.video-info-detail .time,.video-info-detail time' :
    '#noteContainer .note-content .date,.note-detail-mask .note-content .date,#noteContainer .note-content time,.note-detail-mask .note-content time';
  // Douyin renders neighboring videos outside the viewport, including their metadata.
  const slides = platform === 'dy' ? [...document.querySelectorAll('.slider-video')] : [];
  const active = slides.filter(slide => {
    const {top,bottom,left,right} = slide.getBoundingClientRect();
    return top <= innerHeight/2 && bottom > innerHeight/2 && left <= innerWidth/2 && right > innerWidth/2 &&
      !slide.closest('[hidden],[aria-hidden="true"]') && getComputedStyle(slide).visibility !== 'hidden';
  });
  if (slides.length && active.length !== 1) return false;
  const scope = active[0] || document;
  const shown = s => Array.from(scope.querySelectorAll(s)).filter(e => e.getClientRects().length &&
    getComputedStyle(e).visibility !== 'hidden' &&
    !e.closest('.comment-item,.sub-comment-item,[data-e2e="comment-level-1"],[data-e2e="comment-level-2"],'+
      '[data-e2e="comment-item"],[aria-hidden="true"],[hidden]'));
  const subject = shown(title).map(e=>e.innerText).join(' ');
  const clocks = shown(dates);
  if (readyOnly) return Boolean(subject.trim() && clocks.length);
  if (!/复盘|收盘|收评|盘后|大盘|A股|涨停|连板|龙虎榜/iu.test(subject)) return false;
  const published = /^(?:发布于|发表于|发布时间)\s*[：:]?\s*/u;
  const edited = /^(?:最后\s*)?(?:编辑|修改|更新)(?:于|时间|\s|[：:]|$)/u;
  const today = chinaDate(clock);
  const validDay = key => {
    const midnight = Date.parse(key+'T00:00:00+08:00');
    return Number.isFinite(midnight) && chinaDate(midnight) === key;
  };
  function wallDay(key, suffix) {
    if (!validDay(key)) return false;
    const text = suffix.trimStart();
    const time = text.match(/^T?(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d{1,3})?))?(?=$|[\s·])/u);
    if (!time) return /^[T\d]/u.test(text) ? false : key;
    const [,hours,minutes,seconds='00'] = time;
    const stamp = Date.parse(key+'T'+hours.padStart(2,'0')+':'+minutes+':'+seconds+'+08:00');
    return Number.isFinite(stamp) && stamp <= clock && chinaDate(stamp) === key ? key : false;
  }
  function publicationDay(value) {
    if (/^\d{4}-\d{2}-\d{2}T.+(?:Z|[+-]\d{2}:?\d{2})$/iu.test(value)) {
      const stamp = Date.parse(value);
      return validDay(value.slice(0,10)) && Number.isFinite(stamp) && stamp <= clock ? chinaDate(stamp) : false;
    }
    const namedDay = value.match(/^(今天|今日|昨天|昨日)(.*)$/u);
    if (namedDay) {
      const day = namedDay[1] === '昨天' || namedDay[1] === '昨日' ? chinaDate(clock-86400000) : today;
      return wallDay(day,namedDay[2]);
    }
    const relative = value.match(/^(\d+)\s*(秒|分钟|小时)前(?=$|[\s·])/u);
    if (relative || /^刚刚(?=$|[\s·])/u.test(value)) {
      const unit = relative ? {秒:1000,分钟:60000,小时:3600000}[relative[2]] : 60000;
      const hi = relative ? clock-Number(relative[1])*unit : clock;
      const lo = hi-unit+1;
      if (lo < -8.64e15 || !Number.isFinite(lo)) return false;
      return chinaDate(lo) === chinaDate(hi) ? chinaDate(hi) : null;
    }
    const absolute = value.match(/^(?:(\d{4})[-/.年])?(\d{1,2})[-/.月](\d{1,2})日?(?=$|[T\s·])/u);
    if (!absolute) return null;
    const [,year,month,day] = absolute;
    const key = [year||today.slice(0,4),month.padStart(2,'0'),day.padStart(2,'0')].join('-');
    return wallDay(key,value.slice(absolute[0].length));
  }
  let confirmed = false;
  for (const el of clocks) {
    const labels = [el.getAttribute('datetime'),el.getAttribute('title'),el.innerText]
      .map(value => (value || '').trim().replace(/^[·・]\s*/u,'')).filter(Boolean);
    const revision = labels.some(value => edited.test(value));
    for (const value of labels) {
      // An edit label describes its node's unqualified time attributes too.
      if (edited.test(value) || (revision && !published.test(value))) continue;
      const key = publicationDay(value.replace(published,''));
      if (key === null) continue;
      if (key !== date) return false;
      confirmed = true;
    }
  }
  return confirmed;
}

export function approvedHotAuthor({platform,authors}) {
  const selector = {
    dy: '[data-e2e="video-author-name"] a,a[data-e2e="video-author-name"],.video-info-detail .author a,.video-info-detail [class*="author"] a',
    xhs: '#noteContainer .author-container a,.note-detail-mask .author-wrapper a,#noteContainer .author-wrapper a',
  }[platform];
  if (!selector || !authors.length) return false;
  const site = host => host.replace(/^www\./,'');
  const path = url => url.pathname.replace(/\/$/,'');
  const allowed = new Set(authors.map(address => path(new URL(address))));
  const slides = platform === 'dy' ? [...document.querySelectorAll('.slider-video')] : [];
  const active = slides.filter(slide => {
    const {top,bottom,left,right} = slide.getBoundingClientRect();
    return top <= innerHeight/2 && bottom > innerHeight/2 && left <= innerWidth/2 && right > innerWidth/2 &&
      !slide.closest('[hidden],[aria-hidden="true"]') && getComputedStyle(slide).visibility !== 'hidden';
  });
  if (slides.length && active.length !== 1) return false;
  return [...(active[0] || document).querySelectorAll(selector)].some(link => {
    if (!link.getClientRects().length || link.closest('[hidden],[aria-hidden="true"],.comment-item')) return false;
    const author = new URL(link.href,location.href);
    return author.protocol==='https:' && !author.username && !author.password && !author.port &&
      site(author.hostname)===site(location.hostname) && allowed.has(path(author));
  });
}

export function douyinCommentButton(selector) {
  const visible = node => {
    if (!node.getClientRects().length || node.closest('[hidden],[aria-hidden="true"]') ||
        getComputedStyle(node).visibility === 'hidden') return false;
    const {top,bottom,left,right} = node.getBoundingClientRect();
    return top < innerHeight && bottom > 0 && left < innerWidth && right > 0;
  };
  if ([...document.querySelectorAll('[data-e2e="comment-level-1"],[data-e2e="comment-item"],.comment-item')].some(visible)) return -1;
  const hasSlides = document.querySelector('.slider-video');
  const buttons = [...document.querySelectorAll(selector)].flatMap((button,index) => {
    if (!visible(button)) return [];
    if (hasSlides) {
      const rect = button.closest('.slider-video')?.getBoundingClientRect();
      if (!rect || rect.top > innerHeight/2 || rect.bottom <= innerHeight/2 || rect.left > innerWidth/2 || rect.right <= innerWidth/2) return [];
    }
    return [index];
  });
  return buttons.length===1 ? buttons[0] : -1;
}

export function thsDiscussionCards({selector, readyOnly = false, position = 0}) {
  const visible = node => node.getClientRects().length && !node.closest('[hidden],[aria-hidden="true"]') &&
    getComputedStyle(node).visibility !== 'hidden';
  // A preview indicates readable discussion, but only dates in the detail count.
  const cards = [...document.querySelectorAll(selector)].flatMap((title,index) => {
    if (!visible(title)) return [];
    const card = title.closest('.common_post');
    const clock = card.querySelector('.user-introduce')?.innerText.trim().match(/^今天\s*(\d{2}:\d{2})(?!\d)/u)?.[1];
    const preview = [...card.querySelectorAll('.comments__item')].some(visible);
    return [{index,priority:clock && clock > '20:15' ? 2 : preview ? 0 : 1}];
  });
  cards.sort((a,b)=>a.priority-b.priority);
  return readyOnly ? cards.length > position : cards.slice(0,6).map(card=>card.index);
}

// Return public paths, or locate a previously selected path in the current DOM.
// The browser follows the displayed anchor with its own query string.
export function discoverWorks({platform, track, readyOnly = false, targetPath = null, date, query,
  excludePaths = [], now = Date.now()}) {
  const pattern = {
    em:/^\/news,[\w-]+,\d+\.html$/i, xq:/^\/\d+\/\d+\/?$/,
    ths:/^\/(?:pid[_/]\d+|[^/]+\/post\/\d+|(?:discussion|article)\/\d+)(?:\.s?html?)?\/?$/,
    dy:/^\/video\/\d+\/?$/, xhs:/^\/(?:explore|discovery\/item|search_result)\/[a-z\d]{16,32}\/?$/i,
  }[platform];
  const containers = {
    dy:track === 'kol' ? '[data-e2e="user-post-list"],[data-e2e="user-post-list-item"]' :
      '[data-e2e="search-result"],[data-e2e*="search-card"],[class*="search-result"]',
    xhs:track === 'kol' ? '#userPostedFeeds,.user-page .feeds-container,.feeds-tab-container .note-item' :
      '.search-page,.search-layout,.search-result-container,.feeds-container .note-item',
  };
  const financial = /A\s*股|复盘|收评|收盘|大盘|指数|龙虎榜|涨停|股市|板块|题材|连板|盘后|情绪周期/iu;
  const found = new Map();
  const excluded = new Set(excludePaths.map(path => path.replace(/\/$/,'')));
  const creatorPath = platform === 'xhs' && track === 'kol' ? location.pathname.replace(/\/$/,'') : '';
  const xhsCreator = /^\/user\/profile\/[a-f\d]{24}$/i.test(creatorPath);
  const xueqiuTimeline = platform === 'xq' && track === 'community' && date;
  function publishedToday(anchor, path) {
    const card = anchor.closest('.timeline__item');
    if (!card) return false;
    const timeLink = [...card.querySelectorAll('a.date-and-source[href]')].find(link => {
      if (!link.getClientRects().length || link.closest('[hidden],[aria-hidden="true"]') ||
          link.closest('.timeline__item') !== card) return false;
      const url = new URL(link.href, location.href);
      return url.protocol === 'https:' && !url.username && !url.password && !url.port &&
        ['xueqiu.com','www.xueqiu.com'].includes(url.hostname) &&
        url.pathname.replace(/\/$/, '') === path.replace(/\/$/, '');
    });
    const text = timeLink?.innerText.trim().replace(/^(?:发布于|发表于)[\s:：]*/u, '');
    if (!text) return false;
    const chinaDay = ms => new Date(ms + 8 * 3600000).toISOString().slice(0,10);
    const today = chinaDay(now);
    if (date !== today) return false;
    const ago = text.match(/^(\d+)\s*(秒|分钟|小时)前(?=\s|·|$)/u);
    if (ago) {
      const unit = {秒:1000,分钟:60000,小时:3600000}[ago[2]];
      const latest = now - Number(ago[1]) * unit;
      return Number.isFinite(latest) && latest - unit + 1 >= Date.parse(date + 'T00:00:00+08:00');
    }
    const stamp = text.match(/^(今天|今日|(?:(\d{4})[-/.年])?(\d{1,2})[-/.月](\d{1,2})日?)(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?(?=\s|·|$)/u);
    if (!stamp) return false;
    const [,dayLabel,year,month,day,hour,minute,second='00'] = stamp;
    const dayKey = /^(今天|今日)$/.test(dayLabel) ? today :
      [year || today.slice(0,4),month.padStart(2,'0'),day.padStart(2,'0')].join('-');
    return dayKey === date && (hour === undefined ||
      Date.parse(`${dayKey}T${hour.padStart(2,'0')}:${minute}:${second}+08:00`) <= now);
  }
  const selector = targetPath ? 'a[href*="'+targetPath+'"]' : 'a[href]';
  for (const [index,anchor] of document.querySelectorAll(selector).entries()) {
    if (!anchor.getClientRects().length || anchor.closest('[hidden],.advertisement,[data-ad]')) continue;
    if (platform === 'xq' && query && (!anchor.matches('a.date-and-source') ||
        anchor.closest('[aria-hidden="true"]') || getComputedStyle(anchor).visibility !== 'visible' ||
        !anchor.closest('.timeline__item')?.innerText.includes(query))) continue;
    const url = new URL(anchor.href, location.href);
    if (targetPath && url.pathname !== targetPath) continue;
    if (excluded.has(url.pathname.replace(/\/$/,''))) continue;
    const sameXueqiu = platform === 'xq' && ['xueqiu.com','www.xueqiu.com'].includes(location.hostname)
      && ['xueqiu.com','www.xueqiu.com'].includes(url.hostname);
    const xhsProfileNote = xhsCreator && url.pathname.startsWith(creatorPath+'/') &&
      /^[a-f\d]{24}\/?$/i.test(url.pathname.slice(creatorPath.length+1));
    if (url.protocol !== 'https:' || url.username || url.password || url.port ||
        (!sameXueqiu && url.origin !== location.origin) || (!pattern.test(url.pathname) && !xhsProfileNote)) continue;
    let likes = null;
    let replies = null;
    if (containers[platform]) {
      if (!anchor.closest(containers[platform])) continue;
      const card = anchor.closest('.note-item,li,article,[data-e2e*="card"],[data-e2e="user-post-list-item"]')
        || anchor.parentElement;
      const title = [card?.innerText, anchor.title, anchor.querySelector('img')?.alt].join(' ');
      if (!financial.test(title)) continue;
      const text = card?.querySelector('.like-wrapper .count,[data-e2e*="like-count"],.like-count')?.textContent;
      const count = text?.trim().replaceAll(',','').match(/^(\d+(?:\.\d+)?)\s*(万)?$/);
      if (count) likes = Number(count[1]) * (count[2] ? 10000 : 1);
    }
    if (readyOnly) return true;
    if (targetPath) return index;
    if (platform === 'em' && track === 'community') {
      const value = anchor.closest('tr.listitem')?.querySelector('.reply')?.textContent?.trim();
      if (value && /^\d{1,9}$/.test(value)) replies = Number(value);
    }
    const previous = found.get(url.pathname);
    const sameDay = Boolean(previous?.sameDay || (xueqiuTimeline && publishedToday(anchor,url.pathname)));
    found.set(url.pathname, {path:url.pathname, likes, replies:replies ?? previous?.replies ?? null, sameDay});
    if (found.size >= 40) break;
  }
  if (readyOnly) return false;
  if (targetPath) return -1;
  const works = Array.from(found.values());
  // Ordered result links are retained for the platform's popularity search.
  // Where displayed likes exist, prefer the most discussed visible works.
  if (track === 'hot') works.sort((a,b) => (b.likes ?? -1)-(a.likes ?? -1));
  if (platform === 'em' && track === 'community') {
    // The verified 列表「评论」column describes volume, not comment dates.
    const priority = work => work.replies > 0 ? 0 : work.replies === null ? 1 : 2;
    works.sort((a,b) => priority(a)-priority(b));
  }
  if (xueqiuTimeline) works.sort((a,b) => Number(b.sameDay)-Number(a.sameDay));
  // The first result can be a pinned older work. Inspect a bounded shortlist
  // until the collector has found two dated reviews, or the time budget ends.
  return works.slice(0,6).map(work=>work.path);
}

export function xueqiuSearchReady({query}) {
  const visible = el => Boolean(el?.getClientRects().length) && !el.closest('[hidden],[aria-hidden="true"]') &&
    getComputedStyle(el).visibility === 'visible';
  const field = document.querySelector('input[placeholder="搜索该股票相关信息"]');
  return location.pathname.replace(/\/$/,'') === '/S/SH000001' && visible(field) && field.value === query &&
    Array.from(document.querySelectorAll('a')).some(link => visible(link) && link.innerText.trim() === '返回查看全部');
}

function sources(platform, spec) {
  if (platform === 'dy' || platform === 'xhs') {
    const creators = (spec.kol || spec.urls || []).filter(address => {
      const url = safeUrl(platform,address);
      return url && (platform === 'dy' ? /^\/user\/[\w-]+\/?$/ : /^\/user\/profile\/[\w-]+\/?$/).test(url.pathname);
    });
    const tags = (spec.tags || [spec.tag || 'A股复盘']).slice(0,2);
    const hot = tags.map(t => {
      const q = encodeURIComponent('#'+String(t).replace(/^#/,''));
      return platform === 'dy' ? 'https://www.douyin.com/search/'+q+'?type=video&sort_type=1' :
        'https://www.xiaohongshu.com/search_result?keyword='+q+'&type=51&sort=popularity_descending';
    });
    return {kol:creators, hot};
  }
  return {community:(spec.seeds || spec.urls || []).filter(address=>safeUrl(platform,address))};
}

function controlError(error) {
  return /(?:user.control|user.takeover|space.inactive|space.unassigned|not.owned|delegated.to.user)/i
    .test(String(error?.code || '')+' '+String(error?.message || ''));
}

function timedOut(error) {
  return /timeout|timed.out|unresponsive/i.test(String(error?.code)+' '+String(error?.message));
}

function checkDestination(platform, address) {
  const url = new URL(address);
  if ((platform === 'dy' && url.hostname === 'sso.douyin.com') ||
      (platform === 'em' && url.hostname === 'passport2.eastmoney.com') ||
      (platform === 'ths' && url.hostname === 'passport.10jqka.com.cn') ||
      (platform === 'xhs' && ['rednote.com','www.rednote.com'].includes(url.hostname) && url.pathname === '/login')) {
    throw Error('login_required');
  }
  if (!safeUrl(platform,address)) throw Error('off_platform');
  if (/^\/(?:passport\/login|login|signin)(?:\/|$)/i.test(url.pathname)) throw Error('login_required');
}

async function readPlatform(task, page, platform, spec, date) {
  const comments = [], seen = new Set(), tracks = [], trackStatus = {}, trackDetails = {};
  const requested = sources(platform,spec);
  let deadline, detail, truncated=false;
  const budget = max => {
    const left = deadline-Date.now();
    if (left < 1) throw Error('timeout');
    return Math.min(left,max);
  };
  let active = page;
  async function go(url, retry=true, navigationTimeout=8500) {
    if (!safeUrl(platform,url)) throw Error('off_platform');
    detail.stage='seed_navigation';
    try {
      // Embedded resources can stall after the document is usable. The DOM
      // checks below wait for the specific links and comments we need.
      await active.goto(url,{waitUntil:'commit',timeout:budget(navigationTimeout)});
    } catch (error) {
      if (!retry || controlError(error) || !timedOut(error) || deadline-Date.now()<4000) throw error;
      detail.navigationRetries++;
      await active.goto(url,{waitUntil:'commit',timeout:budget(14000)});
    }
    checkDestination(platform,await active.url());
    detail.stage='seed_loaded';
  }
  async function sample(track, include=true) {
    checkDestination(platform,await active.url());
    const payload = await active.evaluate(extractComments,{platform,date,track,now:Date.now(),gateOnly:!include});
    if (['login_required','captcha_required'].includes(payload.status)) throw Error(payload.status);
    if (!include) return 0;
    detail.stage='comment_sample';
    // Repeated snapshots may include the same rows. Keep the largest single-page count.
    for (const name of COMMENT_COUNTS) {
      if (Object.hasOwn(payload.counts || {},name)) {
        detail[name] = Math.max(detail[name] ?? 0,payload.counts[name]);
      }
    }
    if(payload.truncated) truncated=true;
    for (const c of payload.comments) {
      const key = c.date+'|'+c.time+'|'+c.text;
      if (!seen.has(key)) { seen.add(key); comments.push(c); }
    }
    return payload.comments.length;
  }
  async function xueqiuSearch(links, track, discoveryArgs) {
    const field = 'loc=css:input[placeholder="搜索该股票相关信息"]';
    const query = '复盘';
    let loaded = false;
    try {
      await active.waitForSelector(field,{state:'visible',timeout:budget(1200)});
      await active.fill(field,query,{timeout:budget(1200)});
      await active.press(field,'Enter',{timeout:budget(1200)});
      await active.waitForFunction(xueqiuSearchReady,{query},{timeout:budget(4500)});
      loaded = true;
    } catch (error) {
      if (controlError(error)) throw error;
    }
    let results;
    const searchArgs = {...discoveryArgs,query,excludePaths:links};
    try {
      await sample(track,false);
      if (!loaded) return links;
      results = await active.evaluate(discoverWorks,searchArgs);
      if (!results.length) {
        // The search marker can appear before its discussion cards are rendered.
        try {
          await active.waitForFunction(discoverWorks,{...searchArgs,readyOnly:true},{timeout:budget(2800)});
        } catch (error) {
          if (controlError(error) || !timedOut(error)) throw error;
        }
        await sample(track,false);
        if (!await active.evaluate(xueqiuSearchReady,{query})) return links;
        results = await active.evaluate(discoverWorks,searchArgs);
      }
    } catch (error) {
      if (controlError(error) || !timedOut(error)) throw error;
      return links;
    }
    const normalized = path => path.replace(/\/$/,'');
    const known = new Set(links.map(normalized));
    const extra = results.filter(path => {
      const key = normalized(path);
      if (known.has(key)) return false;
      known.add(key);
      return true;
    });
    detail.searchCandidates = Math.max(detail.searchCandidates ?? 0,extra.length);
    return [...extra.slice(0,3),...links].slice(0,6);
  }
  async function readWork(track, discovered=false, thsMobile=false) {
    const panel = '[aria-label="展开评论"]';
    if (track !== 'community') {
      await sample(track,false);
      detail.stage='work_date';
      try {
        await active.waitForFunction(datedReview,{platform,date,now:Date.now(),readyOnly:true},{timeout:budget(3500)});
      } catch (error) { if (controlError(error) || !timedOut(error)) throw error; }
      await sample(track,false);
      if (!await active.evaluate(datedReview,{platform,date,now:Date.now()})) {
        detail.workDateRejected++;
        return 0;
      }
      if (track === 'hot') {
        detail.stage='hot_author';
        const authors = (spec.kol || []).concat(spec.hot_kol || []);
        if (!await active.evaluate(approvedHotAuthor,{platform,authors})) {
          detail.hotAuthorRejected++;
          return 0;
        }
      }
    }
    let count = await sample(track);
    if (!count) {
      if (platform === 'dy') {
        const index = await active.evaluate(douyinCommentButton,DY_COMMENT_BUTTONS);
        if (index >= 0) await active.click('loc=css:'+DY_COMMENT_BUTTONS+' >> nth='+index,
          {label:'查看当前作品评论',timeout:budget(2500)});
      } else {
        const open = await active.evaluate(sel => {
          const items = Array.from(document.querySelectorAll(sel)).filter(e=>e.getClientRects().length);
          return items.length === 1 && !document.querySelector('.comment-item,.reply_item,.comment__item');
        },panel);
        if (open) await active.click(panel,{label:'查看作品评论',timeout:budget(2500)});
      }
      const commentTimeout = discovered && (platform === 'xq' || platform === 'em' || thsMobile) ? 6500 : 1800;
      try {
        await active.waitForFunction(inViewport=>[...document.querySelectorAll(
          '.reply_item,.reply-item,.comment__item,.comment-item,.comment_item,.cmt-item,.comment_domestic .discuss_card,'+
          '[data-e2e="comment-level-1"],[role="dialog"]'
        )].some(node=>{
          if (!inViewport) return true;
          const {top,bottom,left,right} = node.getBoundingClientRect();
          return top < innerHeight && bottom > 0 && left < innerWidth && right > 0 &&
            !node.closest('[hidden],[aria-hidden="true"]') && getComputedStyle(node).visibility !== 'hidden';
        }),platform === 'dy' ? true : undefined,{timeout:budget(commentTimeout)});
      } catch (err) { if (controlError(err)) throw err; }
      count = await sample(track);
    }
    return count;
  }
  for (const [track, urls] of Object.entries(requested)) {
    let matched = 0, worksRead = 0, failed = false, expired = false;
    const xueqiuWorks = new Set();
    const thsWorks = new Set();
    const attemptedSocialWorks = new Set();
    if (!urls.length) { trackStatus[track]='unconfigured'; continue; }
    deadline=Date.now()+(track === 'community' ? 36000 : 26000);
    detail=trackDetails[track]={stage:'configured', navigationRetries:0, links:0, works:0,
      workLinkTimeouts:0, workLinkReplacements:0, workDateRejected:0, hotAuthorRejected:0, rows:0, dated:0, inWindow:0};
    if(urls.length>3) truncated=true;
    const seeds = urls.slice(0,3);
    for (const [seedIndex, seed] of seeds.entries()) {
      try {
        active = page;
        // Give the next approved seed a chance before retrying a dead one.
        const finalSeed = seedIndex === seeds.length - 1;
        await go(seed, finalSeed, track === 'community' && finalSeed ? 20000 : 8500);
        const thsMobile = platform === 'ths' && seed === THS_FEED && await active.url() === THS_FEED;
        let xqIndex = false;
        if (platform === 'xq') {
          const path = new URL(await active.url()).pathname.replace(/\/$/, '');
          xqIndex = path === '/S/SH000001';
          if (/^\/\d+\/\d+$/.test(path)) {
            // A configured discussion supplies its own comments only. Its
            // recommendations and references do not form the stock timeline.
            if (!xueqiuWorks.has(path)) {
              xueqiuWorks.add(path);
              detail.works++;
              matched += await readWork(track,true);
            }
            continue;
          }
        }
        if (track === 'community' && !thsMobile && !xqIndex) {
          const direct = await readWork(track);
          if (direct) { matched+=direct; continue; }
        } else {
          // Check blocking UI without treating any feed-level commentary as a sample.
          await sample(track,false);
        }
        const discovery = thsMobile ? thsDiscussionCards : discoverWorks;
        const discoveryArgs = thsMobile ? {selector:THS_TITLES} : {platform,track,date};
        let links = await active.evaluate(discovery,discoveryArgs);
        if (!links.length) {
          // A community list can populate well after the document commits.
          // Keep time for the next seed except on the final community attempt.
          const linkTimeout = track === 'community' && finalSeed && !xqIndex ? 22000 : 6500;
          try {
            await active.waitForFunction(discovery,{...discoveryArgs,readyOnly:true},
              {timeout:budget(linkTimeout)});
          } catch (err) { if (controlError(err) || !timedOut(err)) throw err; }
          await sample(track,false);
          links = await active.evaluate(discovery,discoveryArgs);
        }
        const communityBase = track === 'community' ? await active.url() : null;
        if (xqIndex && deadline-Date.now() >= 14000) {
          links = await xueqiuSearch(links,track,discoveryArgs);
        }
        detail.links=Math.max(detail.links, links.length);
        if(links.length>=6)truncated=true;
        for (const [index,listedPath] of links.entries()) {
          if (worksRead>=LIMIT_PER_TRACK || Date.now()>=deadline) { truncated=true; break; }
          let path = listedPath;
          if (attemptedSocialWorks.has(path)) continue;
          const xueqiuPath = platform === 'xq' ? path.replace(/\/$/, '') : null;
          if (xueqiuPath && xueqiuWorks.has(xueqiuPath)) continue;
          let preserve=false;
          try {
            if (thsMobile) {
              let titleIndex = listedPath;
              if (index) {
                active = page;
                await go(seed,false);
                await sample(track,false);
                if (await active.url() !== THS_FEED) throw Error('work_feed_changed');
                detail.stage='work_link';
                await active.waitForFunction(thsDiscussionCards,{selector:THS_TITLES,readyOnly:true,position:index},
                  {timeout:budget(6500)});
                titleIndex = (await active.evaluate(thsDiscussionCards,{selector:THS_TITLES}))[index];
              }
              if (!Number.isInteger(titleIndex)) throw Error('work_link_missing');
              detail.stage='work_navigation';
              const receipt = await active.click('loc=css:'+THS_TITLES+' >> nth='+titleIndex,
                {label:'打开同花顺讨论',timeout:budget(2800)});
              if (receipt?.popups?.length) active=task.page(receipt.popups[0].label);
              checkDestination(platform,await active.url());
              try {
                await active.waitForFunction(article=>location.origin+location.pathname===article,
                  THS_ARTICLE,{timeout:budget(3200)});
              } catch (error) {
                if (controlError(error)) throw error;
                await sample(track,false);
                throw error;
              }
              const url = new URL(await active.url());
              checkDestination(platform,url.href);
              const workIds = url.searchParams.getAll('contentId');
              if (url.origin+url.pathname !== THS_ARTICLE || workIds.length !== 1 ||
                  !/^[\w-]{1,80}$/.test(workIds[0])) throw Error('work_identity_missing');
              if (thsWorks.has(workIds[0])) continue;
              thsWorks.add(workIds[0]);
            } else if (communityBase) {
              const work = safeUrl(platform, new URL(path, communityBase).href);
              if (!work) throw Error('off_platform');
              active = page;
              detail.stage='work_navigation';
              await active.goto(work.href, {waitUntil:'commit',timeout:budget(15000)});
            } else {
              attemptedSocialWorks.add(path);
              if (index) {
                active = page;
                await go(seed, false);
                await sample(track,false);
              }
              detail.stage='work_link';
              let target = {platform,track,targetPath:path};
              let anchorIndex = await active.evaluate(discoverWorks,target);
              if (anchorIndex < 0) {
                let linkWaitError;
                try {
                  await active.waitForFunction(discoverWorks,{...target,readyOnly:true},{timeout:budget(6500)});
                } catch (err) {
                  if (controlError(err) || !timedOut(err)) throw err;
                  detail.workLinkTimeouts++;
                  linkWaitError = err;
                }
                await sample(track,false);
                if (linkWaitError) {
                  const visible = await active.evaluate(discoverWorks,{platform,track});
                  const replacement = visible.find(candidate => !attemptedSocialWorks.has(candidate));
                  if (!replacement) throw linkWaitError;
                  path = replacement;
                  target = {platform,track,targetPath:path};
                  attemptedSocialWorks.add(path);
                  detail.workLinkReplacements++;
                  truncated = true;
                }
                anchorIndex = await active.evaluate(discoverWorks,target);
              }
              if (anchorIndex < 0) throw Error('work_link_missing');
              // Follow signed social links on the page without exporting their query strings.
              detail.stage='work_navigation';
              const receipt = await active.click('loc=css:a[href*="'+path+'"] >> nth='+anchorIndex,{
                label:'打开复盘讨论',timeout:budget(2800)});
              if (receipt?.popups?.length) active=task.page(receipt.popups[0].label);
            }
            if (!thsMobile) {
              checkDestination(platform,await active.url());
              const id = path.split('/').filter(Boolean).pop();
              await active.waitForFunction(({path,id,xueqiu}) => {
                if (xueqiu) return location.pathname.replace(/\/$/,'') === path.replace(/\/$/,'');
                return location.pathname === path || location.pathname.endsWith('/'+id) ||
                  new URLSearchParams(location.search).get('modal_id') === id;
              },{path,id,xueqiu:platform === 'xq'},{timeout:budget(3200)});
              checkDestination(platform,await active.url());
            }
            detail.works++;
            if (xueqiuPath) xueqiuWorks.add(xueqiuPath);
            const found = await readWork(track,true,thsMobile);
            matched += found;
            if (found) worksRead++;
          } catch(err) {
            preserve=controlError(err)||['login_required','captcha_required'].includes(err.message);
            if (preserve) throw err;
            failed=true;
            if (timedOut(err)) expired=true;
          } finally {
            if (active !== page && !preserve) await active.close();
          }
        }
      } catch(err) {
        if (controlError(err)) throw err;
        if (['login_required','captcha_required'].includes(err.message)) {
          trackStatus[track] = err.message;
          if (matched) tracks.push(track);
          return {status:err.message,tracks,trackStatus,trackDetails,comments,truncated:true};
        }
        failed = true;
        if (timedOut(err)) expired=true;
      }
      if (Date.now() >= deadline) break;
      if (worksRead >= LIMIT_PER_TRACK && seed !== urls.at(-1)) { truncated=true; break; }
    }
    if (matched) tracks.push(track);
    if(failed||Date.now()>=deadline)truncated=true;
    trackStatus[track] = matched ? 'ok' : expired||Date.now()>=deadline ? 'timeout' : failed ? 'unavailable' : 'empty';
  }
  const values = Object.values(trackStatus);
  let status = 'empty';
  if (tracks.length === Object.keys(requested).length) status = 'ok';
  else if (tracks.length) status = 'partial';
  else if (values.includes('timeout')) status = 'timeout';
  else if (values.includes('unavailable')) status = 'unavailable';
  return {status,tracks,trackStatus,trackDetails,
    truncated:truncated||comments.length>MAX_COMMENTS*4,comments:comments.slice(0,MAX_COMMENTS*4)};
}

export async function readPlatforms(config) {
  if (!/^\d{4}-\d\d-\d\d$/.test(config.date)) throw Error('invalid_date');
  const result = Object.fromEntries(PLATFORMS.map(p=>[p,{status:'unavailable',tracks:[],comments:[]}]));
  const spaceName = '短线复盘只读采集 '+config.date;
  const existing = (await listTaskSpaces()).find(s=>s.name===spaceName);
  // A scheduled run never claims tabs left with an operator.
  if (existing) {
    for (const row of Object.values(result)) row.status='user_control';
    return result;
  }
  const task = await taskSpace(spaceName);
  const page = task.page('p1');
  for (const platform of PLATFORMS) {
    try {
      const row = await readPlatform(task,page,platform,config.platforms?.[platform] || {},config.date);
      result[platform] = row;
      if (['login_required','captcha_required'].includes(row.status)) {
        await task.handOff();
        return result;
      }
    } catch(err) {
      if (controlError(err)) {
        result[platform].status='user_control';
        return result;
      }
    }
  }
  await task.finish({keep:[]});
  return result;
}

export const readSentiment = readPlatforms;
