# coding=utf-8
"""
目标站: FoFo影院 (fofo22.com)
模板: fofo22 影视聚合适配版
站点类型: 影视聚合搜索 / 爬虫播放
核心逻辑: 逆向 JS decryptDict 解密播放数据，POST /source/ 获取真实 m3u8 播放地址
"""
import re
import sys
import json
import urllib.parse
import urllib.request

sys.path.append('..')
from base.spider import Spider


class Spider(Spider):

    def init(self, extend=""):
        self.site_url = "https://fofo22.com"
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'zh-CN,zh;q=0.9',
            'Referer': self.site_url + "/",
        }
        self.default_pic = "https://pic.rmb.bdstatic.com/bjh/user/default.png"

    # ========== 工具方法 ==========

    def _fix_url(self, url):
        if not url:
            return ""
        url = url.strip()
        if url.startswith("//"):
            return "https:" + url
        if not url.startswith("http"):
            return urllib.parse.urljoin(self.site_url, url)
        return url

    def _decrypt_str(self, s):
        """逆向页面 JS decryptDict() 的字符解密：每个字符 charCode - 1"""
        if not s:
            return s
        return ''.join(chr(ord(c) - 1) for c in s)

    def _decrypt_obj(self, obj):
        """递归解密 decryptDict 输出的 JS 对象（key 和 value 均需解密）"""
        if isinstance(obj, str):
            dec = self._decrypt_str(obj)
            try:
                return json.loads(dec)
            except Exception:
                return dec
        elif isinstance(obj, list):
            return [self._decrypt_obj(x) for x in obj]
        elif isinstance(obj, dict):
            result = {}
            for k, v in obj.items():
                dk = self._decrypt_str(k)
                result[dk] = self._decrypt_obj(v)
            return result
        return obj

    def _parse_js_object(self, raw_str):
        """
        将 JS 对象字面量解析为 Python dict
        不使用 eval()，避免在受限环境中失败
        策略：将单引号字符串转为双引号，再用 json.loads 解析
        """
        # 将单引号字符串转换为双引号字符串
        # 匹配 '...' 形式的字符串（不跨行，不含单引号本身）
        json_str = re.sub(r"'([^']*)'", r'"\1"', raw_str)
        return json.loads(json_str)

    def _get_play_data(self, html):
        """
        从详情页 HTML 中提取并解密 decryptDict 播放数据
        返回: (play_from_list, play_url_list)
        """
        m = re.search(r'var\s+urlList\s*=\s*decryptDict\((\{.*?\})\)\s*[;\n\r]', html, re.DOTALL)
        if not m:
            return [], []
        raw_str = m.group(1)

        # 策略1：用 json.loads 解析（最安全）
        raw = None
        try:
            raw = self._parse_js_object(raw_str)
        except Exception:
            pass

        # 策略2：用 eval 解析（兼容性好但受限环境可能不支持）
        if raw is None:
            try:
                raw = eval(raw_str)
            except Exception:
                pass

        # 策略3：用 ast.literal_eval 解析
        if raw is None:
            try:
                import ast
                raw = ast.literal_eval(raw_str)
            except Exception:
                return [], []

        try:
            data = self._decrypt_obj(raw)
            sources = data.get("source", [])
            url_list = data.get("url_list", [])

            play_from = []
            play_url = []
            for i, source in enumerate(sources):
                if i >= len(url_list):
                    break
                episodes = url_list[i]
                if not episodes:
                    continue
                ep_list = []
                for ep in episodes:
                    sid = str(ep.get("sid", ""))
                    title = ep.get("title", "")
                    if not sid:
                        continue
                    ep_list.append(f"{title}${sid}")
                if ep_list:
                    play_from.append(str(source))
                    play_url.append("#".join(ep_list))
            return play_from, play_url
        except Exception:
            return [], []

    def _fetch_m3u8(self, sid, referer):
        """
        POST /source/ 获取真实 m3u8 播放地址
        sid: 纯数字的资源 ID
        """
        source_api = f"{self.site_url}/source/"
        post_headers = {
            'User-Agent': self.headers['User-Agent'],
            'X-Requested-With': 'XMLHttpRequest',
            'Content-Type': 'application/x-www-form-urlencoded',
            'Referer': referer,
        }

        # 策略1：使用 self.post（部分 TVBox 框架支持）
        try:
            resp = self.post(source_api, headers=post_headers, data={"id": sid})
            if resp and resp.text:
                url = resp.text.strip()
                if url and url.startswith("http"):
                    return url
        except Exception:
            pass

        # 策略2：使用 urllib.request（最通用）
        try:
            post_data = urllib.parse.urlencode({"id": sid}).encode('utf-8')
            req = urllib.request.Request(source_api, data=post_data, headers=post_headers, method='POST')
            with urllib.request.urlopen(req, timeout=15) as resp:
                url = resp.read().decode('utf-8').strip()
                if url and url.startswith("http"):
                    return url
        except Exception:
            pass

        return ""

    def _extract_videos(self, html):
        """从 HTML 中提取视频列表（首页 / 分类 / 搜索通用）"""
        videos = []
        pattern = re.compile(
            r'<a\s+href="(/(?:dianying|dianshiju|zongyi|dongman)/(\d+))"[^>]*class="thumbnail"[^>]*>.*?'
            r'<img[^>]*src="([^"]*)"[^>]*alt="([^"]*)"[^>]*>.*?'
            r'<div\s+class="note"><span>([^<]*)</span>',
            re.DOTALL
        )
        seen = set()
        for href, vid, pic, name, note in pattern.findall(html):
            if vid in seen:
                continue
            seen.add(vid)
            vod_name = name.strip() if name.strip() else vid
            videos.append({
                "vod_id": href.lstrip('/'),
                "vod_name": vod_name,
                "vod_pic": self._fix_url(pic),
                "vod_remarks": note.strip()
            })
        return videos

    # ========== 筛选配置 ==========

    def _get_filters(self):
        movie_genres = [
            {"n": "全部", "v": "0"}, {"n": "剧情", "v": "1"}, {"n": "喜剧", "v": "2"},
            {"n": "动作", "v": "3"}, {"n": "爱情", "v": "4"}, {"n": "科幻", "v": "5"},
            {"n": "悬疑", "v": "6"}, {"n": "惊悚", "v": "7"}, {"n": "恐怖", "v": "8"},
            {"n": "犯罪", "v": "9"}, {"n": "同性", "v": "10"}, {"n": "音乐", "v": "11"},
            {"n": "歌舞", "v": "12"}, {"n": "传记", "v": "13"}, {"n": "历史", "v": "14"},
            {"n": "战争", "v": "15"}, {"n": "西部", "v": "16"}, {"n": "奇幻", "v": "17"},
            {"n": "冒险", "v": "18"}, {"n": "灾难", "v": "19"}, {"n": "武侠", "v": "20"},
            {"n": "伦理", "v": "21"},
        ]
        zongyi_genres = [
            {"n": "全部", "v": "0"}, {"n": "真人秀", "v": "1"}, {"n": "脱口秀", "v": "2"},
            {"n": "纪录片", "v": "3"}, {"n": "传记", "v": "4"}, {"n": "歌舞", "v": "5"},
        ]
        movie_areas = [
            {"n": "全部", "v": "0"}, {"n": "中国大陆", "v": "1"}, {"n": "美国", "v": "2"},
            {"n": "香港", "v": "3"}, {"n": "台湾", "v": "4"}, {"n": "日本", "v": "5"},
            {"n": "韩国", "v": "6"}, {"n": "英国", "v": "7"}, {"n": "法国", "v": "8"},
            {"n": "德国", "v": "9"}, {"n": "意大利", "v": "10"}, {"n": "西班牙", "v": "11"},
            {"n": "印度", "v": "12"}, {"n": "泰国", "v": "13"}, {"n": "俄罗斯", "v": "14"},
            {"n": "伊朗", "v": "15"}, {"n": "加拿大", "v": "16"}, {"n": "澳大利亚", "v": "17"},
            {"n": "爱尔兰", "v": "18"}, {"n": "瑞典", "v": "19"}, {"n": "巴西", "v": "20"},
            {"n": "丹麦", "v": "21"},
        ]
        zongyi_areas = [
            {"n": "全部", "v": "0"}, {"n": "中国大陆", "v": "1"}, {"n": "美国", "v": "2"},
            {"n": "香港", "v": "3"}, {"n": "台湾", "v": "4"}, {"n": "日本", "v": "5"},
            {"n": "韩国", "v": "6"},
        ]
        dongman_areas = [
            {"n": "全部", "v": "0"}, {"n": "中国大陆", "v": "1"}, {"n": "美国", "v": "2"},
            {"n": "日本", "v": "3"}, {"n": "韩国", "v": "4"},
        ]
        years = [
            {"n": "全部", "v": "0"}, {"n": "2026", "v": "2026"}, {"n": "2025", "v": "2025"},
            {"n": "2024", "v": "2024"}, {"n": "2023", "v": "2023"}, {"n": "2022", "v": "2022"},
            {"n": "2021", "v": "2021"}, {"n": "2020", "v": "2020"}, {"n": "2019", "v": "2019"},
            {"n": "2018", "v": "2018"}, {"n": "2017", "v": "2017"}, {"n": "2016", "v": "2016"},
            {"n": "2015", "v": "2015"}, {"n": "2014", "v": "2014"}, {"n": "2013", "v": "2013"},
            {"n": "2012", "v": "2012"}, {"n": "2011", "v": "2011"}, {"n": "2010", "v": "2010"},
            {"n": "2009", "v": "2009"}, {"n": "2008", "v": "2008"}, {"n": "2007", "v": "2007"},
            {"n": "2006", "v": "2006"}, {"n": "2005", "v": "2005"}, {"n": "其他", "v": "1"},
        ]
        sorts = [
            {"n": "按时间", "v": "0"}, {"n": "按人气", "v": "1"}, {"n": "按评分", "v": "2"},
        ]

        def make(genres, areas):
            return [
                {"key": "genre", "name": "类型", "value": genres},
                {"key": "area", "name": "地区", "value": areas},
                {"key": "year", "name": "年份", "value": years},
                {"key": "sort", "name": "排序", "value": sorts},
            ]

        return {
            "dianying": make(movie_genres, movie_areas),
            "dianshiju": make(movie_genres, movie_areas),
            "zongyi": make(zongyi_genres, zongyi_areas),
            "dongman": make(movie_genres, dongman_areas),
        }

    # ========== 首页 ==========

    def homeContent(self, filter):
        categories = [
            {"type_id": "dianying", "type_name": "电影"},
            {"type_id": "dianshiju", "type_name": "电视剧"},
            {"type_id": "zongyi", "type_name": "综艺"},
            {"type_id": "dongman", "type_name": "动漫"},
        ]
        resp = self.fetch(self.site_url + "/", headers=self.headers)
        videos = self._extract_videos(resp.text) if resp else []
        return {
            "class": categories,
            "list": videos[:30],
            "filters": self._get_filters()
        }

    def homeVideoContent(self):
        return self.homeContent(False)

    # ========== 分类 ==========

    def categoryContent(self, tid, pg, filter, extend):
        page = int(pg) if pg else 1
        extend = extend or {}
        genre = extend.get("genre", "0")
        area = extend.get("area", "0")
        year = extend.get("year", "0")
        sort = extend.get("sort", "0")

        if genre == "0" and area == "0" and year == "0" and sort == "0":
            url = f"{self.site_url}/{tid}?page={page}"
        else:
            url = f"{self.site_url}/{tid}/{genre}-{area}-{year}-{sort}?page={page}"

        resp = self.fetch(url, headers=self.headers)
        videos = []
        pagecount = 1
        if resp:
            html = resp.text
            videos = self._extract_videos(html)
            m = re.search(r'class="pagination[^"]*"[^>]*>(.*?)</div>', html, re.DOTALL)
            if m:
                pages = re.findall(r'page=(\d+)', m.group(0))
                if pages:
                    pagecount = max(int(p) for p in pages)

        return {
            "list": videos,
            "page": page,
            "pagecount": pagecount if pagecount > 0 else 1,
            "limit": 24,
            "total": pagecount * 24 if pagecount > 0 else len(videos)
        }

    # ========== 搜索 ==========

    def searchContent(self, key, quick, pg="1"):
        page = int(pg) if pg else 1
        encoded = urllib.parse.quote(key)
        url = f"{self.site_url}/search?q={encoded}&page={page}"
        resp = self.fetch(url, headers=self.headers)
        videos = []
        pagecount = 1
        if resp:
            html = resp.text
            videos = self._extract_videos(html)
            m = re.search(r'class="pagination[^"]*"[^>]*>(.*?)</div>', html, re.DOTALL)
            if m:
                pages = re.findall(r'page=(\d+)', m.group(0))
                if pages:
                    pagecount = max(int(p) for p in pages)

        return {
            "list": videos,
            "page": page,
            "pagecount": pagecount if pagecount > 0 else 1,
            "limit": 24,
            "total": pagecount * 24 if pagecount > 0 else len(videos)
        }

    # ========== 详情 ==========

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        vid = str(ids[0])
        url = f"{self.site_url}/{vid}"
        resp = self.fetch(url, headers=self.headers)
        if not resp:
            return {"list": []}

        html = resp.text

        # ---- 标题 + 年份 ----
        name = vid
        year = ""
        title_match = re.search(r'<h1[^>]*class="product-title"[^>]*>(.*?)</h1>', html, re.DOTALL)
        if title_match:
            title_html = title_match.group(1)
            year_m = re.search(r'\((\d{4})\)', title_html)
            if year_m:
                year = year_m.group(1)
            name = re.sub(r'<[^>]+>', '', title_html).strip()
            name = re.sub(r'\(\d{4}\)', '', name).strip()
            name = re.sub(r'\d+\.\d+', '', name).strip()
            if not name:
                name = vid

        # ---- 封面图 ----
        pic = self.default_pic
        # 优先 og:image
        pic_match = re.search(r'<meta[^>]*property="og:image"[^>]*content="([^"]+)"', html)
        if pic_match:
            pic = self._fix_url(pic_match.group(1))
        else:
            # 查找 product-header 内的 thumb 图片（src 可能在 class 之前或之后）
            header_m = re.search(r'class="product-header"[^>]*>(.*?)</header>', html, re.DOTALL)
            if header_m:
                img_m = re.search(r'<img[^>]*>', header_m.group(1))
                if img_m:
                    src_m = re.search(r'src="([^"]+)"', img_m.group(0))
                    if src_m:
                        pic = self._fix_url(src_m.group(1))
            if pic == self.default_pic:
                # 全局查找 thumb 图片
                img_m = re.search(r'<img[^>]*class="[^"]*thumb[^"]*"[^>]*>', html)
                if img_m:
                    src_m = re.search(r'src="([^"]+)"', img_m.group(0))
                    if src_m:
                        pic = self._fix_url(src_m.group(1))

        # ---- 影视信息（导演 / 主演 / 类型 / 地区 / 简介）----
        director = ""
        actor = ""
        type_name = ""
        area = ""
        content = ""

        excerpts = re.findall(r'<div\s+class="product-excerpt">(.*?)</div>', html, re.DOTALL)
        for excerpt in excerpts:
            label_m = re.match(r'\s*(.*?)[：:]', excerpt)
            if not label_m:
                continue
            label = label_m.group(1).strip()
            span_m = re.search(r'<span>(.*?)</span>', excerpt, re.DOTALL)
            if not span_m:
                continue
            raw_val = span_m.group(1)
            val = re.sub(r'<[^>]+>', ' ', raw_val)
            val = re.sub(r'\s+', ' ', val).strip()

            if label == '导演' and not director:
                director = val
            elif label == '主演' and not actor:
                actor = val
            elif label == '类型' and not type_name:
                type_name = val
            elif label in ('制片国家/地区', '制片国家') and not area:
                area = val
            elif label in ('剧情简介', '简介') and not content:
                content = val

        # ---- 播放数据 ----
        play_from, play_url = self._get_play_data(html)
        if not play_url:
            play_from = ["默认线路"]
            play_url = [f"播放${vid}"]

        result = [{
            "vod_id": vid,
            "vod_name": name,
            "vod_pic": pic,
            "vod_content": content,
            "vod_actor": actor,
            "vod_director": director,
            "vod_year": year,
            "vod_area": area,
            "vod_type": type_name,
            "vod_play_from": '$$$'.join(play_from),
            "vod_play_url": '$$$'.join(play_url)
        }]
        return {"list": result}

    # ========== 播放 ==========

    def playerContent(self, flag, id, vipFlags):
        sid = id
        if "$" in id:
            sid = id.split("$")[-1]

        # 如果 sid 包含 "/"（来自兜底线路的 vid），提取纯数字部分
        if "/" in sid:
            sid = sid.rsplit("/", 1)[-1]

        referer = self.site_url + "/"

        # sid 是纯数字，POST /source/ 获取真实 m3u8
        m3u8_url = self._fetch_m3u8(sid, referer)

        if m3u8_url and ('.m3u8' in m3u8_url or '.mp4' in m3u8_url):
            return {
                "parse": 0,
                "url": m3u8_url,
                "header": self.headers
            }

        if not m3u8_url:
            m3u8_url = f"{self.site_url}/{sid}"

        return {
            "parse": 1,
            "url": m3u8_url,
            "header": self.headers
        }

    # ========== 辅助 ==========

    def isVideoFormat(self, url):
        return '.m3u8' in url or '.mp4' in url

    def manualVideoCheck(self):
        return False



