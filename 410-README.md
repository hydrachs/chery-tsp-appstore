# 奇瑞车机应用商店 · 高通410随身WiFi 刷 OpenWrt 本地部署

![410 随身 WiFi 棒子](docs/images/410-stick.png)

![部署完成后的车机应用商店](docs/images/chery-appstore-result.jpg)

> 版本：2026-10-20（应用库 **15 个**）｜ 适用：MSM8916（骁龙410）随身WiFi 棒子
> 实测设备：UFI001B/UFI001C（丝印 UFI_ZC_HW01CDE / HW1.3）、**UFI103S**（2026-10-19 实装验证）
> **本文是唯一可用方案**（Debian、Magisk 两套旧方案已废弃）

> 📁 **文件对应关系**：本文是 410 部署包（`payload/` 目录）的整理版。在本仓库中，
> `payload/chery/` 对应根目录的 `server.py`、`admin.py`、`apps_out.json`、`web/index.html`；
> `payload/init.d/tsp-server`、`payload/init.d/tsp-admin` 对应 `examples/tsp-server.init`、
> `examples/tsp-admin.init`；`payload/chery/certs/` 是你自己生成的证书。文中出现的 `payload/...`
> 路径都按这个对应关系理解。

> **2026-10-14 变更**：应用库由 23 个精简为 **12 个**（删 5 个多余高德＝只留 `com.autonavi.amapcar.qiying95`、
> 3 个桌面、`com.baidu.mapauto`、`com.ss.android.ugc.douyin`、`com.baiyang.music`，以及 DiPlay 原版条目），
> 并新增 **MiAuto**（`com.miauto.app` v0.1.1）。
>
> **2026-10-18 变更**：新增 **高德双全(7.5全屏双灯)**（`com.autonavi.amapaut3` v7.5.0.600082，id=24），
> 与 `com.autonavi.amapcar.qiying95` 并存。
>
> **2026-10-19 变更**：新增 **应用管家**（`com.yunpan.appmanage` v1.7.9 公签版，id=14）。
> 同日用 **UFI103S 全新实装验证**一遍完整流程，见「十、新机部署实录」。
>
> **2026-10-20 增补**：新增 **高德地图9.1(milu共存版)**（`com.autonavi.amapauto.milu` v9.1.0.600087）
> 与 **应用管家**（`com.yunpan.appmanage` v1.9.0）。当前 **15 个应用**。
>
> **2026-10-20 变更**：**汽水音乐车机版** 替换为 **SVIP 版**（`com.luna.music.car` v1.1.27.2，破解 SVIP 音质及音效 + 一键退出 + 清缓存）。
>
> **2026-10-19 增补（已撤回）**：曾新增 高德地图9.1(milu共存版)（`com.autonavi.amapauto.milu` v9.1.0.600087）与应用管家，
> 后按要求删除，当前 13 个应用不含这两个。
>
> **2026-10-18 后台增强（重要，本包已包含）**：
> 1. **流式上传**：修掉了大 APK 上传导致 **OOM 被杀**的致命问题（详见 README 5.1 与排错 §七）
> 2. **ffmpeg 图标**：652 上传后自动生成 130×130 图标（需 `opkg install ffmpeg`，见步骤 2.5）
> 3. **追加模式**：上传只往列表末尾加一条，**不再重排已有 id**，同包名拒绝覆盖
> 4. **名称兜底**：APK 解析不出应用名时，`softwareName` 用**完整包名**（而非包名最后一段）

---

## 一、这个方案在干什么

让**车机自带的应用商店**从**你自己的随身WiFi**下载 APK，而不是连奇瑞官方服务器。

```
车机（连棒子热点）
  │  ① 请求 https://YOUR_HOST:651
  ▼
棒子 dnsmasq:  pkica.mychery.com → <棒子热点IP>        ← 劫持点
（`pkica.mychery.com` 是车机原应用使用的 TSP 主机名）
  │              本机实测是 YOUR_LAN_IP，你的可能不同，见步骤 4
  │
  │  ② 请求打到棒子自己的 651
  ▼
棒子 server.py :651 (HTTPS 自签证书)
  │  返回应用列表，每项下载地址 = https://YOUR_HOST:651
  │  （用域名，车机自己解析又回到棒子，与热点 IP 无关）
  │  ③ 车机下载 APK（走局域网 WiFi，不耗 4G 流量）
  ▼
车机安装
```

