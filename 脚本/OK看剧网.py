# coding=utf-8
# OK看剧网 www.okkanju.com | TVBox Python 爬虫 
# 站点: https://www.okkanju.com/  (SSR 页面 + 第三方解析 iframe)
# 覆盖: 分类 / 地区·年份·状态·排序筛选 / 列表翻页 / 搜索 / 详情 / 多线路顺序 / 播放解析 / 副标题

import re
import json
import urllib.parse

try:
    from base.spider import Spider
except ImportError:
    import requests as _rq
    try:
        import urllib3
        urllib3.disable_warnings()
    except Exception:
        pass

    class _BaseSpider:
        def __init__(self):
            self._session = None

        @property
        def _sess(self):
            if self._session is None:
                self._session = _rq.Session()
                self._session.verify = False
                adapter = _rq.adapters.HTTPAdapter(
                    pool_connections=10, pool_maxsize=10, max_retries=0)
                self._session.mount('https://', adapter)
                self._session.mount('http://', adapter)
            return self._session

        def fetch(self, url, headers=None, **kw):
            timeout = kw.pop('timeout', 15)
            r = self._sess.get(url, headers=headers, timeout=timeout, **kw)
            r.encoding = 'utf-8'
            return r

        def log(self, *a, **kw):
            try:
                print("[okkanju]", *a)
            except Exception:
                pass

    Spider = _BaseSpider


HOST = "https://www.okkanju.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

INTRO_PREFIX = "🍊小橙子为您介绍剧情👉请不要相信视频中的广告，以免上当受骗！"

# 露骨/伦理类标题过滤 (与站点“伦理片”频道不上榜保持一致)
_ADULT_RE = re.compile(r"操逼|性爱|色情|淫荡|H\s*版|癖好|AV片|成人影片|Cosplay|cosplay")

# 频道: slug -> 名称 (伦理片频道按要求不上榜)
CHANNELS = [
    {"type_id": "movie",        "type_name": "电影"},
    {"type_id": "tv",           "type_name": "电视剧"},
    {"type_id": "variety",      "type_name": "综艺"},
    {"type_id": "anime",        "type_name": "动漫"},
    {"type_id": "short-drama",  "type_name": "短剧"},
]

_AREAS = ["大陆", "美国", "日本", "韩国", "欧美", "泰国", "英国", "香港", "台湾", "其他"]
_YEARS = ["2030", "2028", "2027", "2026", "2025", "2024", "2023", "2022"]
_STATUS = [("更新中", "updating"), ("已完结", "completed"), ("已收录", "available")]
_SORTS = [("热度", "popular"), ("评分", "rating")]


def _filter_rows():
    rows = [
        {"key": "area", "name": "地区",
         "value": [{"n": "全部", "v": ""}] +
                  [{"n": x, "v": x} for x in _AREAS]},
        {"key": "year", "name": "年份",
         "value": [{"n": "全部", "v": ""}] +
                  [{"n": x, "v": x} for x in _YEARS]},
        {"key": "status", "name": "状态",
         "value": [{"n": "全部", "v": ""}] +
                  [{"n": n, "v": v} for n, v in _STATUS]},
        {"key": "sort", "name": "排序",
         "value": [{"n": "全部", "v": ""}] +
                  [{"n": n, "v": v} for n, v in _SORTS]},
    ]
    return rows


FILTERS = {c["type_id"]: _filter_rows() for c in CHANNELS}

# ===================== 正则 =====================

_RE_CARD = re.compile(
    r'<a[^>]+href="(/detail/video-(\d+))"[^>]*>([\s\S]*?)</a>', re.I)
_RE_ARIA = re.compile(r'aria-label="查看《([^》]*)》详情"', re.I)
_RE_ALT = re.compile(r'alt="《([^》]*)》海报"', re.I)
_RE_PIC = re.compile(r'data-lazy-src="([^"]+)"', re.I)
_RE_PIC_FALLBACK = re.compile(r'<noscript><img[^>]*src="([^"]+)"', re.I)
_RE_STATUS = re.compile(r'<span class="(?:home-card-)?status">([^<]*)</span>', re.I)
_RE_SCORE = re.compile(r'<span class="(?:home-card-)?score">([^<]*)</span>', re.I)
_RE_PAGE = re.compile(r'/channel/[a-z-]+\?[^"\']*?page=(\d+)')
_RE_PAGE_SEARCH = re.compile(r'/search\?[^"\']*page=(\d+)')

