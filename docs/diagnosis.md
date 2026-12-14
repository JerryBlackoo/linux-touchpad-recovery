# 逐层排查 · 是设置变了，还是手指数据没上来？

[首页](../README.md) · [现场复盘](incident.md) · [修复与复测](recovery.md)

下面将现场命令整理为可重跑的步骤，统一了筛选和显示格式。`event4`、`event5` 只在这台机器的这次启动中成立。示例用 Bash，GNOME 命令在受影响用户的图形会话终端运行，日志和设备访问在宿主机运行。

## 1. 先把动作拆开

在文件管理器和一张足够长的网页上各试一次。测试期间不要碰外接鼠标，先停下键盘输入，等一两秒再动手指。

| 操作 | 只坏这一项时，优先怀疑什么 |
| --- | --- |
| 单指移动 | 设备是否启用、是否有输入事件、打字时是否被暂时抑制 |
| 两指轻触后立即一起抬起，板面没有按下 | 轻点开关、轻点按钮映射、触点是否被识别 |
| 两指放在板面中间，实际按下再放开 | 物理按键策略，按位置还是按手指数判定 |
| 两指保持接触并上下移动 | 双指滚动开关、能否持续跟踪两根手指 |
| 仅一个应用中异常 | 应用对右键、滚动或手势的处理 |

本案最有价值的补充信息是「**双指上下滑动也不行**」。一个右键映射不容易解释滚动消失，再加上指针速度突变，优先检查这些功能共同依赖的输入数据。

## 2. 查桌面会话和设置

```bash
date --iso-8601=seconds
uname -r
cat /etc/os-release
printf 'Session=%s Desktop=%s\n' "$XDG_SESSION_TYPE" "$XDG_CURRENT_DESKTOP"
dpkg-query --show libinput10 gnome-shell gsettings-desktop-schemas
gsettings list-recursively org.gnome.desktop.peripherals.touchpad
gsettings list-recursively org.gnome.desktop.peripherals.mouse
```

最初读到了以下值。`speed` 在终端中可能显示为 `-0.10000000000000001`，这里写作 `-0.1`。

| 键 | 初值 | 含义 |
| --- | --- | --- |
| `send-events` | `'enabled'` | GNOME 允许使用触控板 |
| `tap-to-click` | `true` | 允许轻触点击 |
| `tap-button-map` | `'default'` | 轻点的手指数映射交给默认策略 |
| `click-method` | `'default'` | 物理按下时的判断方式交给默认策略 |
| `two-finger-scrolling-enabled` | `true` | 双指滚动已经开启 |
| `edge-scrolling-enabled` | `false` | 未启用边缘滚动 |
| `natural-scroll` | `true` | 影响方向，无法解释两个方向都没反应 |
| `disable-while-typing` | `true` | 刚敲完键盘时应稍等再测 |
| `speed` | `-0.1` | 触控板偏好，外接鼠标类别的速度为 `0.0` |

`default` 不是「配置曾被重置」的证据。dconf 数据库的修改时间也无法定位到某一个键。这里没有故障发生前的同项快照。如遇 dconf 只读或会话连接错误，应回到真实桌面用户会话再查一次。本次已在桌面会话复核。不要用 `sudo gsettings` 查询自己的偏好。

## 3. 对上物理设备、输入接口和驱动

```bash
# 如果不知道型号，先浏览设备名称、物理路径和事件节点
grep -E '^(N: Name|P: Phys|H: Handlers)' /proc/bus/input/devices

# 按完整块筛选本机触控板
awk 'BEGIN { RS="" } /SYNACEF5/ {print $0 "\n"}' /proc/bus/input/devices
python3 touchpad.py inspect
```

实际配对用到的几行如下，省略长路径和能力位图。

```text
N: Name="SYNACEF5:00 06CB:CEF5 Mouse"
P: Phys=i2c-SYNACEF5:00
H: Handlers=mouse0 event4

N: Name="SYNACEF5:00 06CB:CEF5 Touchpad"
P: Phys=i2c-SYNACEF5:00
H: Handlers=mouse1 event5
```

用上一步的编号检查分类。`/dev/input/by-path` 的名称可能以 `event-mouse` 结尾，不能只凭这个名字猜测设备类型。

```bash
for node in event4 event5; do
    readlink -f "/sys/class/input/$node"
    udevadm info --query=property --path="/sys/class/input/$node" |
        grep -E '^(ID_INPUT|LIBINPUT_DEVICE_GROUP|ID_PATH=)'
done
readlink -f /sys/bus/i2c/devices/i2c-SYNACEF5:00/driver
readlink -f /sys/bus/i2c/devices/i2c-SYNACEF5:00/0018:06CB:CEF5.*/driver
```

本机 Mouse 有 `ID_INPUT_MOUSE=1` 和 `ID_INPUT_POINTINGSTICK=1`，Touchpad 有 `ID_INPUT_TOUCHPAD=1`。两者的组名都是 `18/6cb/cef5:i2c-SYNACEF5:00`。向上追溯到同一个 HID 实例，传输驱动是 `i2c_hid_acpi`、HID 驱动是 `hid-multitouch`。

若根本没有对应的 Touchpad 节点，先查内核的设备枚举和错误日志。仓库工具会在身份或节点不匹配时停止，不要改成匹配所有 I²C 设备。

## 4. 把拔电、合盖和挂起分开查

