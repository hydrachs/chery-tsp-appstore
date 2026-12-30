#!/usr/bin/env python3
"""
TSP Server - 模拟奇瑞车机TSP接口
劫持 pkica.mychery.com:651 → 本服务器
"""

import json
import ssl
import http.server
import os
import logging
import re
import threading
import time
import urllib.request
import urllib.parse
from urllib.parse import urlparse

logging.basicConfig(level=logging.INFO, format='[TSP] %(asctime)s %(message)s')
log = logging.getLogger('TSP')

# 容器默认UTC，统一转北京时间(UTC+8)
TZ_OFFSET = 8 * 3600

class BeijingFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        ct = time.localtime(record.created + TZ_OFFSET)
        if datefmt:
            return time.strftime(datefmt, ct)
        return time.strftime('%Y-%m-%d %H:%M:%S', ct)

_handler = logging.StreamHandler()
_handler.setFormatter(BeijingFormatter('[TSP] %(asctime)s %(message)s'))
log.handlers = [_handler]
log.setLevel(logging.INFO)
log.propagate = False

# ============================================================
# 应用列表配置 - 从 apps_out.json 读取
# ============================================================
APPS_CONFIG_FILE = '/data/apps_out.json'

# ============================================================
# Bark 推送配置
# ============================================================
BARK_URL = "http://192.168.1.153:28080/PNhq8CMshKWQvxeESiNu4L"
NOTIFY_COOLDOWN = 600      # 同一辆车连接通知间隔（秒），10分钟
DOWNLOAD_COOLDOWN = 60     # 同一文件下载通知间隔（秒），1分钟
_notified = {}             # key -> 上次通知时间戳

# 事件日志（供管理后台展示）
EVENTS_FILE = '/data/logs/events.log'
_events_lock = threading.Lock()

def record_event(etype, **kwargs):
    """记录事件到日志文件（JSON Lines），供后台读取"""
    ev = {'type': etype, 'ts': int(time.time()), 'time': now_str()}
    ev.update(kwargs)
    try:
        with _events_lock:
            os.makedirs(os.path.dirname(EVENTS_FILE), exist_ok=True)
            with open(EVENTS_FILE, 'a', encoding='utf-8') as f:
                f.write(json.dumps(ev, ensure_ascii=False) + '\n')
    except Exception as e:
        log.warning(f"记录事件失败: {e}")

def should_notify(key, cooldown):
    """去重：同一 key 在 cooldown 秒内只通知一次"""
    now = time.time()
    if key in _notified and now - _notified[key] < cooldown:
        return False
    _notified[key] = now
    return True

SERVER_TAG = "[NAS]"

def send_bark(title, content):
    """后台线程发送 Bark 通知，不阻塞主流程"""
    def _send():
        try:
            url = BARK_URL + "/" + urllib.parse.quote(SERVER_TAG + " " + title) + "/" + urllib.parse.quote(content)
            req = urllib.request.Request(url, headers={'User-Agent': 'TSP-Server'})
            urllib.request.urlopen(req, timeout=5)
            log.info(f"Bark推送成功: {title}")
        except Exception as e:
            log.warning(f"Bark推送失败: {e}")
    t = threading.Thread(target=_send)
    t.daemon = True
    t.start()

def now_str():
    return time.strftime('%m-%d %H:%M:%S', time.localtime(time.time() + TZ_OFFSET))

# ============================================================
# 预览/模拟流量识别
# 652 后台「车机预览」「模拟完整流程」产生的请求：不推送 Bark、不写事件日志
# ============================================================
PREVIEW_GIDS = ('admin-preview',)
PREVIEW_UA_MARKS = ('python-urllib', 'chery-simulator')


def is_preview_traffic(global_id='', user_agent=''):
    """判断是否为 652 后台自身产生的预览/模拟流量"""
    if global_id and global_id in PREVIEW_GIDS:
        return True
    ua = (user_agent or '').lower()
    for m in PREVIEW_UA_MARKS:
        if m in ua:
            return True
    return False

def load_apps():
    if os.path.exists(APPS_CONFIG_FILE):
        try:
            with open(APPS_CONFIG_FILE, 'r', encoding='utf-8') as f:
                apps = json.load(f)
                if apps and len(apps) > 0:
                    return apps
        except:
            pass
    return []

def find_app_name(filename):
    """根据文件名查找应用名"""
    for a in load_apps():
        url = a.get('softwareUrl', '')
        if url.endswith('/' + filename) or url.endswith(filename):
            return a.get('softwareName', filename)
    return filename

