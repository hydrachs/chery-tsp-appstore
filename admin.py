#!/usr/bin/env python3
import json, os, http.server, logging, struct, zipfile, threading, time
from urllib.parse import urlparse, parse_qs

logging.basicConfig(level=logging.INFO, format="[ADMIN] %(asctime)s %(message)s")
log = logging.getLogger("ADMIN")

APPS_OUT = "/data/apps_out.json"
SETTINGS_FILE = "/data/settings.json"      # 后台自己的设置（公网地址、日志保留天数）

PUBLIC_HOST = os.getenv("PUBLIC_HOST", "YOUR_HOST")
PUBLIC_PORT = int(os.getenv("TSP_PORT", "651"))
EVENTS_KEEP_DAYS = 30                       # 默认保留 30 天


def load_settings():
    """读取后台设置。文件不存在就用默认值 —— 保证新装也能跑。"""
    global PUBLIC_HOST, PUBLIC_PORT, EVENTS_KEEP_DAYS
    if not os.path.exists(SETTINGS_FILE):
        return
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if d.get("public_host"):
            PUBLIC_HOST = str(d["public_host"]).strip()
        if d.get("public_port"):
            PUBLIC_PORT = int(d["public_port"])
        if d.get("events_keep_days") is not None:
            EVENTS_KEEP_DAYS = max(1, min(3650, int(d["events_keep_days"])))
    except Exception as e:
        log.warning("读取设置失败: %s", e)


def save_settings(d):
    """原子写入设置，避免写一半断电变成空文件。"""
    global PUBLIC_HOST, PUBLIC_PORT, EVENTS_KEEP_DAYS
    tmp = SETTINGS_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_FILE)
        if d.get("public_host"):
            PUBLIC_HOST = str(d["public_host"]).strip()
        if d.get("public_port"):
            PUBLIC_PORT = int(d["public_port"])
        if d.get("events_keep_days") is not None:
            EVENTS_KEEP_DAYS = max(1, min(3650, int(d["events_keep_days"])))
    except Exception as e:
        log.error("保存设置失败: %s", e)
        raise


load_settings()

# ============ AXML 解析：从 APK 提取包名/版本号/版本码 ============
def _read_string_pool(data, chunk_start):
    string_count, style_count, flags, strings_start, styles_start = struct.unpack_from('<IIIII', data, chunk_start + 8)
    utf8 = bool(flags & 0x100)
    offsets = struct.unpack_from('<' + 'I' * string_count, data, chunk_start + 28)
    str_data_start = chunk_start + strings_start
    strings = []
    for off in offsets:
        s_pos = str_data_start + off
        s_val = ''
        try:
            if utf8:
                p = s_pos
                length = data[p]
                if length & 0x80:
                    length = ((length & 0x7f) << 8) | data[p + 1]; p += 2
                else: p += 1
                dlen = data[p]
                if dlen & 0x80:
                    dlen = ((dlen & 0x7f) << 8) | data[p + 1]; p += 2
                else: p += 1
                s_val = data[p:p + dlen].decode('utf-8', errors='ignore')
            else:
                length = struct.unpack_from('<H', data, s_pos)[0]
                s_val = data[s_pos + 2:s_pos + 2 + length * 2].decode('utf-16-le', errors='ignore')
        except:
            s_val = ''
        strings.append(s_val)
    return strings

def parse_axml(data):
    result = {'package': '', 'versionName': '', 'versionCode': ''}
    strings = []
    pos = 8
    while pos + 8 <= len(data):
        chunk_type, header_size, chunk_size = struct.unpack_from('<HHI', data, pos)
        if chunk_size < 8 or pos + chunk_size > len(data):
            break
        if chunk_type == 0x0001:
            strings = _read_string_pool(data, pos)
        elif chunk_type == 0x0102:
            if pos + 36 > len(data):
                break
            el_ns = struct.unpack_from('<I', data, pos + 16)[0]
            el_name = struct.unpack_from('<I', data, pos + 20)[0]
            attr_start, attr_size, attr_count = struct.unpack_from('<HHH', data, pos + 24)
            name = strings[el_name] if 0 <= el_name < len(strings) else ''
            attrs = {}
            for i in range(attr_count):
                apos = pos + 16 + attr_start + i * attr_size
                if apos + 20 > len(data): break
                a_ns, a_name, a_raw = struct.unpack_from('<III', data, apos)
                tsize, res0, dtype = struct.unpack_from('<HBB', data, apos + 12)
                tdata = struct.unpack_from('<I', data, apos + 16)[0]
                a_name_str = strings[a_name] if 0 <= a_name < len(strings) else ''
                val = ''
                if a_raw != 0xFFFFFFFF and 0 <= a_raw < len(strings):
                    val = strings[a_raw]
                elif dtype == 0x03 and 0 <= tdata < len(strings):
                    val = strings[tdata]
                else:
                    val = str(tdata)
                attrs[a_name_str] = val
            if name == 'manifest':
                result['package'] = attrs.get('package', '')
                if 'versionName' in attrs:
                    result['versionName'] = attrs['versionName']
                if 'versionCode' in attrs:
                    result['versionCode'] = attrs['versionCode']
            elif name == 'application':
                # 只取 application 元素自己的 label（第一个）
                lbl = attrs.get('label', '')
                if lbl:
                    result['_labelRef'] = lbl
        pos += chunk_size
    return result