# ---- TVBox 本地线路过滤（自动生成，勿改） ----
_TVBOX_DROP_LINES = ["优质(9)", "天堂(9)", "新浪(8)", "量子(9)", "金鹰(8)"]
_TVBOX_LINE_ORDER = ["优质(9)", "量子(9)", "新浪(8)", "天堂(9)", "金鹰(8)"]
_TVBOX_DROP_SUB = []
_TVBOX_ORDER_SUB = []
_TVBOX_SINK_SUB = []
_TVBOX_LINE_CAP = 4
_TVBOX_ZY_CDN = ["ffzy", "feifei", "yzzy", "cdnlz", "lzzy", "lzcdn", "lz-cdn", "bfzy", "rrcdnbf", "fengbao", "ffvip", "7bbffvip", "modujx", "modudm", "mujizybf", "jisuzy", "jisuzyv", "zuidazy", "wsyzym3u8", "xluuss", "bfvvs", "dytt", "phimgood", "ryiplay", "ryplay", "ruyijx", "gsuus", "guangsuzy", "maowushi", "ukuzi", "niuniuzy", "rstu6", "mzm3u8", "ppqrrs", "qqqrst", "hhuus", "bdzybf", "bfikuncdn", "wlcdn88", "dious", "ly166", "xgplay13", "taopianplay", "kuktxu", "2767.org", "892539"]
_TVBOX_ZY_API = "/api\\.php/(provide|providedown)|/inc/api_mac|provide/vod|providedown/vod"
_TVBOX_ZY_KW = ["量子", "非凡", "暴风", "魔都", "极速", "最大", "蜗牛", "影库", "红牛", "新浪", "光速", "如意", "卧龙", "无界", "人尽", "牛牛", "猫屋", "电影天堂", "天堂", "4K资源", "索尼", "无尽", "魔爪", "猫眼", "快车", "百度", "ikun", "速播", "站外", "西瓜", "淘宝片", "天空", "卧龙", "拍律", "xiguam3u8", "ikm3u8", "tpm3u8", "rym3u8", "taopian"]
_TVBOX_ZY_NEG = ["官方", "自营", "自有", "正版"]
_TVBOX_PN_FLAGS = ["腾讯", "腾讯视频", "qq", "爱奇艺", "爱奇艺视频", "iqiyi", "qiyi", "优酷", "优酷视频", "youku", "芒果TV", "芒果", "mgtv", "哔哩哔哩", "B站", "bilibili", "搜狐视频", "乐视视频", "PPTV", "咪咕视频", "央视频", "华数"]
_TVBOX_PN_HOSTS = ["v.qq.com", "film.qq.com", "iqiyi.com", "qiyipic.com", "youku.com", "mgtv.com", "bilibili.com", "b23.tv", "sohu.com", "le.com", "pptv.com", "miguvideo.com", "cntv.cn", "wasu.com"]
import re