def find_app_by_id(app_id):
    """根据 softwareId 查找应用名"""
    for a in load_apps():
        if str(a.get('softwareId')) == str(app_id):
            return a.get('softwareName', '未知应用')
    return '未知应用(id=%s)' % app_id

# 图标转 Base64 缓存（APK 要求 softwareIcon 是 Base64 图片数据，不是URL）
_icon_b64_cache = {}
ICON_CACHE_FILE = '/data/logs/icons_b64.json'

def _load_icon_cache():
    global _icon_b64_cache
    if os.path.exists(ICON_CACHE_FILE):
        try:
            with open(ICON_CACHE_FILE, 'r', encoding='utf-8') as f:
                _icon_b64_cache = json.load(f)
        except:
            _icon_b64_cache = {}

def _save_icon_cache():
    try:
        os.makedirs(os.path.dirname(ICON_CACHE_FILE), exist_ok=True)
        with open(ICON_CACHE_FILE, 'w', encoding='utf-8') as f:
            json.dump(_icon_b64_cache, f)
    except Exception as e:
        log.warning(f"保存图标缓存失败: {e}")

def icon_to_base64(icon_name):
    """把 icons/ 目录下的图片转成 Base64 字符串（带缓存）"""
    if not icon_name:
        return ''
    if icon_name in _icon_b64_cache:
        return _icon_b64_cache[icon_name]
    # icon_name 形如 com.xxx.png，优先用 130x130 缩放版
    path = os.path.join('/data/icons_130', icon_name)
    if not os.path.exists(path):
        path = os.path.join('/data/icons', icon_name)
    result = ''
    try:
        if os.path.exists(path):
            import base64
            with open(path, 'rb') as f:
                result = base64.b64encode(f.read()).decode()
            log.info(f"图标转Base64: {icon_name} ({len(result)}字符)")
    except Exception as e:
        log.warning(f"图标转换失败 {icon_name}: {e}")
    _icon_b64_cache[icon_name] = result
    _save_icon_cache()
    return result

def build_app_list():
    """构建应用列表，把 softwareIcon 的URL转成Base64数据"""
    apps = load_apps()
    out = []
    for a in apps:
        b = dict(a)
        icon_url = a.get('softwareIcon', '')
        # 从URL提取文件名，如 https://xx/icons/com.xxx.png → com.xxx.png
        icon_name = icon_url.split('/')[-1].strip() if icon_url else ''
        if icon_name:
            b['softwareIcon'] = icon_to_base64(icon_name)
        out.append(b)
    return out

# 安装状态码含义（来自APK代码）
STATUS_MAP = {'0': '安装成功', '1': '更新成功', '2': '卸载'}

APPS = load_apps()
THEMES = []
_load_icon_cache()

# ============================================================
# TSP 接口处理
# ============================================================

SWITCH_FILE = '/data/logs/switch.json'

def switch_enabled():
    """读取服务开关，默认开启"""
    try:
        with open(SWITCH_FILE, 'r', encoding='utf-8') as f:
            return bool(json.load(f).get('enabled', True))
    except Exception:
        return True

def handle_tsp_request(body, client_ip='', user_agent=''):
    """处理 TSP 命令请求"""
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return error_response("0401", "json parse error")

    service_type = data.get("serviceType", "")
    version = data.get("version", "0100")
    business_id = data.get("businessId", "100")
    global_id = data.get("globalId", "")
    request_id = data.get("requestId", "")

    log.info(f"serviceType={service_type}, globalId={global_id}, ip={client_ip}")

    # 服务开关：关闭时返回维护中，车机仍能收到响应（不会显示网络错误）
    if not switch_enabled():
        log.info("服务已关闭，返回维护中")
        return {
            "version": version,
            "businessId": business_id,
            "serviceType": service_type,
            "globalId": global_id,
            "resultCode": "0201",
            "resultMsg": "service stopped by admin",
            "data": {},
        }

    short_ua = user_agent[:60] if user_agent else ''

    if service_type == "015":
        # 车机请求应用列表 = 打开了商店
        # 652 自身的预览/模拟流量：不推送、不记日志
        if is_preview_traffic(global_id, user_agent):
            return app_list_response(version, business_id, global_id)
        if should_notify("conn:" + global_id, NOTIFY_COOLDOWN):
            send_bark("🚗 车机连接商店",
                      f"ID: {global_id}\nIP: {client_ip}\n时间: {now_str()}")
            record_event("connect", gid=global_id, ip=client_ip, ua=short_ua)
        return app_list_response(version, business_id, global_id)
    elif service_type == "016":
        # 安装状态上报
        # 652 模拟流程的上报：不推送、不记日志
        if is_preview_traffic(global_id, user_agent):
            return upload_status_response(version, business_id, global_id)
        d = data.get("data", {}) or {}
        status = str(d.get("status", ""))
        app_id = str(d.get("appId", ""))
        app_name = find_app_by_id(app_id)
        status_text = STATUS_MAP.get(status, "状态%s" % status)
        icon = {'0': '✅', '1': '🔄', '2': '🗑️'}.get(status, 'ℹ️')
        if should_notify("install:%s:%s" % (app_id, status), 30):
            send_bark("%s %s" % (icon, status_text),
                      "%s\nID: %s" % (app_name, global_id))
            record_event("install", status=status, status_text=status_text,
                         app_id=app_id, name=app_name, gid=global_id, ip=client_ip)
        return upload_status_response(version, business_id, global_id)
    elif service_type == "024":
        return theme_list_response(version, business_id, global_id)
    else:
        # 未知 serviceType 也返回成功，但空数据
        return success_response(version, business_id, global_id, {})


