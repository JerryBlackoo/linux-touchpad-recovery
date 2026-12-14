# 现场复盘 · 为什么指针还能动

[返回首页](../README.md) · [排查命令](diagnosis.md) · [修复代码与复测](recovery.md)

## 一次故障，三个层次的原因

**直接原因已定位。** 在这次采样中，内核对外提供的两条事件流中，只有触控板自己的 Mouse 接口给出了可用的移动信息。Touchpad 接口没有给出手指数或多点坐标。桌面可以移动光标，却缺少识别双指操作的输入。这比「系统把设置重置了」更能同时解释三个症状。

**工作机制有支持证据。** 设备描述符里同时有 Mouse、Touch Pad 和 Input Mode 三部分。故障期间的事件分布符合兼容鼠标上报的表现。查询模式值时设备返回了读错误。无法区分是设备模式本身改变、设备与驱动的状态不同步，还是输入路径上的其他异常。现场没有采集原始 I²C 总线通信。

**最初的触发条件尚未确定。** 持续放电、合盖、开盖是可查到的时间线。没有在拔电前后连续采样，也没有把「只拔电」「只合盖」「两者一起」分开复现。无法定位手势失效的准确秒数，更不能由先后顺序推出因果。

## 设备与软件环境

| 项目 | 现场值 |
| --- | --- |
| 机器 | Lenovo 小新 Pro 14 IRH8（XiaoXinPro 14 IRH8，83AL） |
| 系统 | Ubuntu 24.04.3 LTS，x86_64，Linux `6.14.0-37-generic` |
| 桌面 | GNOME Shell `46.0-0ubuntu6~24.04.12`，Wayland |
| 输入库 | libinput `1.25.0-1ubuntu3.2` |
| 内置触控板 | Synaptics `06CB:CEF5`，I²C 设备名 `i2c-SYNACEF5:00` |
| 驱动层次 | I²C 设备绑定 `i2c_hid_acpi`，HID 子设备绑定 `hid-multitouch` |
| 其他指针来源 | 外接 2.4G 鼠标和 keyd 虚拟指针均存在，未纳入采样 |

## 时间线

以下为同一天的本机时间（UTC+8）。省略主机名、电池序列号和无关日志。电源状态来自 UPower 历史采样，开合盖来自 logind，挂起和重枚举来自内核日志。三者记录的是不同事件。

| 时间 | 可观测事实 | 如何解读 |
| --- | --- | --- |
| 11:26:21 | 开机时创建 Mouse 和 Touchpad 接口 | 两个接口从开机起就同时存在 |
| 11:56:58 → 15:03:14 | `PM: suspend entry (s2idle)` → `PM: suspend exit` | 本次启动有过系统挂起，这次挂起在下午已经结束 |
| 16:33 → 17:14 | libinput 丢弃过坐标跳变，随后提示日志限流 | 值得保留的早期线索，无法证明与晚间现象同源。限流后不能从沉默推断绝无异常 |
| 21:35:40 | 合盖 | 拔电附近至少有两轮开合盖 |
| 21:49:35 | 记录到 `discharging`，此后观测期内持续放电 | 这是电池状态的采样时刻，可能与物理拔插有时间差 |
| 21:49:49 | 开盖 | 开盖时已经有放电记录 |
| 21:50:23 → 22:04:49 | 再合盖、开盖 | 同期未见新的系统挂起、恢复或触控板重新枚举 |
| 约 22:15 | 在桌面核对偏好，指定双指点击方式并调低速度 | 双指滚动原本就开着，随后仍报告无法双指滚动 |
| 22:18:11 | 主动读取 HID 特性报告失败，内核记录 `-121` | 发生在排查时，晚于症状出现 |
| 紧接着 32 秒 | Mouse 相对位移 1,547 条，触点坐标 0 条 | 定位到触点在 evdev 层已缺失 |
| 22:21:05 → 22:21:06 | 单设备解绑再绑定，HID 实例由 `.0001` 变为 `.0004` | 内核确实重建了设备；旧的文件描述符不能继续用 |
| 重绑后首轮 45 秒 | 两个计数均为 0 | 无有效动作样本，无法判定成功或失败 |
| 随后 | 使用者反馈先是过慢，调整后希望再快一点，最终确认双指滚动、双指轻点右键都恢复 | 这是应用层验证 |
| 约 22:30 | 用仓库采样器补测 40 秒，触点峰值 2，双指 Y 方向有变化的帧数 724 | 独立验证多点坐标重新到达 evdev |

