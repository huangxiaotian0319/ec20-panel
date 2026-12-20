# EC20 电话短信网关面板

[![CI](https://github.com/huangxiaotian0319/ec20-panel/actions/workflows/ci.yml/badge.svg)](https://github.com/huangxiaotian0319/ec20-panel/actions/workflows/ci.yml)

把 Quectel EC20 4G 模组和 SIM 卡变成家里的“固定电话 + 短信收发器”：
OpenWrt / iStoreOS 路由器上跑 Asterisk，局域网（或 IPv6 远程）的 SIP 软电话用这张卡接打电话，
网页面板收发短信、看通话记录、管模组。一台路由器可以接多块模组，每块一张卡、一条线路。

> **English summary.** A self-hosted phone and SMS gateway for an OpenWrt router with a Quectel EC20
> LTE modem (or several): Asterisk + chan_quectel in Docker, SIP extensions that call through the SIM
> (VoLTE), and a web panel (Vue 3) for SMS conversations, call log, blacklist, cellular details, signal
> history, eSIM profiles (experimental), several modems with a line per extension, a host watchdog and
> safe update scripts. The UI and the documentation
> are in Chinese. The web UI is licensed for noncommercial use only (see [许可](#许可)).

**目录**：[功能](#功能) · [组成](#组成) · [需要什么](#需要什么) · [部署](#部署) · [配置项](#配置项) ·
[更新与回滚](#更新与回滚) · [安全](#安全) · [排错](#排错) · [已知限制](#已知限制) · [开发](#开发) · [许可](#许可)

![仪表盘](docs/images/dashboard-light-desktop.png)

| 通话记录与黑名单 | 蜂窝网络详情与信号历史 |
|---|---|
| ![通话记录](docs/images/calls-light-desktop.png) | ![蜂窝网络](docs/images/cellular-light-desktop.png) |
| 短信会话与验证码复制 | eSIM 管理（实验功能） |
| ![短信](docs/images/sms-code-light-desktop.png) | ![eSIM](docs/images/esim-light-desktop.png) |
| 多模组管理 | 按模组区分的短信会话 |
| ![模组](docs/images/modems-light-desktop.png) | ![多模组短信](docs/images/modems-sms-light-desktop.png) |
| 网络选择与蜂窝数据开关 | 串口调试（AT 控制台） |
| ![网络选择](docs/images/network-light-desktop.png) | ![串口调试](docs/images/console-light-desktop.png) |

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

**多模组**（2.3 起）
- “模组”页列出接在路由器上的模组：新插上的会被检测到，点“添加”即可，不用改配置文件，也不用重启。
- 模组按所插的 **USB 口**识别，重启或 ttyUSB 序号变化后不会认错；只有一块模组时换 USB 口会自动跟随。
- 每块模组有自己的短信会话、通话记录、信号历史、事件日志和巡检状态；顶部可以切换当前查看的模组。
- 来电：每块模组可以指定响铃的分机（默认全部）。外呼：每个分机可以选一条外呼线路，没选的走默认模组。
- 发短信时选择用哪张卡；回复沿用会话所属的卡。推送通知在有多块模组时会带上模组名。
- 修复、重启、巡检恢复都只动出问题的那一块，不打断其他模组上的通话。
- 已知型号：EC20 / EC25（`2c7c:0125`）、SIM7600（`1e0e:9001`，未实测）；其他型号添加时手动选择串口。

**模组**
- 状态、信号、驻网、IMEI/IMSI（默认打码）。
- 蜂窝详情：制式、频段、基站/扇区、RSRP/RSRQ/SINR、VoLTE 是否就绪、数据连接是否激活、
  ICCID、模组温度。通过模组的**第二个 AT 口**只读查询，不经过电话通道。
- 网络选择：看 4G 和 2G/3G 的注册状态（已注册、搜索中、被拒绝）；扫描周围的网络并手动选运营商，
  限制网络制式（自动 / 仅 4G / 仅 3G / 仅 2G），设置漫游（自动 / 允许 / 禁止），一键恢复自动。
  这些设置写在模组里，重启后仍然有效；手动选的运营商注册不上时会自动改回自动选择。
- 蜂窝数据开关：让模组和运营商建立或断开数据连接。它不打开路由器的蜂窝上网（见下面“运维”），
  路由器和局域网设备不会通过这张卡上网；开关状态不保存。
- 串口调试：在页面上向模组发一条 AT 命令并查看应答，走备用 AT 口。会关机、刷机、恢复出厂、
  改写标识的命令不执行；通话中只能发查询命令。
- 信号历史：每分钟采样，保留 30 天，掉网时段标红。
- 一键“检查并修复”和“重启模组”，通话中拒绝执行。
- eSIM（实验功能）：插的是 eUICC 卡时，可查看、切换、下载、删除配置，处理通知。基于 lpac。

**运维**
- 宿主机巡检（cron 每分钟）：逐块模组检查，连续三次异常才处理，按“通道重连 → 模组重启 → 容器重启”
  逐级恢复，有通话时不动（重启容器要求所有模组都空闲）；异常和恢复都推送 Bark。面板里有事件日志和
  14 天可用率。
- 蜂窝上网默认关闭并用防火墙阻断（所有 `wwan*` 接口）：卡只用来打电话发短信，不跑流量。
- 登录页 + 会话 Cookie + CSRF + 登录限速；面板只经 nginx 的 HTTPS 提供，后端只听 127.0.0.1。

## 组成

```
手机/电脑上的 SIP 软电话 ──UDP 5060──▶ Asterisk (PJSIP) ──chan_quectel──▶ 模组 quectel0, quectel1 … ──▶ 运营商
浏览器 ──HTTPS 18080──▶ nginx ──▶ 面板后端 127.0.0.1:18081 ──▶ Asterisk CLI / AMI
                                              ├─ /dev/ec20/<模组>-data / -audio（驱动使用的 AT 口和音频口）
                                              └─ /dev/ec20/<模组>-side（备用 AT 口：查询、网络选择、AT 控制台、lpac）
宿主机 cron ──每分钟──▶ watchdog.sh（逐块模组巡检、自动恢复、Bark 告警）
```

| 目录 | 内容 |
|---|---|
| `backend/` | 面板后端，Python 3 标准库：`server.py` 启动与配置生成，`panelapi.py` HTTP 接口，`sms.py` 短信，`calls.py` 通话记录/黑名单，`modems.py` 模组列表、USB 识别和设备节点，`modem.py` 备用 AT 口，`metrics.py` 信号历史，`esim.py` eSIM，`diagnostics.py` / `eventlog.py` 修复与事件日志，`dev_server.py` 本地模拟器 |
| `web/` | 前端，Vue 3 + Vite + TypeScript + Tailwind + Element Plus |
| `config/` | Asterisk 配置模板 |
| `watchdog/` | 宿主机巡检脚本，见 `watchdog/README.md` |
| `deploy/` | 安装、更新、验证、自检脚本，nginx 配置 |
| `docs/API.md` | 接口文档 |

## 需要什么

- x86_64 的 OpenWrt / iStoreOS 路由器（开发和实测环境：iStoreOS 25.12，x86/64），装有 Docker 和
  compose 插件，系统盘剩余 1 GB 以上。其他架构没有试过。
- 一块或多块 Quectel EC20（或同系列 EC25 等 USB ID `2c7c:0125` 的模组），各插一张能打电话的 SIM 卡。
  每块模组在路由器上出现四个串口（`/dev/ttyUSB*`，需要 `kmod-usb-serial-option`）；哪个是哪个由面板
  按 USB 接口号识别，不需要配置。多块模组请用带供电的 USB 口或集线器。
- 运营商和卡支持 VoLTE（实测：中国移动）。
- 一个指向路由器的域名（内网 DNS 记录或 hosts 条目即可），面板按这个名字访问。
- 自己电脑上有 ssh 和 tar。使用源码时还需要 Node.js 20+；正式部署包已含编译好的前端。

## 部署

> 全新安装脚本只做过两种验证：在路由器上只写文件不启动（`--prepare-only`），以及把生成的配置放进
> 隔离容器里启动并登录。**没有在一台空白路由器上完整装过一遍**（开发用的那台是从旧版本升级上来的）。
> 第一次用请留意每一步的输出。

从 [最新 Release](https://github.com/huangxiaotian0319/ec20-panel/releases/latest) 下载附件 `ec20-panel-2.4.1.tar.gz` 和 `SHA256SUMS`，不要选自动生成的 Source code。以 2.4.1 为例：

```sh
sha256sum -c SHA256SUMS
tar -xzf ec20-panel-2.4.1.tar.gz
cd ec20-panel-2.4.1
```

也可以直接克隆仓库并进入源码目录。以下命令仅用于全新安装，已有网关请看[更新与回滚](#更新与回滚)。

```sh
cp .env.example .env        # 按注释改：面板域名、路由器 LAN 地址和网段
sh deploy/push.sh root@192.168.1.1 install
```

`push.sh` 使用正式包的 `www/` 或在本机构建前端，把部署文件传到路由器，再运行 `deploy/install.sh`。安装脚本会：

1. 把配置、后端、前端写到 `/opt/asterisk-ec20-lan`，生成 AMI 密钥和面板密码（只存在路由器上）。
2. 生成一张自签名证书（10 年）。换成正式证书：替换 `panel-public/tls/` 下的 `fullchain.pem` 和
   `privkey.pem`，把 `.env` 里的 `EC20_TLS_SELF_SIGNED` 清空，再 `docker exec ec20-panel-https nginx -s reload`。
3. 构建两个镜像：Asterisk + chan_quectel（从源码编译，首次几分钟），以及面板镜像。
4. 关闭并阻断模组的蜂窝上网（防火墙区域 `ec20_block` 覆盖所有 `wwan*` 接口、热插拔脚本）。不想要这一步：
   `EC20_KEEP_CELLULAR_DATA=1`。
5. 启动容器，加入每分钟一次的巡检 cron，运行只读验证。

装完后：

- 面板：`https://<EC20_PUBLIC_HOST>:18080`。用户名和生成的密码在路由器的
  `/opt/asterisk-ec20-lan/data/panel-auth.json`，登录后请在“设置”里改掉。
- 软电话（Linphone、Zoiper 等）：服务器填路由器 LAN 地址，端口 5060，传输 UDP，
  账号是分机号，密码在面板“分机 → 连接参数”里。拨 600 做回声测试。
- “设置”里填 Bark 地址后，短信、未接来电和巡检告警才会推送到手机。
- 再接一块模组：插上后打开“模组”页，在“检测到的模组”里点“添加”，起个名字，选它来电时响铃的分机；
  要让某个分机用它外呼，在“分机 → 编辑”里选外呼线路。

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

模组、分机、Bark 地址、黑名单、来电通知开关都在面板里设置，保存在 `data/` 下。2.2 及更早版本的
`EC20_AUDIO_TTY` / `EC20_DATA_TTY` / `EC20_SIDE_TTY` 不再使用，留在 `.env` 里也没有影响。

## 更新与回滚

解压新版部署包并进入目录（使用源码时先 `git pull`），不需要创建或上传 `.env`：

```sh
sh deploy/push.sh root@192.168.1.1 update
```

更新脚本（路由器上的 `update.sh`）在切换前会：在生产镜像里跑全部后端和巡检测试；构建候选镜像；在一次性
容器里用真实的 Asterisk 自检（短信交接、CDR、黑名单、双模组的来电归属和按线路外呼，见
`deploy/selftest.sh`）；确认没有通话和模组任务。切换会重启电话容器几秒钟。新后端起不来，或者切换前就绪的
模组在 150 秒内没有重新就绪，会自动换回旧的。切换前已在搜网的模组不要求立即驻网，但原有语音和
短信通道必须恢复。如果电话服务仍在运行，回滚前会再检查通话和队列；忙碌或无法确认时暂缓回滚。

- 回到上一版后端（连同它的模组配置和巡检脚本）：`/opt/asterisk-ec20-lan/update.sh --rollback`
- 同时更新了界面时，可另行恢复上一版界面：`/opt/asterisk-ec20-lan/update-ui.sh /opt/asterisk-ec20-lan/backups/panel-prev --keep-assets`
- 只换界面（不重启任何东西）：`/opt/asterisk-ec20-lan/update-ui.sh <含 www/ 的目录>`
- 只读验证：`docker exec asterisk-ec20-lan python3 /var/lib/asterisk/db/verify-panel.py`

数据都在 `/opt/asterisk-ec20-lan/data`（短信、分机、模组列表、设置、事件日志）和 `log/master.db`
（通话记录），更新和回滚都不动它们。备份这两个目录即可。

**从 2.2 升级到 2.3**：原来的模组自动成为“模组 1”（`quectel0`），短信、通话记录和信号历史都归到它名下，
行为不变。电话容器访问串口的方式变了（见[安全](#安全)），`.env` 里的串口变量不再需要。已有安装的防火墙
区域只覆盖 `wwan0`，更新脚本不会改防火墙；**接第二块模组之前**请执行一次：

```sh
uci set firewall.ec20_block.device='wwan+' && uci commit firewall && /etc/init.d/firewall reload
```

没有执行时，巡检仍会把新模组的 `wwan1` 关掉，面板的“蜂窝上网”一项会显示“需要检查”。

## 安全

- 面板只通过 nginx 的 HTTPS（18080 端口）提供；后端只监听 `127.0.0.1:18081`。nginx 只接受配置的域名，
  带 CSP 等安全响应头，并对登录和接口限速。
- 登录用会话 Cookie（`HttpOnly`、`Secure`、`SameSite=Strict`），所有修改类请求要求 CSRF 令牌并校验来源；
  同一 IP 10 分钟内输错 5 次密码会被锁定 10 分钟。
- IMEI、IMSI、ICCID、EID 默认打码；分机密码只在打开“连接参数”时读取；原始 Asterisk 输出按需查看。
- 电话容器去掉了全部 Linux capabilities，只留一项 `MKNOD`：后端按模组所在的 USB 口在容器内的
  `/dev/ec20/` 下创建设备节点，这样模组重新枚举或新插入时不用重启容器。容器的设备规则
  （`device_cgroup_rules: c 188:* rwm`）把它能打开的设备限定为 USB 串口（主设备号 188），其他设备
  即使建了节点也打不开；更新脚本每次都会验证这一点。代价是容器能访问路由器上**所有** USB 串口设备
  （2.2 只能访问写在 `.env` 里的三个）；后端只会打开已配置模组的串口。
- 密钥（面板密码、AMI 密钥、Bark 地址）只保存在路由器的 `data/` 和 `config/` 里，权限仅 root 可读，
  不在仓库中。
- 模组的蜂窝上网默认关闭并阻断，避免这张卡被当成上网出口产生流量费。

## 排错

| 现象 | 先看什么 |
|---|---|
| 浏览器打不开面板 | 是否用 `EC20_PUBLIC_HOST` 的名字访问（用 IP 会被拒绝）；`docker ps` 里 `ec20-panel-https` 是否在运行；自签名证书需要在浏览器里点一次“继续访问” |
| 面板显示“未连接”或接口报错 | `docker logs --tail 50 asterisk-ec20-lan`；`curl http://127.0.0.1:18081/api/session` 应返回 JSON |
| “模组”页提示“没有检测到模组” | 模组没插好或没上电：路由器上 `ls /sys/bus/usb-serial/devices/` 应有它的四个 ttyUSB；是否装了 `kmod-usb-serial-option` |
| “模组”页提示“无法访问它的串口” | `compose.yaml` 是否是 2.3 的（有 `cap_add: [MKNOD]` 和 `device_cgroup_rules`）；未知型号是否选对了 AT 口和音频口 |
| 换了 USB 口后模组不工作 | 多块模组时不会自动跟随：在“模组”页移除旧的那条，再从“检测到的模组”里添加 |
| 模组状态一直不是“空闲就绪” | 面板“设备 → 原始输出”；SIM 是否插好、是否欠费；`logread -e ec20-watchdog` 看巡检做了什么 |
| 能注册分机但打不出电话 | SIM 是否开通 VoLTE（“设备 → 蜂窝网络”里看 VoLTE 是否就绪）；拨 600 回声测试确认软电话音频正常 |
| 通话没有声音 | 软电话和路由器之间 UDP 10000–10019 是否放行；远程使用需要 IPv6 且防火墙放行 |
| 收不到短信推送 | “设置”里 Bark 地址是否启用，点“测试”；短信本身是否已出现在面板里 |
| 换卡后一直“正在搜索网络” | “设备 → 蜂窝网络 → 网络选择”：注册状态是“被网络拒绝”还是一直搜索；点“扫描网络”看能看到哪些运营商、是否标为“禁止”；制式或漫游被限制过就点“恢复自动”。巡检在驻不上网时会按规则重启模组（每小时最多 3 次），每次重启都会让搜网重新开始 |
| 蜂窝详情、网络选择、串口调试、eSIM 显示不可用 | “模组 → 编辑 → 串口”里是否选了备用 AT 口；有的型号没有这个口 |
| “蜂窝上网”显示“需要检查” | 有 `wwan` 接口没被防火墙区域覆盖（常见于升级后接了第二块模组），见[更新与回滚](#更新与回滚)里的 `uci` 命令 |
| 更新脚本中止 | 它在切换前中止不会影响线上；按输出提示处理。通话中会拒绝执行，稍后重试 |

巡检的状态和日志见 `watchdog/README.md`。

## 已知限制

- 多模组只在**一块真实模组**加模拟器上验证过：双模组的拨号方案、来电和短信归属、驱动的增删设备用
  真实的 Asterisk 在隔离容器里测过，界面用模拟的两块模组测过，但没有同时接两块真实模组跑过。
- 最多 8 块模组。模组按 USB 口绑定：多块模组时把其中一块换到别的 USB 口，需要在面板里重新添加。
- 黑名单对所有模组生效，不能按模组分别设置。
- 一张卡同一时间只能有一路通话。
- eSIM：读取（芯片信息、配置列表、通知）在一张真实的可插拔 eUICC 上跑通过；启用、停用、下载、删除只在模拟器上
  测过。普通 SIM 卡下只会显示“没有检测到 eSIM 卡”。
- 网络选择、蜂窝数据开关和串口调试按 Quectel EC2x 的 AT 手册实现（`AT+COPS`、`AT+QCFG="nwscanmode"`、
  `AT+QCFG="roamservice"`、`AT+CGACT`），其他厂商的模组不一定支持。
- 在一块真实的 EC20 上验证过的部分：读取注册状态和设置、串口调试、扫描（约 80 秒）、手动选择一个拒绝该卡的
  运营商后自动改回自动选择。选网成功、修改网络制式和漫游、蜂窝数据开关只在模拟器上测过。
- 扫描和选网期间，EC20 的主 AT 口也不应答：电话通道驱动会断开，结束后 30 秒内自动重连。所以这些操作只在
  模组空闲时开始，期间电话和短信不可用。
- 蜂窝数据开关只管模组一侧的数据连接，不提供上网：路由器的 `wwan` 接口始终关闭并被防火墙拦截。
  在 4G 下，数据连接常常随驻网自动建立，关掉后模组或网络可能会再次建立它。
- 不支持 Wi-Fi 通话（VoWiFi）。它不是模组的功能，需要在路由器上另外实现到运营商的隧道和 IMS 注册。
- 送达报告取决于运营商：模组确认发出后，如果 24 小时内没有送达报告，状态保持“已发出”并注明。
- 蜂窝详情目前只解析 LTE 小区；2G/3G 下只显示制式和状态。
- 界面和时间按中文、北京时间设计。
- chan_quectel 的命令队列不能用来发自定义 AT 查询（EC20 的 `AT+QTEMP` 应答格式会让它超时并重连模组），
  所以查询都走备用 AT 口；模组没有备用口时，蜂窝详情、网络选择、串口调试和 eSIM 不可用，其余功能照常。

## 开发

```sh
python3 backend/dev_server.py --reset     # 模拟硬件的后端 :18081，账号 admin / ec20-dev-password
cd web && npm ci && npm run dev           # 前端
```

场景文件 `backend/.devdata/scenario`：`healthy`、`call`、`unregistered`、`offline`（描述第一块模组）。
模拟器里有两块 EC20：第一块已配置，第二块在“模组”页等待添加。

```sh
for t in panelapi features modems diagnostics eventlog watchdog; do python3 backend/tests/test_$t.py || break; done
cd web && npm run typecheck && npm run lint && npm run test && npm run build
# 浏览器端到端（需要上面的 dev_server 和 npm run preview；每个脚本前用 --reset 重启 dev_server）
node scripts/e2e.mjs; node scripts/e2e-features.mjs; node scripts/e2e-modems.mjs
```

`test_watchdog.py` 用替身的 docker、date 等命令驱动真实的 `watchdog/*.sh`。
`e2e*.mjs` 会增删分机和模组、发短信、重启模组，只能对模拟器运行。对真实路由器用只读的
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
