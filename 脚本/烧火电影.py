# -*- coding: utf-8 -*-
# OK影视 2.5：直连请求，不依赖 FongMi net 或图片/媒体代理。
import json
import re
import time
import urllib.parse


def _diag(message):
    try:
        from java import jclass
        jclass("android.util.Log").i("ShaohuoDiag", str(message))
    except Exception:
        pass


_diag("module begin build=hosts-4-home")
import requests

from lxml import etree
_diag("dependencies imported")

try:
    from base.spider import Spider as BaseSpider
except Exception as exc:
    _diag("base import fallback: " + type(exc).__name__)
    class BaseSpider(object):
        pass


class Spider(BaseSpider):
    # JSON ext.hosts 可调整顺序；每次浏览最多尝试三个站点，各请求一次。
    BUILTIN_HOSTS = ['https://shdy5.us', 'https://shdy3.com', 'https://shdy2.com']

    def __init__(self):
        _diag("constructor begin")
        super(Spider, self).__init__()
        self.hosts = list(self.BUILTIN_HOSTS)
        self.siteUrl = self.hosts[0]
        self.session = requests.Session()
        self.session.trust_env = False
        self.preferred_quality = 720
        self.ua = (
            "Mozilla/5.0 (Linux; Android 11; Pixel 5) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/90.0.4430.91 Mobile Safari/537.36"
        )
        self.pageSize = 36
        self.tabs = [
            ("1", "电影"),
            ("2", "电视剧"),
        ]
        self.genres = {
            "1": [
                ("", "全部类型"),
                ("6", "喜剧"),
                ("7", "爱情"),
                ("8", "恐怖"),
                ("9", "动作"),
                ("10", "科幻"),
                ("11", "战争"),
                ("12", "犯罪"),
                ("14", "奇幻"),
                ("15", "剧情"),
                ("16", "冒险"),
                ("17", "悬疑"),
                ("18", "惊悚"),
                ("19", "其它"),
            ],
            "2": [
                ("", "全部地区"),
                ("20", "大陆"),
                ("21", "TVB"),
                ("22", "韩剧"),
                ("23", "美剧"),
                ("24", "日剧"),
                ("25", "英剧"),
                ("26", "台剧"),
                ("27", "其它"),
            ],
        }
        _diag("constructor done")

    def init(self, extend=""):
        _diag("init begin")
        options = {}
        if isinstance(extend, dict):
            options = extend
        elif extend:
            try:
                options = json.loads(extend)
            except Exception:
                options = {}
        if not isinstance(options, dict):
            options = {}
        raw = options.get("hosts", [])
        if isinstance(raw, str):
            raw = raw.split(",")
        if not isinstance(raw, list):
            raw = []
        # 兼容旧 host 单站配置；显式配置不补入其它站点。
        hosts = []
        for value in [options.get("host")] + raw:
            host = self._valid_host(value)
            if host and host not in hosts:
                hosts.append(host)
        self.hosts = hosts[:3] or list(self.BUILTIN_HOSTS)
        self.siteUrl = self.hosts[0]
        self.preferred_quality = 1080 if str(options.get("quality")) == "1080" else 720
        self.tabs = [("1", "电影"), ("2", "电视剧")]
        _diag("init done")
        return None

    @staticmethod
    def _valid_host(value):
        if not isinstance(value, str):
            return ""
        try:
            parsed = urllib.parse.urlsplit(value.strip())
            if (parsed.scheme in ("http", "https") and parsed.hostname
                    and parsed.port != 0 and not parsed.username and not parsed.password
                    and parsed.path in ("", "/") and not parsed.query and not parsed.fragment):
                return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc.lower(), "", "", ""))
        except ValueError:
            pass
        return ""

    def getName(self):
        return "烧火电影"

    def _headers(self, referer=""):
        return {
            ('User-Agent'): self.ua,
            "Referer": referer or (self.siteUrl + "/"),
            "Accept": ('text/html,application/xhtml+xml,*/*;q=0.8'),
            ('Accept-Language'): ('zh-CN,zh;q=0.9'),
            ('Connection'): ('keep-alive'),
        }

    def _req(self, url, options=None):
        # 已观察到同一站点短暂连接失败后恢复；GET 最多重试一次，POST 不重放。
        attempts = 2 if (options or {}).get("method", "GET").upper() == "GET" else 1
        if (options or {}).get("browse"):
            attempts = 1
        error_type = "RequestException"
        for attempt in range(attempts):
            started = time.monotonic()
            try:
                response = self._request(url, options)
                _diag('request done host=%s method=%s status=%s elapsed_ms=%s' %
                      (urllib.parse.urlsplit(url).netloc, (options or {}).get('method', 'GET'),
                       response.get('code'), int((time.monotonic() - started) * 1000)))
                return response
            except requests.RequestException as exc:
                error_type = type(exc).__name__
                _diag("request failed host=%s error=%s" %
                      (urllib.parse.urlsplit(url).netloc, error_type))
        # 不在错误消息里泄露临时签名或解析参数，也不关闭证书验证。
        raise RuntimeError("直连网络请求失败（%s）" % error_type)

    def _request(self, url, options=None):
        opts = options or {}
        headers = dict(opts.get("headers") or self._headers())
        headers["Accept-Encoding"] = "gzip, deflate"
        kwargs = {"headers": headers, "timeout": (2, 2) if opts.get("browse") else (4, 8), "stream": True}
        if opts.get("postType") == "json":
            kwargs["json"] = opts.get("data")
        elif "data" in opts:
            kwargs["data"] = opts["data"]
        with self.session.request(opts.get("method", "GET"), url, **kwargs) as response:
            # 某些直链没有文件后缀；先看响应头，不能把整部 MP4 当文本清单读取。
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if opts.get("media_probe") and content_type in ("video/mp4", "video/x-flv",
                                                           "video/x-matroska", "video/mp2t"):
                return {"code": response.status_code, "content": b"",
                        "headers": dict(response.headers), "url": response.url,
                        "direct_video": True}
            chunks = []
            size = 0
            for chunk in response.iter_content(32768):
                size += len(chunk)
                if size > 2 * 1024 * 1024:
                    raise RuntimeError("页面或清单过大，已停止读取")
                chunks.append(chunk)
            return {"code": response.status_code, "content": b"".join(chunks),
                    "headers": dict(response.headers), "url": response.url}

    def _get_text(self, url, options=None):
        resp = self._req(url, options)
        code = int(resp.get("code") or 0)
        text = resp.get("content") or ""
        if isinstance(text, bytes):
            text = text.decode("utf-8", "ignore")
        if code in (404, 410):
            return None
        if code < 200 or code >= 300:
            raise RuntimeError("页面暂时不可用（HTTP %s）" % code)
        return text

    def _browse_cards(self, path):
        # 只对分类/搜索 GET 轮换，不改写影片 ID、解析 POST 或签名媒体 URL。
        candidates = [self.siteUrl] + [h for h in self.hosts if h != self.siteUrl]
        for host in candidates[:3]:
            try:
                text = self._get_text(host + path, {"browse": True,
                                      "headers": self._headers(host + "/")})
                root = etree.HTML(text or "")
                if root is None or not root.xpath("//ul[contains(concat(' ',normalize-space(@class),' '),' v_list ')]"):
                    raise RuntimeError("列表页面无效")
                items = self._parse_cards(text, host)
                self.siteUrl = host
                _diag("browse success host=%s items=%s" % (urllib.parse.urlsplit(host).netloc, len(items)))
                return items
            except RuntimeError as exc:
                error = str(exc)
        raise RuntimeError(error)

    def _abs(self, href):
        href = str(href or "").strip()
        if not href:
            return ""
        return urllib.parse.urljoin(self.siteUrl + "/", href)

    def _pic(self, url):
        return self._abs(url)

    def _remarks(self, meta):
        meta = re.sub(r"\s+", " ", str(meta or "")).strip()
        if meta:
            return meta[:48]
        return ""

    def _card(self, vod_id, name, pic, remark, host=None):
        return {
            "vod_id": (host or self.siteUrl) + "/movie/" + vod_id + ".html",
            "vod_name": name,
            "vod_pic": urllib.parse.urljoin((host or self.siteUrl) + "/", pic),
            ('vod_remarks'): self._remarks(remark),
            "style": {"type": "rect", "ratio": 0.714},
        }

    def _parse_cards(self, html_text, host=None):
        root = etree.HTML(html_text or "")
        items = []
        if root is None:
            return items
        nodes = root.xpath("//ul[contains(@class,'v_list')]//div[contains(@class,'v_img')]")
        for node in nodes:
            links = node.xpath(".//a")
            if not links:
                continue
            link = links[0]
            href = link.get("href") or ""
            match = re.search(r"/movie/(\d+)\.html", href)
            if not match:
                continue
            title = (link.get("title") or "").strip()
            if not title:
                title = "".join(link.itertext()).strip()
            if not title:
                continue
            pic = ""
            imgs = node.xpath(".//img")
            if imgs:
                pic = imgs[0].get(('data-original')) or imgs[0].get("src") or ""
            remark = ""
            notes = node.xpath(".//*[contains(@class,'v_note')]")
            if notes:
                remark = "".join(notes[0].itertext()).strip()
            items.append(self._card(match.group(1), title, pic, remark, host))
        return items

    def _page_result(self, items, page):
        limit = self.pageSize
        if not items:
            return {
                "list": [],
                "page": page,
                ('pagecount'): page,
                "limit": limit,
                "total": (page - 1) * limit,
            }
        full = len(items) >= limit
        pagecount = page + 1 if full else page
        total = pagecount * limit if full else (page - 1) * limit + len(items)
        return {
            "list": items,
            "page": page,
            ('pagecount'): pagecount,
            "limit": limit,
            "total": total,
        }

    def homeContent(self, filter):
        _diag("home begin")
        # 分类必须立即返回。旧电视实测网络等待16秒会使宿主丢弃本次结果。
        # 本站已核实导航只有电影/电视剧；推荐内容交给 homeVideoContent 加载。
        result = {
            "class": [
                {"type_id": tid, ('type_name'): name} for tid, name in self.tabs
            ]
        }
        if filter:
            filters = {}
            for tid, name in self.tabs:
                if tid not in self.genres:
                    continue
                filters[tid] = [{
                    "key": "genre",
                    "name": "地区" if tid == "2" else "类型",
                    "init": "",
                    "value": [
                        {"n": label, "v": value}
                        for value, label in self.genres[tid]
                    ],
                }]
            result["filters"] = filters
        _diag("home done classes=%s items=%s" % (len(result.get("class", [])), len(result.get("list", []))))
        return result

    def homeVideoContent(self):
        _diag("home videos begin")
        try:
            result = self._page_result(self._browse_cards('/'), 1)
        except RuntimeError as exc:
            result = self._page_result([], 1)
            result['msg'] = str(exc)
        _diag("home videos done items=%s" % len(result.get("list", [])))
        return result

    def categoryContent(self, tid, pg, filter, extend):
        _diag("category begin tid=%s page=%s" % (tid, pg))
        try:
            page = int(pg)
        except Exception:
            page = 1
        if page < 1:
            page = 1
        ext = extend if isinstance(extend, dict) else {}
        genre = str(ext.get("genre") or "")
        allowed = [item[0] for item in self.genres.get(str(tid), [])]
        list_id = genre if genre in allowed and genre else str(tid)
        if not list_id.isdigit():
            return self._page_result([], page)
        try:
            items = self._browse_cards(
                "/list/" + list_id +
                (".html" if page == 1 else "-" + str(page) + ".html")
            )
        except RuntimeError as exc:
            result = self._page_result([], page)
            result["msg"] = str(exc)
            return result
        return self._page_result(items, page)

    def searchContent(self, key, quick, pg="1"):
        try:
            page = int(pg)
        except Exception:
            page = 1
        if page < 1:
            page = 1
        keyword = str(key or "").strip()
        empty = {
            "list": [],
            "page": page,
            ('pagecount'): page,
            "limit": self.pageSize,
            "total": 0,
        }
        if not keyword or page > 1:
            return empty
        try:
            items = self._browse_cards(
                '/s----------.html?wd=' + urllib.parse.quote(keyword)
            )
        except RuntimeError as exc:
            empty["msg"] = str(exc)
            return empty
        return self._page_result(items, page)

    def _clean_body(self, text):
        lines = []
        for raw in str(text or "").splitlines():
            line = re.sub(r"\s+", " ", raw).strip()
            if not line:
                continue
            if "导演" in line:
                continue
            if re.search(r"共\s*\d+\s*集", line):
                continue
            lines.append(line)
        return " ".join(lines).strip()

    def _content(self, intro, structured_parts):
        head = []
        body = self._clean_body(intro)
        if not body:
            parts = []
            for part in structured_parts:
                part = re.sub(r"\s+", " ", str(part or "")).strip()
                if part and "导演" not in part:
                    parts.append(part)
            body = " · ".join(parts)
        if body:
            head.append(body)
        return "\n".join(head)

    def _detail(self, video_id):
        vod_id = str(video_id or "").strip()
        host = self.siteUrl
        if not re.fullmatch(r"\d+", vod_id):
            parsed = urllib.parse.urlsplit(vod_id)
            host = self._valid_host(urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", "")))
            match = re.fullmatch(r"/movie/(\d+)\.html", parsed.path)
            if host not in self.hosts or not match or parsed.query or parsed.fragment:
                raise RuntimeError("无效的影片地址")
            vod_id = match.group(1)
        if not re.fullmatch(r"\d+", vod_id):
            raise RuntimeError("无效的影片编号")
        detail_url = host + "/movie/" + vod_id + ".html"
        html_text = self._get_text(detail_url)
        if html_text is None:
            return None
        root = etree.HTML(html_text or "")
        if root is None:
            raise RuntimeError("详情解析失败")
        title = ""
        heads = root.xpath("//h1[contains(@class,'v_title')]")
        if not heads:
            heads = root.xpath("//h1")
        if heads:
            title = re.sub(r"\s+", " ", "".join(heads[0].itertext())).strip()
        if not title:
            return None
        info_text = ""
        boxes = root.xpath("//*[contains(@class,'v_info_box')]")
        if boxes:
            info_text = re.sub(r"\s+", " ", "".join(boxes[0].itertext())).strip()
        score_match = re.match(r"([0-9.]+)分", info_text)
        score = score_match.group(1) if score_match else ""
        area = ""
        year = ""
        genres = []
        actors = []
        for part in info_text.split("/"):
            part = part.strip()
            if not part:
                continue
            if re.fullmatch(r"\d{4}", part):
                year = part
            elif part.startswith("主演:") or part.startswith("主演："):
                raw = re.sub(r"^主演[:：]", "", part)
                for name in re.split(r"[,，、]", raw):
                    name = name.strip()
                    if name:
                        actors.append(name)
            elif part.startswith("导演"):
                continue
            elif re.search(r"[,，]", part) and not part.endswith("分") and not genres:
                for name in re.split(r"[,，、]", part):
                    name = name.strip()
                    if name:
                        genres.append(name)
            elif not area and not part.endswith("分") and "剧情介绍" not in part:
                area = part
        intro = ""
        mores = root.xpath("//*[@id='info_more']")
        if mores:
            intro = re.sub(r"\s+", " ", "".join(mores[0].itertext())).strip()
            intro = re.sub(r"^剧情介绍[:：]?\s*", "", intro)
        if not intro:
            body_text = re.sub(r"\s+", " ", "".join(root.itertext()))
            match = re.search(r"剧情介绍[:：]\s*(.+?)(?=\s+(?:同类型影片|播放源)|$)", body_text)
            if match:
                intro = match.group(1).strip()
        poster = ""
        if boxes:
            imgs = boxes[0].xpath(".//img")
            if imgs:
                poster = urllib.parse.urljoin(host + "/",
                    imgs[0].get(('data-original')) or imgs[0].get("src") or ""
                )
        if not poster:
            imgs = root.xpath("//img[contains(@class,'lazyload')]")
            if imgs:
                poster = urllib.parse.urljoin(host + "/",
                    imgs[0].get(('data-original')) or imgs[0].get("src") or ""
                )
        play_nodes = root.xpath("//*[@id='play_link']/li")
        play_froms = []
        play_urls = []
        line_nodes = root.xpath("//*[@id='play_source']/li | //*[@id='play_tab']/li | "
                                "//ul[contains(concat(' ',normalize-space(@class),' '),' from_list ')]/li")
        for index, node in enumerate(play_nodes):
            episodes = []
            for link in node.xpath(".//a"):
                href = link.get("href") or ""
                if not href:
                    continue
                ep_name = re.sub(r"\s+", " ", "".join(link.itertext())).strip()
                ep_name = re.sub(r"[$#]+", "", ep_name).strip()
                if not ep_name:
                    ep_name = "第" + str(len(episodes) + 1) + "集"
                episodes.append((ep_name, urllib.parse.urljoin(detail_url, href)))
            def ep_number(item):
                match = re.search(r"\d+", item[0])
                return int(match.group(0)) if match else 0
            episodes.sort(key=ep_number)
            if not episodes:
                continue
            line_name = ""
            if index < len(line_nodes):
                line_name = "".join(line_nodes[index].itertext()).strip()
            line_name = re.sub(r"[$#]+", "", line_name)
            play_froms.append(line_name or ("烧火线路" + str(index + 1)))
            play_urls.append(
                "#".join(name + "$" + href for name, href in episodes)
            )
        if not play_urls:
            raise RuntimeError("未解析到分集")
        structured = [title]
        if genres:
            structured.append("/".join(genres))
        if year:
            structured.append(year + "年")
        if area:
            structured.append(area)
        if score:
            structured.append(score + "分")
        if actors:
            structured.append("主演：" + "、".join(actors))
        actor_text = "、".join(actors)
        vod = {
            "vod_id": detail_url,
            "vod_name": title,
            "vod_pic": self._pic(poster),
            "vod_bg": poster,
            ('vod_background'): poster,
            ('vod_banner'): poster,
            ('vod_actor'): actor_text,
            ('vod_director'): "",
            ('vod_remarks'): self._remarks(score + "分" if score else ""),
            ('vod_content'): self._content(intro, structured),
            ('vod_play_from'): "$$$".join(play_froms),
            ('vod_play_url'): "$$$".join(play_urls),
        }
        if year:
            vod["vod_year"] = year
        return vod

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        if isinstance(ids, str):
            ids = [ids]
        vods = []
        for video_id in ids:
            try:
                vod = self._detail(video_id)
            except Exception as exc:
                return {"list": [], "msg": str(exc)}
            if vod is None:
                return {"list": [], "msg": "未找到该影片"}
            vods.append(vod)
        return {"list": vods}

    def playerContent(self, flag, id, vipFlags):
        play = str(id or "").strip()
        if not play:
            return {"parse": 0, "url": "", "msg": "缺少播放地址"}
        play_url = self._abs(play)
        play_parts = urllib.parse.urlsplit(play_url)
        _diag('player begin host=%s page=%s' % (play_parts.netloc,
              play_parts.path if re.fullmatch(r'/play/[0-9-]+\.html', play_parts.path) else '<page>'))
        try:
            html_text = self._get_text(play_url)
            if html_text is None:
                return {"parse": 0, "url": "", "msg": "播放页不存在"}
            root = etree.HTML(html_text or "")
            iframe_src = ""
            if root is not None:
                frames = root.xpath("//iframe")
                if frames:
                    iframe_src = frames[0].get("src") or ""
            if not iframe_src:
                return {"parse": 0, "url": "", "msg": "未找到播放框"}
            player_url = urllib.parse.urljoin(play_url, iframe_src)
            resp = self._req(
                player_url,
                {"headers": self._headers(play_url)},
            )
            code = int(resp.get("code") or 0)
            player_text = resp.get("content") or ""
            if isinstance(player_text, bytes):
                player_text = player_text.decode("utf-8", "ignore")
            if code < 200 or code >= 300:
                return {
                    "parse": 0,
                    "url": "",
                    "msg": "播放解析页暂时不可用（HTTP %s）" % code,
                }
            boot_match = re.search(r"__HHJX_BOOTSTRAP__\s*=\s*(\{[\s\S]*?\})", player_text)
            if not boot_match:
                return {"parse": 0, "url": "", "msg": "未找到解析引导"}
            try:
                boot = json.loads(boot_match.group(1))
            except Exception:
                return {"parse": 0, "url": "", "msg": "解析引导不是 JSON"}
            if not isinstance(boot, dict):
                return {"parse": 0, "url": "", "msg": "解析引导结构无效"}
            if boot.get("error"):
                return {"parse": 0, "url": "", "msg": str(boot.get("error"))}
            cipher_match = re.search(r"[?&]url=([0-9A-Fa-f]+)", player_url)
            cipher = cipher_match.group(1) if cipher_match else ""
            origin_match = re.match(r"(https?://[^/]+)", player_url)
            if not origin_match:
                return {"parse": 0, "url": "", "msg": "解析域名无效"}
            api_origin = origin_match.group(1)
            parse_options = {
                    "method": "POST",
                    "postType": "json",
                    "data": {
                        "url": boot.get("url") or cipher,
                        "t": boot.get("t"),
                        "key": boot.get("key"),
                        ('client_fallback'): False,
                    },
                    "headers": {
                        ('User-Agent'): self.ua,
                        "Referer": player_url,
                        ('Content-Type'): ('application/json'),
                    },
                }
            if boot.get('act') == 99:
                parse_options['data']['act'] = 99
            aresp = self._req(api_origin + '/api/parse', parse_options)
            acode = int(aresp.get("code") or 0)
            atext = aresp.get("content") or ""
            if isinstance(atext, bytes):
                atext = atext.decode("utf-8", "ignore")
            try:
                data = json.loads(atext) if atext else {}
            except Exception:
                data = {}
            if not isinstance(data, dict):
                data = {}
            # 网站 ext=youku 返回的是视频编号，不是失效媒体地址。
            # 沿用网页公开的服务端备用流程，仅一次新请求；不重放失败的POST。
            if 200 <= acode < 300 and data.get('code') == 200 and data.get('ext') == 'youku':
                _diag('player server fallback begin')
                fallback_options = dict(parse_options)
                fallback_options['data'] = dict(parse_options['data'], client_fallback=True)
                aresp = self._req(api_origin + '/api/parse', fallback_options)
                acode = int(aresp.get('code') or 0)
                try:
                    data = json.loads(aresp.get('content') or '{}')
                except (ValueError, TypeError):
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                if data.get('ext') == 'youku':
                    return {'parse': 0, 'url': '', 'msg': '站点备用接口仍返回浏览器解析指令，请换线路'}
            url = str(data.get("url") or "")
            if acode < 200 or acode >= 300 or data.get('code', 200) != 200 or not url:
                msg = str(data.get("msg") or ("HTTP %s" % acode))
                return {"parse": 0, "url": "", "msg": "播放解析失败：" + msg}
            headers = {
                ('User-Agent'): self.ua,
                "Referer": player_url,
                "Origin": api_origin,
            }
            url, is_hls = self._select_media(url, headers)
            _diag('player return host=%s hls=%s' % (urllib.parse.urlsplit(url).netloc, is_hls))
            result = {"parse": 0, "jx": 0, "playUrl": "", "url": url, "header": headers}
            if is_hls:
                result["format"] = "application/vnd.apple.mpegurl"
            return result
        except Exception as exc:
            _diag('player failed error=%s' % type(exc).__name__)
            return {"parse": 0, "url": "", "msg": str(exc)}

    @staticmethod
    def _attributes(line):
        return dict((m.group(1), m.group(2).strip('"')) for m in
                    re.finditer(r'([A-Z0-9-]+)=("[^"\n]*"|[^,\r\n]*)', line))

    @staticmethod
    def _unsupported_codec(codecs):
        return bool(re.search(r"(?:hvc1|hev1|hevc|av01|vp09|dvh1|dvhe)", codecs, re.I))

    def _select_media(self, url, headers):
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise RuntimeError("解析接口未返回 HTTP(S) 媒体直链")
        path = parsed.path.lower()
        if path.endswith((".mp4", ".flv", ".mkv", ".ts")):
            return url, False
        if path.endswith(".mpd"):
            raise RuntimeError("当前仅支持旧电视使用的 HLS/视频直链")
        # 只检查清单，不转发媒体；选中子清单后播放器直接请求上游。
        for depth in range(3):
            response = self._req(url, {"headers": headers, "media_probe": True})
            if not 200 <= response["code"] < 300:
                raise RuntimeError("媒体清单 HTTP %s" % response["code"])
            if response.get("direct_video"):
                return url, False
            text = response["content"].decode("utf-8-sig", "replace").strip()
            if not text.startswith("#EXTM3U"):
                raise RuntimeError("媒体地址没有返回 HLS 清单")
            if "#EXT-X-STREAM-INF:" not in text:
                return url, True
            lines = text.splitlines()
            candidates = []
            for index, line in enumerate(lines):
                if not line.startswith("#EXT-X-STREAM-INF:"):
                    continue
                attrs = self._attributes(line)
                resolution = re.fullmatch(r"(\d+)x(\d+)", attrs.get("RESOLUTION", ""))
                if not resolution or self._unsupported_codec(attrs.get("CODECS", "")):
                    continue
                width, height = map(int, resolution.groups())
                if width > 1920 or height not in (720, 1080):
                    continue
                # 外置音轨不能靠返回单独的视频子清单保留。
                if attrs.get("AUDIO") and re.search(
                        r'#EXT-X-MEDIA:[^\n]*TYPE=AUDIO[^\n]*URI=', text):
                    continue
                uri = next((row.strip() for row in lines[index + 1:] if row.strip()), "")
                if not uri or uri.startswith("#"):
                    continue
                bandwidth = attrs.get("BANDWIDTH", "0")
                bandwidth = int(bandwidth) if bandwidth.isdigit() else 0
                candidates.append((height != self.preferred_quality, bandwidth,
                                   urllib.parse.urljoin(response["url"], uri)))
            if not candidates:
                raise RuntimeError("清单中未找到适合直连的 720P/1080P 分支")
            url = sorted(candidates)[0][2]
        raise RuntimeError("媒体清单嵌套过深")

    def localProxy(self, params):
        return [404, "text/plain", "Direct connection only"]

    def isVideoFormat(self, url):
        low = str(url or "").lower()
        return any(k in low for k in (".m3u8", ".mp4", ".flv", ".mkv", ".ts", ".mpd"))

    def manualVideoCheck(self):
        return False

    def liveContent(self, url=""):
        return ""

    def destroy(self):
        self.session.close()
        return None

