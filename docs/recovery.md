# 如何修复、复测和回退

[首页](../README.md) · [现场复盘](incident.md) · [逐层排查](diagnosis.md) · [完整实现](../touchpad.py)

## 1. 先区分三种改动

| 层次 | 本次操作 | 实际作用 |
| --- | --- | --- |
| GNOME 偏好 | 指定 `fingers` 和 `lrm`，先把速度降到 `-0.4` | 确定「收到触点后」如何解释点击。此时双指滚动仍然异常 |
| 硬件与驱动连接 | 对 `i2c-SYNACEF5:00` 执行一次 `unbind → bind` | 让这一个设备再次走驱动初始化。此后使用者确认双指滚动和轻点右键恢复，补测也重新出现多点坐标 |
| 指针手感 | 速度从 `-0.4` 调回 `-0.1`，再调到 `0.0` | 按使用反馈调整灵敏度。这个数值不是恢复多指的必要条件 |

每个设置改动的结果都重新读取过。只改偏好时，实际事件仍然只走内置 Mouse 接口。重绑之后保留了新的点击偏好，因此没有单独做「恢复默认点击映射后右键是否仍然可用」的对照。没有更换内核、刷写固件、安装自动重置服务或改动合盖策略。

## 2. 什么时候适合重绑

先完成[双接口采样](diagnosis.md)。确认同一块触控板的 Mouse 有相对位移，同时 Touchpad 的多点坐标、触点峰值和双指状态计数持续为零。若已经看到稳定的双指坐标，优先查上层手势处理。

以下操作只适用于本案的设备和驱动。预留键盘或外接鼠标，防止短暂断开期间无法操作。抬起手指，结束前一次采样。

```bash
# 只检查，不要求 root
python3 touchpad.py inspect
python3 touchpad.py rebind
```

这两条命令应打印唯一的物理设备、两个当前节点以及驱动名。预览应指向 `/sys/bus/i2c/drivers/i2c_hid_acpi`，目标必须是 `i2c-SYNACEF5:00`。如不匹配，工具会停止。核对后才执行下面这一条。

```bash
sudo python3 -I touchpad.py rebind --apply
```

### 实际写入的字节和路径

现场使用管理员权限运行一次性 Python 程序。以下是两次关键写入的简化摘录。完整可运行版在 [rebind 和 ensure_bound](../touchpad.py) 中，包含设备检查、失败重试和重新枚举检查，实际操作请使用上面的命令。

```python
from pathlib import Path
import time

driver = Path("/sys/bus/i2c/drivers/i2c_hid_acpi")
target = "i2c-SYNACEF5:00"
try:
    (driver / "unbind").write_text(target)
finally:
    time.sleep(0.35)
    if not (Path("/sys/bus/i2c/devices") / target / "driver").exists():
        (driver / "bind").write_text(target)
```

`unbind` 和 `bind` 是内核提供的 sysfs 控制文件。写入设备名会立即请求驱动执行操作。这里使用的是 I²C 设备名，不能填 `event5`、`06CB:CEF5` 或 `0018:06CB:CEF5.0001`。这些名字分别属于 evdev、厂商与产品标识、HID 实例。重绑 I²C 设备会同时影响它下面的 Mouse 与 Touchpad 接口。

### 从现场代码到仓库版

真实机器上执行过一次性程序的解绑与绑定。随后在同一台机器上跑了仓库版 `inspect`、`rebind` 预览和 `sample --seconds 40`。仓库版 `rebind --apply` 的重试与异常路径使用[模拟 sysfs 测试](../tests/test_touchpad.py)覆盖，未为测试再次断开已经恢复的设备。

- 现场事先核对了 `.0001` 和 `event4/5`。仓库版改为从指定 I²C 设备下查找唯一的 HID 实例，检查两个驱动链接和完整接口名。采样打开设备后还核对设备号和内核返回的名称。这样重启或重枚举后不需要猜节点编号。
- `rebind` 默认预览。显式执行时，先检查两个控制文件都可写。解绑后在 `finally` 中尝试恢复绑定，等待间隔依次为 0.35、0.8、1.5 秒。若已自动绑定就不重复写。重绑窗口内推迟处理常见终止信号，无法抵御断电或 `SIGKILL`。
- 写入后最多约 4 秒检查两个输入接口是否重新注册。只有驱动链接存在、HID 子设备和两个 evdev 接口匹配才报告重新注册。实际手势仍需单独验证。
- 现场的首次统计在事件到达时更新触点峰值和纵向变化次数。仓库版先从内核读取当前槽位，要求启动时没有手指按住，并在 `SYN_REPORT` 帧末统计多个触点。两个版本都按轴统计位移，都不保存手指轨迹。新的纵向帧计数与旧的逐事件计数分开列出。

## 3. 如何判断是否成功

首先确认设备确实重新出现。

```bash
journalctl -b -k -o short-iso --no-pager -g 'SYNACEF5|06CB:CEF5' -n 8
python3 touchpad.py inspect
```