**三合一**：棒子 = WiFi 热点 + DNS 劫持 + 应用服务器。**完全离线，不需要公网 IP、不需要 VPS、不需要 NAS。**

---

## 二、为什么必须刷 OpenWrt（而不是 Debian / Magisk）

| | **OpenWrt（本方案）** | Debian（旧） | Magisk（旧） |
|---|---|---|---|
| 系统 | ImmortalWrt SNAPSHOT | Debian 13 | 原厂 Android 4.4.4 |
| 运行环境 | Python 3.11 ✔ | Python ✔ | 无 Python，得用 Go 重写 |
| 热点 | 原生 wpad，开箱可用 | NetworkManager，开机不自启，坑多 | 原厂热点 |
| 开机自启 | procd，稳定 | systemd，但热点常不自动拉起 | Magisk service.d，依赖 root |
| DNS 劫持 | uci/dnsmasq，持久化 | 改 /etc/hosts | Magisk 模块改 hosts |
| 刷机风险 | 低（原厂固件可完备份） | 中（丢 WCNSS 固件会废 WiFi/4G） | 免刷，但受限于 Android 4.4 |
| **结论** | ✅ **可用** | ❌ 热点/自启坑多 | ❌ 无 Python 环境 |

> 为什么 410 棒子刷 OpenWrt 是正解：**ImmortalWrt 官方有 msm89xx/msm8916 目标**，
> 且自带 wifi AP 模式、dnsmasq、procd，正好是本方案需要的三样东西。

---

## 三、硬件前提

### 3.1 板子版本（决定成败）

**拆壳看丝印**，别看商品标题（标"410"可能是 210/MSM8909）：

| 丝印 | 评价 |
|---|---|
| `UFI001B` / `UFI001C` / `UFI003` / `UFI-W-001` | ✅ 推荐，一键包齐全 |
| `UFI103S` | ✅ **2026-10-19 实装验证通过**（固件同为 SNAPSHOT r27121，流程完全一致） |
| `UZ801` | 🔶 可用，进 9008 要短接 |
| `SP970` / `JZ02_V10` | ❌ 避开 |

### 3.2 存储

- eMMC 4GB，刷完剩约 2.8GB → 装得下约 **743MB** 的 APK 库（本方案与 Debian 不同，不需要 TF 卡）
- 实测：系统 519MB + 精简后 APK 库 ~743MB + 图标，占用约 40%，剩约 1.9GB

### 3.3 内存与散热

- 内存 392MB（可用约 210MB）。`server.py` 是标准库 `ThreadingHTTPServer`，两个进程共约 55MB，**够用**
- ⚠️ 插 SIM 卡走 4G 时发热明显，社区报告会导致**网络不稳/掉线/重启**，建议加散热片

### 3.4 网络角色

- 棒子开热点（SSID 默认 `OpenWrt`，**本部署改成 `CheryApp`**）
- 上游走 4G 插卡（棒子只有单射频：开热点就不能同时连别的 WiFi）
- 车机连热点 → 下载走**局域网**，不耗 4G 流量

---

## DNS/hosts 劫持目标

车机原应用访问的固定 TSP 主机名是 `pkica.mychery.com`。因此无论使用 dnsmasq 还是 hosts，都要添加：

```text
<棒子热点IP>  pkica.mychery.com
```

`pkica.mychery.com` 是这里要解析的实际目标域名。应用列表里的下载地址也应使用车机能访问的服务器地址，并确保 DNS/hosts 让车机回到本地服务。

## 部署顺序总览

410 棒子方案不是 Docker 方案，顺序不能颠倒。先将设备刷成兼容的 OpenWrt/ImmortalWrt 固件，再让棒子作为热点运行服务，随后把 TSP 服务文件和 procd 自启动脚本写入设备，最后用 dnsmasq 把原 TSP 域名解析到棒子的热点 IP。车机连接这个热点后，应用商店请求才会进入本地 651 服务。管理后台使用 652 端口，可选启用。