_RE_H1 = re.compile(r'<h1[^>]*>([\s\S]*?)</h1>', re.I)
_RE_EYEBROW = re.compile(r'class="eyebrow">([^<]*)<', re.I)
_RE_OGIMG = re.compile(r'og:image"[^>]*content="([^"]+)"', re.I)
_RE_SCORE_BIG = re.compile(r'class="detail-score"><strong>([^<]*)<', re.I)
_RE_FACT = re.compile(r'<dt>([^<]+)</dt>\s*<dd>([^<]*)</dd>', re.I)
_RE_STORY = re.compile(r'id="story-copy">([\s\S]*?)</p>', re.I)
_RE_SUBTITLE = re.compile(r'class="detail-subtitle">([^<]*)<', re.I)
_RE_SOURCE_BTN = re.compile(
    r'<button[^>]*data-detail-source="[^"]*"[^>]*>[\s\S]*?</button>', re.I)
_RE_SRC_NAME = re.compile(r'data-source-name="([^"]*)"', re.I)
_RE_SRC_EPS = re.compile(r'data-source-episodes="([^"]*)"', re.I)
_RE_PLAYER_URL = re.compile(r'data-player-url="([^"]*)"', re.I)
_RE_PLAYER_DATA = re.compile(r'id="player-data"[^>]*>([\s\S]*?)</script>', re.I)
_RE_DIRECT_MEDIA = re.compile(
    r'https?://[^"\'\s\\]+\.(?:m3u8|mp4|flv)[^"\'\s\\]*', re.I)


