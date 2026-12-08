# -*- coding: utf-8 -*-
# 看剧AI kanju19.com (hipy t4 py源)
# 协议: HMAC-SHA256 请求签名; 剧集token经 /v1/playback/resolve 解析多线路
# 追剧日历: /v1/watch-calendar (对应 https://kanju19.com/updates)
import sys
import time
import math
import hmac
import hashlib
import secrets
import datetime
import urllib.parse

sys.path.append('..')
try:
    from base.spider import Spider
except ImportError:
    class Spider:
        def fetch(self, url, headers=None, **kw):
            import requests as rq
            kw.pop('timeout', None)
            r = rq.get(url, headers=headers, timeout=15, **kw)
            r.encoding = 'utf-8'
            return r

import requests

HOSTS = [
    "https://kanju19.com",
    "https://main.kanju13.com",
    "https://kanju20.com",
    "https://kanju.ai",
]
KEY = "557d0e4ae929f438da6bd84412374e6086b8af09b3fed54bf22601d5bf8c54a0"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
YJ_M3U8 = "https://zy.baipiaozhe.com/v1/playback/yjm3u8/%s.m3u8"
CLIENT = {
    "x-ai-movie-client-name": "dianyingtiantang-frontend",
    "x-ai-movie-client-version": "1.0.0",
    "x-ai-movie-build-version": "dianyingtiantang-v2026.08.11.1-8cbb0b0d407e-672e67d62528",
    "x-ai-movie-protocol-version": "2026-07-05.library-v2.playback-v1",
}

CATEGORIES = {
    "movie": "电影", "series": "电视剧", "short_drama": "短剧",
    "anime": "动漫", "variety": "综艺", "documentary": "纪录片",
}

# 实测各 genre 取值服务端均真实过滤(假类型返回0条)
GENRES = {
    "movie": ["动作", "冒险", "剧情", "喜剧", "奇幻", "古装", "家庭", "科幻"],
    "series": ["动作", "冒险", "剧情", "刑侦", "古装", "历史", "台剧", "悬疑"],
    "short_drama": ["剧情", "动作", "反转爽剧", "古装仙侠", "喜剧", "女频恋爱", "家庭", "年代"],
    "anime": ["热血", "冒险", "奇幻", "日本动漫", "国产动漫", "爆笑", "武侠", "儿童"],
    "variety": ["大陆综艺", "真人秀", "情感", "爱情", "社交观察"],
    "documentary": ["历史", "纪录片"],
}

# 追剧日历筛选项, 与 /updates 页面四个 tab 一致
CAL_KINDS = [("series", "电视剧"), ("anime", "动漫"), ("variety", "综艺"), ("movie", "电影")]
CAL_KIND_SET = {"series", "anime", "variety", "movie"}
WEEKDAYS = [("0", "今天"), ("1", "周一"), ("2", "周二"), ("3", "周三"),
            ("4", "周四"), ("5", "周五"), ("6", "周六"), ("7", "周日")]
CAL_SORTS = [("heat", "热度优先"), ("year", "年份最新")]
CAL_LIMIT = 20