def _lookup_string_by_name(arsc, target_name, target_id=None):
    """在 resources.arsc 中按资源名（如 app_name）或资源ID查找字符串值"""
    def read_pool(off):
        sc, st, fl, ss, _ = struct.unpack_from('<IIIII', arsc, off + 8)
        utf8 = bool(fl & 0x100)
        offs = struct.unpack_from('<' + 'I' * sc, arsc, off + 28)
        sd = off + ss
        out = []
        for o in offs:
            p = sd + o; s = ''
            try:
                if utf8:
                    l = arsc[p]
                    if l & 0x80: l = ((l & 0x7f) << 8) | arsc[p + 1]; p += 2
                    else: p += 1
                    d = arsc[p]
                    if d & 0x80: d = ((d & 0x7f) << 8) | arsc[p + 1]; p += 2
                    else: p += 1
                    s = arsc[p:p + d].decode('utf-8', 'ignore')
                else:
                    l = struct.unpack_from('<H', arsc, p)[0]
                    s = arsc[p + 2:p + 2 + l * 2].decode('utf-16-le', 'ignore')
            except: pass
            out.append(s)
        return out

    key_strings = []
    pos = 8
    while pos + 8 <= len(arsc):
        ct, hs, cz = struct.unpack_from('<HHI', arsc, pos)
        if cz < 8 or pos + cz > len(arsc): break
        if ct == 0x0002:
            sub = pos + hs
            while sub + 8 <= pos + cz:
                sct, shs, scz = struct.unpack_from('<HHI', arsc, sub)
                if scz < 8: break
                if sct == 0x0200:
                    pkg_id = struct.unpack_from('<I', arsc, sub + 8)[0]
                    p2 = sub + shs
                    while p2 + 8 <= sub + scz:
                        t2, h2, s2 = struct.unpack_from('<HHI', arsc, p2)
                        if s2 < 8: break
                        if t2 == 0x0001:
                            key_strings = read_pool(p2)
                        elif t2 == 0x0201:
                            tid = struct.unpack_from('<B', arsc, p2 + 8)[0]
                            cnt = struct.unpack_from('<I', arsc, p2 + 12)[0]
                            estart = struct.unpack_from('<I', arsc, p2 + 16)[0]
                            for ei in range(cnt):
                                eoff = p2 + 20 + ei * 4
                                if eoff + 4 > len(arsc): break
                                ev = struct.unpack_from('<I', arsc, eoff)[0]
                                if ev == 0xFFFFFFFF: continue
                                rid = (pkg_id << 24) | (tid << 16) | ei
                                epos = p2 + estart + (ev & 0xFFFF) * 4
                                if epos + 8 > len(arsc): continue
                                esz = struct.unpack_from('<H', arsc, epos)[0]
                                ekey = struct.unpack_from('<I', arsc, epos + 4)[0]
                                kname = key_strings[ekey] if ekey < len(key_strings) else ''
                                # 匹配资源ID 或 资源名
                                if target_id is not None:
                                    if rid != target_id: continue
                                else:
                                    if kname != target_name: continue
                                vpos = epos + esz
                                if vpos + 8 > len(arsc): continue
                                vdt = struct.unpack_from('<B', arsc, vpos + 3)[0]
                                vdata = struct.unpack_from('<I', arsc, vpos + 4)[0]
                                if vdt == 0x03 and vdata < len(key_strings):
                                    return key_strings[vdata]
                        p2 += s2
                sub += scz
        pos += cz
    return ''

# ============ 从APK提取图标 ============
def extract_icon_from_apk(apk_path, pkg_name):
    """从APK提取图标，保存到 icons/ 和 icons_130/"""
    import zipfile
    try:
        zf = zipfile.ZipFile(apk_path)
        icon_ref = _find_icon_ref(zf.read('AndroidManifest.xml'))
        names = zf.namelist()

        def pick(basename):
            """按 文件名 精确匹配，按密度优先级挑选"""
            # 先 png 再 webp
            for ext in ('.png', '.webp'):
                target = basename + ext
                # 按密度优先级
                for dens in ('xxxhdpi', 'xxhdpi', 'xhdpi', 'hdpi', 'mdpi', 'nodpi'):
                    for n in names:
                        low = n.lower()
                        fn = n.rsplit('/', 1)[-1].lower()
                        if fn != target: continue
                        if dens not in low: continue
                        if 'round' in fn or 'foreground' in fn or 'background' in fn: continue
                        return zf.read(n)
                # 不指定密度，匹配任意目录
                for n in names:
                    fn = n.rsplit('/', 1)[-1].lower()
                    if fn == target:
                        if 'round' in fn or 'foreground' in fn or 'background' in fn: continue
                        return zf.read(n)
            return None

        icon_data = None
        if icon_ref:
            rname = icon_ref.split('/')[-1]  # @drawable/v3_icon → v3_icon
            icon_data = pick(rname)

        # 兜底：ic_launcher
        if not icon_data:
            icon_data = pick('ic_launcher')
        # 再兜底：app_icon
        if not icon_data:
            icon_data = pick('app_icon')

        if not icon_data:
            return False

        # 写入 icons/
        raw_path = '/data/icons/' + pkg_name + '.png'
        if icon_data[:4] == b'\x89PNG':
            with open(raw_path, 'wb') as f: f.write(icon_data)
        else:
            tmp = '/tmp/_icon_' + pkg_name
            with open(tmp, 'wb') as f: f.write(icon_data)
            os.system('ffmpeg -y -i "%s" "%s" 2>/dev/null' % (tmp, raw_path))
            os.remove(tmp)
        # 生成 130x130
        os.system('ffmpeg -y -i "%s" -vf "scale=130:130:force_original_aspect_ratio=decrease,pad=130:130:(ow-iw)/2:(oh-ih)/2:color=0x00000000" "/data/icons_130/%s.png" 2>/dev/null' % (raw_path, pkg_name))
        # 清图标缓存
        try:
            if os.path.exists('/data/logs/icons_b64.json'):
                os.remove('/data/logs/icons_b64.json')
        except: pass
        log.info('图标已提取: ' + pkg_name)
        return True
    except Exception as e:
        log.warning('图标提取失败 %s: %s' % (pkg_name, e))
        return False