def app_list_response(version, business_id, global_id):
    """serviceType=015: 返回应用列表"""
    return {
        "version": version,
        "businessId": business_id,
        "serviceType": "015",
        "globalId": global_id,
        "resultCode": "0200",
        "resultMsg": "success",
        "data": {
            "softwareList": build_app_list()
        }
    }


def upload_status_response(version, business_id, global_id):
    """serviceType=016: 上传安装状态"""
    log.info("应用状态上报成功（忽略）")
    return success_response(version, business_id, global_id)


def theme_list_response(version, business_id, global_id):
    """serviceType=024: 主题列表"""
    return {
        "version": version,
        "businessId": business_id,
        "serviceType": "024",
        "globalId": global_id,
        "resultCode": "0200",
        "resultMsg": "success",
        "data": {
            "list": THEMES
        }
    }


def success_response(version, business_id, global_id, data=None):
    if data is None:
        data = {}
    return {
        "version": version,
        "businessId": business_id,
        "serviceType": "000",
        "globalId": global_id,
        "resultCode": "0200",
        "resultMsg": "success",
        "data": data
    }


def error_response(code, msg):
    return {
        "resultCode": code,
        "resultMsg": msg,
        "data": {}
    }


# ============================================================
# HTTP/HTTPS Server
# ============================================================