class Spider(Spider):
    def init(self, extend=""):
        self._hi = 0
        self._cal_more = {}
        for i, h in enumerate(HOSTS):
            try:
                r = requests.get(h + "/v1/runtime/bootstrap", headers={"User-Agent": UA}, timeout=(5, 10))
                if r.status_code == 200:
                    self._hi = i
                    break
            except Exception:
                continue
        return ""

    def getName(self):
        return "看剧AI19"

    def isVideoFormat(self, url):
        pass

    def manualVideoCheck(self):
        pass

    def _host(self):
        return HOSTS[getattr(self, '_hi', 0)]

    def _sign(self, method, path):
        ts = str(int(time.time() * 1000))
        nonce = secrets.token_hex(16)
        msg = "%s\n%s\n%s\n%s" % (method, path, ts, nonce)
        sig = hmac.new(KEY.encode(), msg.encode(), hashlib.sha256).hexdigest()
        return ts, nonce, sig

    def _req(self, method, path, body=None):
        for _ in range(len(HOSTS)):
            host = self._host()
            try:
                ts, nonce, sig = self._sign(method, path)
                hdrs = {
                    "User-Agent": UA, "Accept": "application/json",
                    "Referer": host + "/",
                    "x-ai-movie-timestamp": ts, "x-ai-movie-nonce": nonce,
                    "x-ai-movie-signature": sig,
                }
                hdrs.update(CLIENT)
                if body is not None:
                    hdrs["Content-Type"] = "application/json"
                    r = requests.post(host + path, json=body, headers=hdrs, timeout=10)
                else:
                    r = requests.get(host + path, headers=hdrs, timeout=10)
                if r.status_code in (200, 201):
                    return r.json()
            except Exception:
                pass
            self._hi = (self._hi + 1) % len(HOSTS)
        return {}

    @staticmethod
    def _parse_ext(extend):
        """兼容 dict / query串 / 空值"""
        if isinstance(extend, dict):
            return extend
        d = {}
        if extend:
            for pair in str(extend).split("&"):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    d[urllib.parse.unquote(k)] = urllib.parse.unquote(v)
        return d

    @staticmethod
    def _today_weekday():
        """Asia/Shanghai 的 ISO 星期: 周一=1 ... 周日=7 (与接口 weekday 一致)"""
        tz = datetime.timezone(datetime.timedelta(hours=8))
        return datetime.datetime.now(tz).isoweekday()

    def _vod(self, c):
        return {
            "vod_id": c.get("id", ""),
            "vod_name": c.get("title", ""),
            "vod_pic": c.get("poster_url", ""),
            "vod_remarks": c.get("remarks") or str(c.get("year") or ""),
            "vod_year": str(c.get("year") or ""),
            "vod_area": c.get("area") or "",
            "vod_class": "/".join((c.get("genres") or [])[:3]),
        }

    def _cal_vod(self, c):
        remark = c.get("latest_episode_label") or c.get("season_label") or ""
        return {
            "vod_id": c.get("id", ""),
            "vod_name": c.get("title", ""),
            "vod_pic": c.get("poster_url", ""),
            "vod_remarks": remark or str(c.get("year") or ""),
            "vod_year": str(c.get("year") or ""),
        }

    def homeContent(self, filter=False):
        cls = [{"type_id": "calendar", "type_name": "📅追剧日历"}]
        for k, v in CATEGORIES.items():
            cls.append({"type_id": k, "type_name": v})
        filters = {}
        # 各内容分类: 类型(genre)筛选 —— 走标准 filters/extend, 不再用 subs
        for k in CATEGORIES:
            filters[k] = [{
                "key": "genre", "name": "类型",
                "value": [{"n": "全部", "v": ""}] + [{"n": g, "v": g} for g in GENRES[k]],
            }]
        # 追剧日历: 类型(电影/电视剧/动漫/综艺) + 日期 + 排序
        filters["calendar"] = [
            {"key": "kind", "name": "类型",
             "value": [{"n": n, "v": v} for v, n in CAL_KINDS]},
            {"key": "weekday", "name": "日期",
             "value": [{"n": n, "v": v} for v, n in WEEKDAYS]},
            {"key": "sort", "name": "排序",
             "value": [{"n": n, "v": v} for v, n in CAL_SORTS]},
        ]
        return {"class": cls, "filters": filters, "list": []}

    def homeVideoContent(self):
        seen, lst = set(), []
        j = self._req("GET", "/v1/feed/home")
        for s in (j.get("sections") or []):
            for c in (s.get("cards") or []):
                v = self._vod(c)
                if v["vod_id"] and v["vod_id"] not in seen:
                    seen.add(v["vod_id"])
                    lst.append(v)
        for c in (j.get("cards") or []):
            v = self._vod(c)
            if v["vod_id"] and v["vod_id"] not in seen:
                seen.add(v["vod_id"])
                lst.append(v)
        return {"list": lst}

    def _cal_group(self, j, kind, wd):
        """从 watch-calendar 响应中取出指定星期/类型的分组, 返回 (more_url, items, total)"""
        days = j.get("days") or []
        day = None
        for d in days:
            if int(d.get("weekday") or 0) == wd:
                day = d
                break
        if day is None and days:
            day = days[0]
        if not day:
            return None, [], 0
        grp = (day.get("groups") or {}).get(kind) or {}
        return grp.get("more_url"), (grp.get("preview") or []), int(grp.get("total") or 0)

    def _calendar_content(self, pn, ext):
        kind = ext.get("kind") or "series"
        if kind not in CAL_KIND_SET:
            kind = "series"
        sort = ext.get("sort") or "heat"
        if sort not in ("heat", "year"):
            sort = "heat"
        try:
            wd = int(ext.get("weekday") or "0")
        except Exception:
            wd = 0
        if wd <= 0:
            wd = self._today_weekday()
        wd = min(max(wd, 1), 7)
        key = "%s:%d:%s" % (kind, wd, sort)
        if pn <= 1:
            path = ("/v1/watch-calendar?week=current&sort=%s&kind=%s&weekday=%d&limit=%d"
                    % (sort, kind, wd, CAL_LIMIT))
            j = self._req("GET", path)
            more, cards, total = self._cal_group(j, kind, wd)
            self._cal_more[key] = more
        else:
            more = self._cal_more.get(key)
            if not more:
                return {"page": pn, "pagecount": 1, "limit": CAL_LIMIT, "total": 0, "list": []}
            # more_url 已含 view/cursor 等全部 query, 直接按完整 path 重新签名
            j = self._req("GET", more)
            more, cards, total = self._cal_group(j, kind, wd)
            self._cal_more[key] = more
        return {
            "page": pn,
            "pagecount": max(int(math.ceil(total / float(CAL_LIMIT))), 1),
            "limit": CAL_LIMIT,
            "total": total,
            "list": [self._cal_vod(c) for c in cards],
        }

    def categoryContent(self, tid, pg=1, filter=False, extend=""):
        try:
            pn = max(int(str(pg)), 1)
        except Exception:
            pn = 1
        ext = self._parse_ext(extend)
        if str(tid) == "calendar":
            return self._calendar_content(pn, ext)
        cat = str(tid)
        if cat not in CATEGORIES:
            cat = "movie"
        gen = ext.get("genre", "")
        limit = 40
        path = "/v1/browse/catalog?kind=%s&page=%d&limit=%d" % (cat, pn, limit)
        if gen:
            path += "&genre=%s" % urllib.parse.quote(gen)
        j = self._req("GET", path)
        cards = j.get("cards") or []
        total = int((j.get("pagination") or {}).get("total") or 0)
        return {
            "page": pn,
            "pagecount": max(int(math.ceil(total / float(limit))), 1),
            "limit": limit,
            "total": total,
            "list": [self._vod(c) for c in cards],
        }

    def detailContent(self, ids):
        if isinstance(ids, list):
            vid = ids[0] if ids else ""
        else:
            vid = str(ids) if ids else ""
        vid = vid.split("/")[0]
        if not vid:
            return {"list": []}
        d = self._req("GET", "/v1/catalog/%s" % vid)
        if not d or d.get("error"):
            return {"list": []}
        eps = d.get("episodes") or []
        urls = []
        for e in eps:
            tok = e.get("token")
            if not tok:
                continue
            name = e.get("title") or e.get("display_name") or "第%d集" % (len(urls) + 1)
            urls.append("%s$%s" % (name, tok))
        play_from, play_url = "kanju", "#".join(urls)
        if eps and urls:
            tok0 = eps[0].get("token")
            if tok0:
                rj = self._req("GET", "/v1/playback/resolve/%s" % tok0)
                names, seen = [], set()
                for lo in (rj.get("line_options") or []):
                    n = lo.get("provider_name") or lo.get("label") or ""
                    if n and n not in seen:
                        seen.add(n)
                        names.append(n)
                    if len(names) >= 12:
                        break
                if names:
                    play_from = "$$$".join(names)
                    play_url = "$$$".join(["#".join(urls)] * len(names))
        kind = d.get("content_kind") or ""
        remark = d.get("remarks") or ""
        if kind and kind != "movie" and d.get("episode_count"):
            remark = remark or "全%s集" % d.get("episode_count")
        return {"list": [{
            "vod_id": vid, "vod_name": d.get("title", ""), "vod_pic": d.get("poster_url", ""),
            "vod_year": str(d.get("year") or ""), "vod_area": d.get("area") or "",
            "vod_class": "/".join((d.get("genres") or [])[:3]),
            "vod_director": "/".join((d.get("directors") or [])[:2]),
            "vod_actor": "/".join((d.get("actors") or [])[:3]),
            "vod_content": d.get("description") or "",
            "vod_remarks": remark,
            "vod_play_from": play_from, "vod_play_url": play_url,
        }]}

    def searchContent(self, key, quick=False, pg="1"):
        k = str(key or "").strip()
        if not k:
            return {"list": []}
        try:
            pn = max(int(str(pg)), 1)
        except Exception:
            pn = 1
        j = self._req("GET", "/v1/browse/catalog?q=%s&page=%d&limit=20" % (urllib.parse.quote(k), pn))
        return {"list": [self._vod(c) for c in (j.get("cards") or [])]}

    def playerContent(self, flag, id, vipFlags=None):
        tok = str(id or "").strip()
        if not tok:
            return {"parse": 1, "playUrl": "", "url": "", "header": {"User-Agent": UA}}
        rj = self._req("GET", "/v1/playback/resolve/%s" % tok)
        lines = rj.get("line_options") or []

        def resolve_line(ticket):
            rj2 = self._req("POST", "/v1/playback/resolve-line", {"ticket": ticket})
            return ((rj2.get("line") or {}).get("url") or "").strip()

        def pick(cands):
            for lo in cands:
                u = (lo.get("url") or "").strip()
                if u.startswith("resolve://"):
                    u = resolve_line(u[10:])
                if u.startswith("http"):
                    return u
            return ""

        ordered = []
        if flag:
            ordered += [lo for lo in lines if (lo.get("provider_name") or "") == str(flag)]
        ordered += [lo for lo in lines if lo.get("url_kind") == "m3u8" and lo.get("resolved")]
        ordered += lines
        url = pick(ordered)
        if not url:
            murl = YJ_M3U8 % tok
            try:
                r = requests.get(murl, headers={"User-Agent": UA}, timeout=8)
                if r.status_code == 200 and "#EXTM3U" in r.text:
                    url = murl
            except Exception:
                pass
        if not url:
            return {"parse": 1, "playUrl": "", "url": "", "header": {"User-Agent": UA}}
        direct = (".m3u8" in url) or (".mp4" in url) or (".mkv" in url) or (".flv" in url)
        return {
            "parse": 0 if direct else 1,
            "playUrl": "",
            "url": url,
            "header": {"User-Agent": UA, "Referer": self._host() + "/"},
        }

    def localProxy(self, param):
        return None