def _tvbox_host_of(url):
    m = re.match(r'https?://([^/?]+)', str(url or ''))
    return m.group(1).split(':')[0].lower() if m else ''

def _tvbox_is_structural(url, flag=''):
    # 资源站线路（CDN/采集API/线路名关键词）与需解析平台线路（平台播放页）
    # 运行时判定：采样之外的线路靠签名兑底；否定词只压线路名正向信号。
    u = str(url or '')
    f = str(flag or '')
    if _TVBOX_ZY_API and re.search(_TVBOX_ZY_API, u):
        return True
    host = _tvbox_host_of(u)
    if host:
        for kw in _TVBOX_ZY_CDN:
            if kw in host:
                return True
        for h in _TVBOX_PN_HOSTS:
            if host == h or host.endswith('.' + h):
                return True
    for neg in _TVBOX_ZY_NEG:
        if neg and neg in f:
            return False
    for kw in _TVBOX_ZY_KW:
        if kw and kw in f:
            return True
    fl = f.lower()
    for name in _TVBOX_PN_FLAGS:
        if name.lower() in fl:
            return True
    return False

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
    keep = [(f, u) for f, u in zip(parts_from, parts_url) if f not in drop and not any(s in f for s in _TVBOX_DROP_SUB) and not _tvbox_is_structural(u, f)]
    if not keep or len(keep) == len(parts_from):
        return
    item['vod_play_from'] = '$$$'.join(f for f, _ in keep)
    item['vod_play_url'] = '$$$'.join(u for _, u in keep)

def _tvbox_sort_lines(result, order):
    if not order and not _TVBOX_ORDER_SUB:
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
