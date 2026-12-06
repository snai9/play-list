#!/usr/bin/python
# -*- coding: utf-8 -*-
"""
观影网站 TVBox/OK影视 爬虫  v8 - 双模式认证版
认证优先级：
  1. 账号密码（ext 中有 username+password）→ 自动登录，永不过期
  2. Cookie 降级（ext 中只有 cookie）→ 兼容旧用法，cookie 失效需手动更新
  3. 无认证 → 只能访问公开内容
其他特性：
  - 多域名自动检测（内置6个 + ext.hosts 自定义，优先级最高）
  - 登录表单含全部隐藏字段，与实际接口一致
"""
import re, json, base64, requests, time
from urllib.parse import quote
from base.spider import Spider

requests.packages.urllib3.disable_warnings(
    requests.packages.urllib3.exceptions.InsecureRequestWarning
)


class Spider(Spider):
    SKIP_KEYWORDS = ["网盘", "磁力", "下载", "云盘", "百度", "夸克", "迅雷"]
    POW_CHECK_STRINGS = ["powSolve", '"refresh":1', '"code":419']
    DEFAULT_LIMIT = 24
    HOME_LIST_SIZE = 20
    MIN_HOME_SIZE = 10

    # 内置已知域名（最新可用的放第一位）
    BUILTIN_HOSTS = [
        "https://www.xn--vcsx1ip8b8w4i.com",        # 黑客帝国（当前最新）
        "https://www.xn--kivn76b41nnhi.com",         # 星际穿越
        "https://www.xn--wcv59z.com",                # 教父
        "https://www.xn--74qz10cqsltibh40akss.com",  # 肖申克的救赎
        "https://www.xn--dpqv20e8ug6r8a.com",        # 阿甘正传
        "https://www.xn--10vr61a3xc5x3b.com",        # 盗梦空间
    ]

    def getName(self):
        return "观影"

    def _detect_host(self, extra_hosts=None):
        """
        按顺序探测域名可用性，返回第一个能正常响应的域名。
        extra_hosts 来自 ext.hosts，优先级高于内置列表。
        """
        candidates = []
        if extra_hosts:
            for h in extra_hosts:
                h = h.rstrip("/")
                if h and h not in candidates:
                    candidates.append(h)
        for h in self.BUILTIN_HOSTS:
            if h not in candidates:
                candidates.append(h)
        for host in candidates:
            try:
                r = requests.get(
                    host + "/tv",
                    headers={"User-Agent": self.ua},
                    timeout=8,
                    verify=False,
                    allow_redirects=True
                )
                if r.status_code == 200 and len(r.text) > 200:
                    return host
            except Exception:
                continue
        return self.BUILTIN_HOSTS[0]  # 全部失败时降级用第一个

    def init(self, extend=""):
        self.img = "https://s.tutu.pm/img"
        self.ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        )
        self.classes = {"mv": "电影", "tv": "剧集", "ac": "动漫"}
        self.username = ""
        self.password = ""
        self._login_ok = False

        self.session = requests.Session()
        self.session.verify = False
        self.session.headers.update({
            "User-Agent": self.ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })

        extra_hosts = []
        raw_cookie = ""
        if extend:
            try:
                cfg = extend if isinstance(extend, dict) else json.loads(extend)
                self.username = cfg.get("username", "")
                self.password = cfg.get("password", "")
                raw_cookie = cfg.get("cookie", "")
                h = cfg.get("hosts", [])
                if isinstance(h, str):
                    extra_hosts = [x.strip().rstrip("/") for x in h.split(",") if x.strip()]
                elif isinstance(h, list):
                    extra_hosts = [x.strip().rstrip("/") for x in h if x.strip()]
            except Exception:
                raw_cookie = extend  # 兼容直接传 cookie 字符串的旧用法

        self.host = (extra_hosts or self.BUILTIN_HOSTS)[0]
        self._extra_hosts = extra_hosts
        self._raw_cookie = raw_cookie
        self._session_ready = False
        self._last_error = ""
        self.session.headers.update({"Referer": self.host + "/"})
        return True

    def _ensure_session(self):
        if self._session_ready:
            return
        self.host = self._detect_host(self._extra_hosts)
        self.session.headers.update({"Referer": self.host + "/"})
        raw_cookie = self._raw_cookie

        if self.username and self.password:
            # ── 模式1：账号密码 ── 先 PoW，再登录
            for trigger in [self.host + "/tv"]:
                ok, html = self._do_pow_if_needed(trigger)
                if ok and not self._needs_pow(html):
                    break
            self._login_ok = self._login()

        elif raw_cookie:
            # ── 模式2：Cookie 降级 ── 注入 cookie 后过 PoW
            domain = self.host.replace("https://", "").replace("http://", "").rstrip("/")
            for pair in raw_cookie.split(";"):
                pair = pair.strip()
                if "=" not in pair:
                    continue
                k, v = pair.split("=", 1)
                k = k.strip()
                # browser_pow 由程序自动获取，不手动注入
                if k and k != "browser_pow":
                    self.session.cookies.set(k, v.strip(), domain=domain, path="/")
            for trigger in [self.host + "/tv"]:
                ok, html = self._do_pow_if_needed(trigger)
                if ok and not self._needs_pow(html):
                    break

        else:
            # ── 模式3：无认证 ── 仅过 PoW，只能访问公开内容
            for trigger in [self.host + "/tv"]:
                ok, html = self._do_pow_if_needed(trigger)
                if ok and not self._needs_pow(html):
                    break

        self._session_ready = True

    def destroy(self):
        try:
            self.session.close()
        except Exception:
            pass

    def _login(self):
        if not self.username or not self.password:
            return False
        try:
            domain = self.host.replace("https://", "").replace("http://", "").rstrip("/")
            for name in ["app_auth", "PHPSESSID"]:
                try:
                    self.session.cookies.clear(domain=domain, path="/", name=name)
                except Exception:
                    pass

            login_url = self.host + "/user/login"
            r = self.session.post(
                login_url,
                data={
                    "username": self.username,
                    "password": self.password,
                    "dosubmit": "1",
                    "siteid": "1",
                    "cookietime": "10506240",
                    "code": "",
                },
                headers={
                    "Referer": login_url,
                    "Origin": self.host,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "*/*",
                    "sec-fetch-dest": "empty",
                    "sec-fetch-mode": "cors",
                    "sec-fetch-site": "same-origin",
                },
                timeout=20
            )
            if "app_auth" in r.cookies:
                return True
            if self.session.cookies.get("app_auth"):
                return True
            try:
                d = r.json()
                if d.get("success") or d.get("code") == 200 or d.get("status") == "ok":
                    return True
            except Exception:
                pass
            return False
        except Exception:
            return False

    def _needs_pow(self, html):
        return any(s in html for s in self.POW_CHECK_STRINGS)

    def _solve_pow(self, n, x, t, max_seconds=6.0):
        """Compute x ** (2 ** t) mod n, allowing other Python threads to run."""
        if not isinstance(t, int) or not 0 <= t <= 250000:
            raise ValueError("Unsupported verification work factor")
        if n <= 1 or n.bit_length() > 8192 or x < 0 or x.bit_length() > 8192:
            raise ValueError("Unsupported verification integer size")
        deadline = time.monotonic() + max_seconds
        value = x % n
        for completed in range(0, t, 32):
            if time.monotonic() >= deadline:
                raise TimeoutError("Verification calculation budget exceeded")
            count = min(32, t - completed)
            value = pow(value, 1 << count, n)
            # sleep releases the GIL so Chaquopy can close Java/Python objects.
            time.sleep(0)
        return value

    def _do_pow_if_needed(self, trigger_url, max_retry=1):
        for attempt in range(max_retry):
            try:
                hdrs = {
                    "Referer": self.host + "/",
                    "User-Agent": self.ua,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
                }
                r = self.session.get(trigger_url, headers=hdrs, timeout=20)
                r.encoding = r.apparent_encoding or "utf-8"
                html = r.text
                if not self._needs_pow(html):
                    return True, html
                d = self.session.get(
                    self.host + "/res/pow",
                    headers={"Referer": trigger_url},
                    timeout=10
                ).json()
                if "N" not in d:
                    time.sleep(1)
                    continue
                n = int(d["N"], 16)
                x = int(d["x"], 16)
                t = int(d["t"])
                y = self._solve_pow(n, x, t)
                resp = self.session.post(
                    self.host + "/res/pow",
                    data={"y": format(y, "x")},
                    headers={"Referer": trigger_url},
                    timeout=15
                ).json()
                if resp.get("success"):
                    r = self.session.get(trigger_url, headers=hdrs, timeout=8)
                    r.encoding = r.apparent_encoding or "utf-8"
                    return not self._needs_pow(r.text), r.text
                time.sleep(0.5)
            except Exception:
                time.sleep(1)
        return False, ""

    def _get(self, u, ref=""):
        try:
            self._ensure_session()
            url = self.host + u if u.startswith("/") else u
            hdrs = {
                "Referer": ref or self.host + "/",
                "User-Agent": self.ua,
                "Accept": "*/*",
                "X-Requested-With": "XMLHttpRequest"
            }
            r = self.session.get(url, headers=hdrs, timeout=20)
            r.encoding = r.apparent_encoding or "utf-8"

            if self._needs_pow(r.text) or "请先登录" in r.text:
                # 先过 PoW
                self._do_pow_if_needed(self.host + "/tv")
                # 账号密码模式才能自动重新登录；cookie 模式无法自动续期
                if self.username and self.password:
                    self._login_ok = self._login()
                r = self.session.get(url, headers=hdrs, timeout=20)
                r.encoding = r.apparent_encoding or "utf-8"

            if r.status_code != 200:
                self._last_error = "网站返回 HTTP " + str(r.status_code)
                return ""
            if self._needs_pow(r.text):
                self._last_error = "网站验证未通过"
                return ""
            if "请先登录" in r.text or "/user/login" in r.url:
                self._last_error = "登录状态已失效"
                return ""
            self._last_error = ""
            return r.text
        except requests.Timeout:
            self._last_error = "连接网站超时"
            return ""
        except requests.RequestException:
            self._last_error = "连接网站失败"
            return ""
        except Exception as exc:
            self._last_error = "脚本异常 " + type(exc).__name__
            return ""

    def _json_get(self, u, ref=""):
        try:
            return json.loads(self._get(u, ref))
        except (ValueError, TypeError):
            if not self._last_error:
                self._last_error = "网站未返回有效数据"
            return {}

    def _b64e(self, o):
        s = o if isinstance(o, str) else json.dumps(
            o, ensure_ascii=False, separators=(",", ":")
        )
        return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")

    def _b64d(self, s):
        try:
            return json.loads(
                base64.urlsafe_b64decode((s + "=" * (-len(s) % 4)).encode()).decode()
            )
        except Exception:
            try:
                return base64.urlsafe_b64decode(
                    (s + "=" * (-len(s) % 4)).encode()
                ).decode()
            except Exception:
                return s

    def _obj(self, h, k):
        if not h:
            return None
        p = "_obj." + k
        i = h.find(p)
        if i < 0:
            return None
        i = h.find("=", i)
        if i < 0:
            return None
        i += 1
        while i < len(h) and h[i].isspace():
            i += 1
        if i >= len(h) or h[i] not in "[{":
            return None
        q = h[i]
        end = {"{": "}", "[": "]"}[q]
        deep = 0
        ins = False
        esc = False
        out = []
        for c in h[i:]:
            out.append(c)
            if esc:
                esc = False
                continue
            if c == "\\":
                esc = True
                continue
            if c == '"':
                ins = not ins
                continue
            if ins:
                continue
            if c == q:
                deep += 1
            elif c == end:
                deep -= 1
                if deep == 0:
                    break
        s = "".join(out).replace("\\/", "/").replace("\\'", "'")
        # 中文引号替换为 Unicode 转义，避免 json.loads 报错
        s = s.replace('\u201c', '\\u201c').replace('\u201d', '\\u201d')
        try:
            return json.loads(s)
        except Exception:
            s = re.sub(r",\s*([}\]])", r"\1", s)
            try:
                return json.loads(s)
            except Exception:
                return None

    def _pic(self, d, i):
        return f"{self.img}/{d}/{i}/256.webp" if d and i else ""

    def _vod(self, name, i, d, remarks="", extra=None):
        item = {
            "title": name or "未知",
            "id": str(i or ""),
            "dir": str(d or ""),
            "remarks": str(remarks or "")
        }
        if isinstance(extra, dict):
            item.update(extra)
        return {
            "vod_id": self._b64e(item),
            "vod_name": item["title"],
            "vod_pic": self._pic(item["dir"], item["id"]),
            "vod_remarks": item["remarks"]
        }

    def _list_from_api(self, tid, page=1, sort="uptime", genre="", region="", year="", lang="", quality="", status=""):
        if not tid:
            return []
        params = {
            "page": page,
            "sort": str(sort).strip() if sort else "uptime",
            "genre": str(genre).strip() if genre else "",
            "region": str(region).strip() if region else "",
            "year": str(year).strip() if year else "",
            "lang": str(lang).strip() if lang else "",
            "quality": str(quality).strip() if quality else "",
            "status": str(status).strip() if status else "",
        }
        parts = [f"{k}={quote(str(v))}" for k, v in params.items() if v]
        url = f"/res/{tid}?" + "&".join(parts)
        d = self._json_get(url, self.host + f"/{tid}")
        if not isinstance(d, dict):
            return []
        if "inlist" not in d:
            if not self._last_error:
                self._last_error = "网站未返回片单，可能需要重新验证或登录"
            return []
        inlist = d.get("inlist", {})
        if not isinstance(inlist, dict):
            return []
        items = []
        ts, ids, gs, ds, qs, ty = (
            inlist.get("t", []), inlist.get("i", []), inlist.get("g", []),
            inlist.get("d", []), inlist.get("q", []), inlist.get("ty", tid)
        )
        for n, name in enumerate(ts):
            vid = str(ids[n]) if n < len(ids) else ""
            remarks = str(gs[n]) if n < len(gs) else ""
            score = str(ds[n]) if n < len(ds) and ds[n] else ""
            tags = " ".join(qs[n]) if n < len(qs) and isinstance(qs[n], list) else ""
            remark = " ".join(filter(None, [remarks, score, tags]))
            items.append(self._vod(name, vid, ty, remark))
        return items

    def _suggest_items(self, tid=""):
        arr = []
        seen = set()
        cats = [tid] if tid else ["tv", "mv", "ac"]
        for cat in cats:
            videos = self._list_from_api(cat, page=1, sort="uptime")
            if not videos and self._last_error:
                break
            for v in videos:
                key = v["vod_id"]
                if key in seen:
                    continue
                seen.add(key)
                arr.append(v)
            if len(arr) >= self.HOME_LIST_SIZE:
                break
        if len(arr) < self.MIN_HOME_SIZE and not self._last_error:
            for cat in ["tv", "mv"]:
                if len(arr) >= self.HOME_LIST_SIZE:
                    break
                for v in self._list_from_api(cat, page=2, sort="uptime"):
                    key = v["vod_id"]
                    if key in seen:
                        continue
                    seen.add(key)
                    arr.append(v)
                    if len(arr) >= self.HOME_LIST_SIZE:
                        break
        return arr[:self.HOME_LIST_SIZE]

    def _build_filters(self):
        sort_opts = [
            {"n": "最新更新", "v": "uptime"},
            {"n": "评分最高", "v": "score"},
            {"n": "最热", "v": "hot"}
        ]
        genre_opts = [
            {"n": "全部", "v": ""}, {"n": "剧情", "v": "剧情"}, {"n": "喜剧", "v": "喜剧"},
            {"n": "爱情", "v": "爱情"}, {"n": "动作", "v": "动作"}, {"n": "科幻", "v": "科幻"},
            {"n": "古装", "v": "古装"}, {"n": "悬疑", "v": "悬疑"}, {"n": "惊悚", "v": "惊悚"},
            {"n": "犯罪", "v": "犯罪"}, {"n": "奇幻", "v": "奇幻"}, {"n": "战争", "v": "战争"},
            {"n": "历史", "v": "历史"}, {"n": "纪录", "v": "纪录"}
        ]
        region_opts = [
            {"n": "全部", "v": ""}, {"n": "大陆", "v": "大陆"}, {"n": "香港", "v": "香港"},
            {"n": "台湾", "v": "台湾"}, {"n": "日本", "v": "日本"}, {"n": "韩国", "v": "韩国"},
            {"n": "美国", "v": "美国"}, {"n": "欧美", "v": "欧美"}, {"n": "英国", "v": "英国"},
            {"n": "泰国", "v": "泰国"}, {"n": "其他", "v": "其他"}
        ]
        year_opts = [
            {"n": "全部", "v": ""}, {"n": "2026", "v": "2026"}, {"n": "2025", "v": "2025"},
            {"n": "2024", "v": "2024"}, {"n": "2023", "v": "2023"}, {"n": "2022", "v": "2022"},
            {"n": "2021", "v": "2021"}, {"n": "2020", "v": "2020"}, {"n": "2019", "v": "2019"}
        ]
        status_opts = [
            {"n": "全部", "v": ""}, {"n": "完结", "v": "完结"}, {"n": "连载", "v": "连载"}
        ]
        one = [
            {"key": "sort", "name": "排序", "value": sort_opts},
            {"key": "genre", "name": "类型", "value": genre_opts},
            {"key": "region", "name": "地区", "value": region_opts},
            {"key": "year", "name": "年份", "value": year_opts},
            {"key": "status", "name": "状态", "value": status_opts},
        ]
        return {k: one for k in self.classes}

    def homeContent(self, filter=False):
        return {
            "class": [{"type_id": k, "type_name": v} for k, v in self.classes.items()],
            "filters": self._build_filters()
        }

    def homeVideoContent(self):
        self._last_error = ""
        items = self._suggest_items("")
        if not items and self._last_error:
            items = [{
                "vod_id": "guanying_connection_status",
                "vod_name": "观影连接未完成",
                "vod_pic": "",
                "vod_remarks": self._last_error
            }]
        return {"list": items}

    def categoryContent(self, tid, pg, filter, extend):
        tid = str(tid).strip()
        page = int(pg) if str(pg).isdigit() else 1
        params = {"sort": "uptime", "genre": "", "region": "", "year": "", "status": ""}
        ext = {}
        if isinstance(extend, dict):
            ext = extend
        elif isinstance(extend, str) and extend.strip():
            try:
                ext = json.loads(extend)
            except Exception:
                pass
        for key in params:
            value = ext.get(key, "")
            if value:
                params[key] = str(value).strip()
        items = self._list_from_api(tid, page=page, **params)
        pagecount = page if len(items) < self.DEFAULT_LIMIT else page + 1
        return {
            "list": items,
            "page": page,
            "pagecount": pagecount,
            "limit": self.DEFAULT_LIMIT,
            "total": pagecount * self.DEFAULT_LIMIT,
            "filters": {}
        }

    def _parse_episodes(self, list_data):
        eps = []
        if not list_data:
            return eps
        for block in list_data:
            if not isinstance(block, list) or len(block) < 2:
                if isinstance(block, str):
                    eps.append(block.strip())
                continue
            parts_raw, nums_raw = block[0], block[1]
            if isinstance(parts_raw, list):
                parts = [str(p).replace("\r", "").replace("\n", "").strip() for p in parts_raw if p is not None]
                prefix = parts[0] if len(parts) >= 1 else ""
                suffix = "".join(parts[1:]) if len(parts) >= 2 else ""
            else:
                prefix = str(parts_raw).replace("\r", "").replace("\n", "").strip()
                suffix = ""
            if isinstance(nums_raw, int):
                eps.append(f"{prefix}{nums_raw}{suffix}")
            elif isinstance(nums_raw, list):
                if len(nums_raw) == 2 and isinstance(nums_raw[0], int) and isinstance(nums_raw[1], int) and nums_raw[1] > nums_raw[0]:
                    for n in range(nums_raw[0], nums_raw[1] + 1):
                        eps.append(f"{prefix}{n}{suffix}")
                else:
                    for n in nums_raw:
                        if isinstance(n, (int, str)):
                            eps.append(f"{prefix}{n}{suffix}")
            else:
                eps.append(f"{prefix}{nums_raw}{suffix}")
        return eps

    def _fetch_page_with_pow(self, url, headers, max_retries=3):
        """
        抓取播放页 HTML，自动处理 PoW。
        优先用 session.get，遇到 PoW 再触发解题，最多重试 max_retries 次。
        """
        self._ensure_session()
        for attempt in range(max_retries):
            try:
                r = self.session.get(url, headers=headers, timeout=20)
                r.encoding = r.apparent_encoding or "utf-8"
                html = r.text
                if not self._needs_pow(html):
                    return html
                # 触发 PoW 解题
                ok, pow_html = self._do_pow_if_needed(url)
                if ok:
                    # PoW 通过后再取一次页面
                    r2 = self.session.get(url, headers=headers, timeout=20)
                    r2.encoding = r2.apparent_encoding or "utf-8"
                    html2 = r2.text
                    if not self._needs_pow(html2):
                        return html2
            except Exception:
                if attempt < max_retries - 1:
                    time.sleep(1)
        return ""

    def _fetch_detail_html(self, dr, vid):
        """
        抓取详情页 HTML，三步走：
          1. 直接 GET /{dr}/{vid}（Referer = 分类列表页）
          2. 若遇 PoW → 解题后重试
          3. 若登录态失效（含 "请先登录"）→ 重新登录后再试
        """
        self._ensure_session()
        detail_url = f"{self.host}/{dr}/{vid}"
        ref = f"{self.host}/{dr}"
        hdrs = {
            "Referer": ref,
            "User-Agent": self.ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        for attempt in range(3):
            try:
                r = self.session.get(detail_url, headers=hdrs, timeout=20)
                r.encoding = r.apparent_encoding or "utf-8"
                html = r.text

                # PoW 拦截
                if self._needs_pow(html):
                    ok, _ = self._do_pow_if_needed(detail_url)
                    if ok:
                        r = self.session.get(detail_url, headers=hdrs, timeout=20)
                        r.encoding = r.apparent_encoding or "utf-8"
                        html = r.text

                # 登录态失效
                if "请先登录" in html or "login" in r.url:
                    if self.username and self.password:
                        self._do_pow_if_needed(f"{self.host}/tv")
                        self._login_ok = self._login()
                        r = self.session.get(detail_url, headers=hdrs, timeout=20)
                        r.encoding = r.apparent_encoding or "utf-8"
                        html = r.text

                if "_obj.player" in html or "vod-detail" in html or vid in html:
                    return html
            except Exception:
                time.sleep(1)
        return ""

    def _strip_tags(self, s):
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', s or '')).strip()

    def _parse_detail_meta(self, html):
        """从 _obj.d JSON 直接提取元数据，精准无误"""
        meta = {"year": "", "area": "", "actor": "", "director": "", "content": "", "remarks": ""}
        if not html:
            return meta

        # 直接读 _obj.d = {...}
        d = self._obj(html, "d")
        if not isinstance(d, dict):
            return meta

        meta["year"]     = str(d.get("year", ""))
        meta["director"] = " / ".join(d.get("daoyan", []))
        meta["actor"]    = " / ".join(d.get("zhuyan", []))
        meta["area"]     = " / ".join(d.get("diqu", []))
        meta["content"]  = d.get("summary", "")
        meta["remarks"]  = self._strip_tags(d.get("status", "")).split("，")[0].strip()

        return meta

    def detailContent(self, ids):
        if ids and ids[0] == "guanying_connection_status":
            return {"list": [{
                "vod_id": ids[0], "vod_name": "观影连接状态",
                "vod_content": "首页修复2。" + self._last_error,
                "vod_play_from": "", "vod_play_url": ""
            }]}
        item = self._b64d(ids[0])
        if not isinstance(item, dict):
            return {"list": []}
        dr = item.get("dir", "mv")
        vid = item.get("id", "")
        title = item.get("title", "未知")

        # ── Step 1：优先抓详情页 HTML（含 _obj.player 播放列表 + 元数据）──
        html = self._fetch_detail_html(dr, vid)
        player = self._obj(html, "player") if html else None
        pl = player.get("playlist", []) if isinstance(player, dict) else []

        # ── Step 2：HTML 取不到播放列表时降级走 REST API ──
        if not pl:
            down = self._json_get(f"/res/downurl/{dr}/{vid}", f"{self.host}/{dr}/{vid}")
            if isinstance(down, dict):
                pl = down.get("playlist", [])

        # ── Step 3：组装剧集列表 ──
        pf, pu = [], []
        for line in pl:
            if not isinstance(line, dict):
                continue
            name = line.get("t", "在线播放")
            if any(kw in name for kw in self.SKIP_KEYWORDS):
                continue
            eps = self._parse_episodes(line.get("list", []))
            if not eps:
                continue
            line_i = line.get("i", "")
            encoded = [
                f"{ep_name}${self._b64e({'line': line_i, 'ep': idx, 'ep_name': ep_name, 'vid': vid, 'dir': dr})}"
                for idx, ep_name in enumerate(eps, 1)
            ]
            pf.append(name)
            pu.append("#".join(encoded))

        if not pf:
            pf = ["在线播放"]
            pu = [f"正片${self._b64e({'line': vid, 'ep': 1, 'ep_name': '正片', 'vid': vid, 'dir': dr})}"]

        # ── Step 4：补充详情元数据 ──
        meta = self._parse_detail_meta(html)

        return {
            "list": [{
                "vod_id": ids[0],
                "vod_name": title,
                "vod_pic": self._pic(dr, vid),
                "vod_year": meta["year"],
                "vod_area": meta["area"],
                "vod_actor": meta["actor"],
                "vod_director": meta["director"],
                "vod_content": meta["content"],
                "vod_remarks": meta["remarks"] or item.get("remarks", ""),
                "vod_play_from": "$$$".join(pf),
                "vod_play_url": "$$$".join(pu)
            }]
        }

    def playerContent(self, flag, id, vipFlags):
        if not id or id == "noop":
            return {"parse": 0, "jx": 0, "url": ""}
        payload = self._b64d(id)
        if not isinstance(payload, dict):
            return {"parse": 0, "jx": 0, "url": ""}
        line_i = payload.get("line", "")
        ep_idx = payload.get("ep", 1)
        vid = payload.get("vid", line_i)
        dr = payload.get("dir", "tv")
        url = self._fetch_play_url(line_i, ep_idx, vid, dr)
        if url and url.startswith("http"):
            return {"parse": 0, "jx": 0, "url": url,
                    "header": {"User-Agent": self.ua, "Referer": self.host + f"/{dr}/{vid}"}}
        return {"parse": 0, "jx": 1, "url": f"{self.host}/py/{line_i}/{ep_idx}"}

    def _fetch_play_url(self, line_i, ep_idx, vid="", dr="tv"):
        if not line_i:
            return ""
        self._ensure_session()
        page_url = f"{self.host}/py/{line_i}/{ep_idx}"
        ref = f"{self.host}/{dr}/{vid}" if vid else f"{self.host}/{dr}"
        hdrs = {
            "Referer": ref,
            "User-Agent": self.ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        }
        try:
            html = self._fetch_page_with_pow(page_url, hdrs)
            if not html and self.username and self.password:
                self._do_pow_if_needed(f"{self.host}/{dr}")
                self._login_ok = self._login()
                html = self._fetch_page_with_pow(page_url, hdrs)
            if html:
                player = self._obj(html, "player")
                if isinstance(player, dict):
                    url = player.get("url", "").strip()
                    if url.startswith("http"):
                        return url
                m = re.search(r'"url"\s*:\s*"(https?[^"]+\.m3u8)"', html)
                if m:
                    return m.group(1).replace("\\/", "/")
        except Exception:
            pass
        return ""

    # ─────────────────────────────────────────────────────────
    # 调试工具：把详情页关键 HTML 片段 dump 成搜索结果返回
    # 用法：在 TVBox 搜索框输入  __debug__:{dr}/{vid}
    #       例如：__debug__:tv/12345
    # 返回的"搜索结果"的 vod_content 就是 HTML 片段，方便肉眼核对结构
    # ─────────────────────────────────────────────────────────
    def searchContent(self, key, quick, pg="1"):
        key = str(key).strip() if key else ""
        # 调试模式
        if key.startswith("__debug__:"):
            parts = key[len("__debug__:"):].strip().split("/")
            dr = parts[0] if parts else "tv"
            vid = parts[1] if len(parts) > 1 else ""
            if vid:
                html = self._fetch_detail_html(dr, vid)
                meta = self._parse_detail_meta(html)
                # 截取 HTML 中间 2000 字符帮助定位结构
                snippet = html[max(0, len(html)//2 - 1000): len(html)//2 + 1000] if html else "抓取失败"
                snippet_clean = re.sub(r'<script[\s\S]*?</script>', '', snippet)
                snippet_clean = re.sub(r'<style[\s\S]*?</style>', '', snippet_clean)
                return {
                    "list": [{
                        "vod_id": self._b64e({"id": vid, "dir": dr, "title": "DEBUG"}),
                        "vod_name": f"[调试] {dr}/{vid}",
                        "vod_pic": self._pic(dr, vid),
                        "vod_remarks": f"导演:{meta['director']} 地区:{meta['area']} 年:{meta['year']}",
                        "vod_content": f"演员:{meta['actor']}\n简介:{meta['content']}\n---HTML片段---\n{snippet_clean[:800]}"
                    }],
                    "page": 1, "pagecount": 1, "limit": 1, "total": 1
                }
        # 正常搜索
        from urllib.parse import quote as _q
        d = self._json_get("/res/search_suggest?q=" + _q(key))
        items = [
            self._vod(v.get("title", ""), v.get("id", ""), v.get("dir", "mv"), v.get("year", ""), v)
            for v in (d if isinstance(d, list) else [])
        ]
        return {"list": items, "page": 1, "pagecount": 1, "limit": 30, "total": len(items)}