# ---- TVBox 本地线路过滤（自动生成，勿改） ----
_TVBOX_DROP_LINES = ["海外-官方C", "高清-官方B"]
_TVBOX_LINE_ORDER = ["1080P-官方R", "高清-官方B", "1080P-专享U", "专享4K-Y", "海外-官方C"]
_TVBOX_DROP_SUB = []
_TVBOX_ORDER_SUB = []
_TVBOX_SINK_SUB = []
_TVBOX_LINE_CAP = 4
_TVBOX_ZY_CDN = ["ffzy", "feifei", "yzzy", "cdnlz", "lzzy", "lzcdn", "lz-cdn", "bfzy", "rrcdnbf", "fengbao", "ffvip", "7bbffvip", "modujx", "modudm", "mujizybf", "jisuzy", "jisuzyv", "zuidazy", "wsyzym3u8", "xluuss", "bfvvs", "dytt", "phimgood", "ryiplay", "ryplay", "ruyijx", "gsuus", "guangsuzy", "maowushi", "ukuzi", "niuniuzy", "rstu6", "mzm3u8", "ppqrrs", "qqqrst", "hhuus", "bdzybf", "bfikuncdn", "wlcdn88", "dious", "ly166", "xgplay13", "taopianplay", "kuktxu", "2767.org", "892539"]
_TVBOX_ZY_API = "/api\\.php/(provide|providedown)|/inc/api_mac|provide/vod|providedown/vod"
_TVBOX_ZY_CODES = ["BD", "BF", "FF", "HH", "HN", "IK", "IQY", "JS", "JY", "KC", "LZ", "MT", "MY", "MZ", "NN", "PL", "RY", "SD", "SN", "TK", "UK", "WJ", "WL", "XL", "YZ"]
_TVBOX_ZY_KW = ["量子", "非凡", "暴风", "魔都", "极速", "最大", "蜗牛", "影库", "红牛", "新浪", "光速", "如意", "卧龙", "无界", "人尽", "牛牛", "猫屋", "电影天堂", "天堂", "4K资源", "索尼", "无尽", "魔爪", "猫眼", "快车", "百度", "ikun", "速播", "站外", "西瓜", "淘宝片", "天空", "卧龙", "拍律", "xiguam3u8", "ikm3u8", "tpm3u8", "rym3u8", "taopian"]
_TVBOX_ZY_NEG = ["官方", "自营", "自有", "正版"]
_TVBOX_PN_FLAGS = ["腾讯", "腾讯视频", "qq", "爱奇艺", "爱奇艺视频", "iqiyi", "qiyi", "优酷", "优酷视频", "youku", "芒果TV", "芒果", "mgtv", "哔哩哔哩", "B站", "bilibili", "搜狐视频", "乐视视频", "PPTV", "咪咕视频", "央视频", "华数"]
_TVBOX_PN_HOSTS = ["v.qq.com", "film.qq.com", "iqiyi.com", "qiyipic.com", "youku.com", "mgtv.com", "bilibili.com", "b23.tv", "sohu.com", "le.com", "pptv.com", "miguvideo.com", "cntv.cn", "wasu.com"]
import re