def _find_icon_ref(data):
    """从AXML找 application 的 icon 属性值"""
    strings = []
    pos = 8
    while pos + 8 <= len(data):
        try: ct, hs, cz = struct.unpack_from('<HHI', data, pos)
        except: break
        if cz < 8 or pos + cz > len(data): break
        if ct == 0x0001:
            strings = _read_string_pool(data, pos)
        elif ct == 0x0102:
            if pos + 36 > len(data): break
            en = struct.unpack_from('<I', data, pos + 20)[0]
            ast, asz, ac = struct.unpack_from('<HHH', data, pos + 24)
            nm = strings[en] if en < len(strings) else ''
            if nm == 'application':
                for i in range(ac):
                    ap = pos + 16 + ast + i * asz
                    if ap + 20 > len(data): break
                    ans, an, ar = struct.unpack_from('<III', data, ap)
                    k = strings[an] if an < len(strings) else ''
                    if k == 'icon' and ar != 0xFFFFFFFF and ar < len(strings):
                        return strings[ar]
        pos += cz
    return None

def extract_apk_info(apk_path):
    info = {'package': '', 'versionName': '', 'versionCode': '', 'size': 0, 'appName': ''}
    try:
        with zipfile.ZipFile(apk_path) as zf:
            data = zf.read('AndroidManifest.xml')
            r = parse_axml(data)
            label_ref = r.pop('_labelRef', '')
            info.update(r)
            # 解析应用名
            if label_ref:
                if label_ref.startswith('@'):
                    # @string/app_name → 按资源名查
                    res_name = label_ref.split('/')[-1]
                    try:
                        arsc = zf.read('resources.arsc')
                        val = _lookup_string_by_name(arsc, res_name)
                        if val:
                            info['appName'] = val
                    except: pass
                elif label_ref.isdigit() and int(label_ref) > 0x10000:
                    # 资源ID（如 2131558438）→ 按ID查
                    try:
                        arsc = zf.read('resources.arsc')
                        val = _lookup_string_by_name(arsc, None, int(label_ref))
                        if val:
                            info['appName'] = val
                    except: pass
                else:
                    # 直接是字符串
                    info['appName'] = label_ref
        info['size'] = round(os.path.getsize(apk_path) / 1024, 1)
    except Exception as e:
        info['error'] = str(e)
    return info

def _find_label_ref(data):
    """找 application 的 label 属性值（如 @string/app_name 或资源ID）"""
    strings = []
    pos = 8
    while pos + 8 <= len(data):
        try: ct, hs, cz = struct.unpack_from('<HHI', data, pos)
        except: break
        if cz < 8 or pos + cz > len(data): break
        if ct == 0x0001:
            strings = _read_string_pool(data, pos)
        elif ct == 0x0102:
            if pos + 36 > len(data): break
            en = struct.unpack_from('<I', data, pos + 20)[0]
            ast, asz, ac = struct.unpack_from('<HHH', data, pos + 24)
            nm = strings[en] if en < len(strings) else ''
            if nm == 'application':
                for i in range(ac):
                    ap = pos + 16 + ast + i * asz
                    if ap + 20 > len(data): break
                    ans, an, ar = struct.unpack_from('<III', data, ap)
                    tsz, r0, dt = struct.unpack_from('<HBB', data, ap + 12)
                    td = struct.unpack_from('<I', data, ap + 16)[0]
                    k = strings[an] if an < len(strings) else ''
                    if k == 'label':
                        if dt == 0x01:  # reference
                            return td  # 资源ID
                        elif ar != 0xFFFFFFFF and ar < len(strings):
                            return strings[ar]  # 字符串
        pos += cz
    return None

def _lookup_string_resource(arsc, target):
    """在 resources.arsc 里按资源ID或@string名找字符串值"""
    # 解析所有 string pool
    def read_pool(off):
        sc, st, fl, ss, _ = struct.unpack_from('<IIIII', arsc, off + 8)
        utf8 = bool(fl & 0x100)
        offs = struct.unpack_from('<' + 'I' * sc, arsc, off + 28)
        sd = off + ss
        out = []
        for o in offs:
            p = sd + o; s = ''
            try:
                if utf8:
                    l = arsc[p]
                    if l & 0x80: l = ((l & 0x7f) << 8) | arsc[p + 1]; p += 2
                    else: p += 1
                    d = arsc[p]
                    if d & 0x80: d = ((d & 0x7f) << 8) | arsc[p + 1]; p += 2
                    else: p += 1
                    s = arsc[p:p + d].decode('utf-8', 'ignore')
                else:
                    l = struct.unpack_from('<H', arsc, p)[0]
                    s = arsc[p + 2:p + 2 + l * 2].decode('utf-16-le', 'ignore')
            except: pass
            out.append(s)
        return out

    global_strings = []
    key_strings = []
    pos = 8
    while pos + 8 <= len(arsc):
        ct, hs, cz = struct.unpack_from('<HHI', arsc, pos)
        if cz < 8 or pos + cz > len(arsc): break
        if ct == 0x0002:
            sub = pos + hs
            while sub + 8 <= pos + cz:
                sct, shs, scz = struct.unpack_from('<HHI', arsc, sub)
                if scz < 8: break
                if sct == 0x0200:
                    pkg_id = struct.unpack_from('<I', arsc, sub + 8)[0]
                    p2 = sub + shs
                    while p2 + 8 <= sub + scz:
                        t2, h2, s2 = struct.unpack_from('<HHI', arsc, p2)
                        if s2 < 8: break
                        if t2 == 0x0001:
                            key_strings = read_pool(p2)
                        elif t2 == 0x0201:
                            tid = struct.unpack_from('<B', arsc, p2 + 8)[0]
                            cnt = struct.unpack_from('<I', arsc, p2 + 12)[0]
                            estart = struct.unpack_from('<I', arsc, p2 + 16)[0]
                            for ei in range(cnt):
                                eoff = p2 + 20 + ei * 4
                                if eoff + 4 > len(arsc): break
                                ev = struct.unpack_from('<I', arsc, eoff)[0]
                                if ev == 0xFFFFFFFF: continue
                                epos = p2 + estart + (ev & 0xFFFF) * 4
                                if epos + 8 > len(arsc): continue
                                esz = struct.unpack_from('<H', arsc, epos)[0]
                                ekey = struct.unpack_from('<I', arsc, epos + 4)[0]
                                vpos = epos + esz
                                if vpos + 8 > len(arsc): continue
                                vdt = struct.unpack_from('<B', arsc, vpos + 3)[0]
                                vdata = struct.unpack_from('<I', arsc, vpos + 4)[0]
                                if vdt == 0x03:
                                    sval = key_strings[vdata] if vdata < len(key_strings) else ''
                                    rid = (pkg_id << 24) | (tid << 16) | ei
                                    if sval:
                                        if target == rid:
                                            return sval
                                        if isinstance(target, str) and target.startswith('@') and key_strings[ekey] == target.split('/')[-1]:
                                            return sval
                        p2 += s2
                sub += scz
        pos += cz
    return ''