1. 备份原固件并刷入兼容的 OpenWrt/ImmortalWrt。
2. 首次启动后设置 root 密码、热点和网络。
3. 安装 Python 及必要模块，把 `server.py`、`admin.py`、应用清单、APK 和证书写入 `/data` 与 `/certs`。
4. 安装并启用 `tsp-server`，需要后台时再启用 `tsp-admin`。
5. 在 dnsmasq 中添加 `pkica.mychery.com` 到棒子热点 IP 的映射，重启 dnsmasq。
6. 验证 651、可选的 652，以及车机实际解析结果。

## 四、刷机（参考 B 站教程）

> 刷机部分本文只给要点，详细步骤看视频跟做。

**参考视频**：《高通410刷openwrt，把随身WiFi棒子刷成软路由，nas服务器》
- UP主：向往未来s ｜ BV1Hh4y1u75F ｜ 2023-06-21
- 刷机包（百度网盘，见原视频简介）：`https://pan.baidu.com/s/1r1gbwcj8EBTuUeOeUAO9EQ?pwd=fky7` 提取码 `fky7`

**刷机要点**：

1. **先全量备份原厂固件** —— 尤其是 `modem` 分区（WCNSS 固件）。丢了会导致 4G 和 WiFi 全废
2. 进 9008（EDL）模式：多数 UFI 板短接 BOOT 点，UZ801 需短接特定测试点
3. 用刷机工具写入 ImmortalWrt 镜像
4. 首次开机后网线/USB 连棒子，浏览器进 LuCI 后台（**后台地址以实际为准**，常见默认 `192.168.1.1` 或 `192.168.4.1`，看刷机包说明），root 密码自设

---

## 五、部署流程（刷完机后）

```
① LuCI 里改 WiFi SSID（可选，改成 CheryApp）
② 装 python3（3.11.7，含全部标准库模块）
③ 建目录 /data /certs /app/web，拷代码 + APK 库 + 证书
④ 配 DNS 劫持（dnsmasq 一条 address= 规则）
⑤ 装 procd 开机自启（tsp-server，可选 tsp-admin）
⑥ 验证
```

### 步骤 1：改 SSID（可选）

LuCI → 网络 → 无线 → 编辑 → 常规设置 → ESSID 改成 `CheryApp` → 保存并应用。

命令行等价：

```bash
uci set wireless.default_radio0.ssid='CheryApp'
uci commit wireless
wifi reload
```

### 步骤 2：装 python3

> ⚠️ **最容易踩的坑**：设备出厂固件是 `SNAPSHOT r27121`，其 opkg 源
> `downloads.immortalwrt.org/snapshots/...` 的包目录**已被上游轮换清空**（全 404）。
> 必须把源切到**release 版**（23.05.7）才能装包。

```sh
# 1) 备份原源（可回滚）
cp /etc/opkg/distfeeds.conf /etc/opkg/distfeeds.conf.bak

# 2) 切到 23.05.7 release 源
cat > /etc/opkg/distfeeds.conf <<'EOF'
# 不要把本项目地址当作 opkg 软件源。core 源请按你的 OpenWrt 版本配置真实镜像
src/gz immortalwrt_base https://YOUR_RELEASE_MIRROR/base
src/gz immortalwrt_packages https://YOUR_RELEASE_MIRROR/packages
src/gz immortalwrt_luci https://YOUR_RELEASE_MIRROR/luci
EOF

# 3) 更新并安装
opkg update
opkg install python3          # 装元包，会自动带上所有标准库子包

# 4) 验证（关键模块缺一不可）
for m in ssl http.server urllib.request zipfile logging; do
  python3 -c "import $m" 2>/dev/null && echo "OK   $m" || echo "MISS $m"
done
# 期望 5 行全 OK
```

> `python3-light` 是精简版，**缺 ssl / http.server / urllib / zipfile / logging**，装它不够。
> 必须装 `python3` 元包（依赖列表含 python3-openssl/urllib/logging 等）。