| 标识 | 解绑前 | 重新绑定后 |
| --- | --- | --- |
| HID | `0018:06CB:CEF5.0001` | `0018:06CB:CEF5.0004` |
| 内核输入对象 | `input7 / input8` | `input23 / input24` |
| 用户空间节点 | `event4 / event5` | `event4 / event5` |

本次 evdev 编号恰好被复用。即使路径相同，旧的设备对象已经失效，必须重新打开。不能仅看 `event5` 文件是否还在。

接着重新运行采样。在提示出现后单指移动、双指上下滑动、双指轻点。

```bash
sudo python3 -I touchpad.py sample --seconds 40
```

现场保留了三轮汇总。前两轮为当时的一次性程序，后一次是仓库中的工具。

```text
故障时，32 秒
Mouse motion count: 1547 Touch movement count: 0 Peak contacts: 0 Two-finger starts: 0 Two-finger vertical movements: 0

重绑后第一轮，45 秒
Mouse motion count: 0 Touch movement count: 0 Peak contacts: 0 Two-finger starts: 0 Two-finger vertical movements: 0

恢复后补测，40 秒
mouse_rel_xy=0 mt_xy=3170 peak_contacts=2 two_finger_starts=15 two_finger_y_frames=724
```

第一轮与第三轮显示输出从相对位移转回了触点坐标。中间一轮完全没有操作数据，应视为无结论。之后观察到 `/proc/interrupts` 中 `SYNACEF5:00` 对应计数增加，但硬件中断本身也不能证明有两个触点。

最后在同一张长页面测试双指上下滚动，再在文件管理器空白处双指轻点并确认弹出上下文菜单。**本案使用者确认这两项都已恢复。** 物理双指按下可另测，现场没有对这一项单独确认。多点坐标能够到达内核与应用真正收到了右键，分别由采样和实际操作验证。

## 4. 单独调整 GNOME，或回到排查前

以下命令以登录用户身份运行。先查看本机支持的范围，每台机器都应先记下自己的初始值。

```bash
schema=org.gnome.desktop.peripherals.touchpad
gsettings range "$schema" click-method
gsettings range "$schema" tap-button-map
gsettings range "$schema" speed
gsettings list-recursively "$schema"
```

本次保留的三项显式设置如下。`fingers` 控制物理按下时如何选键，`lrm` 将一、二、三指轻点依次映射为左、右、中键。`speed` 的范围为 `-1.0` 到 `1.0`，`0.0` 是中间值。`tap-to-click` 和 `two-finger-scrolling-enabled` 原先已经为 `true`，现场没有改写它们。

```bash
gsettings set org.gnome.desktop.peripherals.touchpad click-method fingers
gsettings set org.gnome.desktop.peripherals.touchpad tap-button-map lrm
gsettings set org.gnome.desktop.peripherals.touchpad speed 0.0
gsettings list-recursively org.gnome.desktop.peripherals.touchpad
```

如需回到**本案例排查前**的有效值，可执行下面三条命令。其他用户要换成自己的原值。这里恢复的是读到的偏好值，不能还原 dconf 中某键之前是否被显式设置过。

```bash
gsettings set org.gnome.desktop.peripherals.touchpad click-method default
gsettings set org.gnome.desktop.peripherals.touchpad tap-button-map default
gsettings set org.gnome.desktop.peripherals.touchpad speed -0.1
```

## 5. 失败时怎样处理

- **提示身份不匹配或缺少接口。** 工具不会开始解绑。检查 `/proc/bus/input/devices` 和驱动链接。其他型号需要独立确定目标，不要去掉校验。
- **已解绑但未重新绑定。** 检查下面两条命令。仅当目标名称正确，设备目录还在，且确实缺少 `driver` 链接时，才需要单独补做 `bind`。
- **驱动已经绑定，但 Touchpad 节点未出现。** 查看内核日志中的 I²C、HID 探测错误，先保存工作。若输入设备持续不可用，可正常重启恢复枚举。不要反复解绑整条总线。
- **已有双指数据，应用仍无响应。** 回到[上层手势检查](diagnosis.md)，分别排查轻点、按下和滚动，以及不同应用的行为。

```bash
cat /sys/bus/i2c/devices/i2c-SYNACEF5:00/name
ls -ld /sys/bus/i2c/devices/i2c-SYNACEF5:00/driver
```

确认是上述未绑定状态后，可用下面的命令只尝试绑定，不再解绑。

```bash
device=/sys/bus/i2c/devices/i2c-SYNACEF5:00
if [ "$(cat "$device/name")" = "SYNACEF5:00" ] && [ ! -L "$device/driver" ]; then
    printf '%s' i2c-SYNACEF5:00 | sudo tee /sys/bus/i2c/drivers/i2c_hid_acpi/bind >/dev/null
fi
```

本次操作完成后的正常状态是设备已绑定。重绑只重新初始化当下的设备连接，没有持久化系统规则需要撤销，也没有证据能保证不再复发。
