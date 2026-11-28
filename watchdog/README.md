# EC20 状态监控

部署位置：路由器 `/opt/asterisk-ec20-lan/watchdog.sh`。

- cron 每分钟运行一次，连续三次异常才告警及修复。
- 使用 18080 面板中保存且启用的 Bark 地址，可配置多个；修改面板地址后自动使用新配置。
- 先尝试推送异常，再按通道重连、模块重启、容器重启逐级恢复。
- 两次恢复至少相隔 10 分钟，每小时最多三次；达到限制后提示人工检查。
- 有通话、短信队列或无法确认活动状态时，不执行破坏性恢复。
- 容器被停用或 USB 丢失时告警，不擅自启动容器或复位 USB。
- 每次检查保持 wwan0 关闭；既有热插拔禁用脚本和防火墙阻断继续生效。保留语音所需 IMS 注册。
- 恢复就绪后推送一次恢复通知。就绪是驱动状态检查，不等同于实际通话或短信送达测试。
- Bark 失败按目标重试，最多十次，退避最长 15 分钟；成功目标不重复投递。通知队列保留最多七天、100 条事件。
- 网络中断时推送可能延迟；不等待手机确认，仍继续安全恢复。

查看状态：

```sh
cat /tmp/ec20-watchdog/status
logread -e ec20-watchdog
cat /tmp/ec20-watchdog-last.log
```

暂停监控及恢复（不会移除独立蜂窝防火墙和热插拔防护）：

```sh
touch /opt/asterisk-ec20-lan/watchdog.disabled
```

恢复监控：

```sh
rm /opt/asterisk-ec20-lan/watchdog.disabled
```

通知辅助脚本及队列：`data/watchdog-notify.py`、`data/watchdog-notifications.json`。辅助脚本只读取 Bark 配置，不读取短信内容。配置、通知队列和脚本应仅 root 可访问。