> `immortalwrt_core` 那行（msm89xx 目标）即使 404 也没关系 —— 我们不需要内核模块，只要 base/packages/luci。

### 步骤 2.5：装 ffmpeg（652 上传自动出图标，强烈建议）

不装也能跑，但 652 后台上传 APK 后**不会生成图标**（只会静默失败，`icon:false`）。

```sh
opkg install ffmpeg
# 约 6.8MB（ffmpeg 97KB + libffmpeg-full 6.36MB + lame-lib + libopus）
# 4G 网络下约 10 分钟，请耐心等待
```

验证：

```sh
ffmpeg -version | head -1
# 期望：ffmpeg version 5.1.3 ...

# 实测单张图标：144×144 → 130×130 约 0.1 秒（4 核 A53）
```

> ⚠️ **如果反复失败**（日志里 `wget returned 4`），说明 4G 下载 6MB 的 `libffmpeg-full`
> 撑不住。**改用「手工解包安装」**，见 `410-排错.md` → **一之三：手工安装大软件包**。
>
> 实测：本机下载 ipk → scp 到棒子 → 解包 → 拷文件，全程 1 分钟搞定，且
> **`opkg install /path/to.ipk` 是没用的**（它仍会去源站下载）。

> **必须装完整 `opkg install ffmpeg`**，只装 `libffmpeg-full` 没有命令行工具。
> ⚠️ 装之前确认 `/` 分区至少剩 100MB（`df -h /`）。

### 步骤 3：建目录 + 拷数据

`server.py` 内部路径写死为 `/data/` 和 `/certs/`（为 Docker 设计），所以直接在设备根下建同名目录即可，**无需改代码**。

```sh
# 在棒子上执行
mkdir -p /data/apps /data/icons /data/icons_130 /data/logs /certs /app/web
```

然后把本包 `payload/` 的内容传上去（在持有本包的机器上执行）。

> ⚠️ **先把自己棒子的热点 IP 记下来**，本文后续所有命令都用变量 `$IP` 指代它。
> 在棒子上执行：
>
> ```sh
> ip -4 addr show | grep -E 'br-lan|wlan' -A2 | grep inet
> # 本机实测是 YOUR_LAN_IP；标准 OpenWrt 常见 192.168.1.1。
> # 下面所有命令里的 YOUR_LAN_IP 都换成你查到的这个 IP。
> ```

```sh
IP=YOUR_LAN_IP               # ← 改成你自己的热点 IP
BR=root@$IP

# 小文件
scp payload/chery/server.py payload/chery/apps_out.json  $BR:/data/
scp payload/chery/certs/server.crt payload/chery/certs/server.key  $BR:/certs/
scp -r payload/chery/icons payload/chery/icons_130  $BR:/data/
scp payload/chery/admin.py  $BR:/data/            # 可选（652后台）
scp payload/chery/web/index.html  $BR:/app/web/   # 可选（652后台页面）

# APK 库（约 743MB，慢；也可用管道或 U 盘）
scp -r payload/chery/apps  $BR:/data/
```

> **大文件提速**：若从另一台内网机器拷，可用管道免落盘
> `ssh NAS "tar cf - apps" | ssh root@$IP "cd /data && tar xf -"`

### 步骤 4：配 DNS 劫持

> ⚠️ **这里必须用你自己棒子的 IP**（步骤 3 开头查到的那个）。
> 本文示例写 `YOUR_LAN_IP`，你若不是这个网段，**照抄会指向一个不存在的地址，车机商店必然打不开**。

两种写法，**二选一即可**（本机实测两种都写了，冗余但不冲突）：

**方式 A（推荐，LuCI/uci 持久化）**：

```sh
ip=YOUR_LAN_IP               # ← 改成你自己的热点 IP
uci add_list dhcp.@dnsmasq[0].address="/pkica.mychery.com/$ip"
uci commit dhcp
/etc/init.d/dnsmasq restart
```

**方式 B（/etc/hosts）**：

```sh
ip=YOUR_LAN_IP               # ← 改成你自己的热点 IP
echo "$ip  pkica.mychery.com" >> /etc/hosts
```