现场的 `/etc/systemd/logind.conf.d/lid-close.conf` 中，`HandleLidSwitch`、`HandleLidSwitchExternalPower`、`HandleLidSwitchDocked` 均为 `ignore`。这个配置和晚间没有系统挂起记录相符。它只说明 logind 的合盖处理策略，不能说明每个外设的电源状态。系统仍在运行时，设备内部状态也可能变化。

## 一块板，两个接口

以故障时的路径为例。`0018` 是 Linux 的 I²C 总线类型标识，后面是厂商 ID、产品 ID 和这次枚举的实例编号。

```text
i2c-SYNACEF5:00                                  i2c_hid_acpi
└── 0018:06CB:CEF5.0001                          hid-multitouch
    ├── input7  → event4   … Mouse              REL_X / REL_Y
    └── input8  → event5   … Touchpad           ABS_MT_SLOT / TRACKING_ID / POSITION_X,Y
```

Mouse 和 Touchpad 的 `Phys` 都是 `i2c-SYNACEF5:00`，udev 也把它们归进同一个 `LIBINPUT_DEVICE_GROUP`。外接鼠标走 USB，现场为 `event7`。如果只看系统光标、只看一个名字里有 Mouse 的节点，或者把所有指针事件混在一起，就无法知道位移来自哪件硬件。

### 为什么这三个症状一起发生

