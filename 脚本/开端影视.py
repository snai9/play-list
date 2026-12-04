# -*- coding: utf-8 -*-

from Crypto.Cipher import AES
import sys, json, base64, urllib3
from base.spider import Spider
from urllib.parse import urljoin
from Crypto.Util.Padding import unpad
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
sys.path.append('..')

class Spider(Spider):
    host, site, path, timeout, targets = '','','', 5, {b'\xb1\xa1\xa6\xe2'.decode('big5'), b'\xc2\xd7\xc0\xed'.decode('gbk'), b'\xba\xd6\xa7Q'.decode('big5'), b"\xff\xfe\x0cT'`".decode('utf-16')}
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_13_2; rv:107) Gecko/20100101 Firefox/98',
        'Accept-Encoding': 'gzip',
        'referer': '',
        'Cookie': ''
    }

    def init(self, extend=''):
        try:
            if extend:
                ext = json.loads(extend)
            else:
                ext = {'host':'https://api.kaiduan.fun','path':{'search':'/user/movie/cms/v1/search?name={key}&page=1&count=10','detail':'/user/movie/cms/v1/play?id='}}
            self.host = ext['host'].rstrip('/')
            self.headers['referer'] =  f'{self.host}/'
            self.headers['Cookie'] = f'{self.host}/'
            self.site = ext.get('site')
            self.path = ext.get('path')
            timeout = ext.get('timeout')
            if timeout: self.timeout = timeout
        except Exception:
            self.host = ''

    def homeContent(self, filter):
        if not self.host: return None
        return {'class':[{'type_id':'电影','type_name':'电影'},{'type_id':'连续剧','type_name':'连续剧'},{'type_id':'动漫','type_name':'动漫'},{'type_id':'短剧','type_name':'短剧'},{'type_id':'综艺','type_name':'综艺'},{'type_id':'纪录片','type_name':'纪录片'}]}

    def homeVideoContent(self):
        return self.categoryContent('电影,连续剧,动漫,短剧,综艺,纪录片',1,False,{})

    def categoryContent(self, tid, pg, filter, extend):
        if not self.host: return None
        response = self.fetch(f'{self.host}/user/movie/cms/v1/category?count=20&names={tid}&page={pg}',headers=self.headers, verify=False, timeout=self.timeout).text
        data = json.loads(self.decrypt(response))['datas']
        videos = self.arr2vods(data)
        return {'list': videos}

    def searchContent(self, key, quick, pg='1'):
        if not self.host or str(pg) != '1': return None
        if self.site:
            path = f'/other/module?name={self.site}&params=search|{key}'
        else:
            if '{key}' in self.path['search']:
                path = self.path['search'].replace('{key}',key)
            else:
                path = f"{self.path['search']}{key}"
        if not path.startswith('http'):
            path = f'{self.host}{path}'
        response = self.decrypt(self.fetch(path, headers=self.headers, verify=False, timeout=self.timeout).text)
        response = json.loads(response)
        if 'datas' in response or 'data' in response:
            data = response.get('datas',response.get('data'))
        else:
            data = response
        videos = self.arr2vods(data)
        return {'list': videos, 'page': pg}

    def detailContent(self, ids):
        if not self.host: return None
        if str(ids[0]).startswith('http'):
            path = ids[0]
        else:
            if '{key}' in ids[0]:
                path = self.path['detail'].replace('{key}',ids[0])
            else:
                path = f"{self.path['detail']}{ids[0]}"
            if not path.startswith('http'): path = f'{self.host}{path}'
        data = self.decrypt(self.fetch(path,headers=self.headers, verify=False, timeout=self.timeout).text)
        raw_data = json.loads(data)
        show, play_urls = [], []
        if 'data' in raw_data:
            data = raw_data['data']
        else:
            data = raw_data
        classify = data.get('classify',data.get('category',data.get('vodClass')))
        if isinstance(classify, str) and any(i in classify for i in self.targets): return None
        urls2 = []
        for i in data.get('episodes',data.get('episodeList',[])):
            if isinstance(i,dict) and 'episode' in i:
                urls = []
                for j in i['episode']:
                    urls.append(f"{j['name']}${j['url']}")
                show.append(i.get('title', i.get('name')))
                play_urls.append('#'.join(urls))
            else:
                urls2.append(f"{i['name']}${i['url']}")
        if urls2:
            show.append('1线')
            play_urls = ['#'.join(urls2)]
        if not(show and play_urls) and 'datas' in raw_data:
            for i in raw_data['datas']:
                show.append(i['name'])
                play_urls.append(i['urls'])
        video = {
            'vod_id': ids[0],
            'vod_name': data.get('name',data.get('vodName')),
            'vod_pic': data.get('pic',data.get('vodPic')),
            'vod_remarks': data.get('remarks',data.get('vodRemarks')),
            'vod_year': data.get('year',data.get('vodYear')),
            'vod_area': data.get('area',data.get('vodArea')),
            'vod_actor': data.get('actor',data.get('vodActor')),
            'vod_director': data.get('director',data.get('vodDirector')),
            'vod_content': data.get('details',data.get('vodContent',data.get('content'))),
            'vod_play_from': '$$$'.join(show),
            'vod_play_url': '$$$'.join(play_urls),
            'type_name': classify
        }
        return {'list': [video]}

    def playerContent(self, flag, url, vip_flags):
        try:
            if '|' in url: url = self.raw_url(url)
        except Exception:
            pass
        return { 'jx': 0, 'parse': '0', 'url': url, 'header': {'User-Agent':'ijkplayer/1.0.0 (Linux;Android 11) ExoPlayerLib/2.14.1','Accept-Encoding':'gzip'}}

    def decrypt(self,data):
        prefix = "AkEdSJx"
        if not data.startswith(prefix): return data
        base64_str = data[len(prefix):]
        decode_bytes = base64.b64decode(base64_str)
        if len(decode_bytes) < 32:
            raise ValueError("加密数据长度不足")
        key = decode_bytes[:16]
        iv = decode_bytes[16:32]
        ciphertext = decode_bytes[32:]
        cipher = AES.new(key, AES.MODE_CBC, iv)
        plaintext_bytes = unpad(cipher.decrypt(ciphertext), AES.block_size)
        return plaintext_bytes.decode('utf-8')

    def arr2vods(self,arr):
        videos = []
        for i in arr:
            classify = i.get('classify',i.get('category',i.get('vodClass')))
            if not(isinstance(classify, str) and any(i in classify for i in self.targets)):
                videos.append({
                    'vod_id': i.get('url',i.get('vodId',i.get('id'))),
                    'vod_name': i.get('name',i.get('vodName')),
                    'vod_pic': i.get('pic',i.get('vodPic')),
                    'vod_remarks': i.get('remarks',i.get('vodRemarks')),
                    'vod_year': i.get('year',i.get('vodYear')),
                    'type_name': classify
                })
        return videos

    def raw_url(self,original_url):
        try:
            response = self.fetch(original_url,allow_redirects=False,stream=True,timeout=20)
            if 300 <= response.status_code < 400:
                redirect_location = response.headers.get('Location')
                if redirect_location:
                    real_url = urljoin(original_url, redirect_location)
                    return real_url
            return original_url
        except Exception:
            return original_url

    def getName(self):
        pass

    def isVideoFormat(self, url):
        pass

    def manualVideoCheck(self):
        pass

    def destroy(self):
        pass

    def localProxy(self, param):
        pass



# ---- TVBox 本地线路过滤（自动生成，勿改） ----
_TVBOX_DROP_LINES = ["1080zyk", "360zy", "bfzym3u8", "ffm3u8", "ikm3u8", "kdjx", "lzm3u8", "modum3u8", "rym3u8", "xiguam3u8"]
_TVBOX_LINE_ORDER = ["xiguam3u8", "lzm3u8", "ffm3u8", "1080zyk", "bfzym3u8", "rym3u8", "360zy", "modum3u8", "ikm3u8", "kdjx"]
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