> **不确定 IP 时**，在棒子上跑一句直接配好，不用手填：
> ```sh
> ip=$(ip -4 addr show br-lan 2>/dev/null | grep -oP '(?<=inet\s)\d+(\.\d+){3}' | head -1)
> [ -z "$ip" ] && ip=$(ip -4 addr show wlan0 | grep -oP '(?<=inet\s)\d+(\.\d+){3}' | head -1)
> echo "用 IP: $ip"
> uci add_list dhcp.@dnsmasq[0].address="/pkica.mychery.com/$ip"
> uci commit dhcp && /etc/init.d/dnsmasq restart
> ```

> 设备默认已开 `dns_redirect='1'`（强制客户端 DNS 指向本机），所以车机
> **不用改任何设置**，DHCP 拿到网关后 DNS 自然走棒子。

### 步骤 5：装开机自启（procd）

```sh
# tsp-server (651)
cp payload/init.d/tsp-server /etc/init.d/tsp-server
chmod +x /etc/init.d/tsp-server
/etc/init.d/tsp-server enable
/etc/init.d/tsp-server start

# tsp-admin (652, 可选)
cp payload/init.d/tsp-admin /etc/init.d/tsp-admin
chmod +x /etc/init.d/tsp-admin
/etc/init.d/tsp-admin enable
/etc/init.d/tsp-admin start
```

### 步骤 6：验证

```sh
# ① 两个端口在听
netstat -ltn | grep -E '651|652'
# 期望：0.0.0.0:651 和 0.0.0.0:652 都是 LISTEN

# ② 进程
ps w | grep 'python3 /data'

# ③ 自启已挂（rc.d 里有 S97/S98 软链）
ls /etc/rc.d/ | grep tsp
# 期望：S97tsp-server  S98tsp-admin  K10tsp-server  K10tsp-admin

# ④ DNS 劫持（用你自己的 IP）
nslookup pkica.mychery.com <你的热点IP>
# 期望：返回 <你的热点IP>（不是公网地址）

# ⑤ 模拟车机拉列表（在棒子上自己测）
curl -k -X POST https://YOUR_HOST:651/cheryHU/hu/command \
  -H 'Content-Type: application/json' \
  -d '{"serviceType":"015","version":"0100","businessId":"100","globalId":"test"}'
# 期望：JSON 含 resultCode:"0200" 和 softwareList 数组

# ⑥ ★关键★ 列表里的下载地址是域名
curl -k -s -X POST https://YOUR_HOST:651/cheryHU/hu/command \
  -H 'Content-Type: application/json' -d '{"serviceType":"015"}' \
  | grep -o 'https://[^"]*apk' | head -2
# 期望：https://pkica.mychery.com:651/apps/xxx.apk
# 用域名而非 IP —— 车机解析域名时又被 dnsmasq 指回棒子，形成闭环。
# 410 部署包的 apps_out.json 已预置为 pkica.mychery.com，无需再改。
# 本仓库的示例 apps_out.json 用 YOUR_HOST 占位符，部署前按需替换。

# ⑦ 试下载一个 APK
curl -k -r 0-200 https://YOUR_HOST:651/apps/example.apk -o /dev/null -w '%{http_code}\n'
# 期望：206

# ⑧ 652 后台（可选）
curl -s http://YOUR_HOST:652/ | head -c 200
```

全部通过后，**车机连上棒子热点 `CheryApp` → 打开车机自带应用商店 → 应能看到应用列表并下载**。

---

## 五之一、652 后台上传 APK（重要）

### 5.1 流式上传：本包已修复 OOM 崩溃

**旧版实现有致命缺陷**：

```python
body = self.rfile.read(cl)          # 整个 APK 读进内存
parts = body.split(b"--" + boundary) # 再复制一份
```

410 只有 **392MB 内存**（可用约 210MB）。传一个 100MB 的 APK，峰值内存 250MB+，
**会被内核 OOM 直接杀掉**，procd 约 6 秒后自动拉起：

```
Out of memory: Killed process 8704 (python3)
total-vm:312944kB, anon-rss:251924kB
```

**本包改为两遍扫描流式上传**：

