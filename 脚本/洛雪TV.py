#!/usr/bin/python
# -*- coding: utf-8 -*-
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote, unquote, urlencode, urlparse
import requests
from base.spider import Spider

class Spider(Spider):
    def getName(self):
        return "洛雪TV"

    def init(self, extend=""):
        self.name = "洛雪TV"
        self.host = "https://tv.lxyy.club"
        self.headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36", "Referer": self.host + "/", "Accept": "application/json, text/plain, */*"}
        self.session = requests.Session()
        self.session.headers.update(self.headers)
        self.img = "https://image.tmdb.org/t/p/w400"
        self.parser = "https://svip.qlplayer.cyou/?url="
        self.line_api = {}
        mb = {"sort_by": "popularity.desc", "primary_release_date_lte": "today", "include_adult": "false", "include_video": "false"}
        sb = {"sort_by": "popularity.desc", "first_air_date_lte": "today", "include_null_first_air_dates": "false", "include_adult": "false"}
        ab = dict(sb, with_genres="16")
        self.cm = {
            "movie-all": ("movie", {}), "movie-popular": ("movie", {}), "movie-latest": ("movie", {"sort_by": "primary_release_date.desc"}), "movie-rated": ("movie", {"sort_by": "vote_average.desc", "vote_count_gte": "200"}), "cn-movie": ("movie", {"with_original_language": "zh", "with_origin_country": "CN"}), "movie-action": ("movie", {"with_genres": "28"}), "movie-comedy": ("movie", {"with_genres": "35"}), "movie-romance": ("movie", {"with_genres": "10749"}), "movie-mystery": ("movie", {"with_genres": "9648"}), "movie-scifi": ("movie", {"with_genres": "878"}),
            "series-all": ("tv", {}), "series-hot": ("tv", {}), "series-latest": ("tv", {"sort_by": "first_air_date.desc"}), "series-rated": ("tv", {"sort_by": "vote_average.desc", "vote_count_gte": "200"}), "cn-tv": ("tv", {"with_original_language": "zh", "with_origin_country": "CN", "without_genres": "16"}), "series-korea": ("tv", {"with_origin_country": "KR"}), "series-japan": ("tv", {"with_origin_country": "JP"}), "series-western": ("tv", {"with_original_language": "en"}),
            "anime-all": ("tv", {"with_genres": "16"}), "anime-cn": ("tv", {"with_genres": "16", "with_original_language": "zh", "with_origin_country": "CN"}), "anime-japan": ("tv", {"with_genres": "16", "with_origin_country": "JP"}), "anime-western": ("tv", {"with_genres": "16", "with_original_language": "en"}), "anime-latest": ("tv", {"with_genres": "16", "sort_by": "first_air_date.desc"})
        }
        self.cats = [
            ("movie", mb), ("series", sb), ("anime", ab)
        ]
        self.classes = []
        for g, base in self.cats:
            for tid, lbl in {
                "movie": [("movie-all", "全部"), ("movie-popular", "热门"), ("movie-latest", "最新"), ("movie-rated", "高分"), ("cn-movie", "国产"), ("movie-action", "动作"), ("movie-comedy", "喜剧"), ("movie-romance", "爱情"), ("movie-mystery", "悬疑"), ("movie-scifi", "科幻")],
                "series": [("series-all", "全部"), ("series-hot", "热播"), ("series-latest", "最新"), ("series-rated", "高分"), ("cn-tv", "国产"), ("series-korea", "韩剧"), ("series-japan", "日剧"), ("series-western", "欧美")],
                "anime": [("anime-all", "全部"), ("anime-cn", "国漫"), ("anime-japan", "日漫"), ("anime-western", "欧美"), ("anime-latest", "最新")]
            }.get(g, []):
                self.classes.append({"type_id": tid, "type_name": lbl})
        if extend:
            try:
                p = json.loads(extend).get("proxy") if isinstance(extend, str) else extend.get("proxy")
                if p:
                    self.session.proxies = {k: v for k, v in p.items()} if isinstance(p, dict) else {"http": p, "https": p}
            except Exception:
                pass

    def _get(self, url):
        try:
            r = self.session.get(url, headers=self.headers, timeout=20, verify=False, proxies=self.session.proxies or None)
            return r.json() if r.status_code == 200 else {}
        except Exception:
            return {}

    def _tmdb(self, media, params, page):
        q = dict(params)
        q.update({"page": page, "language": "zh-CN"})
        return self._get(self.host + "/api/tmdb.php?path=discover/" + media + "&" + urlencode(q))

    def _item(self, v):
        name = v.get("title") or v.get("name") or ""
        return {"vod_id": quote(name), "vod_name": name, "vod_pic": (self.img + v["poster_path"]) if v.get("poster_path") else "", "vod_remarks": (v.get("release_date") or v.get("first_air_date") or "")[:4]}

    def _rank(self):
        d = self._get(self.host + "/api/ranking.php")
        return [{"vod_id": quote(v.get("title") or ""), "vod_name": v.get("title") or "", "vod_pic": (self.img + v["posterPath"]) if v.get("posterPath") else "", "vod_remarks": v.get("mediaType") or ""} for v in (d.get("items") or []) if v.get("title")]

    def homeContent(self, filter):
        return {"class": self.classes, "list": self._rank()[:30], "filters": {}}

    def homeVideoContent(self):
        return {"list": self._rank()[:40]}

    def categoryContent(self, tid, pg, filter, extend):
        pg = int(pg) if str(pg).isdigit() else 1
        media, params = self.cm.get(tid, ("movie", {}))
        d = self._tmdb(media, params, pg)
        items = [self._item(v) for v in (d.get("results") or [])]
        return {"page": pg, "pagecount": int(d.get("total_pages") or 1), "limit": len(items) or 20, "total": int(d.get("total_results") or 0), "list": items}

    def _join(self, eps):
        return "#".join(f"{self._clean(e.get('name') or str(i + 1))}${e.get('url')}" for i, e in enumerate(eps) if e.get("url"))

    @staticmethod
    def _clean(name):
        """去掉线路名/集名中可能导致播放器解析失败的 emoji 与特殊字符"""
        return re.sub(r"[^\w\u4e00-\u9fff .\-()+——]", "", str(name)).strip() or "线路"

    def _extend_vod(self, vod, dl, r):
        if not vod.get("vod_pic"):
            vod["vod_pic"] = dl.get("pic") or r.get("pic") or ""
        for k, f in (("vod_content", "content"), ("vod_director", "director"), ("vod_actor", "actor"), ("vod_area", "area"), ("vod_year", "year"), ("vod_remarks", "remarks")):
            if not vod.get(k) and dl.get(f):
                vod[k] = dl.get(f)
        if not vod.get("vod_remarks"):
            vod["vod_remarks"] = " / ".join(x for x in (r.get("remarks"), r.get("type"), str(r.get("year") or "")) if x)

    @staticmethod
    def _to_direct(url):
        """将自营 jlplayer 页面(/s/<hash>)转换为同源的 smart.m3u8 直链，绕开 shield 解析器"""
        m = re.search(r"jimaoys95\.com/s/([0-9a-f]+)", url)
        if m:
            return "https://jimaoys94.com/public/playback/%s/smart.m3u8" % m.group(1)
        return url

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        raw = ids[0]
        name = unquote(raw.split(":", 3)[-1] if raw.startswith("tmdb:") else raw)
        d = self._get(self.host + "/api/proxy.php?action=search&wd=" + quote(name))
        rs = (d.get("results") or [])[:8]
        if not rs:
            return {"list": []}
        vod = {"vod_id": raw, "vod_name": name, "vod_pic": "", "vod_play_from": "", "vod_play_url": ""}
        fs, us = [], []

        def fetch(r):
            return r, self._get(self.host + "/api/proxy.php?action=detail&source=" + quote(str(r.get("source") or "")) + "&id=" + quote(str(r.get("id") or "")))

        done = {}
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {ex.submit(fetch, r): (r.get("source"), r.get("id")) for r in rs}
            for fut in as_completed(futs):
                r, dd = fut.result()
                done[(r.get("source"), r.get("id"))] = dd
        for r in rs:
            dd = done.get((r.get("source"), r.get("id"))) or {}
            dls = dd.get("details") or [] if isinstance(dd, dict) else []
            if not dls:
                continue
            dl = dls[0]
            self._extend_vod(vod, dl, r)
            api = dl.get("player_api") or ""
            src_name = self._clean(dl.get("source_name") or r.get("source_name") or str(r.get("source") or "线路"))
            groups = dl.get("episodes") or []
            if len(groups) <= 1:
                eps = groups[0].get("episodes") or [] if groups else []
                if not eps:
                    pu = dl.get("play_url") or ""
                    eps = [{"name": x.split("$")[0], "url": self._to_direct(x.split("$", 1)[1])} for x in pu.split("#") if "$" in x]
                else:
                    eps = [dict(e, url=self._to_direct(e.get("url") or "")) for e in eps]
                u = self._join(eps)
                if u:
                    fs.append(src_name)
                    us.append(u)
                    self.line_api[src_name] = api
            else:
                for g in groups:
                    eps = g.get("episodes") or []
                    eps = [dict(e, url=self._to_direct(e.get("url") or "")) for e in eps]
                    u = self._join(eps)
                    if u:
                        ln = self._clean(f"{src_name}-{g.get('group') or '线路'}")
                        fs.append(ln)
                        us.append(u)
                        self.line_api[ln] = api
        if not fs:
            return {"list": []}
        vod["vod_play_from"] = "$$$".join(fs)
        vod["vod_play_url"] = "$$$".join(us)
        return {"list": [vod]}

    def searchContent(self, key, quick, pg="1"):
        d = self._get(self.host + "/api/proxy.php?action=search&wd=" + quote(key) + "&page=" + str(pg))
        items = []
        for r in (d.get("results") or []):
            nm = r.get("name") or ""
            if not nm:
                continue
            rm = " / ".join(x for x in (r.get("remarks"), r.get("type"), str(r.get("year") or "")) if x)
            items.append({"vod_id": quote(nm), "vod_name": nm, "vod_pic": r.get("pic") or "", "vod_remarks": rm})
        return {"list": items, "page": int(pg) if str(pg).isdigit() else 1}

    def playerContent(self, flag, id, vipFlags):
        api = self.line_api.get(flag) or ""
        if re.search(r"\.(?:m3u8|mp4)(?:$|[?#])", urlparse(id).path, re.I):
            return {"parse": 0, "url": id, "header": json.dumps({})}
        if not api:
            api = self.parser
        return {"parse": 1, "url": api + quote(id, safe=""), "header": json.dumps({})}


# ---- TVBox 本地线路过滤（自动生成，勿改） ----
_TVBOX_DROP_LINES = ["360资源", "ikun", "电影天堂", "魔都"]
_TVBOX_LINE_ORDER = ["自营-jlplayer", "自营-jlm3u8", "魔都", "电影天堂", "ikun", "360资源"]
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