# ============ AXML 解析结束 ============


def load_apps():
    if os.path.exists(APPS_OUT):
        try:
            with open(APPS_OUT, "r") as f:
                return json.load(f)
        except:
            pass
    return []

def save_apps(apps):
    with open(APPS_OUT, "w") as f:
        json.dump(apps, f, ensure_ascii=False, indent=2)
    log.info("saved " + str(len(apps)) + " apps")


def _pkg_display_name(pkg):
    """包名 → 可读名字，只在上传者没填、APK 也解析不出时兜底。
    com.web1n.permissiondog → Permissiondog
    com.autonavi.amapauto.milu → Amapauto Milu
    比直接取最后一段更可辨认，至少能看出是哪个应用。"""
    try:
        parts = [x for x in str(pkg).split(".") if x]
        if not parts:
            return str(pkg)
        tail = parts[-2:] if len(parts) >= 3 else parts[-1:]
        words = []
        for seg in tail:
            if seg.lower() in ("com", "cn", "org", "net", "app", "android"):
                continue
            words.append(seg[:1].upper() + seg[1:] if seg else seg)
        return " ".join(words) or parts[-1]
    except Exception:
        return str(pkg)


def append_app(pkg, file_name, fields=None):
    """在现有 apps_out.json 末尾追加一条，不改动已有条目的 id 和字段。
    返回 (entry, error)。error 非空时不写文件。"""
    apps = load_apps()
    if not isinstance(apps, list):
        return None, "apps_out.json 不是数组"
    # 包名已存在时：更新那一条，而不是拒绝。
    #
    # 原来的行为是直接报错「包名已存在」，但 APK 文件其实已经被覆盖写入磁盘了 ——
    # 结果是「文件是新的、列表是旧的」：车机下到新版 APK，
    # 看到的却是旧的版本号和大小。这比拒绝上传更糟。
    #
    # 升级同一个应用本来就是这个包名再传一次，所以正确的做法是：
    # 保留原来的 softwareId（车机的排序/收藏不会乱），
    # 只更新版本号、大小、文件名这些会变的字段。
    for a in apps:
        if a.get("packageName") == pkg:
            old_id = a.get("softwareId")
            old_name = a.get("softwareName") or pkg.split(".")[-1]
            f = fields or {}
            base = "https://" + PUBLIC_HOST + ":" + str(PUBLIC_PORT)
            icon_name = file_name[:-4] + ".png" if file_name.endswith(".apk") else pkg + ".png"
            a["softwareUrl"] = base + "/apps/" + file_name
            a["softwareIcon"] = base + "/icons/" + icon_name
            if f.get("softwareVersion"):
                a["softwareVersion"] = f["softwareVersion"]
            if f.get("softwareSize"):
                a["softwareSize"] = f["softwareSize"]
            # 名字：用户这次填了就用新的；没填则保留原名（不要拿包名去覆盖已有的中文名）
            if f.get("softwareName"):
                a["softwareName"] = f["softwareName"]
            elif not a.get("softwareName"):
                a["softwareName"] = old_name
            if f.get("describe") is not None:
                a["describe"] = f.get("describe") or a.get("describe", "")
            save_apps(apps)
            log.info("更新应用 id=%s %s (%s) v%s", old_id, a.get("softwareName"), pkg, a.get("softwareVersion"))
            marked = dict(a)
            marked["_updated"] = True
            return marked, None

    ids = [a.get("softwareId") for a in apps if isinstance(a.get("softwareId"), int)]
    new_id = (max(ids) + 1) if ids else 1
    base = "https://" + PUBLIC_HOST + ":" + str(PUBLIC_PORT)
    icon_name = file_name[:-4] + ".png" if file_name.endswith(".apk") else pkg + ".png"
    entry = {
        "softwareId": new_id,
        "softwareName": (fields or {}).get("softwareName") or pkg.split(".")[-1],
        "softwareVersion": (fields or {}).get("softwareVersion") or "1.0",
        "softwareSize": (fields or {}).get("softwareSize") or 0,
        "softwareUrl": base + "/apps/" + file_name,
        "softwareIcon": base + "/icons/" + icon_name,
        "packageName": pkg,
        "describe": (fields or {}).get("describe", ""),
        "briefIntro": (fields or {}).get("briefIntro", ""),
        "screenshot": "",
        "systemApp": False,
        "state": 0,
        "flags": 0,
    }
    apps.append(entry)
    save_apps(apps)
    return entry, None

SWITCH_FILE = "/data/logs/switch.json"

def read_switch():
    """读取 651 服务开关状态，默认开启"""
    try:
        with open(SWITCH_FILE, "r", encoding="utf-8") as f:
            return bool(json.load(f).get("enabled", True))
    except Exception:
        return True

def write_switch(enabled):
    """写入 651 服务开关状态"""
    os.makedirs(os.path.dirname(SWITCH_FILE), exist_ok=True)
    with open(SWITCH_FILE, "w", encoding="utf-8") as f:
        json.dump({"enabled": bool(enabled)}, f)
    return bool(enabled)

