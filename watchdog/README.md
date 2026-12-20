# EC20 状态监控

部署位置：路由器 `/opt/asterisk-ec20-lan/watchdog.sh`。

- cron 每分钟运行一次，连续三次异常才告警及修复。
- 逐块检查面板管理的每块模组（列表来自面板写的 `data/panel-modems.list`；没有这个文件时按 2.3 之前的方式
  只检查 `quectel0`）。每块模组有自己的失败计数、告警、恢复记录和频率限制；多块模组时通知标题带模组名。
- 通道重连和模组重启只要求**这块模组**没有通话和短信任务，不会打断其他模组上的通话；重启容器要求
  **所有模组**都空闲，否则暂缓。
- 使用 18080 面板中保存且启用的 Bark 地址，可配置多个；修改面板地址后自动使用新配置。
- 先尝试推送异常，再按通道重连、模块重启、容器重启逐级恢复。模块重启只通过 `modem.py` 走备用 AT 口，
  端口不可用时不向电话驱动发送 AT 命令。
- 两次恢复至少相隔 10 分钟，每小时最多三次；达到限制后提示人工检查。
- 有通话、短信队列或无法确认活动状态时，不执行破坏性恢复。
- 面板里的手动修复、模组端口调整、短信提交、eSIM、串口调试及网络操作占用 `data/ec20-repair.lock`：这期间巡检直接
  跳过这一轮（不计入失败次数），不会在扫描中途重启模组。
- 容器被停用或 USB 丢失时告警，不擅自启动容器或复位 USB。
- 每次检查保持所有 `wwan*` 接口关闭；既有热插拔禁用脚本和防火墙阻断继续生效。保留语音所需 IMS 注册。
  `watchdog-run.sh` 会检查每个 `wwan` 接口是否被防火墙区域覆盖，没有覆盖时面板显示“蜂窝上网：需要检查”。
- 恢复就绪后推送一次恢复通知。就绪是驱动状态检查，不等同于实际通话或短信送达测试。
- Bark 失败按目标重试，最多十次，退避最长 15 分钟；成功目标不重复投递。通知队列保留最多七天、100 条事件。
- 网络中断时推送可能延迟；不等待手机确认，仍继续安全恢复。

查看状态：

```sh
cat /tmp/ec20-watchdog/status            # 第一块模组（quectel0）
cat /tmp/ec20-watchdog/quectel1/status   # 其他模组各有一个目录
logread -e ec20-watchdog
cat /tmp/ec20-watchdog-last.log
```

恢复记录：`data/watchdog-recoveries`（quectel0）、`data/watchdog-recoveries-<模组>`（其他模组）。

暂停监控及恢复（不会移除独立蜂窝防火墙和热插拔防护）：

```sh
touch /opt/asterisk-ec20-lan/watchdog.disabled
```

恢复监控：

```sh
rm /opt/asterisk-ec20-lan/watchdog.disabled
```

测试：`python3 backend/tests/test_watchdog.py`（用替身的 docker 等命令驱动真实脚本，覆盖单模组和多模组）。

通知辅助脚本及队列：`data/watchdog-notify.py`、`data/watchdog-notifications.json`。辅助脚本只读取 Bark 配置，不读取短信内容。配置、通知队列和脚本应仅 root 可访问。
