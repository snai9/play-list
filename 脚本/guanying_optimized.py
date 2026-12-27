#!/usr/bin/python
# -*- coding: utf-8 -*-
"""
观影。仅显示西瓜线路，登录信息保存在电视应用的私有目录。
未配置登录时在电视弹窗输入，也可通过本机 9978 代理表单填写。
"""
import re, json, base64, requests, time, math
import hmac
import os
import sys
import threading
from urllib.parse import quote, urljoin, urlsplit, parse_qs
from base.spider import Spider

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
_M3U8_URL_RE = re.compile(r'"url"\s*:\s*"(https?[^"]+\.m3u8)"')
_URI_ATTR_RE = re.compile(r'(?<![A-Z0-9-])URI="([^"]+)"')
_SCRIPT_RE = re.compile(r"<script[\s\S]*?</script>")
_STYLE_RE = re.compile(r"<style[\s\S]*?</style>")

requests.packages.urllib3.disable_warnings(
    requests.packages.urllib3.exceptions.InsecureRequestWarning
)


class Spider(Spider):
    SKIP_KEYWORDS = ["网盘", "磁力", "下载", "云盘", "百度", "夸克", "迅雷"]
    POW_CHECK_STRINGS = ["powSolve", '"refresh":1', '"code":419']
    DEFAULT_LIMIT = 24
    HOME_LIST_SIZE = 20
    MIN_HOME_SIZE = 10
    AUTH_ITEM = "guanying_login_settings"
    MANIFEST_CACHE_BYTES = 1024 * 1024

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
        并行探测域名可用性，按候选顺序返回第一个能正常响应的域名。
        extra_hosts 来自 ext.hosts，优先级高于内置列表。
        原版串行探测最坏要等 6 个域名 x 8 秒；并行后最坏约 8 秒。
        """
        candidates = []
        for host in list(extra_hosts or []) + list(self.BUILTIN_HOSTS):
            host = str(host).rstrip("/")
            if host and host not in candidates:
                candidates.append(host)

        def probe(host):
            try:
                r = requests.get(
                    host + "/tv",
                    headers={"User-Agent": self.ua},
                    timeout=8,
                    verify=False,
                    allow_redirects=True
                )
                return r.status_code == 200 and len(r.text) > 200
            except Exception:
                return False

        if len(candidates) <= 1:
            return candidates[0] if candidates and probe(candidates[0]) else self.BUILTIN_HOSTS[0]
        try:
            from concurrent.futures import ThreadPoolExecutor
            pool = ThreadPoolExecutor(max_workers=len(candidates))
            try:
                futures = [pool.submit(probe, host) for host in candidates]
                deadline = time.monotonic() + 9
                for host, future in zip(candidates, futures):
                    try:
                        if future.result(timeout=max(0.1, deadline - time.monotonic())):
                            return host
                    except Exception:
                        continue
            finally:
                pool.shutdown(wait=False)
        except Exception:
            for host in candidates:
                if probe(host):
                    return host
        return self.BUILTIN_HOSTS[0]  # 全部失败时降级用第一个

    def init(self, extend=""):
        self.img = "https://s.tutu.pm/img"
        self.ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        )
        self.classes = {"tv": "剧集", "mv": "电影", "zy": "综艺"}
        self.username = ""
        self.password = ""
        self._login_ok = False
        self._auth_lock = threading.RLock()
        self._ui_refs = []
        self._dialog_open = False
        self._prompted = False
        self._auth_message = ""
        self._verification = {}
        self._login_qr_status = {"state": "not_opened"}
        self._wallpaper_status = {"state": "not_checked"}
        self._wallpaper_lock = threading.RLock()
        self._wallpaper_next_check = 0
        self._login_images = []
        self._form_token = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
        self._pair_code = "%06d" % (int.from_bytes(os.urandom(4), "big") % 1000000)
        self._pair_failures = 0
        self._pair_blocked_until = 0
        self._auth_path = self._private_auth_path()
        self._ad_enabled = True
        self._ad_mode = "website"
        self._force_ad_filter_settings = False
        self._forced_ad_filter_settings = None
        self._diagnostic_url = ""
        self._diagnostic_label = ""
        self._diagnostic_status = {"state": "not_configured", "attempts": 0}
        self._ad_status = {"state": "idle"}
        self._manifest_lock = threading.RLock()
        self._manifests = {}
        # Real media requests traverse the source proxy. This stage is
        # byte-preserving until decoder/PTS/encoder validation authorizes a cut.
        self._media_lock = threading.RLock()
        self._media = {}
        # Bound simultaneous full-segment buffers to cap player-prefetch peaks.
        self._media_fetch_slots = threading.BoundedSemaphore(3)
        self.MEDIA_CACHE_SECONDS = 3600
        # A diagnostic VOD playlist may contain hundreds of TS segments.
        # Keep enough bounded proxy tokens for the entire 692-segment fixture.
        self.MEDIA_TOKEN_LIMIT = 1024
        self.MEDIA_MAX_BYTES = 8 * 1024 * 1024
        # Passive MPEG-TS/PES/PTS probe. It observes the exact bytes that are
        # returned to the player and never changes the passthrough payload.
        self.MEDIA_PROBE_MAX_PTS = 128

        self.session = requests.Session()
        self.session.verify = False
        try:
            from requests.adapters import HTTPAdapter
            _adapter = HTTPAdapter(pool_connections=6, pool_maxsize=10)
            self.session.mount("https://", _adapter)
            self.session.mount("http://", _adapter)
        except Exception:
            pass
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
                self._cfg_site_key = str(cfg.get("site_key") or cfg.get("siteKey") or "")
                self._diagnostic_url = str(cfg.get("diagnostic_url") or "")
                self._diagnostic_label = str(cfg.get("diagnostic_label") or "")[:80]
                self._ad_enabled = cfg.get("filter_ads", True) not in (False, 0, "false")
                if cfg.get("ad_filter_mode") in ("website", "signature"):
                    self._ad_mode = cfg["ad_filter_mode"]
                self._force_ad_filter_settings = cfg.get("force_ad_filter_settings") is True
                if self._force_ad_filter_settings:
                    self._forced_ad_filter_settings = (self._ad_enabled, self._ad_mode)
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
        saved = self._read_auth()
        if saved is not None:
            self.username = str(saved.get("username") or "")
            self.password = str(saved.get("password") or "")
            self._raw_cookie = str(saved.get("cookie") or "")
        self._session_ready = False
        self._last_error = ""
        self.session.headers.update({"Referer": self.host + "/"})
        try:
            with open(self._playback_settings_path(), "r", encoding="utf-8") as stream:
                playback = json.load(stream)
                self._ad_enabled = playback.get("filter_ads", self._ad_enabled) not in (False, 0, "false")
                if playback.get("ad_filter_mode") in ("website", "signature"):
                    self._ad_mode = playback["ad_filter_mode"]
        except (OSError, ValueError, AttributeError):
            pass
        if self._forced_ad_filter_settings is not None:
            self._ad_enabled, self._ad_mode = self._forced_ad_filter_settings
        # siteKey 修正后本地代理可达，恢复默认广告过滤，首页开关可切直连
        self._prepare_wallpaper_cache()
        return True

    def _prepare_wallpaper_cache(self):
        """Downsample the client's cached wallpaper before another page opens.

        Keep this deliberately small: the client may decode the image again while
        inflating a new Activity. A 320x180 JPEG bounds that transient bitmap to
        about 225 KiB in ARGB_8888, while the original stays intact on failure.
        """
        with self._wallpaper_lock:
            now = time.monotonic()
            if now < self._wallpaper_next_check:
                return
            self._wallpaper_next_check = now + 30
            bitmap, stream, temporary = None, None, ""
            try:
                from java import jclass
                file = jclass("com.github.catvod.utils.Path").wallCache()
                path = str(file.getAbsolutePath())
                if not os.path.isfile(path):
                    self._wallpaper_status = {"state": "no_cache"}
                    return
                original = os.stat(path)
                factory = jclass("android.graphics.BitmapFactory")
                options_class = jclass("android.graphics.BitmapFactory$Options")
                bounds = options_class()
                bounds.inJustDecodeBounds = True
                factory.decodeFile(path, bounds)
                width, height = int(bounds.outWidth), int(bounds.outHeight)
                if width <= 0 or height <= 0:
                    self._wallpaper_status = {"state": "unreadable_kept"}
                    return
                if width <= 320 and height <= 180:
                    if self._wallpaper_status.get("state") != "resized":
                        self._wallpaper_status = {"state": "within_limit", "width": width, "height": height}
                    return
                sample = 1
                while width / sample > 320 or height / sample > 180:
                    sample *= 2
                options = options_class()
                options.inSampleSize = sample
                options.inScaled = False
                bitmap = factory.decodeFile(path, options)
                if bitmap is None:
                    raise ValueError("背景缓存缩图失败")
                small_width, small_height = int(bitmap.getWidth()), int(bitmap.getHeight())
                if small_width > 320 or small_height > 180:
                    raise ValueError("背景缓存尺寸仍然过大")
                temporary = path + ".guanying-small.tmp"
                stream = jclass("java.io.FileOutputStream")(temporary)
                if not bitmap.compress(jclass("android.graphics.Bitmap$CompressFormat").JPEG, 85, stream):
                    raise OSError("背景缓存保存失败")
                stream.flush()
                stream.close()
                stream = None
                current = os.stat(path)
                if (current.st_mtime_ns, current.st_size) != (original.st_mtime_ns, original.st_size):
                    self._wallpaper_status = {"state": "changed_retry"}
                    return
                os.replace(temporary, path)
                self._wallpaper_status = {"state": "resized", "original_width": width,
                    "original_height": height, "width": small_width, "height": small_height}
            except ImportError:
                self._wallpaper_status = {"state": "unavailable"}
            except Exception as exc:
                self._wallpaper_status = {"state": "original_kept", "error": type(exc).__name__}
            finally:
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
                if bitmap is not None:
                    try:
                        bitmap.recycle()
                    except Exception:
                        pass
                if temporary and os.path.isfile(temporary):
                    try:
                        os.remove(temporary)
                    except OSError:
                        pass

    def _memory_status(self):
        status = {"wallpaper": dict(self._wallpaper_status)}
        with self._manifest_lock:
            status["manifest_cached_bytes"] = sum(sys.getsizeof(item["body"]) for item in self._manifests.values() if "body" in item)
            status["manifest_cache_limit_bytes"] = self.MANIFEST_CACHE_BYTES
        try:
            from java import jclass
            runtime = jclass("java.lang.Runtime").getRuntime()
            status["java_heap_max_mb"] = round(runtime.maxMemory() / 1048576.0, 1)
            status["java_heap_used_mb"] = round((runtime.totalMemory() - runtime.freeMemory()) / 1048576.0, 1)
        except Exception:
            pass
        return status

    def _playback_settings_path(self):
        return os.path.join(os.path.dirname(self._auth_path), "playback.json") if self._auth_path else ""

    def _save_ad_setting(self, enabled, mode="website"):
        if mode not in ("website", "signature"):
            raise ValueError("不支持的广告过滤模式")
        path = self._playback_settings_path()
        if not path:
            raise OSError("应用私有存储不可用")
        with self._auth_lock:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            temporary = path + ".tmp"
            try:
                with open(temporary, "w", encoding="utf-8") as stream:
                    json.dump({"filter_ads": bool(enabled), "ad_filter_mode": mode}, stream)
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.remove(temporary)
            with self._manifest_lock:
                self._ad_enabled = bool(enabled)
                self._ad_mode = mode
                self._ad_status = {"state": "idle" if enabled else "disabled", "mode": mode}
                for entry in self._manifests.values():
                    entry.pop("body", None)
                    entry.pop("status", None)
                    entry.pop("filter_key", None)
        return "广告过滤已" + ("开启" if enabled else "关闭") + "，请退出当前播放后重新打开剧集生效"

    def _ensure_session(self):
        with self._auth_lock:
            self._prepare_session()

    def _prepare_session(self):
        if self._session_ready:
            return
        if not self._has_auth():
            self._last_error = "请先打开观影登录设置"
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
            if not ok:
                self._last_error = self._verification.get("error") or "网站验证未通过"
                return
            self._login_ok = self._login()
            if not self._login_ok:
                self._last_error = "账号登录未成功，请检查登录设置"
                return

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
            if not ok:
                self._last_error = self._verification.get("error") or "网站验证未通过"
                return

        else:
            # ── 模式3：无认证 ── 仅过 PoW，只能访问公开内容
            for trigger in [self.host + "/tv"]:
                ok, html = self._do_pow_if_needed(trigger)
                if ok and not self._needs_pow(html):
                    break

        self._session_ready = True
        self._persist_session_cookie()

    def _private_auth_path(self):
        try:
            from java import jclass
            app = jclass("com.chaquo.python.Python").getPlatform().getApplication()
            return os.path.join(str(app.getFilesDir().getAbsolutePath()), "guanying", "login.json")
        except Exception:
            return ""

    def _read_auth(self):
        if not self._auth_path or not os.path.isfile(self._auth_path):
            return None
        try:
            with open(self._auth_path, "r", encoding="utf-8") as stream:
                data = json.load(stream)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            self._auth_message = "本地登录信息读取失败，请重新保存"
            return None

    def _write_auth(self, data):
        if not self._auth_path:
            raise OSError("应用私有存储不可用")
        folder = os.path.dirname(self._auth_path)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        temporary = self._auth_path + ".tmp"
        try:
            with open(temporary, "w", encoding="utf-8") as stream:
                os.chmod(temporary, 0o600)
                json.dump(data, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._auth_path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    def _has_auth(self):
        return bool(self._raw_cookie or (self.username and self.password))

    def _save_credentials(self, username, password, cookie):
        username, password, cookie = str(username).strip(), str(password), str(cookie).strip()
        if cookie:
            if "=" not in cookie or any(c in cookie for c in "\r\n"):
                raise ValueError("请粘贴完整 Cookie，格式为 名称=值; 名称=值")
            data = {"username": "", "password": "", "cookie": cookie}
        elif username and password:
            data = {"username": username, "password": password, "cookie": ""}
        else:
            raise ValueError("请填写账号和密码，或者填写 Cookie")
        with self._auth_lock:
            self._write_auth(data)
            self.username, self.password, self._raw_cookie = data["username"], data["password"], data["cookie"]
            self.session.cookies.clear()
            self._session_ready = False
            self._login_ok = False
            self._last_error = ""
        return "已保存到本机，请返回首页或重新进入观影验证登录"

    def _clear_credentials(self):
        with self._auth_lock:
            self._write_auth({"username": "", "password": "", "cookie": ""})
            self.username = self.password = self._raw_cookie = ""
            self.session.cookies.clear()
            self._session_ready = False
            self._login_ok = False
        return "本机登录信息已清除"

    def _persist_session_cookie(self):
        if not self._auth_path or not self._has_auth():
            return
        cookie = "; ".join(c.name + "=" + c.value for c in self.session.cookies)
        if not cookie:
            return
        try:
            data = {"username": self.username, "password": self.password, "cookie": cookie}
            if self._read_auth() != data:
                self._write_auth(data)
        except OSError:
            self._auth_message = "登录已加载，但本地保存失败"

    def _site_key(self):
        cfg_key = getattr(self, "_cfg_site_key", "")
        if cfg_key:
            return str(cfg_key)
        for attr in ("getSiteKey", "siteKey", "site_key", "key"):
            try:
                value = getattr(self, attr, None)
                value = value() if callable(value) else value
                if value:
                    return str(value)
            except Exception:
                continue
        return "观影_py"

    def _login_url(self):
        try:
            base = self.getProxyUrl(local=False)
            if not base or not base.startswith("http"):
                return ""
            return base + ("&" if "?" in base else "?") + "siteKey=" + quote(self._site_key()) + "&gy=login"
        except Exception:
            return ""

    def _login_status(self):
        """Read-only diagnostics. Never return credentials, pair codes or session IDs."""
        saved = self._read_auth()
        cookie = str((saved or {}).get("cookie") or "")
        names = {part.strip().split("=", 1)[0] for part in cookie.split(";") if "=" in part}
        return {
            "version": "20261207-low-memory-1",
            "storage_path": self._auth_path,
            "file_exists": bool(self._auth_path and os.path.isfile(self._auth_path)),
            "file_readable": saved is not None,
            "saved_account": bool((saved or {}).get("username") and (saved or {}).get("password")),
            "saved_cookie": bool(cookie),
            "saved_cookie_fields": {key: key in names for key in ("PHPSESSID", "app_auth", "browser_verified", "browser_pow")},
            "credentials_loaded": self._has_auth(),
            "session_ready": self._session_ready,
            "host": self.host,
            "last_error": self._last_error,
            "verification": dict(self._verification),
            "login_qr": dict(self._login_qr_status),
            "filter_ads": self._ad_enabled,
            "ad_filter_mode": self._ad_mode,
            "ad_filter": dict(self._ad_status),
            "play_diag": dict(getattr(self, "_play_diag", {})),
            "manifest_diagnostic": dict(self._diagnostic_status),
            "memory": self._memory_status(),
        }

    def _login_qr_bitmap(self, url):
        # Reuse the client's local encoder; the payload is only the LAN settings URL.
        try:
            from java import jclass
            backend = "client_helper"
            try:
                bitmap = jclass("com.fongmi.android.tv.utils.QRCode").getBitmap(url, 200, 4)
            except Exception:
                bitmap = None
            if bitmap is None:
                backend = "zxing"
                writer = jclass("com.google.zxing.MultiFormatWriter")()
                matrix = writer.encode(url, jclass("com.google.zxing.BarcodeFormat").QR_CODE, 1, 1)
                width, height = matrix.getWidth(), matrix.getHeight()
                pixels = [-16777216 if matrix.get(x, y) else -1 for y in range(height) for x in range(width)]
                bitmap = jclass("android.graphics.Bitmap").createBitmap(width, height, jclass("android.graphics.Bitmap$Config").ARGB_8888)
                bitmap.setPixels(pixels, 0, width, 0, 0, width, height)
            if bitmap is not None and bitmap.getWidth() > 0:
                self._login_qr_status = {"state": "ready", "backend": backend, "width": bitmap.getWidth(), "height": bitmap.getHeight()}
                return bitmap
            self._login_qr_status = {"state": "unavailable"}
        except Exception as exc:
            self._login_qr_status = {"state": "unavailable", "error": type(exc).__name__}
        return None

    def _needs_login(self, text, url=""):
        return ("请先登录" in text or "未登录，访问受限" in text or
                "/user/login" in url or "HTML('nologin')" in text or
                'HTML("nologin")' in text)

    def _settings_item(self):
        return {
            "vod_id": self.AUTH_ITEM, "vod_name": "观影登录设置", "vod_pic": "",
            "vod_remarks": self._auth_message or ("已配置，可修改或清除" if self._has_auth() else "填写账号密码或 Cookie")
        }

    def _activity(self):
        from java import jclass
        try:
            activity = jclass("com.fongmi.android.tv.App").activity()
            if activity:
                return activity
        except Exception:
            pass
        thread = jclass("android.app.ActivityThread").currentActivityThread()
        field = thread.getClass().getDeclaredField("mActivities")
        field.setAccessible(True)
        for record in field.get(thread).values().toArray():
            paused = record.getClass().getDeclaredField("paused")
            paused.setAccessible(True)
            if paused.getBoolean(record):
                continue
            field = record.getClass().getDeclaredField("activity")
            field.setAccessible(True)
            return field.get(record)
        return None

    def _release_login_views(self):
        # Called on the Android UI thread after dismissal or a failed build.
        for view in self._login_images:
            try:
                view.setImageDrawable(None)
            except Exception:
                pass
        self._login_images = []
        self._ui_refs = []
        self._dialog_open = False

    def _show_login_dialog(self):
        if self._dialog_open:
            return True
        self._prepare_wallpaper_cache()
        try:
            from java import jclass, dynamic_proxy
            activity = self._activity()
            if activity is None:
                return False
            owner = self
            run_base = dynamic_proxy(jclass("java.lang.Runnable"))
            click_base = dynamic_proxy(jclass("android.view.View$OnClickListener"))
            dismiss_base = dynamic_proxy(jclass("android.content.DialogInterface$OnDismissListener"))

            class Click(click_base):
                def onClick(self, view):
                    self.callback()

            class Dismiss(dismiss_base):
                def onDismiss(self, dialog):
                    owner._release_login_views()

            class Show(run_base):
                def run(self):
                    try:
                        layout = jclass("android.widget.LinearLayout")(activity)
                        layout.setOrientation(1)
                        density = activity.getResources().getDisplayMetrics().density
                        padding = int(18 * density)
                        layout.setPadding(padding, padding, padding, padding)
                        tip = jclass("android.widget.TextView")(activity)
                        tip.setText("手机扫码后填写账号密码或 Cookie，保存后返回并重新进入观影。也可在下方用遥控器填写。")
                        layout.addView(tip)
                        url = owner._login_url()
                        if url:
                            pairing = jclass("android.widget.LinearLayout")(activity)
                            pairing.setOrientation(0)
                            pairing.setGravity(17)
                            bitmap = owner._login_qr_bitmap(url)
                            if bitmap is not None:
                                qr = jclass("android.widget.ImageView")(activity)
                                qr.setImageBitmap(bitmap)
                                qr.getDrawable().setFilterBitmap(False)
                                qr.setContentDescription("观影手机登录设置二维码")
                                qr.setFocusable(False)
                                owner._login_images.append(qr)
                                size = int(200 * density)
                                pairing.addView(qr, jclass("android.widget.LinearLayout$LayoutParams")(size, size))
                                owner._ui_refs.extend([qr, bitmap])
                            address = jclass("android.widget.TextView")(activity)
                            address.setPadding(padding, 0, 0, 0)
                            address_text = "手机扫码设置\n手机与电视连接同一 Wi-Fi\n\n配对码 " + owner._pair_code
                            if bitmap is None:
                                address_text = "配对码 " + owner._pair_code + "\n填写地址\n" + url
                            address.setText(address_text)
                            address.setTextIsSelectable(True)
                            address.setTextSize(18.0)
                            pairing.addView(address, jclass("android.widget.LinearLayout$LayoutParams")(0, -2, 1.0))
                            layout.addView(pairing)
                        inputs = []
                        for hint, kind in [("用户名", 1), ("密码", 129), ("Cookie（可选，与账号密码二选一）", 131201)]:
                            edit = jclass("android.widget.EditText")(activity)
                            edit.setHint(hint)
                            edit.setInputType(kind)
                            edit.setSingleLine(kind != 131201)
                            layout.addView(edit)
                            inputs.append(edit)
                        inputs[0].setText(owner.username)
                        builder = jclass("android.app.AlertDialog$Builder")(activity)
                        builder.setTitle("观影登录设置")
                        scroll = jclass("android.widget.ScrollView")(activity)
                        scroll.addView(layout)
                        builder.setView(scroll)
                        builder.setPositiveButton("保存", None)
                        builder.setNegativeButton("取消", None)
                        builder.setNeutralButton("清除登录", None)
                        dialog = builder.create()
                        dismissed = Dismiss()
                        dialog.setOnDismissListener(dismissed)
                        dialog.show()
                        if url and bitmap is not None:
                            owner._login_qr_status["state"] = "displayed"

                        def save():
                            try:
                                owner._auth_message = owner._save_credentials(*(str(edit.getText()) for edit in inputs))
                                tip.setText(owner._auth_message)
                                dialog.dismiss()
                                jclass("android.widget.Toast").makeText(activity, owner._auth_message, 1).show()
                            except (ValueError, OSError) as exc:
                                tip.setText(str(exc) if isinstance(exc, ValueError) else "保存失败，请检查应用存储")

                        def clear():
                            try:
                                owner._auth_message = owner._clear_credentials()
                                for edit in inputs:
                                    edit.setText("")
                                tip.setText(owner._auth_message)
                            except OSError:
                                tip.setText("清除失败，请检查应用存储")

                        saved, cleared = Click(), Click()
                        saved.callback, cleared.callback = save, clear
                        dialog.getButton(-1).setOnClickListener(saved)
                        dialog.getButton(-3).setOnClickListener(cleared)
                        owner._ui_refs.extend([dialog, dismissed, saved, cleared, layout, scroll] + inputs)
                    except Exception:
                        owner._release_login_views()
                        owner._auth_message = "弹窗未能打开，请使用电脑登录页面"

            runnable = Show()
            self._dialog_open = True
            self._ui_refs.append(runnable)
            activity.runOnUiThread(runnable)
            return True
        except Exception:
            self._dialog_open = False
            return False

    def localProxy(self, param):
        """Never let an unexpected proxy exception escape into OK影视' HTTP bridge.

        NanoHTTPD reports a null status when the callback fails before producing
        a response; always return the documented three-item response tuple.
        """
        try:
            response = self._localProxyImpl(param)
        except Exception as exc:
            self._ad_status = dict(getattr(self, "_ad_status", {}),
                                   state="proxy_dispatch_error",
                                   error=type(exc).__name__)
            return [502, "text/plain; charset=utf-8", "播放代理内部错误"]
        if (not isinstance(response, (list, tuple)) or len(response) != 3 or
                not isinstance(response[0], int) or isinstance(response[0], bool) or
                response[0] < 100 or response[0] > 599 or
                not isinstance(response[1], str) or not response[1] or
                response[2] is None):
            self._ad_status = dict(getattr(self, "_ad_status", {}),
                                   state="proxy_invalid_response")
            return [502, "text/plain; charset=utf-8", "播放代理响应格式错误"]
        return response

    def _localProxyImpl(self, param):
        if isinstance(param, str):
            try:
                param = json.loads(param)
            except ValueError:
                param = {}
        # OK影视2.5不能将Python字典响应头转为Java的Map<String, String>。
        # 使用三项代理协议；页面不回显凭据，保存只接受POST表单。
        if not isinstance(param, dict):
            return [403, "text/plain; charset=utf-8", "请从电视上的观影登录设置打开地址"]
        action = param.get("gy", "login")
        if action == "m3u8":
            return self._serve_manifest(str(param.get("id") or ""))
        if action in ("ts", "media"):
            return self._serve_media(str(param.get("id") or ""))
        if action == "status":
            return [200, "application/json; charset=utf-8", json.dumps(self._login_status(), ensure_ascii=False)]
        if action == "save":
            try:
                content_type = str(param.get("content-type") or "").lower()
                if not content_type.startswith(("application/x-www-form-urlencoded", "application/json")):
                    raise ValueError("请使用表单提交")
                values = param
                if param.get("postData"):
                    values = json.loads(param["postData"])
                if time.monotonic() < self._pair_blocked_until:
                    return [429, "application/json", json.dumps({"ok": False, "message": "配对码错误次数过多，请一分钟后重试"}, ensure_ascii=False)]
                token_ok = hmac.compare_digest(str(param.get("token") or ""), self._form_token)
                form_ok = hmac.compare_digest(str(values.get("form_token") or ""), self._form_token)
                paired = hmac.compare_digest(str(values.get("pair_code") or ""), self._pair_code)
                if not (paired or (token_ok and form_ok)):
                    self._pair_failures += 1
                    if self._pair_failures >= 5:
                        self._pair_blocked_until = time.monotonic() + 60
                        self._pair_failures = 0
                    return [403, "application/json", json.dumps({"ok": False, "message": "请填写电视登录窗口显示的六位配对码"}, ensure_ascii=False)]
                self._pair_failures = 0
                if values.get("operation") == "ad_filter":
                    message = self._save_ad_setting(values.get("filter_ads") == "on",
                                                    values.get("ad_filter_mode", "website"))
                elif values.get("operation") == "clear":
                    message = self._clear_credentials()
                else:
                    message = self._save_credentials(values.get("username", ""), values.get("password", ""), values.get("cookie", ""))
                self._auth_message = message
                body = {"ok": True, "message": message}
                status = 200
            except (ValueError, TypeError):
                body, status = {"ok": False, "message": "请填写账号密码或完整 Cookie，并重新打开页面提交"}, 400
            except OSError:
                body, status = {"ok": False, "message": "本机保存失败，请检查应用存储"}, 500
            return [status, "application/json; charset=utf-8", json.dumps(body, ensure_ascii=False)]
        return [200, "text/html; charset=utf-8", self._login_html()]

    def _login_html(self):
        return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="referrer" content="no-referrer"><meta http-equiv="Cache-Control" content="no-store">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>观影登录设置</title><style>body{font:18px sans-serif;max-width:560px;margin:40px auto;padding:20px;background:#f6f7f9}input,textarea,button{box-sizing:border-box;width:100%;font:inherit;padding:12px;margin:8px 0}label{display:block;margin-top:12px}button{cursor:pointer}#message{white-space:pre-wrap}</style>
<h1>观影登录设置</h1><p>填写账号和密码，或者只填写 Cookie。信息保存在这台电视的应用私有目录。</p>
<form id="login"><label>电视配对码<input name="pair_code" inputmode="numeric" maxlength="6" autocomplete="off" placeholder="电视登录窗口中的六位数字" required></label>
<label>用户名<input name="username" autocomplete="username"></label>
<label>密码<input name="password" type="password" autocomplete="current-password"></label>
<label>Cookie<textarea name="cookie" rows="5" autocomplete="off" placeholder="账号密码与 Cookie 二选一"></textarea></label>
<button type="submit">保存到电视</button><button type="button" id="clear">清除电视上的登录信息</button>
<label><input style="width:auto" type="checkbox" name="filter_ads" __AD_CHECKED__>启用广告处理（关闭即原样播放）</label>
<label>过滤模式<select name="ad_filter_mode"><option value="website" __AD_WEBSITE__>网站分段拦截（可能连带删除约8秒正片）</option><option value="signature" __AD_SIGNATURE__>五分片签名实验</option></select></label>
<p>广告处理选项仍在手机端配对设置页保存到电视。网站模式按网站分段规则拦截，可能连带删除约8秒正片；五分片模式为实验项；关闭广告处理则原样播放。切换后退出播放并重新打开剧集生效。</p>
<button type="button" id="ad-filter">保存广告过滤设置</button></form><p id="message" role="status"></p>
<details id="storage"><summary>检查本机保存状态</summary><pre id="storage-result" style="white-space:pre-wrap;word-break:break-all"></pre></details>
<script>var form=document.getElementById('login'),message=document.getElementById('message');
function send(operation){var data=new URLSearchParams(new FormData(form));data.set('operation',operation);var url=new URL(location.href);url.searchParams.set('gy','save');message.textContent='正在保存';return fetch(url.toString(),{method:'POST',body:data,cache:'no-store',credentials:'omit'}).then(function(r){return r.json()}).then(function(result){message.textContent=result.message;if(result.ok&&operation!=='ad_filter')form.reset()}).catch(function(){message.textContent='无法连接电视，请确认观影已打开并重新打开本页'})}
form.onsubmit=function(event){event.preventDefault();send('save')};document.getElementById('clear').onclick=function(){if(confirm('清除这台电视上保存的观影登录信息？'))send('clear')};
document.getElementById('ad-filter').onclick=function(){send('ad_filter')};
document.getElementById('storage').ontoggle=function(){if(!this.open)return;var output=document.getElementById('storage-result'),url=new URL(location.href);url.searchParams.set('gy','status');url.searchParams.set('_ts',Date.now());output.textContent='正在检查电视';fetch(url.toString(),{cache:'no-store',credentials:'omit'}).then(function(r){return r.json()}).then(function(s){output.textContent='保存位置：'+s.storage_path+String.fromCharCode(10)+'文件存在：'+(s.file_exists?'是':'否')+String.fromCharCode(10)+'文件可读：'+(s.file_readable?'是':'否')+String.fromCharCode(10)+'已保存 Cookie：'+(s.saved_cookie?'是':'否')+String.fromCharCode(10)+'已保存账号密码：'+(s.saved_account?'是':'否')+String.fromCharCode(10)+'登录信息已加载：'+(s.credentials_loaded?'是':'否')+String.fromCharCode(10)+'连接状态：'+(s.last_error||(s.session_ready?'已初始化':'尚未完成连接'))+String.fromCharCode(10)+'验证进度：'+JSON.stringify(s.verification)+String.fromCharCode(10)+'广告过滤：'+(s.filter_ads?'开启':'关闭')+String.fromCharCode(10)+JSON.stringify(s.ad_filter)}).catch(function(){output.textContent='读取失败，请确认观影已打开'})};</script></html>""".replace("__AD_CHECKED__", "checked" if self._ad_enabled else "").replace("__AD_WEBSITE__", "selected" if self._ad_mode == "website" else "").replace("__AD_SIGNATURE__", "selected" if self._ad_mode == "signature" else "")

    def destroy(self):
        with self._manifest_lock:
            self._manifests.clear()
        with self._media_lock:
            self._media.clear()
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
                timeout=12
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

    def _solve_pow(self, n, x, t, max_seconds=20.0):
        """Use Android's BigInteger in bounded chunks, with a Python fallback."""
        if not isinstance(t, int) or not 0 <= t <= 250000:
            raise ValueError("Unsupported verification work factor")
        if n <= 1 or n.bit_length() > 8192 or x < 0 or x.bit_length() > 8192:
            raise ValueError("Unsupported verification integer size")
        deadline = time.monotonic() + max_seconds
        value = x % n
        chunk = 256
        native = None
        try:
            from java import jclass
            native = jclass("java.math.BigInteger")
            modulus, current = native(str(n)), native(str(value))
            exponent = native("1").shiftLeft(chunk)
        except Exception:
            native = None
        self._verification.update(backend="android_big_integer" if native else "python",
                                  completed=0, total=t, calculation_budget_seconds=max_seconds)
        for completed in range(0, t, chunk):
            if time.monotonic() >= deadline:
                raise TimeoutError("Verification calculation budget exceeded")
            count = min(chunk, t - completed)
            if native:
                try:
                    current = current.modPow(exponent if count == chunk else native("1").shiftLeft(count), modulus)
                except Exception:
                    value = int(str(current.toString()))
                    native = None
                    self._verification["backend"] = "python_fallback"
            if not native:
                value = pow(value, 1 << count, n)
            self._verification["completed"] = completed + count
            # Yield between bounded chunks so UI callbacks can acquire the GIL.
            time.sleep(0)
        return int(str(current.toString())) if native else value

    def _do_pow_if_needed(self, trigger_url, max_retry=1):
        started = time.monotonic()
        status = {"stage": "request_page", "error": ""}
        self._verification = status
        for attempt in range(max_retry):
            try:
                hdrs = {
                    "Referer": self.host + "/",
                    "User-Agent": self.ua,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
                }
                r = self.session.get(trigger_url, headers=hdrs, timeout=12)
                r.encoding = "utf-8"
                html = r.text
                status["http_status"] = r.status_code
                if r.status_code != 200:
                    status["error"] = "验证页面 HTTP " + str(r.status_code)
                    return False, ""
                if not self._needs_pow(html):
                    status["stage"] = "page_ready"
                    return True, html
                status["stage"] = "request_challenge"
                d = self.session.get(
                    self.host + "/res/pow",
                    headers={"Referer": trigger_url},
                    timeout=10
                ).json()
                if "N" not in d:
                    status["error"] = "网站未返回完整验证题目"
                    continue
                n = int(d["N"], 16)
                x = int(d["x"], 16)
                t = int(d["t"])
                status.update(stage="calculating", work_factor=t, modulus_bits=n.bit_length())
                calculated = time.monotonic()
                y = self._solve_pow(n, x, t)
                status["calculation_ms"] = int((time.monotonic() - calculated) * 1000)
                status["stage"] = "submit_answer"
                resp = self.session.post(
                    self.host + "/res/pow",
                    data={"y": format(y, "x")},
                    headers={"Referer": trigger_url},
                    timeout=10
                ).json()
                if resp.get("success"):
                    status["stage"] = "check_page"
                    r = self.session.get(trigger_url, headers=hdrs, timeout=8)
                    r.encoding = "utf-8"
                    ok = r.status_code == 200 and not self._needs_pow(r.text)
                    status["stage"] = "verified" if ok else "check_failed"
                    if not ok:
                        status["error"] = "验证提交后网站仍要求验证"
                    return ok, r.text
                status["error"] = "网站未接受验证答案"
            except requests.Timeout:
                status["error"] = "网站验证请求超时"
            except TimeoutError:
                status["error"] = "电视验证计算超过20秒"
            except requests.RequestException:
                status["error"] = "网站验证连接失败"
            except Exception as exc:
                status["error"] = "网站验证异常 " + type(exc).__name__
            finally:
                status["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        return False, ""

    def _get(self, u, ref=""):
        try:
            self._ensure_session()
            if not self._session_ready:
                return ""
            url = self.host + u if u.startswith("/") else u
            hdrs = {
                "Referer": ref or self.host + "/",
                "User-Agent": self.ua,
                "Accept": "*/*",
                "X-Requested-With": "XMLHttpRequest"
            }
            r = self.session.get(url, headers=hdrs, timeout=12)
            r.encoding = "utf-8"

            if self._needs_pow(r.text) or self._needs_login(r.text, r.url):
                # 先过 PoW
                self._do_pow_if_needed(self.host + "/tv")
                # 账号密码模式才能自动重新登录；cookie 模式无法自动续期
                if self.username and self.password:
                    self._login_ok = self._login()
                r = self.session.get(url, headers=hdrs, timeout=12)
                r.encoding = "utf-8"

            if r.status_code != 200:
                self._last_error = "网站返回 HTTP " + str(r.status_code)
                return ""
            if self._needs_pow(r.text):
                self._last_error = "网站验证未通过"
                return ""
            if self._needs_login(r.text, r.url):
                self._last_error = "登录状态已失效"
                self._show_login_dialog()
                return ""
            self._last_error = ""
            with self._auth_lock:
                self._persist_session_cookie()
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
        start = i
        for pos in range(start, len(h)):
            c = h[pos]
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
                    i = pos
                    break
        else:
            i = len(h) - 1
        s = h[start:i + 1].replace("\\/", "/").replace("\\'", "'")
        # 中文引号替换为 Unicode 转义，避免 json.loads 报错
        s = s.replace('\u201c', '\\u201c').replace('\u201d', '\\u201d')
        try:
            return json.loads(s)
        except Exception:
            s = _TRAILING_COMMA_RE.sub(r"\1", s)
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
        if tid == "zy":
            tid = "tv"
            genre = genre or "真人秀_脱口秀"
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

        def fetch_page(cat_page):
            cat, page = cat_page
            try:
                return self._list_from_api(cat, page=page, sort="uptime")
            except Exception:
                return []

        def fetch_parallel(cat_pages):
            if len(cat_pages) <= 1:
                return [fetch_page(cp) for cp in cat_pages]
            try:
                from concurrent.futures import ThreadPoolExecutor
                pool = ThreadPoolExecutor(max_workers=len(cat_pages))
                try:
                    futures = [pool.submit(fetch_page, cp) for cp in cat_pages]
                    deadline = time.monotonic() + 15
                    results = []
                    for future in futures:
                        try:
                            results.append(future.result(
                                timeout=max(0.1, deadline - time.monotonic())) or [])
                        except Exception:
                            results.append([])
                    return results
                finally:
                    pool.shutdown(wait=False)
            except Exception:
                return [fetch_page(cp) for cp in cat_pages]

        cats = [tid] if tid else ["tv", "mv", "zy"]
        for videos in fetch_parallel([(cat, 1) for cat in cats]):
            for v in videos:
                key = v["vod_id"]
                if key in seen:
                    continue
                seen.add(key)
                arr.append(v)
            if len(arr) >= self.HOME_LIST_SIZE:
                break
        if len(arr) < self.MIN_HOME_SIZE and not self._last_error:
            for videos in fetch_parallel([("tv", 2), ("mv", 2)]):
                for v in videos:
                    key = v["vod_id"]
                    if key in seen:
                        continue
                    seen.add(key)
                    arr.append(v)
                    if len(arr) >= self.HOME_LIST_SIZE:
                        break
                if len(arr) >= self.HOME_LIST_SIZE:
                    break
        return arr[:self.HOME_LIST_SIZE]

    def _build_filters(self):
        cached = getattr(self, "_filters_cache", None)
        if cached is not None:
            return {k: list(v) for k, v in cached.items()}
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
        filters = {k: list(one) for k in self.classes}
        filters["zy"] = [item if item["key"] != "genre" else {
            "key": "genre", "name": "类型", "value": [
                {"n": "全部综艺", "v": ""},
                {"n": "真人秀", "v": "真人秀"},
                {"n": "脱口秀", "v": "脱口秀"}
            ]
        } for item in one]
        self._filters_cache = filters
        return {k: list(v) for k, v in filters.items()}

    def homeContent(self, filter=False):
        # 分类不联网、不碰文件：壁纸缓存 init 时已处理，
        # 这里再查会拖慢分类显示（老电视上 Java 调用不便宜）。
        if not self._has_auth() and not self._prompted:
            self._prompted = self._show_login_dialog()
        return {
            "class": [{"type_id": k, "type_name": v} for k, v in self.classes.items()],
            "filters": self._build_filters()
        }

    def homeVideoContent(self):
        if not self._has_auth():
            return {"list": [self._settings_item()]}
        self._last_error = ""
        items = self._suggest_items("")
        if not items and self._last_error:
            items = [{
                "vod_id": "guanying_connection_status",
                "vod_name": "观影连接未完成",
                "vod_pic": "",
                "vod_remarks": self._last_error
            }]
        diag = getattr(self, "_play_diag", {})
        diag_item = {
            "vod_id": "guanying_diag_status",
            "vod_name": "观影诊断状态",
            "vod_pic": "",
            "vod_remarks": str(diag.get("stage") or self._last_error or "尚未播放"),
        }
        toggle_item = {
            "vod_id": "guanying_ad_toggle",
            "vod_name": "广告过滤开关",
            "vod_pic": "",
            "vod_remarks": "当前广告过滤" if self._ad_enabled else "当前直连播放",
        }
        return {"list": [self._settings_item(), diag_item, toggle_item] + items}

    def categoryContent(self, tid, pg, filter, extend):
        tid = str(tid).strip()
        if tid not in self.classes:
            return {"list": [], "page": 1, "pagecount": 1, "limit": 24, "total": 0}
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
                r = self.session.get(url, headers=headers, timeout=15)
                r.encoding = "utf-8"
                html = r.text
                self._play_diag = {
                    "stage": "fetch_play_page", "attempt": attempt + 1,
                    "http": r.status_code, "html_len": len(html),
                    "needs_pow": self._needs_pow(html),
                    "needs_login": self._needs_login(html, r.url),
                    "session_ready": self._session_ready,
                    "login_ok": getattr(self, "_login_ok", None),
                    "host": self.host, "last_error": self._last_error,
                }
                if not self._needs_pow(html):
                    return html
                # 触发 PoW 解题
                ok, pow_html = self._do_pow_if_needed(url)
                if ok:
                    # PoW 通过后再取一次页面
                    r2 = self.session.get(url, headers=headers, timeout=12)
                    r2.encoding = "utf-8"
                    html2 = r2.text
                    if not self._needs_pow(html2):
                        return html2
            except Exception as exc:
                self._play_diag = {
                    "stage": "fetch_play_page_error", "attempt": attempt + 1,
                    "error": type(exc).__name__, "host": self.host,
                    "session_ready": self._session_ready,
                }
                if attempt < max_retries - 1:
                    time.sleep(0.3)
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
                r = self.session.get(detail_url, headers=hdrs, timeout=12)
                r.encoding = "utf-8"
                html = r.text

                # PoW 拦截
                if self._needs_pow(html):
                    ok, _ = self._do_pow_if_needed(detail_url)
                    if ok:
                        r = self.session.get(detail_url, headers=hdrs, timeout=12)
                        r.encoding = "utf-8"
                        html = r.text

                # 登录态失效
                if self._needs_login(html, r.url):
                    if self.username and self.password:
                        self._do_pow_if_needed(f"{self.host}/tv")
                        self._login_ok = self._login()
                        r = self.session.get(detail_url, headers=hdrs, timeout=12)
                        r.encoding = "utf-8"
                        html = r.text

                if "_obj.player" in html or "vod-detail" in html or vid in html:
                    return html
            except Exception:
                time.sleep(0.3)
        return ""

    def _strip_tags(self, s):
        return _WS_RE.sub(' ', _TAG_RE.sub('', s or '')).strip()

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
        if ids and ids[0] == self.AUTH_ITEM:
            self._show_login_dialog()
            address = self._login_url()
            return {"list": [{
                "vod_id": self.AUTH_ITEM, "vod_name": "观影登录设置",
                "vod_content": "手机扫描电视弹窗中的二维码，填写配对码后保存账号密码或 Cookie。也可以在电视弹窗输入，信息保存在本机。\n配对码 " + self._pair_code + "\n" +
                    ("浏览器填写地址\n" + address if address else "请在电视上输入登录信息"),
                "vod_play_from": "", "vod_play_url": ""
            }]}
        if ids and ids[0] == "guanying_ad_toggle":
            try:
                message = self._save_ad_setting(not self._ad_enabled, self._ad_mode)
            except Exception as exc:
                message = "切换失败 " + type(exc).__name__
            return {"list": [{
                "vod_id": ids[0], "vod_name": "广告过滤开关",
                "vod_content": message + "。直连播放不走本地代理、带广告；"
                               "广告过滤走本地代理，代理不通时播不了。",
                "vod_play_from": "", "vod_play_url": ""
            }]}
        if ids and ids[0] == "guanying_diag_status":
            return {"list": [{
                "vod_id": ids[0], "vod_name": "观影诊断状态",
                "vod_content": json.dumps({
                    "play_diag": getattr(self, "_play_diag", {}),
                    "last_error": self._last_error,
                    "host": self.host,
                    "session_ready": self._session_ready,
                    "verification": dict(self._verification),
                    "ad_filter": dict(self._ad_status),
                    "media_diag": dict(getattr(self, "_media_diag", {})),
                    "manifest_diag": dict(getattr(self, "_manifest_diag", {})),
                    "filter_ads": self._ad_enabled,
                }, ensure_ascii=False, indent=1),
                "vod_play_from": "", "vod_play_url": ""
            }]}
        if ids and ids[0] == "guanying_connection_status":
            return {"list": [{
                "vod_id": ids[0], "vod_name": "观影连接状态",
                "vod_content": "观影本地登录版。" + self._last_error,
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
            if "西瓜" not in name or any(kw in name for kw in self.SKIP_KEYWORDS):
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
            return {"list": [], "msg": self._last_error or "本片暂无西瓜线路"}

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
        if "西瓜" not in str(flag):
            return {"parse": 0, "jx": 0, "url": ""}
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
        if not url:
            # 会话可能已过期（Cookie 失效/域名变更/PoW 失效）：强制刷新后重试一次
            try:
                self._session_ready = False
                self._login_ok = False
                self._ensure_session()
                url = self._fetch_play_url(line_i, ep_idx, vid, dr)
            except Exception:
                url = ''
        if url and url.startswith("http"):
            referer = self.host + f"/{dr}/{vid}"
            url = self._prepare_ad_playback(url, referer)
            return {"parse": 0, "jx": 0, "url": url,
                    "header": {"User-Agent": self.ua, "Referer": referer}}
        diag = getattr(self, "_play_diag", {})
        return {"parse": 0, "jx": 0, "url": "",
                "msg": "西瓜线路解析失败 " + json.dumps(diag, ensure_ascii=False)}

    def _map_frame_candidate(self, candidate, frame_pts, tolerance=1e-6,
                             audio_pts=None, idr_before=None,
                             encoder_verified=False):
        """Build the real-source media plan from decoder timestamps.

        The old two-argument call remains a mapping-only result.  Supplying the
        audio timeline and the preceding IDR advances it to the encoder gate,
        but it still never serves media until an independently verified encoder
        and TS muxer report success.
        """
        rejected = {"state": "rejected", "removed_segments": 0,
                    "reason": "invalid_frame_candidate"}
        if not isinstance(candidate, dict) or candidate.get("state") != "reference_match":
            self._ad_status = dict(rejected, reason="no_accepted_candidate")
            return self._ad_status
        start, end = candidate.get("start"), candidate.get("end")
        if (not isinstance(start, int) or isinstance(start, bool) or
                not isinstance(end, int) or isinstance(end, bool) or
                start < 0 or end <= start):
            self._ad_status = dict(rejected, reason="invalid_frame_bounds")
            return self._ad_status
        if not isinstance(frame_pts, (list, tuple)) or end >= len(frame_pts):
            self._ad_status = dict(rejected, reason="missing_terminal_pts")
            return self._ad_status
        pts = frame_pts[:end + 1]
        if any(not isinstance(value, (int, float)) or isinstance(value, bool) or
               not math.isfinite(value) for value in pts):
            self._ad_status = dict(rejected, reason="invalid_pts")
            return self._ad_status
        if any(pts[i + 1] - pts[i] <= tolerance for i in range(len(pts) - 1)):
            self._ad_status = dict(rejected, reason="non_monotonic_or_duplicate_pts")
            return self._ad_status
        if audio_pts is not None:
            if (not isinstance(audio_pts, (list, tuple)) or not audio_pts or
                    any(not isinstance(value, (int, float)) or isinstance(value, bool) or
                        not math.isfinite(value) for value in audio_pts) or
                    any(audio_pts[i + 1] - audio_pts[i] <= tolerance
                        for i in range(len(audio_pts) - 1))):
                self._ad_status = dict(rejected, reason="non_monotonic_audio_pts")
                return self._ad_status
            if audio_pts[0] > pts[start] + tolerance or audio_pts[-1] < pts[end] - tolerance:
                self._ad_status = dict(rejected, reason="audio_does_not_cover_cut")
                return self._ad_status
        if idr_before is not None and (
                not isinstance(idr_before, int) or isinstance(idr_before, bool) or
                idr_before < 0 or idr_before > start):
            self._ad_status = dict(rejected, reason="invalid_idr_boundary")
            return self._ad_status
        state = "mapped_candidate_kept"
        reason = "mapped_pts_is_not_cut_authorization"
        message = "帧指纹候选已映射到解码PTS；仍保留原片，尚未剪辑"
        if audio_pts is not None:
            state = "ready_for_encoder" if encoder_verified else "mapped_requires_encoder"
            reason = ("encoder_verified_but_mux_and_playback_still_required"
                      if encoder_verified else "decoder_pts_mapped_but_encoder_not_verified")
            message = ("音视频时间轴已通过；等待已验证编码器、TS封装与播放回读"
                       if not encoder_verified else
                       "编码器已标记验证，但仍须完成TS封装和电视播放回读")
        self._ad_status = {
            "state": state, "removed_segments": 0,
            "start_frame": start, "end_frame_exclusive": end,
            "start_pts": float(pts[start]), "end_pts": float(pts[end]),
            "duration": float(pts[end] - pts[start]),
            "idr_before": idr_before,
            "audio_checked": audio_pts is not None,
            "reason": reason,
            "message": message,
        }
        return dict(self._ad_status)

    def _filter_ad_playlist(self, text):
        """Inspect short blocks, but preserve them until media boundaries are verified.

        Confirmed counterexample: Shang Gong Zhu episode 9 has programme frames
        at BOTH edges of the two alleged ad segments. HLS discontinuities and
        EXTINF durations do not identify the in-segment advertising boundaries.
        The old exact-signature filter remains a separate experimental option.
        """
        mode = getattr(self, "_ad_mode", "website")
        status = {"state": "unchanged", "mode": mode, "removed_segments": 0,
                  "removed_seconds": 0, "reason": "no_short_blocks"}
        if not self._ad_enabled:
            return text, dict(status, state="disabled", reason="filter_disabled")
        if mode == "signature":
            result, signature_status = self._filter_signature_playlist(text)
            signature_status["mode"] = mode
            return result, signature_status
        lines = text.splitlines()
        markers = [line.strip() for line in lines]
        unsafe = ("#EXT-X-KEY:", "#EXT-X-MAP:", "#EXT-X-BYTERANGE:",
                  "#EXT-X-PART", "#EXT-X-SKIP:", "#EXT-X-DEFINE:",
                  "#EXT-X-DATERANGE:", "#EXT-X-GAP", "#EXT-X-STREAM-INF:",
                  "#EXT-X-MEDIA:", "#EXT-X-I-FRAMES-ONLY")
        if (not markers or markers[0].lstrip("\ufeff") != "#EXTM3U" or
                markers.count("#EXT-X-ENDLIST") != 1 or
                any(line.startswith(unsafe) for line in markers)):
            return text, dict(status, state="unsupported_kept", reason="complex_or_live_playlist")
        if markers.count("#EXT-X-DISCONTINUITY") / float(len(lines)) > 0.01:
            # Dense discontinuity playlists may still contain the independently
            # validated five-segment signature. Try that narrow matcher before
            # failing closed; never broaden the website heuristic itself.
            fallback, fallback_status = self._filter_signature_playlist(text)
            if fallback_status.get("state") == "filtered":
                fallback_status["mode"] = mode
                fallback_status["reason"] = "website_dense_signature_fallback"
                fallback_status["filter_path"] = "website+signature_fallback"
                return fallback, fallback_status
            return text, dict(status, state="unsupported_kept", reason="dense_discontinuities")
        groups, counts, durations = [[]], [], []
        for line in lines:
            if line.strip() == "#EXT-X-DISCONTINUITY":
                groups.append([])
            groups[-1].append(line)
        try:
            ended = False
            for group in groups:
                count, micros, pending = 0, 0, False
                for line in group:
                    marker = line.strip()
                    if marker.startswith("#EXTINF:"):
                        if pending or ended:
                            raise ValueError("unpaired duration")
                        value = int(round(float(marker.split(":", 1)[1].split(",")[0]) * 1000000))
                        if value <= 0:
                            raise ValueError("invalid duration")
                        micros += value
                        pending = True
                    elif marker and not marker.startswith("#"):
                        if not pending or ended:
                            raise ValueError("unpaired URI")
                        count += 1
                        pending = False
                    elif marker == "#EXT-X-ENDLIST":
                        if pending:
                            raise ValueError("missing URI")
                        ended = True
                if pending:
                    raise ValueError("missing URI")
                counts.append(count)
                durations.append(micros)
        except (ValueError, OverflowError):
            return text, dict(status, state="malformed_kept", reason="invalid_segment_pairs")
        removed = {i for i in range(1, len(groups)) if 1 <= counts[i] <= 10}
        if not removed:
            fallback, fallback_status = self._filter_signature_playlist(text)
            if fallback_status.get("state") == "filtered":
                fallback_status["mode"] = mode
                fallback_status["reason"] = "website_no_match_signature_fallback"
                fallback_status["filter_path"] = "website+signature_fallback"
                return fallback, fallback_status
            return text, status
        total = sum(durations)
        removed_time = sum(durations[i] for i in removed)
        if sum(counts[i] for i in removed) >= sum(counts):
            return text, dict(status, state="unsupported_kept", reason="would_remove_all_media")
        # Never discard unrecognised metadata along with a candidate block.
        for i in removed:
            for line in groups[i]:
                marker = line.strip()
                if marker.startswith("#") and not (
                        marker in ("#EXT-X-DISCONTINUITY", "#EXT-X-ENDLIST") or
                        marker.startswith(("#EXTINF:", "#EXT-X-PROGRAM-DATE-TIME:"))):
                    return text, dict(status, state="unsupported_kept", reason="unknown_block_metadata")
        ranges, offset = [], 0
        for i, group in enumerate(groups):
            if i in removed:
                ranges.append({"start": round(offset / 1000000.0, 3),
                               "end": round((offset + durations[i]) / 1000000.0, 3),
                               "segments": counts[i]})
            offset += durations[i]
        # Website mode intentionally removes the complete short discontinuity
        # groups. A group can contain a few seconds of programme material; this
        # trade-off is user-approved. Keep the next surviving group's own
        # discontinuity marker and retain the playlist terminator.
        # Retain one whole TS segment at each candidate edge. HLS cannot cut
        # inside a segment; a short ad sliver may remain, which is user-approved.
        result = []
        actual_removed_segments = 0
        actual_removed_micros = 0
        actual_ranges = []
        offset = 0
        for i, group in enumerate(groups):
            if i not in removed:
                result.extend(group)
                offset += durations[i]
                continue
            header, units, pending = [], [], []
            unit_micros = []
            for line in group:
                marker = line.strip()
                if marker.startswith("#EXTINF:"):
                    pending = [line]
                elif marker and not marker.startswith("#"):
                    pending.append(line)
                    units.append(pending)
                    try:
                        unit_micros.append(int(round(float(pending[0].strip().split(":", 1)[1].split(",")[0]) * 1000000)))
                    except (ValueError, IndexError, OverflowError):
                        return text, dict(status, state="malformed_kept", reason="invalid_segment_pairs")
                    pending = []
                elif pending:
                    pending.append(line)
                else:
                    header.append(line)
            if pending or len(units) != counts[i] or len(unit_micros) != counts[i]:
                return text, dict(status, state="malformed_kept", reason="invalid_segment_units")
            # User-approved hard-cut mode: remove the whole recognized short
            # discontinuity block. Do not keep edge TS segments; those can be
            # enough to leave most or all of a short ad visible.
            prefix_count, prefix_us = 0, 0
            suffix_count, suffix_us = 0, 0
            keep = set()
            result.extend(header)
            for j, unit in enumerate(units):
                if j in keep:
                    result.extend(unit)
                else:
                    actual_removed_segments += 1
                    actual_removed_micros += unit_micros[j]
            if len(keep) < len(units):
                actual_ranges.append({
                    "start": round((offset + prefix_us) / 1000000.0, 3),
                    "end": round((offset + durations[i] - suffix_us) / 1000000.0, 3),
                    "segments": len(units) - len(keep)})
            offset += durations[i]
        if "#EXT-X-ENDLIST" not in [line.strip() for line in result]:
            result.append("#EXT-X-ENDLIST")
        if actual_removed_segments == 0:
            fallback, fallback_status = self._filter_signature_playlist(text)
            if fallback_status.get("state") == "filtered":
                fallback_status["mode"] = mode
                fallback_status["reason"] = "website_edge_retention_signature_fallback"
                fallback_status["filter_path"] = "website+signature_fallback"
                return fallback, fallback_status
            return text, dict(status, state="unchanged", reason="candidate_blocks_too_short_to_trim")
        # If website filtering removed unrelated material, still try the narrow
        # five-segment signature against the original playlist. Prefer its exact
        # cut when matched; otherwise retain the existing website result.
        fallback, fallback_status = self._filter_signature_playlist(text)
        if fallback_status.get("state") == "filtered":
            fallback_status["mode"] = mode
            fallback_status["reason"] = "website_partial_signature_fallback"
            fallback_status["filter_path"] = "website+signature_fallback"
            return fallback, fallback_status

        status.update({"state": "removed", "reason": "website_short_blocks_full_cut",
                       "message": "网站分段规则整组删除已识别的短区间，不保留边缘分片",
                       "removed_segments": actual_removed_segments,
                       "removed_seconds": round(actual_removed_micros / 1000000.0, 3),
                       "candidate_ranges": actual_ranges,
                       "edge_keep_segments": 0,
                       "original_seconds": round(total / 1000000.0, 3),
                       "result_seconds": round((total - actual_removed_micros) / 1000000.0, 3)})
        return "\n".join(result) + "\n", status

    def _filter_signature_playlist(self, text):
        """Experimental stream: remove only a strongly bounded ad signature.

        The original implementation required two exact matches and exact
        EXTINF values. That made a real episode fall back to the original
        playlist when it contained one ad block or when the CDN rounded a
        duration by a few frames. Keep the fail-closed structure, but compare
        the five-duration signature with a small tolerance and allow one
        independently bounded match. This is still segment-level, not
        frame-accurate.
        """
        status = {"state": "unchanged", "removed_segments": 0,
                  "removed_seconds": 0, "reason": "signature_not_found"}
        if not self._ad_enabled:
            status["state"] = "disabled"
            return text, status
        lines = text.splitlines()
        stripped = [line.strip() for line in lines]
        unsafe = ("#EXT-X-KEY:", "#EXT-X-MAP:", "#EXT-X-BYTERANGE:",
                  "#EXT-X-PART", "#EXT-X-SKIP:", "#EXT-X-DEFINE:",
                  "#EXT-X-DATERANGE:", "#EXT-X-GAP")
        if ("#EXT-X-ENDLIST" not in stripped or
                any(line.startswith(unsafe) for line in stripped)):
            status["state"] = "unsupported_kept"
            status["reason"] = "live_or_complex_playlist"
            return text, status
        groups = [[]]
        for line in lines:
            if line.strip() == "#EXT-X-DISCONTINUITY":
                groups.append([])
            groups[-1].append(line)
        signatures, offsets, total = [], [], 0
        try:
            for group in groups:
                values = tuple(int(round(float(line.strip().split(":", 1)[1].split(",")[0]) * 1000000))
                               for line in group if line.strip().startswith("#EXTINF:"))
                uris = [line for line in group if line.strip() and not line.strip().startswith("#")]
                if len(values) != len(uris) or any(value <= 0 for value in values):
                    return text, dict(status, state="malformed_kept",
                                      reason="invalid_segment_pairs")
                signatures.append(values)
                offsets.append(total)
                total += sum(values)
        except (ValueError, OverflowError):
            return text, dict(status, state="malformed_kept",
                              reason="invalid_duration")

        pattern = (6880000, 3440000, 2760000, 5760000, 920000)
        tolerance = 250000  # CDN rounding / one or two frame boundary drift

        def close(actual, expected):
            return abs(actual - expected) <= tolerance

        matches = []
        for start in range(1, len(groups)):
            values = ()
            for end in range(start, min(start + len(pattern), len(groups))):
                if not signatures[end]:
                    break
                values += signatures[end]
                if len(values) > len(pattern):
                    break
                if any(not close(values[i], pattern[i])
                       for i in range(len(values))):
                    break
                if len(values) == len(pattern):
                    candidate_duration = sum(values)
                    before_ok = offsets[start] >= 60000000
                    after_ok = total - offsets[start] - candidate_duration >= 60000000
                    if before_ok and after_ok:
                        matches.append((start, end + 1, candidate_duration))
                    break

        if (not 1 <= len(matches) <= 6 or
                any(offsets[b[0]] - offsets[a[0]] < 120000000
                    for a, b in zip(matches, matches[1:])) or
                sum(item[2] for item in matches) > 120000000):
            return text, status

        removed = set(j for start, end, unused in matches for j in range(start, end))
        for i in removed:
            for line in groups[i]:
                marker = line.strip()
                if marker.startswith("#") and not (marker == "#EXT-X-DISCONTINUITY" or
                        marker.startswith(("#EXTINF:", "#EXT-X-PROGRAM-DATE-TIME:"))):
                    return text, dict(status, state="unsupported_kept",
                                      reason="unknown_candidate_metadata")
        result = []
        for i, group in enumerate(groups):
            if i not in removed:
                result.extend(group)
        if not any(line.strip() == "#EXT-X-ENDLIST" for line in result):
            return text, dict(status, state="malformed_kept",
                              reason="endlist_removed")

        removed_micros = sum(item[2] for item in matches)
        status.update({"state": "filtered", "reason": "signature_matched",
                       "removed_segments": len(matches) * 5,
                       "removed_seconds": round(removed_micros / 1000000.0, 3),
                       "original_seconds": round(total / 1000000.0, 3),
                       "result_seconds": round((total - removed_micros) / 1000000.0, 3),
                       "mode": "signature_cut",
                       "match_count": len(matches),
                       "warning": "实验流按完整HLS分组删除，未做逐帧重编码；失败则保留原清单"})
        return "\n".join(result) + "\n", status

    def _manifest_url(self, token):
        base = self.getProxyUrl(local=True)
        if not base or not base.startswith("http"):
            raise ValueError("本机代理不可用")
        return base + ("&" if "?" in base else "?") + "siteKey=" + quote(self._site_key()) + "&gy=m3u8&id=" + token

    def _media_url(self, token):
        base = self.getProxyUrl(local=True)
        if not base or not base.startswith("http"):
            raise ValueError("本机代理不可用")
        return base + ("&" if "?" in base else "?") + "siteKey=" + quote(self._site_key()) + "&gy=media&id=" + token

    def _register_media(self, url, referer):
        if urlsplit(url).scheme not in ("http", "https"):
            raise ValueError("不支持的媒体分片")
        now = time.monotonic()
        with self._media_lock:
            for key in list(self._media):
                if now - self._media[key]["created"] > self.MEDIA_CACHE_SECONDS:
                    del self._media[key]
            for token, entry in self._media.items():
                if (entry["url"], entry["referer"]) == (url, referer):
                    return token
            while len(self._media) >= self.MEDIA_TOKEN_LIMIT:
                del self._media[next(iter(self._media))]
            token = base64.urlsafe_b64encode(os.urandom(18)).decode().rstrip("=") + ".ts"
            self._media[token] = {"url": url, "referer": referer, "created": now}
            return token

    def _probe_ts(self, body):
        """Passively inspect one returned MPEG-TS segment.

        This is deliberately a probe, not a cutter: the original body is
        returned byte-for-byte even when the probe cannot parse it. PTS values
        are collected from PES starts so a later decoder/encoder worker can be
        compared with the source timeline without trusting EXTINF durations.
        """
        packet_size = 188
        if not isinstance(body, (bytes, bytearray)) or len(body) < packet_size:
            return {"state": "ts_probe_unavailable", "reason": "segment_too_small"}
        if len(body) % packet_size != 0:
            return {"state": "ts_probe_unavailable", "reason": "unaligned_ts_length",
                    "bytes": len(body)}

        pids = {}
        continuity_errors = 0
        video_pts, audio_pts = [], []
        packets = len(body) // packet_size

        def pts_value(data):
            if len(data) < 5:
                return None
            if (data[0] & 1) == 0 or (data[2] & 1) == 0 or (data[4] & 1) == 0:
                return None
            return ((data[0] >> 1 & 7) << 30) | (data[1] << 22) | ((data[2] >> 1) << 15) | (data[3] << 7) | (data[4] >> 1)

        for index in range(packets):
            start = index * packet_size
            packet = body[start:start + packet_size]
            if packet[0] != 0x47:
                return {"state": "ts_probe_unavailable", "reason": "sync_lost",
                        "packet": index, "bytes": len(body)}
            pusi = bool(packet[1] & 0x40)
            pid = ((packet[1] & 0x1F) << 8) | packet[2]
            adaptation = (packet[3] >> 4) & 3
            counter = packet[3] & 0x0F
            if adaptation in (0,):
                return {"state": "ts_probe_unavailable", "reason": "invalid_adaptation_control",
                        "packet": index, "pid": pid}
            payload_start = 4
            if adaptation == 3:
                length = packet[4]
                payload_start = 5 + length
                if payload_start > packet_size:
                    return {"state": "ts_probe_unavailable", "reason": "invalid_adaptation_length",
                            "packet": index, "pid": pid}
            has_payload = adaptation in (1, 3) and payload_start < packet_size
            previous = pids.get(pid)
            if has_payload and previous is not None and counter != ((previous + 1) & 0x0F):
                continuity_errors += 1
            if has_payload:
                pids[pid] = counter
            if not (pusi and has_payload):
                continue
            payload = packet[payload_start:]
            if len(payload) < 14 or payload[:3] != b"\x00\x00\x01":
                continue
            stream_id = payload[3]
            header_length = payload[8] if len(payload) > 8 else 0
            if len(payload) < 9 + header_length:
                continue
            flags = (payload[7] >> 6) & 3
            if flags not in (2, 3) or header_length < 5:
                continue
            value = pts_value(payload[9:14])
            if value is None:
                continue
            if 0xE0 <= stream_id <= 0xEF:
                if len(video_pts) < self.MEDIA_PROBE_MAX_PTS:
                    video_pts.append(value)
            elif 0xC0 <= stream_id <= 0xDF:
                if len(audio_pts) < self.MEDIA_PROBE_MAX_PTS:
                    audio_pts.append(value)

        return {"state": "ts_probe_ok" if continuity_errors == 0 else "ts_probe_continuity_warning",
                "bytes": len(body), "packets": packets, "pids": len(pids),
                "continuity_errors": continuity_errors,
                "video_pts90k": video_pts, "audio_pts90k": audio_pts,
                "video_pts_count": len(video_pts), "audio_pts_count": len(audio_pts)}

    def _serve_media(self, token):
        if not self._media_fetch_slots.acquire(timeout=10):
            self._media_diag = {"state": "busy_503"}
            return [503, "text/plain; charset=utf-8", "busy"]
        try:
            return self._serve_media_limited(token)
        finally:
            self._media_fetch_slots.release()

    def _serve_media_limited(self, token):
        with self._media_lock:
            entry = self._media.get(token)
            if entry is None:
                self._media_diag = {"state": "token_missing_404"}
                return [404, "text/plain; charset=utf-8", "媒体分片已失效"]
            url, referer = entry["url"], entry["referer"]
        try:
            if True:
                with self._cdn_get(url, referer) as response:
                    response.raise_for_status()
                    body_buffer, size = bytearray(), 0
                    deadline = time.monotonic() + 30
                    for chunk in response.iter_content(32768):
                        if time.monotonic() > deadline:
                            raise TimeoutError("媒体分片读取超时")
                        size += len(chunk)
                        if size > self.MEDIA_MAX_BYTES:
                            raise ValueError("媒体分片过大")
                        body_buffer.extend(chunk)
                    body = bytes(body_buffer)
                    del body_buffer
            if not body:
                raise ValueError("媒体分片为空")
            probe = self._probe_ts(body)
            with self._media_lock:
                if token in self._media:
                    self._media[token]["last_bytes"] = len(body)
                    self._media[token]["last_ok"] = True
                    self._media[token]["ts_probe"] = probe
            self._ad_status = dict(self._ad_status,
                                    state="media_probe_passthrough",
                                    ad_removal=False,
                                    media_bytes=len(body), media_token=token,
                                    ts_probe=probe)
            self._media_diag = {"state": "ok", "bytes": len(body),
                                "cdn_host": urlsplit(url).hostname or ""}
            return [200, "video/mp2t", body]
        except Exception as exc:
            self._media_diag = {"state": "error", "error": type(exc).__name__,
                                "cdn_host": urlsplit(url).hostname or ""}
            self._ad_status = dict(self._ad_status,
                                    state="media_proxy_error", error=type(exc).__name__)
            return [502, "text/plain; charset=utf-8", "媒体分片读取失败"]

    def _register_manifest(self, url, referer, depth=0):
        if depth > 4 or urlsplit(url).scheme not in ("http", "https"):
            raise ValueError("不支持的播放清单")
        with self._manifest_lock:
            now = time.monotonic()
            for key in list(self._manifests):
                if now - self._manifests[key]["created"] > 21600:
                    del self._manifests[key]
            for token, entry in self._manifests.items():
                if (entry["url"], entry["referer"], entry["depth"]) == (url, referer, depth):
                    return token
            while len(self._manifests) >= 32:
                del self._manifests[next(iter(self._manifests))]
            token = base64.urlsafe_b64encode(os.urandom(18)).decode().rstrip("=") + ".m3u8"
            self._manifests[token] = {"url": url, "referer": referer, "depth": depth, "created": now}
            return token

    def _cdn_get(self, url, referer):
        # 老电视到 CDN 的 https 不是连接失败就是读超时；CDN 支持 http，
        # 直接 http 优先，失败再回 https，避免先等满 20 秒超时。
        headers = {"User-Agent": self.ua, "Referer": referer}
        urls = [url]
        if url.startswith("https://"):
            urls = ["http://" + url[len("https://"):], url]
        last_exc = None
        for candidate in urls:
            try:
                return requests.get(candidate, headers=headers,
                                    timeout=(6, 20), verify=False, stream=True)
            except requests.exceptions.RequestException as exc:
                last_exc = exc
        raise last_exc

    def _download_manifest(self, url, referer):
        # A separate session: never send the site's account Cookie to a CDN.
        if True:
            with self._cdn_get(url, referer) as response:
                response.raise_for_status()
                chunks, size = [], 0
                deadline = time.monotonic() + 25
                for chunk in response.iter_content(16384):
                    size += len(chunk)
                    if size > 1024 * 1024 or time.monotonic() > deadline:
                        raise ValueError("播放清单过大或读取超时")
                    chunks.append(chunk)
                text = b"".join(chunks).decode("utf-8-sig")
                if not text.lstrip().startswith("#EXTM3U"):
                    raise ValueError("非播放清单")
                return text, response.url

    def _report_manifest_diagnostic(self, token, final_url, text, status):
        """Synchronously post one bounded, redacted manifest fingerprint.

        Do not fire-and-forget here: Android may tear down the spider after the
        response, hiding connection errors. This request is only on manifest
        fetches, has a short timeout, and never carries the upstream URL/query.
        """
        endpoint = getattr(self, "_diagnostic_url", "")
        if not endpoint or not endpoint.startswith("http://"):
            self._diagnostic_status = {"state": "not_configured", "attempts":
                                       int(getattr(self, "_diagnostic_status", {}).get("attempts", 0))}
            return
        previous = getattr(self, "_diagnostic_status", {})
        attempts = int(previous.get("attempts", 0)) + 1
        try:
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            groups, current = [], []
            for line in lines:
                if line == "#EXT-X-DISCONTINUITY":
                    groups.append(current)
                    current = []
                current.append(line)
            groups.append(current)
            durations = []
            for group in groups:
                values = []
                for line in group:
                    if line.startswith("#EXTINF:"):
                        try:
                            values.append(round(float(line.split(":", 1)[1].split(",", 1)[0]), 3))
                        except (ValueError, OverflowError):
                            values.append(None)
                if values:
                    durations.append(values)
            parts = urlsplit(final_url)
            record = {
                "label": getattr(self, "_diagnostic_label", ""),
                "kind": "master" if "#EXT-X-STREAM-INF:" in text else "media",
                "host": parts.hostname or "",
                "path_hash": __import__("hashlib").sha256(parts.path.encode("utf-8", "ignore")).hexdigest()[:16],
                "query_redacted": bool(parts.query),
                "playlist_bytes": len(text.encode("utf-8", "ignore")),
                "segment_groups": durations[:64],
                "segment_count": sum(len(x) for x in durations),
                "discontinuities": max(0, len(durations) - 1),
                "has_endlist": "#EXT-X-ENDLIST" in lines,
                "filter_state": status.get("state", ""),
                "filter_reason": status.get("reason", ""),
                "filter_mode": status.get("mode", getattr(self, "_ad_mode", "")),
                "filter_path": status.get("filter_path", "website"),
                "removed_segments": int(status.get("removed_segments", 0) or 0),
                "removed_seconds": round(float(status.get("removed_seconds", 0) or 0), 3),
                "candidate_ranges": status.get("candidate_ranges", [])[:16],
                "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }
            payload = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            response = requests.post(endpoint, data=payload.encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, timeout=(2, 3))
            response.raise_for_status()
            self._diagnostic_status = {"state": "posted", "attempts": attempts,
                                       "last_http_status": int(response.status_code),
                                       "last_kind": record["kind"],
                                       "last_segment_count": record["segment_count"]}
        except Exception as exc:
            self._diagnostic_status = {"state": "post_failed", "attempts": attempts,
                                       "error": type(exc).__name__}

    def _render_manifest(self, token):
        with self._manifest_lock:
            entry = self._manifests.get(token)
            if entry is None:
                raise ValueError("播放清单已失效，请重新打开剧集")
            filter_key = (self._ad_enabled, getattr(self, "_ad_mode", "website"))
            if (entry.get("body") is not None and entry.get("filter_key") == filter_key
                    and time.monotonic() - entry.get("body_created", 0) < 240):
                self._ad_status = dict(entry.get("status", {}))
                return entry["body"]
        text, final_url = self._download_manifest(entry["url"], entry["referer"])
        master = any(line.strip().startswith(("#EXT-X-STREAM-INF:", "#EXT-X-I-FRAME-STREAM-INF:", "#EXT-X-MEDIA:"))
                     for line in text.splitlines())
        if master:
            status = {"state": "master_loaded"}
            if "#EXT-X-DEFINE:" in text:
                self._ad_status = {"state": "unsupported_kept"}
                return text
        else:
            text, status = self._filter_ad_playlist(text)
        self._report_manifest_diagnostic(token, final_url, text, status)
        def resource(uri, child=False):
            absolute = urljoin(final_url, uri)
            if urlsplit(absolute).scheme not in ("http", "https"):
                return absolute
            if child:
                child_token = self._register_manifest(absolute, entry["referer"], entry["depth"] + 1)
                return self._manifest_url(child_token)
            # Proxy media URIs even in diagnostic mode so the upstream
            # Referer/User-Agent headers are preserved. The bounded token cache
            # accommodates complete VOD manifests (up to MEDIA_TOKEN_LIMIT).
            # This preserves the exact
            # bytes and makes the real TS/PTS stream available to validation.
            media_token = self._register_media(absolute, entry["referer"])
            return self._media_url(media_token)
        result = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                line = resource(stripped, master)
            elif stripped.startswith("#"):
                child = master and stripped.startswith(("#EXT-X-MEDIA:", "#EXT-X-I-FRAME-STREAM-INF:",
                                                        "#EXT-X-I-FRAMES-ONLY:"))
                proxy_uri = not stripped.startswith(("#EXT-X-KEY:", "#EXT-X-MAP:"))
                line = _URI_ATTR_RE.sub(
                              lambda match: 'URI="' + (resource(match.group(1), child) if proxy_uri
                                                       else urljoin(final_url, match.group(1))) + '"', line)
            result.append(line)
        body = "\n".join(result) + "\n"
        with self._manifest_lock:
            self._ad_status = status
            # Cache immutable VOD only; a live manifest must be refreshed.
            if master or "#EXT-X-ENDLIST" in text:
                entry["body"] = body
                entry["body_created"] = time.monotonic()
                entry["status"] = dict(status)
                entry["filter_key"] = filter_key
            if sum(sys.getsizeof(item["body"]) for item in self._manifests.values() if "body" in item) > self.MANIFEST_CACHE_BYTES:
                for item in self._manifests.values():
                    if item is not entry:
                        item.pop("body", None)
                if sys.getsizeof(body) > self.MANIFEST_CACHE_BYTES:
                    entry.pop("body", None)
        return body

    def _serve_manifest(self, token):
        try:
            body = self._render_manifest(token)
            self._manifest_diag = {"state": "served", "bytes": len(body)}
            return [200, "application/vnd.apple.mpegurl", body]
        except Exception as exc:
            self._manifest_diag = {"state": "error", "error": type(exc).__name__}
            self._ad_status = {"state": "manifest_error", "error": type(exc).__name__}
            return [502, "text/plain; charset=utf-8", "播放清单读取失败，请重新打开剧集或关闭广告过滤后重试"]

    def _prepare_ad_playback(self, url, referer):
        # Diagnostics need the manifest proxy even when ad filtering is off.
        # Filtering remains disabled; proxying only observes and rewrites
        # resource URLs so the player can fetch the original media unchanged.
        if not self._ad_enabled:
            self._ad_status = {"state": "direct_http_bypass"}
            if url.startswith("https://"):
                return "http://" + url[len("https://"):]
            return url
        token = None
        try:
            token = self._register_manifest(url, referer)
            proxy_url = self._manifest_url(token)
            selected_proxy_url = proxy_url
            body = self._render_manifest(token)
            # Most Xigua entries have one variant. Inspect it now so a network
            # failure can still fall back to the complete original master.
            for unused in range(4):
                children = [line.strip() for line in body.splitlines()
                            if line.strip() and not line.strip().startswith("#")]
                if (self._ad_status.get("state") != "master_loaded" or
                        len(children) != 1 or "#EXT-X-MEDIA:" in body or
                        "#EXT-X-I-FRAME-STREAM-INF:" in body):
                    break
                selected_proxy_url = children[0]
                child = parse_qs(urlsplit(children[0]).query).get("id", [""])[0]
                body = self._render_manifest(child)
            if self._ad_status.get("state") in ("unchanged", "unsupported_kept", "malformed_kept", "unverified_kept"):
                return url
            # A single selected media playlist avoids an extra master-playlist
            # redirect in older IJK builds and prevents the first-start retry
            # observed on the TV. Multi-variant masters still use proxy_url.
            return selected_proxy_url if selected_proxy_url != proxy_url else proxy_url
        except Exception as exc:
            # Initial inspection failure must not take away a working stream.
            self._ad_status = {"state": "original_fallback", "error": type(exc).__name__}
            return url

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
                        self._play_diag = dict(
                            getattr(self, "_play_diag", {}),
                            stage="play_url_ok",
                            cdn_host=urlsplit(url).hostname or "")
                        return url
                    self._play_diag = dict(
                        getattr(self, "_play_diag", {}),
                        stage="player_url_empty",
                        player_keys=sorted(player.keys())[:10])
                else:
                    self._play_diag = dict(
                        getattr(self, "_play_diag", {}),
                        stage="player_obj_missing")
                m = _M3U8_URL_RE.search(html)
                if m:
                    return m.group(1).replace("\\/", "/")
            else:
                self._play_diag = dict(
                    getattr(self, "_play_diag", {}), stage="play_page_empty")
        except Exception as exc:
            self._play_diag = dict(
                getattr(self, "_play_diag", {}),
                stage="fetch_play_url_error", error=type(exc).__name__)
        return ""

    # ─────────────────────────────────────────────────────────
    # 调试工具：把详情页关键 HTML 片段 dump 成搜索结果返回
    # 用法：在 TVBox 搜索框输入  __debug__:{dr}/{vid}
    #       例如：__debug__:tv/12345
    # 返回的"搜索结果"的 vod_content 就是 HTML 片段，方便肉眼核对结构
    # ─────────────────────────────────────────────────────────
    def searchContent(self, key, quick, pg="1"):
        key = str(key).strip() if key else ""
        if key == "__status__":
            status = self._login_status()
            return {"list": [{
                "vod_id": self._b64e({"id": "0", "dir": "tv", "title": "STATUS"}),
                "vod_name": "[诊断] 观影状态",
                "vod_pic": "",
                "vod_remarks": str(status.get("last_error") or ""),
                "vod_content": json.dumps(status, ensure_ascii=False, indent=1),
            }], "page": 1, "pagecount": 1, "limit": 1, "total": 1}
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
                snippet_clean = _SCRIPT_RE.sub('', snippet)
                snippet_clean = _STYLE_RE.sub('', snippet_clean)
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
            if v.get("dir") in ("tv", "mv")
        ]
        return {"list": items, "page": 1, "pagecount": 1, "limit": 30, "total": len(items)}