def _tvbox_hosts(url):
    import re
    import urllib.parse
    hosts = set()
    for segment in re.split(r'[#$]', str(url or '')):
        segment = segment.strip()
        if not segment.startswith(('http://', 'https://')):
            continue
        try:
            parsed = urllib.parse.urlparse(segment)
            host = (parsed.hostname or '').lower()
            if host:
                hosts.add(host)
            if host in ('127.0.0.1', 'localhost', '::1'):
                real = (urllib.parse.parse_qs(parsed.query).get('url') or [''])[0]
                if real.startswith('//'):
                    real = 'https:' + real
                inner = urllib.parse.urlparse(real).hostname
                if inner:
                    hosts.add(inner.lower())
            for inner_url in re.findall(r'/(https?://[^/?#]+)', parsed.path):
                inner = urllib.parse.urlparse(inner_url).hostname
                if inner:
                    hosts.add(inner.lower())
        except ValueError:
            continue
    return hosts

def _tvbox_is_structural(url, flag=''):
    import re
    value = str(url or '')
    flag = str(flag or '').strip()
    if _TVBOX_ZY_API and re.search(_TVBOX_ZY_API, value, re.I):
        return True
    hosts = _tvbox_hosts(value)
    for host in hosts:
        for keyword in _TVBOX_ZY_CDN:
            if re.search(r'(^|[.\-_])' + re.escape(keyword), host, re.I):
                return True
        if _TVBOX_ZY_CDN and re.search(r'(^|[.\-_])lzv\d+', host, re.I):
            return True
        for platform in _TVBOX_PN_HOSTS:
            if host == platform or host.endswith('.' + platform):
                return True
    # 平台名不能被资源站的“官方”等否定词豁免。
    if any(name.lower() in flag.lower() for name in _TVBOX_PN_FLAGS):
        return True
    # 有真实 CDN 但未命中 URL 证据时，避免仅凭资源站名字误伤自有 CDN。
    if hosts or any(word in flag for word in _TVBOX_ZY_NEG):
        return False
    if flag.upper() in _TVBOX_ZY_CODES:
        return True
    if any(word in flag for word in _TVBOX_ZY_KW):
        return True
    return bool(_TVBOX_ZY_CODES and re.search(
        r'(?i)\b(LZ|FF|BF|HF|HN|YZ|DY|MY|JS|IK|WL|TK|IQY|XL|WJ|BD|DB|SB|SN|MZ|PL)(?:线路|线)',
        flag))

