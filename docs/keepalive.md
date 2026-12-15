# 空闲或开盖后，单指双击选词失效

这次故障的特征是多个应用同时无法用一根手指快速轻点两下选词。点一次外接鼠标左键后就能持续正常。此前遇到的[双指滚动和右键同时失效](incident.md)有另一组证据，两次故障应分开看。

## 已经失灵时能自动恢复吗？

**不能。** 开机服务成功运行一次后就退出，由内核维持控制器的电源策略。启动失败时 systemd 会有限重试，但它不检查应用有没有收到双击。即使显示 `active (exited)`，也不能由此判断手势是否正常。

| 再次出现的症状 | 建议操作 |
| --- | --- |
| 只有单指双击无法选词，其他手势正常 | 先运行 `/usr/local/sbin/touchpad-keepalive status`。若已是 `on` 和 `active`，记录时间，再试一次物理按下触控板或外接鼠标左键。重启保活服务没有经过双击恢复验证。 |
| 指针变快，双指滚动和双指右键一起消失 | 按[双接口排查手册](diagnosis.md)采样。若只有 Mouse 相对位移，且 Touchpad 反复测不到触点，可按[单设备重绑步骤](recovery.md)手动重新初始化。这个操作会短暂断开触控板。 |

## 要验证的假设

本次启动中，内核记录的系统挂起成功和失败次数都为 0。GNOME 的接电及电池自动睡眠均已关闭。最近几次合盖和开盖之间也没有系统挂起日志。

这台机器的 I²C 设备本身显示 `runtime_status=unsupported`，但向上一级找到的 DesignWare 总线控制器支持独立省电。它的 `power/control` 初值是 `auto`，`autosuspend_delay_ms` 为 1000，检查时确实多次看到 `suspended`。该值是运行时省电延迟，不能据此断言每闲置一秒一定挂起，更不能直接认定它造成双击失败。还有一个独立因素是 [libinput 在合盖与开盖时会停用及启用触控板](https://wayland.freedesktop.org/libinput/doc/1.25.0/switches.html)。

[保活脚本](../keepalive.py)只把上述控制器的 `power/control` 切换为 `on`，停用时恢复本机原来的 `auto`。这项[内核运行时电源策略](https://docs.kernel.org/6.14/driver-api/pm/devices.html#sys-devices-power-control-files)不会阻止整机睡眠，也无法禁止外设固件自己的省电逻辑。控制器和上级设备可能因此增加耗电。

## 实机验证结果

启动、停止、再启用[开机服务](../touchpad-keepalive.service)时，`control` 依次变为 `on → auto → on`。随后连续观察 12 秒，`runtime_active_time` 增加了 12,000 毫秒，`runtime_suspended_time` 没有增加。这验证了保活和回退操作。双击选词是否恢复仍需在长时间空闲和开盖后分别复测。

## 查看和管理

```bash
# 查看实际电源策略与挂起累计毫秒数
/usr/local/sbin/touchpad-keepalive status
systemctl is-enabled touchpad-keepalive.service
systemctl status touchpad-keepalive.service
journalctl -b -u touchpad-keepalive.service --no-pager
```

预期为 `control=on`、`runtime_status=active`。空闲一段时间后再次查看，`runtime_suspended_time` 应保持不变。这个数是累计值，开启后不会清零。`autosuspend_delay_ms` 也无需改成零。服务为一次性执行，显示 `active (exited)` 是正常状态。

```bash
# 停用并取消开机自启，同时恢复自动省电
sudo systemctl disable --now touchpad-keepalive.service

# 重新启用并设置开机自启
sudo systemctl enable --now touchpad-keepalive.service
```

## 怎么验证双击是否恢复

1. 开着盖子，先在文本编辑器内确认单指双击能选中一个英文单词。然后保持开盖、不要动输入设备几分钟，再双击同一单词。
2. 保持相同供电条件，合盖几分钟再开。开盖后先别碰外接鼠标，在同一个位置试两次双击，每组间隔一秒。
3. 如果仍然失败，先记下时间和当前电源策略。试着将触控板左下角实际按下、松开一次，再试双击。记录是否必须使用外接鼠标才能恢复。
4. 可用上面的停用命令做对照。如果控制器始终处于 `active` 且仍然复现，就需要排查从轻点合成为左键事件、窗口焦点和应用双击识别的过程。控制器保活有效与双击故障根因已确认是两件事。

## 从源码安装

限于本机的 Synaptics 06CB:CEF5 和 Intel 8086:51e8。脚本会核对控制器归属、触控板身份和总线上的其他设备。无需模拟鼠标操作、监听键盘或定时重新绑定驱动。

```bash
# 在仓库根目录，先只读核对目标
python3 keepalive.py status
sudo install -o root -g root -m 0755 keepalive.py /usr/local/sbin/touchpad-keepalive
sudo install -o root -g root -m 0644 touchpad-keepalive.service /etc/systemd/system/touchpad-keepalive.service
sudo systemctl daemon-reload
sudo systemctl enable --now touchpad-keepalive.service
```

如只想试到重启，在未安装服务时可用 `sudo python3 -I keepalive.py on`，恢复时用 `sudo python3 -I keepalive.py off`。已安装服务时请用 systemctl 管理。