- **还能移动。** Mouse 提供 `REL_X` 和 `REL_Y`。只要有相对位移，桌面就能移动光标。Touchpad 这边的 `ID_INPUT_TOUCHPAD=1` 只说明系统将它识别成触控板，不能保证它正在发数据。参见 [Linux 输入事件定义](https://docs.kernel.org/6.14/input/event-codes.html)。
- **双指轻点和滚动一起消失。** 普通相对位移不包含每根手指的轨迹。libinput 要先判断有几根手指、什么时候落下和抬起、移动是否越过阈值，才能区分[轻点](https://wayland.freedesktop.org/libinput/doc/1.25.0/tapping.html)和[双指滚动](https://wayland.freedesktop.org/libinput/doc/1.25.0/scrolling.html)。两个手势共用了同一批丢失的数据。物理按下的[按手指数判断按键](https://wayland.freedesktop.org/libinput/doc/1.25.0/clickpad-softbuttons.html)也依赖手指数，但与轻点是两套判断。
- **速度变快。** 原本经过触控板手势处理的移动现在表现为相对位移。设备类别、位移单位和指针加速处理可能不同，触控板的 `speed` 也未必作用到这个 Mouse 接口。单凭手感不能推断 GNOME 改写了速度。没有测量相同物理距离下的像素位移，所以不能给出加速倍数。

## 为什么怀疑兼容鼠标模式

描述符说明设备支持什么。它不会直接告诉我们正在使用哪一种模式。核对本机 HID 路径后，可用以下命令读出描述符。星号只替代最后的实例编号。用 `readlink` 检查原始 HID 节点时也要核对父设备，不能假定它永远是 `hidraw0`。

```bash
readlink -f /sys/class/hidraw/hidraw*/device
od -An -tx1 -v /sys/bus/i2c/devices/i2c-SYNACEF5:00/0018:06CB:CEF5.*/report_descriptor
grep -E 'HIDIOCGFEATURE|HIDIOCSFEATURE' /usr/include/linux/hidraw.h
```

现场在 `report_descriptor` 里找到了这些片段。

| 字节片段（十六进制） | 含义 |
| --- | --- |
| `05 01 09 02 a1 01 85 02` | Generic Desktop / Mouse 应用集合，Report ID 2 |
| `05 0d 09 05 a1 01 85 03` | Digitizers / Touch Pad 应用集合，Report ID 3 |
| `05 0d 09 0e a1 01 85 04 … 09 52` | 配置集合，Report ID 4，Usage `0x52` 为 Input Mode |

按 [Precision Touchpad 配置集合规范](https://learn.microsoft.com/en-us/windows-hardware/design/component-guidelines/touchpad-configuration-collection)，模式值 `0` 表示鼠标集合，`3` 表示精确触控板集合。这里 **Report ID 4 是报告编号，0 或 3 才是模式值**。这份规范描述 HID 协议，机器运行的是 Linux。

现场确认了 `hidraw0` 的父设备和报告布局，再尝试读取特性报告。下面是当时读取部分的核心代码，`fd` 表示已核对过的文件描述符。请求号针对本机 x86_64 的 `HIDIOCGFEATURE(2)`。其他设备的编号、长度和字段布局可能完全不同。

```python
data = bytearray([4, 255])  # 第一个字节指定报告，第二个字节预留给返回值
n = fcntl.ioctl(fd, 0xc0024807, data)
if n == 2 and data[0] == 4:
    mode = data[1]
```

实际读取抛出 `OSError: [Errno 121] Remote I/O error`，同时出现了以下内核记录。

```text
i2c_hid_acpi i2c-SYNACEF5:00: failed to get a report from device: -121
```

当时的探测程序有一个条件分支，只有明确读回 `0` 才会尝试写 `3`。这次读操作就抛出了异常，**没有执行直接写模式的分支**。`-121` 说明这笔读取失败，不能当成读取到了 `0`，也不能证明合盖时已经发生了同样的 I/O 错误。仓库工具省去了这条依赖设备特性的探测路径。接口定义见 [HIDRAW 文档](https://docs.kernel.org/6.14/hid/hidraw.html)。

## 为什么重新绑定有机会恢复

对应上游 Linux v6.14 的源码路径如下。发行版可能带有补丁，这几处源码用于解释机制，现场没有对内核函数逐条追踪。

1. [驱动核心的 unbind_store 和 bind_store](https://github.com/torvalds/linux/blob/v6.14/drivers/base/bus.c#L218-L259) 按设备名找到目标，先解开驱动绑定，再尝试重新附加驱动。
2. 本机重新出现了新的 HID 子设备。上游 [mt_probe](https://github.com/torvalds/linux/blob/v6.14/drivers/hid/hid-multitouch.c#L1656-L1733) 会启动硬件，并在初始化末尾调用 `mt_set_modes`，请求正常延迟及完整上报。
3. [mt_need_to_apply_feature 与 mt_set_modes](https://github.com/torvalds/linux/blob/v6.14/drivers/hid/hid-multitouch.c#L1409-L1508) 会根据描述符中的字段准备输入模式、触点开关等配置并发送设置请求。这解释了为什么让驱动重新初始化有机会恢复报告。

这次重绑同时重建了传输、HID 和输入设备，上层也重新打开了节点。恢复后能证明整条路径重新工作，但单次重绑没有隔离出具体是哪一步起效。是否存在固件缺陷、内核回归或独立的电源管理问题，都还需要额外证据。

## 下次怎样缩小触发条件

先在正常状态记录一次基线，再在日常使用中分别观察「只拔电，保持开盖」「保持供电，合盖再开」「拔电后合盖再开」。每次保持同一内核和桌面配置，使用相同的单指和双指动作，记录电源、开合盖、是否真的挂起、设备实例以及前后事件计数。若复现，**在重绑之前**先取证。单次复现仍需重复对照，再决定是否需要针对特定内核或固件版本排查。

[接下来按层排查 →](diagnosis.md)