def _tvbox_filter_lines(result, drop):
    if not isinstance(result, dict):
        return result
    items = result.get('list')
    if isinstance(items, list):
        for item in items:
            _tvbox_filter_item(item, drop)
    else:
        _tvbox_filter_item(result, drop)
    return result

def _tvbox_filter_item(item, drop):
    if not isinstance(item, dict):
        return
    froms = item.get('vod_play_from') or ''
    urls = item.get('vod_play_url') or ''
    if not isinstance(froms, str) or not isinstance(urls, str):
        return
    parts_from = [f.strip() for f in froms.split('$$$')]
    parts_url = urls.split('$$$')
    if len(parts_from) != len(parts_url):
        return
    keep = [(f, u) for f, u in zip(parts_from, parts_url) if f not in drop and not any(s in f for s in _TVBOX_DROP_SUB) and not _tvbox_is_structural(u, f)]
    if len(keep) == len(parts_from):
        return
    item['vod_play_from'] = '$$$'.join(f for f, _ in keep)
    item['vod_play_url'] = '$$$'.join(u for _, u in keep)

def _tvbox_sort_lines(result, order):
    if not order and not _TVBOX_ORDER_SUB and not _TVBOX_SINK_SUB and _TVBOX_LINE_CAP <= 0:
        return result
    if not isinstance(result, dict):
        return result
    items = result.get('list')
    if isinstance(items, list):
        for item in items:
            _tvbox_sort_item(item, order)
    else:
        _tvbox_sort_item(result, order)
    return result