```
第 1 遍：socket → /data/apps/_upload.raw   （内存恒定 64KB）
第 2 遍：扫 raw 文件切段，文件段直接复制    （内存恒定 64KB）
```

实测：**162MB APK 上传成功，进程不重启，内存波动 < 2MB**。
代价是多一次磁盘读写（162MB 约 +16 秒）。

> ⚠️ **临时文件必须在 `/data`，不能放 `/tmp`**。
> OpenWrt 的 `/tmp` 是 **tmpfs（内存盘）**，往那里写等于换个方式吃内存。

### 5.2 追加模式：不重排、不覆盖

后台上传默认使用追加模式（前端自动带 `append=1`）：

| 行为 | 说明 |
|---|---|
| 新包 | 追加到列表末尾，`softwareId = max(id) + 1` |
| **已有 id 保持不动** | 不像旧版那样把所有 id 重排成 1..N |
| 同包名 | **拒绝**，返回 `包名已存在 (id=N 名称)`，不覆盖文件 |
| 名称兜底 | 解析不出应用名时用**完整包名**（如 `com.miauto.app`） |

> 注意：拖拽排序、手动删除仍会把 id 重排成 1..N（这是主动排序的合理行为）。

### 5.3 资源名混淆的 APK 仍取不到图标

`extract_icon_from_apk` 按**文件名**匹配（`ic_launcher` / `app_icon` / manifest 里的 icon 名）。
有些 APK（如 MiAuto）资源名被混淆成 `res/-B.png`，zip 里根本没有 `mipmap/ic_launcher`，
**装了 ffmpeg 也取不到**。解决见 `410-排错.md` §七。

---

## 五之二、关于 652 后台「部署」功能（重要）

652 后台点「部署」时，后端 `/api/deploy` 生成下载地址用的是当前生效的 `PUBLIC_HOST` / `PUBLIC_PORT`：

```python
PUBLIC_HOST = os.getenv("PUBLIC_HOST", "YOUR_HOST")
PUBLIC_PORT = int(os.getenv("TSP_PORT", "651"))
```

生效优先级：

1. `/data/settings.json` 中保存的值 —— 在 652 页面「公网地址 / 端口」点保存会写入该文件（`/api/config` 会落盘）
2. 环境变量 `PUBLIC_HOST` / `TSP_PORT`
3. 都没有时用默认值 `YOUR_HOST` / `651`

> ⚠️ 410 棒子上没有 Docker 环境变量，所以**首次用「部署」前**，先在 652 页面把「公网地址」填成
> `pkica.mychery.com` 并点保存（写入 `/data/settings.json`），或启动 `admin.py` 时带
> `PUBLIC_HOST=pkica.mychery.com`。否则下载地址会是 `https://YOUR_HOST:651/...`，车机装不上。

`PUBLIC_HOST` 应该是**域名** `pkica.mychery.com`（不是 IP）：后台每次「部署」都会**重写**
`/data/apps_out.json`，若它是 IP，就会把正确的域名 URL 覆盖回 IP，车机下次下载就跑到那个 IP 去了。

**所以：用 652 后台改完应用列表、点了「部署」之后，务必按步骤 6 的 ⑥ 复核一遍**
`apps_out.json` 里的 URL 仍是 `pkica.mychery.com:651`。

> ⚠️ 652 后台的「车机预览」从 `https://tsp-server:651/...`（Docker 里的服务名）请求 651。
> 410 棒子上没有这个主机名，预览会失败。需要的话把 `admin.py` 里的 `TSP_INTERNAL_URL`
> 改成 `https://127.0.0.1:651/cheryHU/hu/command`。

---

## 六、文件清单

```
410棒子-部署包/
├── README.md                    ← 本文件
├── payload/
│   ├── chery/                   ★ 拷到棒子 /data 和 /certs
│   │   ├── server.py            ← TSP 服务（651），纯标准库
│   │   ├── admin.py             ← 管理后台（652）：流式上传 + 追加模式 + 图标提取
│   │   ├── apps_out.json        ← 应用列表（URL 已指向 pkica.mychery.com:651）
│   │   ├── apps/                ← APK 库（15 个文件，约 743MB）
│   │   ├── icons/  icons_130/   ← 图标（各 15 个）
│   │   ├── certs/               ← 自签 TLS 证书
│   │   └── web/index.html       ← 652 后台页面
│   └── init.d/                  ★ procd 开机自启脚本
│       ├── tsp-server           ← 651 服务
│       └── tsp-admin            ← 652 后台
└── 410-排错.md
```