EVENTS_FILE = "/data/logs/events.log"

# ============ 车机预览：真实请求 651，返回车机视角数据 ============
TSP_INTERNAL_URL = "https://tsp-server:651/cheryHU/hu/command"

def fetch_tsp(service_type, data=None, timeout=12):
    """在容器内请求 651，拿到车机真正会收到的响应"""
    import ssl as _ssl, urllib.request as _ur, time as _t
    ctx = _ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = _ssl.CERT_NONE
    payload = {
        "version": "0100",
        "businessId": "100",
        "serviceType": service_type,
        "globalId": "admin-preview",
        "requestId": "preview-" + str(int(_t.time() * 1000)),
        "data": data if data is not None else {},
    }
    body = json.dumps(payload).encode("utf-8")
    req = _ur.Request(TSP_INTERNAL_URL, data=body,
                      headers={"Content-Type": "application/json;charset=UTF-8"})
    t0 = _t.time()
    try:
        r = _ur.urlopen(req, context=ctx, timeout=timeout)
        raw = r.read()
        ms = int((_t.time() - t0) * 1000)
        try:
            return {"ok": True, "ms": ms, "status": r.status,
                    "body": json.loads(raw), "raw_len": len(raw)}
        except Exception:
            return {"ok": False, "ms": ms, "status": r.status,
                    "error": "返回非 JSON", "raw": raw[:500].decode("utf-8", "replace")}
    except Exception as e:
        ms = int((_t.time() - t0) * 1000)
        return {"ok": False, "ms": ms, "error": type(e).__name__ + ": " + str(e)}


_events_lock = threading.Lock()
_PREVIEW_GIDS = ("admin-preview",)
_PREVIEW_UA_MARKS = ("python-urllib", "chery-simulator")


def _is_preview_ev(kind, gid, ua):
    """预览流量识别：兼容改造前的旧记录（旧记录只有 gid/ua 字段可判）"""
    if kind == "connect":
        if gid in _PREVIEW_GIDS:
            return True
        if "admin-preview" in gid:
            return True
        u = (ua or "").lower()
        for m in _PREVIEW_UA_MARKS:
            if m in u:
                return True
    return False