class TSPHandler(http.server.BaseHTTPRequestHandler):

    def get_real_ip(self):
        """提取真实客户端IP（优先转发头，因为流量经过CF/FRP代理）"""
        for h in ('CF-Connecting-IP', 'X-Real-IP', 'X-Forwarded-For'):
            v = self.headers.get(h, '')
            if v:
                return v.split(',')[0].strip()
        return self.client_address[0] if self.client_address else ''

    def do_POST(self):
        # 非法 Content-Length（如 "abc"）会抛 ValueError，导致该请求无响应
        try:
            content_length = int(self.headers.get('Content-Length', 0))
        except (TypeError, ValueError):
            content_length = 0
        if content_length < 0:
            content_length = 0
        body = self.rfile.read(content_length).decode('utf-8', 'replace')

        log.info(f"POST {self.path}")
        log.info(f"Body: {body[:500]}")

        if self.path == '/cheryHU/hu/command':
            client_ip = self.get_real_ip()
            user_agent = self.headers.get('User-Agent', '')
            result = handle_tsp_request(body, client_ip, user_agent)
        else:
            result = error_response("0404", "not found")

        response = json.dumps(result, ensure_ascii=False)
        response_bytes = response.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json;charset=UTF-8')
        self.send_header('Content-Length', str(len(response_bytes)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(response_bytes)

    def do_GET(self):
        log.info(f"GET {self.path}")
        client_ip = self.get_real_ip()
        _ua = self.headers.get('User-Agent', '')
        # 文件下载/图标服务
        if self.path.startswith('/apps/') or self.path.startswith('/icons/'):
            # 去掉 query string
            path_only = self.path.split('?')[0]
            # 路径穿越防护：realpath 解析 .. 和软链后，必须仍落在允许目录内
            if path_only.startswith('/apps/'):
                _base = os.path.realpath('/data/apps')
                local_path = os.path.realpath(os.path.join('/data/apps', path_only[len('/apps/'):]))
            else:
                _base = os.path.realpath('/data/icons')
                local_path = os.path.realpath(os.path.join('/data/icons', path_only[len('/icons/'):]))
            if not (local_path == _base or local_path.startswith(_base + os.sep)):
                log.warning(f"路径穿越拦截: {self.path} -> {local_path}")
                self.send_response(403)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', '26')
                self.end_headers()
                self.wfile.write(b'{"error":"forbidden"}')
                return
            if os.path.exists(local_path) and os.path.isfile(local_path):
                range_header = self.headers.get('Range', '')
                # APK下载通知（图标不通知）
                if path_only.startswith('/apps/') and not range_header:
                    # 只有完整下载（非续传）才通知，避免续传重复推送
                    filename = os.path.basename(path_only)
                    if is_preview_traffic('', _ua):
                        pass  # 652 模拟下载：不推送、不记日志
                    elif should_notify("dl:" + filename, DOWNLOAD_COOLDOWN):
                        app_name = find_app_name(filename)
                        size_mb = round(os.path.getsize(local_path) / 1048576, 1)
                        send_bark("📦 下载应用",
                                  f"{app_name}\n{size_mb}MB\nIP: {client_ip}\n{now_str()}")
                        record_event("download", name=app_name, file=filename,
                                     size_mb=size_mb, ip=client_ip, resume=False)
                elif path_only.startswith('/apps/') and range_header:
                    # 断点续传
                    if not is_preview_traffic('', _ua):
                        filename = os.path.basename(path_only)
                        app_name = find_app_name(filename)
                        record_event("resume", name=app_name, file=filename, ip=client_ip,
                                     range=range_header[:40])

                file_size = os.path.getsize(local_path)
                ext = os.path.splitext(local_path)[1].lower()
                mime = 'application/octet-stream'
                if ext == '.apk':
                    mime = 'application/vnd.android.package-archive'
                elif ext in ('.png', '.jpg', '.jpeg', '.gif', '.webp'):
                    mime = f'image/{ext[1:]}'

                # 断点续传：解析 Range 头
                start, end = 0, file_size - 1
                is_partial = False
                if range_header.startswith('bytes='):
                    try:
                        rng = range_header[6:].split(',')[0].strip()
                        if '-' in rng:
                            s, e = rng.split('-', 1)
                            if s:
                                start = int(s)
                            if e:
                                end = int(e)
                            if end >= file_size:
                                end = file_size - 1
                            if start <= end:
                                is_partial = True
                    except:
                        start, end, is_partial = 0, file_size - 1, False

                length = end - start + 1
                if is_partial:
                    self.send_response(206)
                    self.send_header('Content-Range', f'bytes {start}-{end}/{file_size}')
                else:
                    self.send_response(200)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(length))
                self.send_header('Accept-Ranges', 'bytes')
                self.end_headers()
                with open(local_path, 'rb') as f:
                    if start:
                        f.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = f.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                return
            else:
                self.send_response(404)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(b'{"error":"file not found"}')
                return

        # 未匹配任何已知路径：返回 404
        # （原先返回 200 {"status":"ok"} 会让扫描器认为服务存活、继续深挖）
        self.send_response(404)
        self.send_header('Content-Type', 'application/json;charset=UTF-8')
        self.send_header('Content-Length', '0')
        self.send_header('Connection', 'close')
        self.end_headers()

    def log_message(self, format, *args):
        # send_error() 只传 2 个参数，硬取 args[2] 会 IndexError
        try:
            log.info(format % args if args else str(format))
        except Exception:
            log.info(f"{format} {args}")


def run_server():
    host = '0.0.0.0'
    port = 651

    # 检查证书
    cert_file = '/certs/server.crt'
    key_file = '/certs/server.key'

    # 多线程，支持多台车同时下载
    httpd = http.server.ThreadingHTTPServer((host, port), TSPHandler)

    if os.path.exists(cert_file) and os.path.exists(key_file):
        # HTTPS 模式
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert_file, key_file)
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
        log.info(f"TSP Server running on https://{host}:{port} (多线程)")
    else:
        # HTTP 模式（降级）
        log.warning(f"证书不存在！以 HTTP 模式运行在 http://{host}:{port} (多线程)")
        log.warning("注意：APK 请求的是 HTTPS，HTTP 模式无法正常工作！")

    httpd.serve_forever()


if __name__ == '__main__':
    run_server()