---

## 七、已知问题与本机实测状态

| 项 | 状态 |
|---|---|
| 固件 | ImmortalWrt SNAPSHOT r27121-ab66d7ebcc / 内核 6.1.38 |
| Python | 3.11.7（opkg 从 23.05.7 release 源装） |
| **ffmpeg** | ✅ 5.1.3，占 6.8MB（652 上传自动生成 130 图标，单张 ~0.1s） |
| 651 / 652 | ✅ 均正常，procd 自启已挂 |
| APK 库 | 15 个文件，约 743MB（已精简；含 MiAuto、高德双全） |
| 磁盘 | 用约 **35%**，剩约 2.1GB |
| 内存 | 总 392MB，可用约 **210MB**（两服务常驻约 55MB） |
| SSL 证书 | CN=`pkica.mychery.com`，车机 TrustAll 不校验，自签可用 |
| **大 APK 上传** | ✅ 已改流式，162MB 实测通过（旧版会 OOM 被杀） |
| **上传追加** | ✅ 不重排 id、同包名拒绝（`append=1`） |
| 资源混淆 APK | ⚠️ 图标仍可能取不到（按文件名匹配的固有限制），手工补 |

详见 `410-排错.md`。

---

## 十、新机部署实录（2026-10-19，UFI103S）

> 从刷完 OpenWrt 到车机能用，完整走一遍。**按顺序照做，可避开下面全部坑。**

### 10.1 本次遇到的坑（按出现顺序）

| # | 现象 | 原因 | 解决 |
|---|---|---|---|
| 1 | `opkg update` 全 404 | 出厂源是 SNAPSHOT，包目录已被上游清空 | 切 23.05.7 release 源（见步骤 2） |
| 2 | `targets/msm89xx/msm8916` 仍 404 | release 里没有这个 target 目录 | **直接删掉 core 那一行**，只留 base/packages/luci |
| 3 | 设备上不了外网 | 4G 模块 `state: disabled` | `mmcli -m 0 -e` 启用；再 `/etc/init.d/network restart` 拿 IP |
| 4 | `python3` 装完缺模块 | 元包安装被网络中断，依赖没装全 | 手动补：`opkg install python3-openssl python3-urllib python3-logging` |
| 5 | 启动报 `LookupError: unknown encoding: idna` | `socket.getfqdn()` 需要 idna 编码 | `opkg install python3-codecs python3-idna` |
| 6 | 拷 585MB 包到 `/tmp` 爆盘 | **`/tmp` 是 tmpfs（191MB 内存盘）** | 一律放 `/data`（eMMC 2.8GB） |

> **坑 6 最致命**：`/tmp` 写满会导致 `cat: write error: No space left on device`，
> 且会挤占内存。任何大文件（APK 库、tar 包）都必须放 `/data`。

### 10.2 最短路径（复制粘贴版）