```bash
journalctl -b -u systemd-logind -o short-iso --no-pager -g 'Lid (opened|closed)'
journalctl -b -k -o short-iso --no-pager \
    -g 'PM: suspend|SYNACEF5|06CB:CEF5|i2c_hid|i2c_designware|hid-multitouch'
journalctl -b -t gnome-shell -o short-iso --no-pager \
    -g 'libinput|SYNACEF5|Touch jump|touchpad'
systemd-analyze cat-config systemd/logind.conf | grep -E '^HandleLidSwitch'
cat /sys/class/power_supply/ADP1/online /sys/class/power_supply/BAT0/status
```

- `-b` 限制在当前启动，`-k` 只看内核。若已经重启，用 `journalctl --list-boots` 找目标启动，日志仍保留时可改用 `-b -1`。`-o short-iso` 显示日期和时区，避免只比较时分秒。
- `Lid closed` 是盖子状态。要证明系统挂起，还要找 `PM: suspend entry` 与 `PM: suspend exit`。本机晚间只有前者所述的合盖事件和开盖事件。
- `ADP1/online` 为 `0`、`BAT0/status` 为 `Discharging` 只说明读取时的状态。电源名字因机器而异，可先运行 `ls /sys/class/power_supply`。要追溯何时开始放电，额外查 UPower 历史。

下面的命令只列每个电池历史文件当天的状态变化，不打印含序列号的文件名。现场只看了对应主电池的 `history-rate` 文件。UPower 未记录时可能没有输出。

```bash
python3 - <<'PY'
from datetime import datetime
from pathlib import Path

for index, path in enumerate(sorted(Path("/var/lib/upower").glob("history-rate-*.dat")), 1):
    previous = None
    for row in path.read_text().splitlines():
        parts = row.split()
        if len(parts) != 3 or not parts[0].isdigit():
            continue
        when = datetime.fromtimestamp(int(parts[0]))
        state = parts[2]
        if when.date() == datetime.now().date() and state != previous:
            print(index, when, state)
        previous = state
PY
```

从 `21:49:35 discharging` 到 `21:50:23 Lid closed` 间隔 48 秒，这中间还有一次开盖。拿这组记录去对照[完整时间线](incident.md)，不要把时间相近直接解释为设备掉电。

## 5. 直接比较两个接口的事件

在本仓库根目录运行。需要读取设备节点的权限。`-I` 让 Python 以隔离模式运行，采样用标准库，不需要 libinput 命令行工具。代码见 [sample、initial_slot 与 Counts.feed](../touchpad.py)。

```bash
sudo python3 -I touchpad.py sample --seconds 20
```

看到开始提示之后再动手。前 5 秒单指画圈，接着 10 秒在触控板中间双指上下滑动，最后 5 秒双指轻点几次。脚本不会独占设备，不记录坐标轨迹，只输出汇总。如果遇到 `SYN_DROPPED`，说明有事件丢失，脚本会中止这轮统计。若中途重绑导致节点失效，也要重新运行。

### 如何读懂数字

| 输出 | 计数规则 |
| --- | --- |
| `mouse_rel_xy` | 内置 Mouse 的 `EV_REL / REL_X` 或 `REL_Y`，每个轴更新算一条 |
| `mt_xy` | Touchpad 的 `EV_ABS / ABS_MT_POSITION_X` 或 `ABS_MT_POSITION_Y`，每个轴更新算一条 |
| `peak_contacts` | 每个同步帧结束时，活动触点槽位数的最大值 |
| `two_finger_starts` | `BTN_TOOL_DOUBLETAP` 值变为 `1` 的次数，表示进入双指状态，不能当成成功弹出右键菜单的次数 |
| `two_finger_y_frames` | 帧末有两个活动触点，且其中至少一个更新了 Y 坐标的帧数。一次滑动可产生很多帧，也不等于页面滚动次数 |

### 用两帧看懂「两根手指」

以下为解释 [Linux Type B 多点触控协议](https://docs.kernel.org/input/multi-touch-protocol.html) 的**合成示例**，省略无关事件。`SLOT` 是当前要更新的位置，`TRACKING_ID` 是这一根手指从落下到抬起的标识。非负数表示活动，`-1` 表示释放。内核只发送变化量，所以第二帧不必重复第一根手指的所有数据。

```text
ABS_MT_SLOT          0
ABS_MT_TRACKING_ID  41
ABS_MT_POSITION_Y  400
ABS_MT_SLOT          1
ABS_MT_TRACKING_ID  42
ABS_MT_POSITION_Y  420
BTN_TOOL_DOUBLETAP   1
SYN_REPORT                     ← 这时槽 0、1 都在用

ABS_MT_SLOT          0
ABS_MT_POSITION_Y  380
ABS_MT_SLOT          1
ABS_MT_POSITION_Y  400
SYN_REPORT                     ← 仍有两个触点，两根手指都向上移动
```

相比之下，`REL_Y -20` 只能表达一个指针的位移。它没有携带「两根手指」这个事实。

### 如果内核已经有双指数据

此时优先看上层。下列是可选的进一步诊断，现场初次定位时没有安装这些工具，使用的是 Python 直接读取 evdev。

```bash
# Ubuntu 上按需安装
sudo apt install libinput-tools evtest
# 先确认 event5 仍是 Touchpad。各命令用 Ctrl+C 结束
sudo evtest /dev/input/event5
sudo libinput debug-events --enable-tapping --device /dev/input/event5
```

`evtest` 展示原始输入事件，`libinput debug-events` 会在自己的上下文里解释它们。先看是否有滚动事件和 `BTN_RIGHT`，再到应用里复核。命令行调试上下文与当前 GNOME 配置可能不同，`libinput list-devices` 显示的也是库的默认配置，见 [libinput 调试工具说明](https://wayland.freedesktop.org/libinput/doc/1.25.0/tools.html)。

[看这次如何修复，以及两轮有效采样的原始计数 →](recovery.md)
