# Chery TSP 应用商店自建服务

这是一个面向学习和个人设备测试的 Docker 示例，用于为兼容奇瑞「体验专区」TSP 协议的车机提供自定义应用列表和 APK 下载服务。

> 仅在你拥有设备控制权、应用分发权和网络管理权的环境中使用。请遵守车辆厂商协议、当地法律和软件许可证。不要分发未经授权的 APK，也不要干扰他人的车辆或网络。

## 先选择部署模式

本仓库包含两种互相独立的部署方式，请不要混用文件和命令。

### 模式 A：NAS 或服务器 + Docker

![部署完成后的车机应用商店](docs/images/chery-appstore-result.jpg)


适合已有 NAS、云服务器或 Linux 主机的场景。使用根目录的 `docker-compose.yml`，TSP 服务监听 `651`，管理后台默认监听 `652`。网络侧需要把车机使用的 TSP 主机名解析到这台服务器。

### 模式 B：高通 410 随身 WiFi 棒子 + OpenWrt

![410 随身 WiFi 棒子](docs/images/410-stick.png)


适合希望棒子同时承担热点、DNS 解析和应用服务器的场景。先刷 OpenWrt/ImmortalWrt，再把服务文件和 `examples/` 中的 procd 脚本写入棒子，最后通过 dnsmasq 把 TSP 主机名解析到棒子热点 IP。完整步骤见 [`410-README.md`](410-README.md)。这个模式不使用 Docker。

## 项目组成

- `server.py` 提供 HTTPS TSP 接口和 APK/图标下载
- `admin.py` 提供管理页面
- `web/index.html` 管理后台页面（页脚的 `/static/pet/*` 宠物挂件图片未随仓库提供，缺失不影响使用）
- `docker-compose.yml` 启动服务
- `apps_out.json` 应用列表示例
- Bark 推送是可选功能。默认关闭，设置 `BARK_URL` 后才会发送连接和安装通知
- `410-README.md` 410 棒子部署包的整理版
- `410-排错.md` 410 棒子排错手册（配套 410 部署）
- `apps/` 放置你有权分发的 APK，默认被 Git 忽略
- `certs/` 放置运行时证书和私钥，默认被 Git 忽略

## 部署

```bash
cp .env.example .env
mkdir -p certs apps icons logs
openssl req -x509 -nodes -days 3650 -newkey rsa:2048 \
  -keyout certs/server.key -out certs/server.crt \
  -subj "/CN=YOUR_HOST"
```

将授权分发的 APK 放入 `apps/`，图标放入 `icons/`，然后根据文件名修改 `apps_out.json`，把下载地址中的 `YOUR_HOST` 替换为车机实际能访问的主机名或地址。`.env` 里的 `PUBLIC_HOST` 也设成同一个主机名（652 后台生成下载地址时用它）。DNS/hosts 仍然要把 `pkica.mychery.com` 指向同一台服务器。

```bash
docker compose up -d --build
docker compose logs -f tsp-server
```

管理页面默认在 `http://YOUR_HOST:652/`，TSP 服务使用 HTTPS 的 `651` 端口。

## 网络说明

车机原应用默认访问的 TSP 主机名是 `pkica.mychery.com`。改 hosts 或 DNS 时，应把 **`pkica.mychery.com` 解析到你自己的服务器地址**，而不是把车机请求改成另一个域名。你的服务器地址可以是局域网 IP、VPN 地址或公网地址。车机需要能够访问该地址的 `651` 端口。请只在你管理的网络中配置 DNS 或 hosts。公网部署时建议使用受控 VPN 或反向代理，并限制来源地址。不要把管理端口暴露到公网。

## 可选的 Bark 通知

服务端支持通过 Bark 推送车机连接和安装状态。默认不发送任何通知。需要时在 `.env` 中设置你自己的 `BARK_URL`，不要把它提交到仓库。

## 更新应用列表

```bash
docker compose restart tsp-server
```

修改 `server.py` 或 `Dockerfile` 后执行 `docker compose up -d --build`。

## 常见故障与验证

- 列表一直显示加载中时，检查响应是否包含正确的 `Content-Length`，并确认 `serviceType=015` 返回 `resultCode=0200` 和 `data.softwareList`。
- 点击安装后闪退或回到桌面时，先确认 `packageName` 与 APK 内部包名一致，`fileName` 与 `apps/` 中的实际文件名一致。
- 应用名称不要过长。部分车机版本在名称过长时可能出现体验专区闪退，建议使用简短名称。
- 修改 Python 代码或 Dockerfile 后使用 `docker compose up -d --build`。只修改 JSON 时可使用 `docker compose restart tsp-server`。
- 验证下载时要请求实际 APK，例如 `curl -k -I https://YOUR_HOST:651/apps/example.apk`。根路径不是 APK 文件。

## 隐私与发布清单

仓库不应包含真实 IP、域名、Tailscale 地址、VIN、globalId、账号、密码、证书私钥、日志、APK 或厂商内部接口凭据。提交前运行：

```bash
git grep -nE '192\.168\.|10\.|172\.(1[6-9]|2[0-9]|3[01])\.|tailscale|password|secret|BEGIN .* PRIVATE KEY|\.apk' || true
```

## 后续客户端

当前示例重点是服务端和车机协议验证。欢迎社区在遵守协议和软件许可证的前提下，开发 Windows、macOS、Android 等平台的管理工具、应用列表编辑器和客户端，并通过 Pull Request 贡献。