```sh
# 0) 确认能上外网（插 SIM 卡后）
mmcli -m 0 -e
sleep 10
/etc/init.d/network restart
sleep 8
ip -4 addr show wwan0 | grep inet   # 有 100.x.x.x 就对了
ping -c1 YOUR_PUBLIC_IP

# 1) 换源（注意：不要 core 那行，会 404）
cat > /etc/opkg/distfeeds.conf <<'EOF'
src/gz immortalwrt_base https://YOUR_RELEASE_MIRROR/base
src/gz immortalwrt_packages https://YOUR_RELEASE_MIRROR/packages
src/gz immortalwrt_luci https://YOUR_RELEASE_MIRROR/luci
EOF
opkg update

# 2) 装 python3 + 必需模块（一次装全，避免漏依赖）
opkg install python3 python3-openssl python3-urllib python3-logging \
             python3-email python3-cgi python3-uuid python3-codecs python3-idna

# 3) 验证模块（必须全 OK）
for m in ssl http.server urllib.request zipfile logging struct base64 re threading json; do
  python3 -c "import $m" 2>/dev/null && echo "OK   $m" || echo "MISS $m"
done

# 4) 装 ffmpeg（可选，但强烈建议；652 上传自动出图标）
opkg install ffmpeg

# 5) 建目录（注意 /data 不是 /tmp！）
mkdir -p /data/apps /data/icons /data/icons_130 /data/logs /certs /app/web

# 6) 传数据（在持有 payload 的机器上）
IP=<棒子热点IP>
scp payload/chery/server.py payload/chery/admin.py payload/chery/apps_out.json  root@$IP:/data/
scp payload/chery/certs/server.crt payload/chery/certs/server.key              root@$IP:/certs/
scp -r payload/chery/apps payload/chery/icons payload/chery/icons_130          root@$IP:/data/
scp payload/chery/web/index.html                                               root@$IP:/app/web/
scp payload/init.d/tsp-server payload/init.d/tsp-admin                         root@$IP:/etc/init.d/
ssh root@$IP 'chmod +x /etc/init.d/tsp-*'

# ⚠️ 大包传输：如果 scp -r 太慢，用管道（注意目标落在 /data）
# ssh NAS "tar cf - -C payload chery" | ssh root@$IP "cd /data && tar xf -"

# 7) DNS 劫持
uci add_list dhcp.@dnsmasq[0].address="/pkica.mychery.com/$IP"
uci commit dhcp
/etc/init.d/dnsmasq restart

# 8) 自启
/etc/init.d/tsp-server enable && /etc/init.d/tsp-server start
/etc/init.d/tsp-admin  enable && /etc/init.d/tsp-admin  start

# 9) 验证
netstat -ltn | grep -E '651|652'
nslookup pkica.mychery.com $IP     # 应返回 $IP
curl -k -s -X POST https://YOUR_HOST:651 \
  -H 'Content-Type: application/json' -d '{"serviceType":"015"}' | head -c 200
```

### 10.3 UFI103S 实测数据

| 项 | 值 |
|---|---|
| 固件 | ImmortalWrt SNAPSHOT r27121-ab66d7ebcc / 内核 6.1.38 |
| 架构 | `aarch64_generic`（但 opkg 用 `aarch64_cortex-a53` 源可用） |
| 4G | 中国电信 CHN-CT，信号 73%，IP `YOUR_PUBLIC_IP/30` |
| 热点 | `AppChery` / `12345678`（出厂默认，未改） |
| 磁盘 | 1.1G / 3.3G（33%），剩 2.2G |
| 内存 | 总 392MB，可用约 208MB |
| 应用数 | 14 个（2026-10-19 实装当天快照；10-20 增补后当前为 15 个），651 图标 Base64 全部非空 |

### 10.4 4G 相关备忘

```sh
mmcli -L                    # 列出 modem
mmcli -m 0                  # 看状态（state / signal / operator / packet service）
mmcli -m 0 -e               # 启用（插拔 SIM 后必须重新执行）
mmcli -m 0 --set-power-state-on

# 状态正常的样子：
#   state: registered
#   packet service state: attached
#   operator name: CHN-CT
# 但 wwan0 没 IP → /etc/init.d/network restart
```

> **插拔 SIM 卡后** modem 会回到 `disabled`，必须重新 `mmcli -m 0 -e` + `network restart`。

### 10.5 误删恢复

如果不小心删了 `/data/apps` 等目录，**payload tar 是完整快照**，重新解包即可：

```sh
cd /data && tar xf payload.tar
cp -r chery/apps/.       /data/apps/
cp -r chery/icons/.      /data/icons/
cp -r chery/icons_130/.  /data/icons_130/
rm -rf payload.tar chery     # ← 只删这两个，别碰 /data/apps
```


## 重要限制

本部署包只提供 TSP 服务和管理后台，不是 OpenWrt 的 opkg 软件源。`distfeeds.conf` 中的地址必须替换为你选择的、真实可用的 OpenWrt 软件源。车机应用条目还应使用简短名称，并确保 `packageName` 与 APK 内部包名一致。