class Spider(Spider):

    def __init__(self, *args, **kwargs):
        self.extend = {}
        self.site_url = HOST
        self._session = None
        self.init(kwargs.get("extend", ""))

    def getName(self):
        return "OK看剧网"

    def init(self, extend=""):
        try:
            self.extend = json.loads(extend) if extend else {}
        except Exception:
            self.extend = {}
        self.site_url = (self.extend.get("site") or HOST).rstrip("/")
        self.headers = {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": self.site_url + "/",
        }

    # ---------- 工具 ----------

    def _fetch(self, url, timeout=15, referer=None):
        try:
            import urllib.request as _u
            headers = dict(self.headers)
            if referer:
                headers["Referer"] = referer
            req = _u.Request(url, headers=headers)
            with _u.urlopen(req, timeout=timeout) as rsp:
                return rsp.read().decode("utf-8", "ignore")
        except Exception as e:
            self.log("fetch FAIL %s -> %s" % (url, e))
            return ""

    def _clean(self, s):
        if not s:
            return ""
        s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
        s = re.sub(r"<[^>]+>", "", s)
        s = (s.replace("&nbsp;", " ").replace("\xa0", " ")
              .replace("&amp;", "&").replace("&quot;", '"')
              .replace("&#39;", "'").replace("&lt;", "<").replace("&gt;", ">")
              .replace("&#43;", "+"))
        s = re.sub(r"[ \t\r\f\v]+", " ", s)
        s = re.sub(r"\n{2,}", "\n", s)
        return s.strip()

    def _fix_url(self, url):
        if not url:
            return ""
        url = url.strip()
        if url.startswith("//"):
            return "https:" + url
        if url.startswith("http"):
            return url
        if url.startswith("/"):
            return self.site_url + url
        return urllib.parse.urljoin(self.site_url + "/", url)

    def _parse_cards(self, html):
        videos, seen = [], set()
        for m in _RE_CARD.finditer(html):
            href, vid, block = m.group(1), m.group(2), m.group(3)
            if vid in seen:
                continue
            name = ""
            ma = _RE_ARIA.search(block)
            if ma:
                name = ma.group(1)
            if not name:
                ma = _RE_ALT.search(block)
                if ma:
                    name = ma.group(1)
            if not name:
                continue
            if _ADULT_RE.search(name):
                continue
            mp = _RE_PIC.search(block)
            if not mp:
                mp = _RE_PIC_FALLBACK.search(block)
            pic = self._fix_url(mp.group(1)) if mp else ""
            mr = _RE_STATUS.search(block)
            remarks = self._clean(mr.group(1)) if mr else ""
            seen.add(vid)
            videos.append({
                "vod_id": vid,
                "vod_name": self._clean(name)[:100],
                "vod_pic": pic,
                "vod_remarks": remarks,
            })
        return videos

    # ---------- 分类 / 首页 ----------

    def homeContent(self, filter=False):
        return {"class": CHANNELS, "filters": FILTERS}

    def homeVideoContent(self):
        html = self._fetch(self.site_url + "/")
        return {"list": self._parse_cards(html)}

    # ---------- 列表 ----------

    def categoryContent(self, tid, pg="1", filter=False, extend=None):
        page = int(pg) if pg else 1
        if isinstance(extend, str):
            try:
                extend = json.loads(extend) if extend else {}
            except Exception:
                extend = {}
        if not isinstance(extend, dict):
            extend = {}
        ext = {k: v for k, v in extend.items() if v not in ("", None, "全部")}

        qs = [("page", page)]
        if ext.get("area"):
            qs.append(("area", ext["area"]))
        if ext.get("year"):
            qs.append(("year", ext["year"]))
        if ext.get("status"):
            qs.append(("status", ext["status"]))
        if ext.get("sort"):
            qs.append(("sort", ext["sort"]))

        url = "%s/channel/%s?%s" % (
            self.site_url, tid, urllib.parse.urlencode(qs))
        html = self._fetch(url)
        videos = self._parse_cards(html)

        pages = [int(x) for x in _RE_PAGE.findall(html)]
        pagecount = max(pages) if pages else page
        if pagecount < page:
            pagecount = page

        return {
            "list": videos, "page": page, "pagecount": pagecount,
            "limit": 36, "total": pagecount * 36,
        }

    # ---------- 搜索 ----------

    def _search_url(self, key, page):
        q = urllib.parse.quote(key)
        return "%s/search?q=%s&page=%d" % (self.site_url, q, page)

    def searchContent(self, key, quick, pg="1"):
        return self.searchContentPage(key, quick, pg)

    def searchContentPage(self, key, quick, pg="1"):
        key = (key or "").strip()
        if not key:
            return {"list": [], "page": 1, "pagecount": 1, "limit": 30, "total": 0}
        try:
            page = int(pg) if pg else 1
        except (ValueError, TypeError):
            page = 1
        html = self._fetch(self._search_url(key, page))
        videos = self._parse_cards(html)
        pages = [int(x) for x in _RE_PAGE_SEARCH.findall(html)]
        pagecount = max(pages) if pages else page
        return {
            "list": videos, "page": page, "pagecount": pagecount,
            "limit": 30, "total": pagecount * 30,
        }

    # ---------- 详情 ----------

    def _detail_id(self, ids):
        raw = str(ids[0]) if ids else ""
        m = re.search(r"video-(\d+)", raw)
        return m.group(1) if m else raw

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        vid = self._detail_id(ids)
        html = self._fetch("%s/detail/video-%s" % (self.site_url, vid))
        if not html:
            return {"list": []}

        name = ""
        mh = _RE_H1.search(html)
        if mh:
            name = self._clean(mh.group(1))
        if not name:
            name = vid
        if _ADULT_RE.search(name):
            return {"list": []}

        eyebrow = ""
        me = _RE_EYEBROW.search(html)
        if me:
            eyebrow = self._clean(me.group(1))
        classify = ""
        remarks = ""
        if eyebrow and "·" in eyebrow:
            classify, remarks = [x.strip() for x in eyebrow.split("·", 1)]
        elif eyebrow:
            remarks = eyebrow

        mp = _RE_OGIMG.search(html)
        pic = self._fix_url(mp.group(1)) if mp else ""

        facts = dict(_RE_FACT.findall(html))
        year = facts.get("年份", "")
        area = facts.get("地区", "")
        language = facts.get("语言", "")

        director, actor = "", ""
        for m in re.finditer(r"<dt>([^<]+)</dt>\s*<dd>([\s\S]*?)</dd>", html, re.I):
            label, dd = self._clean(m.group(1)), m.group(2)
            texts = [self._clean(a) for a in re.findall(r"<a[^>]*>([\s\S]*?)</a>", dd, re.I)]
            texts = [t for t in texts if t]
            if label == "导演":
                director = ", ".join(texts)
            elif label == "主演":
                actor = ", ".join(texts)

        score = ""
        ms = _RE_SCORE_BIG.search(html)
        if ms:
            score = self._clean(ms.group(1))

        subtitle = ""
        msb = _RE_SUBTITLE.search(html)
        if msb:
            subtitle = self._clean(msb.group(1))

        content = ""
        mc = _RE_STORY.search(html)
        if mc:
            content = self._clean(mc.group(1))
        body = "\n".join(x for x in (subtitle, content) if x)
        content = INTRO_PREFIX + ("\n" + body if body else "")

        # 线路与选集 (线路顺序即 button 出现顺序, 1 基)
        from_names, from_urllists = [], []
        seen = {}
        source_pos = 0
        for btn in _RE_SOURCE_BTN.finditer(html):
            block = btn.group(0)
            mn = _RE_SRC_NAME.search(block)
            meps = _RE_SRC_EPS.search(block)
            if not mn or not meps:
                continue
            source_pos += 1
            src_name = self._clean(mn.group(1)) or "线路"
            try:
                import html as _html
                episodes = json.loads(_html.unescape(meps.group(1)))
            except Exception:
                episodes = []
            if not episodes:
                continue
            if src_name in seen:
                seen[src_name] += 1
                src_name = src_name + str(seen[src_name])
            else:
                seen[src_name] = 1

            segs = []
            for idx, ep in enumerate(episodes, 1):
                ep_name = self._clean(ep.get("t") or "") or ("第%d集" % idx)
                ep_name = ep_name.replace("$", "_").replace("#", "_")
                watch = ep.get("u") or ""
                segs.append("%s$%d:%s" % (ep_name, source_pos, watch))
            from_names.append(src_name)
            from_urllists.append("#".join(segs))

        if not from_urllists:
            return {"list": []}

        return {"list": [{
            "vod_id": vid,
            "vod_name": name,
            "vod_pic": pic,
            "vod_actor": actor,
            "vod_director": director,
            "vod_remarks": remarks,
            "vod_content": content,
            "vod_year": year,
            "vod_area": area,
            "vod_classify": classify,
            "vod_lang": language,
            "vod_score": score,
            "vod_play_from": "$$$".join(from_names),
            "vod_play_url": "$$$".join(from_urllists),
        }]}

    # ---------- 播放 ----------

    @staticmethod
    def _mime_for(vtype, url):
        vtype = (vtype or "").lower()
        url = (url or "").lower()
        if vtype == "mp4" or ".mp4" in url:
            return "video/mp4"
        if vtype == "flv" or ".flv" in url:
            return "video/x-flv"
        # 默认按 HLS 处理 (m3u8 / 无后缀的 m3u8 直链)
        return "application/vnd.apple.mpegurl"

    def _resolve_parser(self, parser_url):
        """解析第三方解析器页面, 提取内嵌直链; 返回 (直链, 类型), 取不到 ("", "")。"""
        if not parser_url or not parser_url.startswith("http"):
            return "", ""
        page = self._fetch(parser_url, referer=self.site_url + "/")
        if not page:
            return "", ""
        md = _RE_PLAYER_DATA.search(page)
        if md:
            try:
                import html as _html
                data = json.loads(_html.unescape(md.group(1)))
                if isinstance(data, dict) and data.get("url"):
                    return data["url"].strip(), (data.get("type") or "")
            except Exception:
                pass
        mm = _RE_DIRECT_MEDIA.search(page)
        if mm:
            return mm.group(0).replace("&amp;", "&"), ""
        return "", ""

    def playerContent(self, flag, id, vipFlags=""):
        # id 形态: "{sourceIndex}:{watchPath}"
        source_idx, watch_path = "1", ""
        if ":" in str(id):
            source_idx, watch_path = str(id).split(":", 1)
        else:
            watch_path = str(id)
        if not source_idx:
            source_idx = "1"

        watch_url = self._fix_url(watch_path)
        if "source=" not in watch_url:
            sep = "&" if "?" in watch_url else "?"
            watch_url = "%s%ssource=%s" % (watch_url, sep, source_idx)

        html = self._fetch(watch_url)
        mu = _RE_PLAYER_URL.search(html)
        parser_url = ""
        if mu:
            import html as _html
            parser_url = urllib.parse.unquote(_html.unescape(mu.group(1)))

        if parser_url:
            direct, vtype = self._resolve_parser(parser_url)
            if direct:
                return {"parse": 0, "playUrl": "", "url": direct,
                        "format": self._mime_for(vtype, direct),
                        "header": {"User-Agent": UA, "Referer": parser_url}}
            # 解析器页面无内嵌直链 (如 m3u8 类解析器需浏览器环境), 交播放器打开 iframe 嗅探
            return {"parse": 1, "playUrl": "", "url": parser_url,
                    "header": {"User-Agent": UA, "Referer": self.site_url + "/"}}

        # 兜底: 交播放器打开播放页自行嗅探
        return {"parse": 1, "playUrl": "", "url": watch_url,
                "header": {"User-Agent": UA, "Referer": self.site_url + "/"}}

    # ---------- 其他契约 ----------

    def localProxy(self, param):
        try:
            import urllib.request as _u
            url = ""
            if isinstance(param, dict):
                url = param.get("url", "")
            else:
                for pair in str(param).split("&"):
                    if "=" in pair:
                        k, v = pair.split("=", 1)
                        if k == "url":
                            url = v
            if not url:
                return [200, "image/jpeg", b"", ""]
            url = urllib.parse.unquote(url) if "%" in url else url
            req = _u.Request(self._fix_url(url), headers=self.headers)
            with _u.urlopen(req, timeout=15) as rsp:
                content = rsp.read()
                ctype = rsp.headers.get("Content-Type", "image/jpeg")
            if not ctype.startswith("image/"):
                ctype = "image/jpeg"
            return [200, ctype, content, ""]
        except Exception:
            return [200, "image/jpeg", b"", ""]

    def isVideoFormat(self, url):
        return ".m3u8" in url or ".mp4" in url or ".flv" in url or url.startswith("http")

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass

    def close(self):
        self.destroy()


# ---- TVBox 本地线路过滤（自动生成，勿改） ----
_TVBOX_DROP_LINES = ["TT", "腾讯", "量子", "非凡"]
_TVBOX_LINE_ORDER = ["乐看", "量子", "TT", "腾讯", "非凡"]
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