def append_event(ev):
    """追加一条事件到 events.log。
    上传是后台自己的操作，和车机侧事件写在同一个文件里，
    这样"什么时候传了什么"和"车机什么时候下载了"能对上。
    写入失败不影响主流程 —— 日志丢了不该让上传失败。"""
    try:
        ev = dict(ev)
        ev.setdefault("ts", int(time.time()))
        if "time" not in ev:
            ev["time"] = time.strftime("%m-%d %H:%M:%S", time.localtime(ev["ts"]))
        line = json.dumps(ev, ensure_ascii=False)
        with _events_lock:
            with open(EVENTS_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception as e:
        log.warning("写事件日志失败: %s", e)


def load_events(limit=200, cat="all"):
    """读取事件。
    cat: all / connect / download / install / preview
    - all 默认隐藏预览流量（预览会污染统计）；要看就去 preview 分类
    - 预览旧记录在读取时判定，不修改原文件
    返回 {events, stats, preview, total}
    """
    stats = {"connect": 0, "download": 0, "install": 0, "upload": 0}
    out = {"events": [], "stats": stats, "preview": 0, "total": 0}
    if not os.path.exists(EVENTS_FILE):
        return out
    try:
        with _events_lock:
            with open(EVENTS_FILE, "r", encoding="utf-8") as f:
                raw = f.readlines()
    except Exception:
        return out

    # 保留期过滤：超过 N 天的记录不参与统计、也不显示。
    # 不在读取时物理删除 —— 万一用户把天数调回来，数据还在。
    cutoff = 0
    if EVENTS_KEEP_DAYS > 0:
        cutoff = int(time.time()) - EVENTS_KEEP_DAYS * 86400

    parsed = []
    dropped = 0
    for idx, ln in enumerate(raw):
        ln = ln.strip()
        if not ln:
            continue
        try:
            ev = json.loads(ln)
        except Exception:
            continue
        ev["_idx"] = idx          # 绝对行号：追加新行不会改变它，删除时按它定位
        if cutoff:
            try:
                if int(ev.get("ts") or 0) < cutoff:
                    dropped += 1
                    continue
            except (TypeError, ValueError):
                pass
        if _is_preview_ev(ev.get("type"), str(ev.get("gid", "")), str(ev.get("ua", ""))):
            ev["_preview"] = True
        parsed.append(ev)
    out["total"] = len(parsed)

    for ev in parsed:
        if ev.get("_preview"):
            out["preview"] += 1
            continue
        t = ev.get("type")
        if t == "connect":
            stats["connect"] += 1
        elif t in ("download", "resume"):
            stats["download"] += 1
        elif t == "install":
            stats["install"] += 1
        elif t == "upload":
            stats["upload"] += 1

    if cat == "preview":
        sel = [e for e in parsed if e.get("_preview")]
    elif cat == "connect":
        sel = [e for e in parsed if e.get("type") == "connect" and not e.get("_preview")]
    elif cat == "download":
        sel = [e for e in parsed if e.get("type") in ("download", "resume") and not e.get("_preview")]
    elif cat == "install":
        sel = [e for e in parsed if e.get("type") == "install" and not e.get("_preview")]
    elif cat == "upload":
        sel = [e for e in parsed if e.get("type") == "upload"]
    else:
        sel = [e for e in parsed if not e.get("_preview")]

    out["events"] = list(reversed(sel))[:limit]
    out["keep_days"] = EVENTS_KEEP_DAYS
    out["dropped_by_retention"] = dropped
    return out


def delete_events(indices):
    """按行号删除事件，其余记录原样保留。
    原子替换 + 补回写入窗口内新追加的行，确保不丢记录。
    """
    idx_set = set()
    for i in indices or []:
        try:
            idx_set.add(int(i))
        except (TypeError, ValueError):
            pass
    if not idx_set or not os.path.exists(EVENTS_FILE):
        return 0
    try:
        with _events_lock:
            with open(EVENTS_FILE, "r", encoding="utf-8") as f:
                lines = f.readlines()
            n_before = len(lines)
            keep = [l for i, l in enumerate(lines) if i not in idx_set]
            removed = n_before - len(keep)
            if removed <= 0:
                return 0
            tmp = EVENTS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(keep)
            # 写入窗口内可能有新事件追加 -> 全部补回来
            try:
                with open(EVENTS_FILE, "r", encoding="utf-8") as f:
                    cur = f.readlines()
                if len(cur) > n_before:
                    with open(tmp, "a", encoding="utf-8") as f:
                        f.writelines(cur[n_before:])
            except Exception:
                pass
            os.replace(tmp, EVENTS_FILE)
        return removed
    except Exception as e:
        log.warning("删除事件失败: %s" % e)
        return 0

HTML = open("/app/web/index.html").read().replace("__HOST__", PUBLIC_HOST).replace("__PORT__", str(PUBLIC_PORT))

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/preview":
            # 列表 + 开关状态，一次给前端
            sw = read_switch()
            out = {"switch_enabled": sw, "query": []}
            for st_type in ("015",):
                r = fetch_tsp(st_type, {"listId": ""} if st_type == "015" else {})
                out["query"].append({"serviceType": st_type, "result": r})
                if st_type == "015" and r.get("ok"):
                    d = r["body"]
                    out["resultCode"] = d.get("resultCode")
                    out["resultMsg"] = d.get("resultMsg")
                    apps = (d.get("data") or {}).get("softwareList") or []
                    out["apps"] = apps
                    out["app_count"] = len(apps)
            self.send_json(out)
        elif self.path == "/api/switch":
            self.send_json({"enabled": read_switch()})
        elif self.path == "/api/config":
            apps = load_apps()
            r = []
            for a in apps:
                fn = a.get("softwareUrl", "").split("/")[-1] if "/" in a.get("softwareUrl", "") else "app.apk"
                r.append({"softwareId": a["softwareId"], "softwareName": a["softwareName"], "softwareVersion": a["softwareVersion"], "softwareSize": a["softwareSize"], "packageName": a["packageName"], "describe": a.get("describe",""), "briefIntro": a.get("briefIntro",""), "fileName": fn})
            self.send_json({"public_host": PUBLIC_HOST, "public_port": PUBLIC_PORT,
                            "events_keep_days": EVENTS_KEEP_DAYS, "apps": r})
        elif self.path.startswith("/api/events"):
            q = parse_qs(urlparse(self.path).query)
            cat = (q.get("cat") or ["all"])[0]
            limit = 200
            try:
                limit = int((q.get("limit") or ["200"])[0])
            except (TypeError, ValueError):
                limit = 200
            limit = max(1, min(limit, 2000))
            self.send_json(load_events(limit, cat))
        elif self.path.startswith("/icon/"):
            # 图标展示：/icon/包名
            pkg = self.path[6:].split("?")[0].strip("/")
            if pkg and ".." not in pkg and "/" not in pkg:
                for d in ("/data/icons_130", "/data/icons"):
                    fp = os.path.join(d, pkg + ".png")
                    if os.path.isfile(fp):
                        with open(fp, "rb") as f:
                            data = f.read()
                        self.send_response(200)
                        self.send_header("Content-Type", "image/png")
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "max-age=3600")
                        self.end_headers()
                        self.wfile.write(data)
                        return
            self.send_response(404); self.end_headers()
        elif self.path.startswith("/static/"):
            # 静态资源：字体、宠物图。原来没有这个分支，字体和图片都取不到。
            # 安全：只允许 /app/web 下的文件，拒绝 .. 和绝对路径。
            rel = self.path[len("/static/"):].split("?")[0]
            if not rel or ".." in rel or rel.startswith("/"):
                self.send_json({"error": "bad path"}); return
            fp = os.path.join("/app/web", rel)
            if os.path.isfile(fp):
                ext = os.path.splitext(fp)[1].lower()
                ctype = {
                    ".woff2": "font/woff2", ".woff": "font/woff",
                    ".webp": "image/webp", ".png": "image/png",
                    ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                    ".svg": "image/svg+xml", ".css": "text/css",
                    ".js": "application/javascript", ".json": "application/json",
                }.get(ext, "application/octet-stream")
                with open(fp, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                # 字体和图片内容不变，可以长缓存
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_response(404); self.end_headers()
        elif self.path == "/":
            b = HTML.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html;charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            # 页面本身不缓存：改版后用户刷新就能拿到新版，
            # 不会因为浏览器拿旧 HTML 而出现"功能明明改了却没效果"。
            self.send_header("Cache-Control", "no-cache, must-revalidate")
            self.end_headers()
            self.wfile.write(b)
        else:
            self.send_json({"error": "not found"})
    def do_POST(self):
        p = urlparse(self.path).path
        # 非法 Content-Length（如 "abc"）会抛 ValueError，导致该请求无响应
        try:
            cl = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            cl = 0
        if cl < 0:
            cl = 0
        body = self.rfile.read(cl)
        if p == "/api/simulate-flow":
            # 模拟车机完整流程：拉列表 -> 下载指定APK -> 上报安装
            steps = []
            req = json.loads(body) if body else {}
            target = req.get("packageName", "")
            # 1) 列表
            r1 = fetch_tsp("015", {"listId": ""})
            steps.append({"step": "拉取应用列表", "serviceType": "015",
                          "ok": r1.get("ok"), "ms": r1.get("ms"),
                          "detail": (str(r1.get("body", {}).get("resultCode", ""))
                                     if r1.get("ok") else r1.get("error", ""))})
            apps = ((r1.get("body") or {}).get("data") or {}).get("softwareList") or [] if r1.get("ok") else []
            steps[-1]["detail"] = f"resultCode={steps[-1]['detail']}, 返回 {len(apps)} 个应用"
            # 2) 选定 APK 并下载
            app = None
            for a in apps:
                if a.get("packageName") == target:
                    app = a; break
            if app is None and apps:
                app = apps[0]
            if app:
                import ssl as _ssl, urllib.request as _ur, time as _t
                ctx = _ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = _ssl.CERT_NONE
                url = app.get("softwareUrl", "")
                t0 = _t.time()
                try:
                    rq = _ur.Request(url, headers={"User-Agent": "chery-simulator"})
                    rr = _ur.urlopen(rq, context=ctx, timeout=30)
                    blob = rr.read()
                    steps.append({"step": "下载 APK", "ok": True,
                                  "ms": int((_t.time() - t0) * 1000),
                                  "detail": f"{app.get('softwareName','')} {len(blob)/1048576:.1f}MB"})
                except Exception as e:
                    steps.append({"step": "下载 APK", "ok": False,
                                  "ms": int((_t.time() - t0) * 1000), "detail": str(e)[:120]})
                # 3) 上报安装状态
                r3 = fetch_tsp("016", {"status": "0", "appId": str(app.get("softwareId", ""))})
                steps.append({"step": "上报安装成功", "serviceType": "016",
                              "ok": r3.get("ok"), "ms": r3.get("ms"),
                              "detail": f"resultCode={(r3.get('body') or {}).get('resultCode','')}" if r3.get("ok") else r3.get("error", "")})
            self.send_json({"success": True, "steps": steps, "app": app})
        elif p == "/api/switch":
            try:
                req = json.loads(body) if body else {}
                en = write_switch(req.get("enabled", True))
                log.info("651 服务开关 -> " + ("开启" if en else "关闭"))
                self.send_json({"success": True, "enabled": en})
            except Exception as e:
                self.send_json({"success": False, "error": str(e)})
        elif p == "/api/config":
            # 原来这里是 {"success": True} 的空实现：
            # 页面上改公网地址、点保存、看着提示成功，其实什么都没存，
            # 刷新就回到旧值。现在真正落盘。
            try:
                c = json.loads(body) if body else {}
                cur = {}
                if os.path.exists(SETTINGS_FILE):
                    try:
                        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                            cur = json.load(f)
                    except Exception:
                        cur = {}
                if "public_host" in c:
                    cur["public_host"] = str(c["public_host"]).strip()
                if "public_port" in c:
                    cur["public_port"] = int(c["public_port"])
                if "events_keep_days" in c:
                    cur["events_keep_days"] = int(c["events_keep_days"])
                save_settings(cur)
                self.send_json({"success": True,
                                "public_host": PUBLIC_HOST,
                                "public_port": PUBLIC_PORT,
                                "events_keep_days": EVENTS_KEEP_DAYS})
            except Exception as e:
                self.send_json({"success": False, "error": str(e)})
        elif p == "/api/deploy":
            c = json.loads(body)
            base = "https://" + PUBLIC_HOST + ":" + str(PUBLIC_PORT)
            out = []
            for a in c.get("apps", []):
                fn = a.get("fileName", "app.apk")
                out.append({"softwareId": a["softwareId"], "softwareName": a["softwareName"], "softwareVersion": a["softwareVersion"], "softwareSize": a["softwareSize"], "softwareUrl": base + "/apps/" + fn, "softwareIcon": base + "/icons/" + fn.replace(".apk",".png"), "packageName": a["packageName"], "describe": a.get("describe",""), "briefIntro": a.get("briefIntro",""), "screenshot": "", "systemApp": False, "state": 0, "flags": 0})

            # ---- 防止前端旧内存覆盖服务端新增条目 ----
            try:
                sent = {a.get("packageName") for a in out}
                deleted = set(c.get("_deleted") or [])
                rescued = []
                for a in load_apps():
                    pkg = a.get("packageName")
                    if pkg and pkg not in sent and pkg not in deleted:
                        out.append(a)
                        rescued.append(pkg)
                if rescued:
                    log.info("deploy 救回服务端独有条目: " + ", ".join(rescued))
            except Exception as e:
                log.warning("deploy 救回逻辑失败: %s" % e)

            # id 冲突时重新分配
            seen = set()
            max_id = max([a.get("softwareId") for a in out if isinstance(a.get("softwareId"), int)] + [0])
            for a in out:
                sid = a.get("softwareId")
                if not isinstance(sid, int) or sid in seen:
                    max_id += 1
                    a["softwareId"] = max_id
                seen.add(a["softwareId"])

            save_apps(out)
            self.send_json({"success": True, "count": len(out), "rescued": len(out) - len(c.get("apps", []))})
        elif p == "/api/delete-events":
            # 按行号删除指定事件，其余记录保留
            try:
                req = json.loads(body) if body else {}
                removed = delete_events(req.get("indices", []))
                log.info("删除事件 %d 条" % removed)
                self.send_json({"success": True, "removed": removed})
            except Exception as e:
                self.send_json({"success": False, "error": str(e)})
        elif p == "/api/clear-events":
            try:
                if os.path.exists(EVENTS_FILE):
                    open(EVENTS_FILE, "w").close()
                self.send_json({"success": True})
            except Exception as e:
                self.send_json({"success": False, "error": str(e)})
        elif p == "/api/delete-files":
            # 删除应用对应的APK和图标文件
            try:
                req = json.loads(body) if body else {}
                fn = req.get("fileName", "")
                deleted = []
                # 安全检查：禁止路径穿越
                if fn and ".." not in fn and "/" not in fn and fn.endswith(".apk"):
                    pkg = fn[:-4]
                    targets = [
                        "/data/apps/" + fn,
                        "/data/icons/" + pkg + ".png",
                        "/data/icons_130/" + pkg + ".png",
                    ]
                    for t in targets:
                        if os.path.isfile(t):
                            os.remove(t)
                            deleted.append(os.path.basename(t))
                    log.info("删除文件: " + ", ".join(deleted) if deleted else "无文件可删")
                self.send_json({"success": True, "deleted": deleted})
            except Exception as e:
                self.send_json({"success": False, "error": str(e)})
        elif p == "/api/upload":
            ct = self.headers.get("Content-Type", "")
            boundary = ct.split("boundary=")[-1].encode() if "boundary=" in ct else b""
            parts = body.split(b"--" + boundary) if boundary else []
            fname = None; fdata = None; user_named = False
            append_mode = False
            want_name = ""          # 用户在页面上填的软件名（必填）
            for part in parts:
                if b"Content-Disposition" not in part: continue
                idx = part.find(b"\r\n\r\n")
                if idx == -1: continue
                hdrs = part[:idx].decode(errors="replace")
                data = part[idx+4:]
                if data.endswith(b"\r\n"): data = data[:-2]
                if data.endswith(b"--"): data = data[:-2]
                if 'name="apk"' in hdrs:
                    fdata = data
                    for ln in hdrs.split("\r\n"):
                        if 'filename="' in ln: fname = ln.split('filename="')[1].split('"')[0]
                elif 'name="fileName"' in hdrs:
                    val = data.decode(errors="replace").strip()
                    if val:
                        fname = val
                        user_named = True
                elif 'name="append"' in hdrs:
                    append_mode = data.decode(errors="replace").strip() in ("1", "true", "yes")
                elif 'name="softwareName"' in hdrs:
                    want_name = data.decode(errors="replace").strip()
            if not fdata: self.send_json({"success": False, "error": "no file"}); return
            log.info("上传开始: file=%r want_name=%r size=%dKB",
                     fname, want_name, len(fdata)//1024)
            # 安全检查：禁止路径穿越
            if fname and (".." in fname or "/" in fname or "\\" in fname):
                self.send_json({"success": False, "error": "invalid filename"}); return
            if not fname or not fname.endswith(".apk"): fname = "app.apk"
            # 保存
            save_path = "/data/apps/" + fname
            with open(save_path, "wb") as f: f.write(fdata)
            # 解析APK（基础信息）
            info = extract_apk_info(save_path)
            # 若未指定文件名且解析出包名，规范化为 包名.apk
            if not user_named and info.get("package"):
                new_name = info["package"] + ".apk"
                if new_name != fname:
                    os.rename(save_path, "/data/apps/" + new_name)
                    fname = new_name
                    save_path = "/data/apps/" + new_name
            # 提取图标
            icon_ok = False
            if info.get("package"):
                icon_ok = extract_icon_from_apk(save_path, info["package"])
                if icon_ok:
                    try:
                        if os.path.exists('/data/logs/icons_b64.json'):
                            os.remove('/data/logs/icons_b64.json')
                    except: pass

            resp = {"success": True, "fileName": fname, "package": info.get("package",""),
                    "versionName": info.get("versionName",""), "versionCode": info.get("versionCode",""),
                    "size": info.get("size", 0), "appName": info.get("appName",""), "icon": icon_ok}

            # 追加模式：只往 apps_out.json 末尾加一条，不重排、不覆盖已有条目
            if append_mode:
                pkg = info.get("package", "")
                if not pkg:
                    resp["success"] = False
                    resp["error"] = "未解析出包名，未写入列表"
                else:
                    # 名字优先级：用户填的 > APK 里解析出的 > 包名兜底。
                    # 实测 15 个 APK 里只有 3 个能解析出中文应用名，
                    # 剩下 12 个会掉到兜底 —— 所以兜底必须尽量可读。
                    fallback = _pkg_display_name(pkg)
                    entry, err = append_app(pkg, fname, {
                        "softwareName": want_name or info.get("appName") or fallback,
                        "softwareVersion": info.get("versionName") or "1.0",
                        "softwareSize": info.get("size") or 0,
                    })
                    if err:
                        resp["success"] = False
                        resp["error"] = err
                    else:
                        resp["appended"] = entry
                        # 新增还是更新？前端要据此提示「已添加」还是「已更新」。
                        resp["updated"] = bool(entry.pop("_updated", False))

            # 上传结果同时写进事件日志，页面上能看见「什么时候传了什么」。
            if resp.get("success"):
                ap = resp.get("appended") or {}
                append_event({
                    "type": "upload",
                    "action": "update" if resp.get("updated") else "add",
                    "name": ap.get("softwareName") or want_name or "",
                    "file": resp.get("fileName", ""),
                    "package": resp.get("package", ""),
                    "version": resp.get("versionName", ""),
                    "size_mb": round((resp.get("size") or 0) / 1024, 1),
                    "id": ap.get("softwareId"),
                    "ok": True,
                })
                log.info("上传成功: %s -> id=%s %s upd=%s",
                         resp.get("fileName"), ap.get("softwareId"),
                         ap.get("softwareName"), resp.get("updated"))
            else:
                append_event({
                    "type": "upload",
                    "action": "fail",
                    "name": want_name or "",
                    "file": fname or "",
                    "package": resp.get("package", ""),
                    "error": resp.get("error", ""),
                    "size_mb": round(len(fdata) / 1024 / 1024, 1) if fdata else 0,
                    "ok": False,
                })
                log.warning("上传失败: %s", resp.get("error"))
            self.send_json(resp)
        else: self.send_json({"error": "not found"})
    def send_json(self, data):
        b = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json;charset=utf-8"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, fmt, *args):
        # send_error() 只传 2 个参数，硬取 args[2] 会 IndexError
        try:
            log.info(fmt % args if args else str(fmt))
        except Exception:
            log.info(f"{fmt} {args}")

srv = http.server.HTTPServer(("0.0.0.0", 652), H)
log.info("Admin on http://0.0.0.0:652")
srv.serve_forever()