def _tvbox_sort_item(item, order):
    froms = item.get('vod_play_from') or ''
    urls = item.get('vod_play_url') or ''
    if not isinstance(froms, str) or not isinstance(urls, str):
        return
    if '$$$' not in froms:
        return
    parts_from = [f.strip() for f in froms.split('$$$')]
    parts_url = urls.split('$$$')
    if len(parts_from) != len(parts_url):
        return
    known = {f: i for i, f in enumerate(order)}
    subs = [p for p in _TVBOX_ORDER_SUB if p]
    sinks = [p for p in _TVBOX_SINK_SUB if p]
    unknown_base = len(order) + len(subs)
    def _tvbox_rank(f):
        for p in sinks:
            if p in f:
                return unknown_base + 1000
        if f in known:
            return known[f]
        for i, pat in enumerate(subs):
            if pat in f:
                return len(order) + i
        return unknown_base
    # 已知线路按 order（画质速度最优在前），未知线路稳定保持原序后置，
    # sink 命中的差线（4K 等）沉到最后但不删除。
    pairs = list(zip(parts_from, parts_url))
    pairs.sort(key=lambda p: _tvbox_rank(p[0]))
    if _TVBOX_LINE_CAP > 0 and len(pairs) > _TVBOX_LINE_CAP:
        pairs = pairs[: _TVBOX_LINE_CAP]
    item['vod_play_from'] = '$$$'.join(f for f, _ in pairs)
    item['vod_play_url'] = '$$$'.join(u for _, u in pairs)

def _tvbox_apply(cls):
    fn = getattr(cls, 'detailContent', None)
    if fn is None:
        return
    def wrapper(self, *a, _fn=fn, **k):
        res = _tvbox_filter_lines(_fn(self, *a, **k), _TVBOX_DROP_LINES)
        return _tvbox_sort_lines(res, _TVBOX_LINE_ORDER)
    setattr(cls, 'detailContent', wrapper)

_tvbox_apply(Spider)
