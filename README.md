# EC20 电话短信网关面板

[![CI](https://github.com/huangxiaotian0319/ec20-panel/actions/workflows/ci.yml/badge.svg)](https://github.com/huangxiaotian0319/ec20-panel/actions/workflows/ci.yml)

把一块 Quectel EC20 4G 模组和一张 SIM 卡变成家里的“固定电话 + 短信收发器”：
OpenWrt / iStoreOS 路由器上跑 Asterisk，局域网（或 IPv6 远程）的 SIP 软电话用这张卡接打电话，
网页面板收发短信、看通话记录、管模组。

> **English summary.** A self-hosted phone and SMS gateway for an OpenWrt router with a Quectel EC20
> LTE modem: Asterisk + chan_quectel in Docker, SIP extensions that call through the SIM (VoLTE), and a
> web panel (Vue 3) for SMS conversations, call log, blacklist, cellular details, signal history,
> eSIM profiles (experimental), a host watchdog and safe update scripts. The UI and the documentation
> are in Chinese. The web UI is licensed for noncommercial use only (see [许可](#许可)).

**目录**：[功能](#功能) · [组成](#组成) · [需要什么](#需要什么) · [部署](#部署) · [配置项](#配置项) ·
[更新与回滚](#更新与回滚) · [安全](#安全) · [排错](#排错) · [已知限制](#已知限制) · [开发](#开发) · [许可](#许可)

![仪表盘](docs/images/dashboard-light-desktop.png)

| 通话记录与黑名单 | 蜂窝网络详情与信号历史 |
|---|---|
| ![通话记录](docs/images/calls-light-desktop.png) | ![蜂窝网络](docs/images/cellular-light-desktop.png) |
| 短信会话与验证码复制 | eSIM 管理（实验功能） |
| ![短信](docs/images/sms-code-light-desktop.png) | ![eSIM](docs/images/esim-light-desktop.png) |

截图里的号码和短信都是开发模拟数据。更多截图见 `docs/images/`。

## 功能

**电话**
- SIP 分机（PJSIP）经 EC20 的 VoLTE 接打电话；来电同时呼叫全部分机；回声测试分机 600。
- 面板里增删改分机、查看注册状态和当前通话。
- 通话记录：呼入 / 呼出 / 未接 / 被拦截，响铃和通话时长、接听分机，可删除。
- 未接来电推送（默认开）、来电振铃推送（默认关），走 Bark。
- 来电黑名单：名单里的号码直接挂断，分机不响铃；大陆手机号带不带 +86 算同一个。

**短信**
- 按联系人聚合的会话视图，收发、删除单条或整个会话、导出 CSV。
- 长短信完整接收（实测到 1000 字）；发送有幂等保护，不会因为重试重复发出。
- 新短信推送到最多 10 个 Bark 地址，逐地址重试；识别到验证码时，通知里的“复制”就是验证码，
  面板里也有一键复制。

**模组**
- 状态、信号、驻网、IMEI/IMSI（默认打码）。
- 蜂窝详情：制式、频段、基站/扇区、RSRP/RSRQ/SINR、VoLTE 是否就绪、数据连接是否激活、
  ICCID、模组温度。通过模组的**第二个 AT 口**只读查询，不经过电话通道。
- 信号历史：每分钟采样，保留 30 天，掉网时段标红。
- 一键“检查并修复”和“重启模组”，通话中拒绝执行。
- eSIM（实验功能）：插的是 eUICC 卡时，可查看、切换、下载、删除配置，处理通知。基于 lpac。

**运维**
- 宿主机巡检（cron 每分钟）：连续三次异常才处理，按“通道重连 → 模组重启 → 容器重启”逐级恢复，
  有通话时不动；异常和恢复都推送 Bark。面板里有事件日志和 14 天可用率。
- 蜂窝上网默认关闭并用防火墙阻断：这张卡只用来打电话发短信，不跑流量。
- 登录页 + 会话 Cookie + CSRF + 登录限速；面板只经 nginx 的 HTTPS 提供，后端只听 127.0.0.1。

## 组成

```
手机/电脑上的 SIP 软电话 ──UDP 5060──▶ Asterisk (PJSIP) ──chan_quectel──▶ EC20 ──▶ 运营商
浏览器 ──HTTPS 18080──▶ nginx ──▶ 面板后端 127.0.0.1:18081 ──▶ Asterisk CLI / AMI
                                              └─ 备用 AT 口 ttyUSB3（只读查询、lpac）
宿主机 cron ──每分钟──▶ watchdog.sh（巡检、自动恢复、Bark 告警）
```

| 目录 | 内容 |
|---|---|
| `backend/` | 面板后端，Python 3 标准库：`server.py` 启动与配置生成，`panelapi.py` HTTP 接口，`sms.py` 短信，`calls.py` 通话记录/黑名单，`modem.py` 备用 AT 口，`metrics.py` 信号历史，`esim.py` eSIM，`diagnostics.py` / `eventlog.py` 修复与事件日志，`dev_server.py` 本地模拟器 |
| `web/` | 前端，Vue 3 + Vite + TypeScript + Tailwind + Element Plus |
| `config/` | Asterisk 配置模板 |
| `watchdog/` | 宿主机巡检脚本，见 `watchdog/README.md` |
| `deploy/` | 安装、更新、验证、自检脚本，nginx 配置 |
| `docs/API.md` | 接口文档 |

## 需要什么

- x86_64 的 OpenWrt / iStoreOS 路由器（开发和实测环境：iStoreOS 25.12，x86/64），装有 Docker 和
  compose 插件，系统盘剩余 1 GB 以上。其他架构没有试过。
- Quectel EC20（或同系列 EC25 等 USB ID `2c7c:0125` 的模组），插着能打电话的 SIM 卡。
  路由器上应出现 `/dev/ttyUSB0`–`ttyUSB3`：`ttyUSB1` 音频、`ttyUSB2` AT、`ttyUSB3` 备用 AT。
- 运营商和卡支持 VoLTE（实测：中国移动）。
- 一个指向路由器的域名（内网 DNS 记录或 hosts 条目即可），面板按这个名字访问。
- 自己电脑上有 Node.js 20+（构建前端）和 ssh。

## 部署

> 全新安装脚本只做过两种验证：在路由器上只写文件不启动（`--prepare-only`），以及把生成的配置放进
> 隔离容器里启动并登录。**没有在一台空白路由器上完整装过一遍**（开发用的那台是从旧版本升级上来的）。
> 第一次用请留意每一步的输出。

```sh
git clone <本仓库> && cd <目录>
cp .env.example .env        # 按注释改：面板域名、路由器 LAN 地址和网段、串口
sh deploy/push.sh root@192.168.1.1 install
```

`push.sh` 在本机构建前端，把仓库打包传到路由器，再运行 `deploy/install.sh`。安装脚本会：

1. 把配置、后端、前端写到 `/opt/asterisk-ec20-lan`，生成 AMI 密钥和面板密码（只存在路由器上）。
2. 生成一张自签名证书（10 年）。换成正式证书：替换 `panel-public/tls/` 下的 `fullchain.pem` 和
   `privkey.pem`，把 `.env` 里的 `EC20_TLS_SELF_SIGNED` 清空，再 `docker exec ec20-panel-https nginx -s reload`。
3. 构建两个镜像：Asterisk + chan_quectel（从源码编译，首次几分钟），以及面板镜像。
4. 关闭并阻断模组的蜂窝上网（防火墙区域 `ec20_block`、热插拔脚本）。不想要这一步：
   `EC20_KEEP_CELLULAR_DATA=1`。
5. 启动容器，加入每分钟一次的巡检 cron，运行只读验证。

装完后：

- 面板：`https://<EC20_PUBLIC_HOST>:18080`。用户名和生成的密码在路由器的
  `/opt/asterisk-ec20-lan/data/panel-auth.json`，登录后请在“设置”里改掉。
- 软电话（Linphone、Zoiper 等）：服务器填路由器 LAN 地址，端口 5060，传输 UDP，
  账号是分机号，密码在面板“分机 → 连接参数”里。拨 600 做回声测试。
- “设置”里填 Bark 地址后，短信、未接来电和巡检告警才会推送到手机。

要从公网（IPv6）访问面板或注册软电话，需要自己在防火墙放行 TCP 18080、UDP 5060 和 UDP 10000–10019。
SIP 端口暴露在公网会被扫描，分机密码请保持足够长。

## 配置项

路由器上的 `/opt/asterisk-ec20-lan/.env`（模板见 `.env.example`），改完后重新创建容器生效：
`docker compose -f /opt/asterisk-ec20-lan/compose.yaml up -d`（会重启电话服务几秒）。

| 变量 | 含义 | 例子 |
|---|---|---|
| `EC20_PUBLIC_HOST` | 面板的域名，也是证书上的名字；浏览器必须用这个名字访问 | `panel.example.com` |
| `EC20_LAN_HOST` | 路由器的 LAN 地址，nginx 和 SIP 监听在这里 | `192.168.1.1` |
| `EC20_LAN_CIDR` | 允许注册 SIP 分机的内网网段 | `192.168.1.0/24` |
| `EC20_WAN_IFACE` | 取公网 IPv6 地址的 WAN 接口（远程软电话用），不用可保持默认 | `pppoe-wan` |
| `EC20_DNS` | 容器使用的 DNS，一般填路由器自己 | `192.168.1.1` |
| `EC20_TLS_SELF_SIGNED` | 使用安装脚本生成的自签名证书时为 `1`，换正式证书后清空 | `1` |
| `EC20_AUDIO_TTY` / `EC20_DATA_TTY` / `EC20_SIDE_TTY` | 模组的音频口、AT 口、备用 AT 口 | `/dev/ttyUSB1` `/dev/ttyUSB2` `/dev/ttyUSB3` |

分机、Bark 地址、黑名单、来电通知开关都在面板里设置，保存在 `data/` 下。

## 更新与回滚

```sh
git pull
sh deploy/push.sh root@192.168.1.1 update
```

更新脚本（路由器上的 `update.sh`）在切换前会：在生产镜像里跑全部后端测试；构建候选镜像；在一次性容器里
用真实的 Asterisk 自检（短信交接、CDR、黑名单拨号方案，见 `deploy/selftest.sh`）；确认没有通话和
模组任务。切换会重启电话容器几秒钟。新后端起不来会自动换回旧的。

- 回到上一版后端：`/opt/asterisk-ec20-lan/update.sh --rollback`
- 只换界面（不重启任何东西）：`/opt/asterisk-ec20-lan/update-ui.sh <含 www/ 的目录>`
- 只读验证：`docker exec asterisk-ec20-lan python3 /var/lib/asterisk/db/verify-panel.py`

数据都在 `/opt/asterisk-ec20-lan/data`（短信、分机、设置、事件日志）和 `log/master.db`（通话记录），
更新和回滚都不动它们。备份这两个目录即可。

## 安全

- 面板只通过 nginx 的 HTTPS（18080 端口）提供；后端只监听 `127.0.0.1:18081`。nginx 只接受配置的域名，
  带 CSP 等安全响应头，并对登录和接口限速。
- 登录用会话 Cookie（`HttpOnly`、`Secure`、`SameSite=Strict`），所有修改类请求要求 CSRF 令牌并校验来源；
  同一 IP 10 分钟内输错 5 次密码会被锁定 10 分钟。
- IMEI、IMSI、ICCID、EID 默认打码；分机密码只在打开“连接参数”时读取；原始 Asterisk 输出按需查看。
- 电话容器去掉了全部 Linux capabilities，只映射模组的三个串口。
- 密钥（面板密码、AMI 密钥、Bark 地址）只保存在路由器的 `data/` 和 `config/` 里，权限仅 root 可读，
  不在仓库中。
- 模组的蜂窝上网默认关闭并阻断，避免这张卡被当成上网出口产生流量费。

## 排错

| 现象 | 先看什么 |
|---|---|
| 浏览器打不开面板 | 是否用 `EC20_PUBLIC_HOST` 的名字访问（用 IP 会被拒绝）；`docker ps` 里 `ec20-panel-https` 是否在运行；自签名证书需要在浏览器里点一次“继续访问” |
| 面板显示“未连接”或接口报错 | `docker logs --tail 50 asterisk-ec20-lan`；`curl http://127.0.0.1:18081/api/session` 应返回 JSON |
| 容器启动失败，提示找不到 `/dev/ttyUSBx` | 模组没插好或串口号变了：`ls /dev/ttyUSB*`，必要时改 `.env` 里的 `EC20_*_TTY` |
| 模组状态一直不是“空闲就绪” | 面板“设备 → 原始输出”；SIM 是否插好、是否欠费；`logread -e ec20-watchdog` 看巡检做了什么 |
| 能注册分机但打不出电话 | SIM 是否开通 VoLTE（“设备 → 蜂窝网络”里看 VoLTE 是否就绪）；拨 600 回声测试确认软电话音频正常 |
| 通话没有声音 | 软电话和路由器之间 UDP 10000–10019 是否放行；远程使用需要 IPv6 且防火墙放行 |
| 收不到短信推送 | “设置”里 Bark 地址是否启用，点“测试”；短信本身是否已出现在面板里 |
| 蜂窝详情、eSIM 显示不可用 | 备用 AT 口（`EC20_SIDE_TTY`）是否存在并映射进了容器 |
| 更新脚本中止 | 它在切换前中止不会影响线上；按输出提示处理。通话中会拒绝执行，稍后重试 |

巡检的状态和日志见 `watchdog/README.md`。

## 已知限制

- 只管理一个模组（`quectel0`）。多模组需要改动后端、巡检和拨号方案，目前没有做。
- 一张卡同一时间只能有一路通话。
- eSIM 页面没有在真实 eUICC 上验证过；普通 SIM 卡下只会显示“没有检测到 eSIM 卡”。
- 送达报告取决于运营商：模组确认发出后，如果 24 小时内没有送达报告，状态保持“已发出”并注明。
- 蜂窝详情目前只解析 LTE 小区；2G/3G 下只显示制式和状态。
- 界面和时间按中文、北京时间设计。
- chan_quectel 的命令队列不能用来发自定义 AT 查询（EC20 的 `AT+QTEMP` 应答格式会让它超时并重连模组），
  所以查询都走备用 AT 口；没有映射备用口时，蜂窝详情和 eSIM 不可用，其余功能照常。

## 开发

```sh
python3 backend/dev_server.py --reset     # 模拟硬件的后端 :18081，账号 admin / ec20-dev-password
cd web && npm ci && npm run dev           # 前端
```

场景文件 `backend/.devdata/scenario`：`healthy`、`call`、`unregistered`、`offline`。

```sh
python3 backend/tests/test_panelapi.py && python3 backend/tests/test_features.py \
  && python3 backend/tests/test_diagnostics.py && python3 backend/tests/test_eventlog.py
cd web && npm run typecheck && npm run lint && npm run test && npm run build
# 浏览器端到端（需要上面的 dev_server 和 npm run preview）
node scripts/e2e.mjs && node scripts/e2e-features.mjs
```

`e2e*.mjs` 会增删分机、发短信、重启模组，只能对模拟器运行。对真实路由器用只读的
`web/scripts/prod-smoke.mjs`。

## 许可

| 部分 | 许可证 |
|---|---|
| `web/`（网页界面） | [PolyForm Noncommercial 1.0.0](web/LICENSE)：**仅限非商业使用** |
| 其余全部（后端、部署脚本、巡检、配置模板、文档） | [MIT](LICENSE) |

网页界面改编自开源项目 [VoHive](https://github.com/6mb/vohive)，必须沿用它的非商业许可，所以**带着这套界面的
整个网关只能用于非商业用途**；后端和脚本可以按 MIT 单独使用。镜像构建时下载的 Asterisk、chan_quectel、
lpac、nginx 各自沿用原许可证。完整说明和必须保留的版权声明见 [NOTICE.md](NOTICE.md)。

版本记录见 [CHANGELOG.md](CHANGELOG.md)。
