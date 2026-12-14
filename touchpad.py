#!/usr/bin/env python3
"""检查并按需重新绑定 SYNACEF5:00。无第三方依赖，默认不写 sysfs。"""

import argparse
import contextlib
import fcntl
import os
from pathlib import Path
import select
import signal
import struct
import sys
import time
from dataclasses import dataclass, field

TARGET = "i2c-SYNACEF5:00"
DEVICE = Path("/sys/bus/i2c/devices") / TARGET
DRIVER = Path("/sys/bus/i2c/drivers/i2c_hid_acpi")
HID_DRIVER = Path("/sys/bus/hid/drivers/hid-multitouch")
PREFIX = "SYNACEF5:00 06CB:CEF5 "
ROLES = ("Mouse", "Touchpad")
EVENT = struct.Struct("@llHHi")  # Linux LP64 struct input_event
EV_SYN, EV_KEY, EV_REL, EV_ABS = 0, 1, 2, 3
SYN_REPORT, SYN_DROPPED = 0, 3
REL_X, REL_Y = 0, 1
MT_SLOT, MT_X, MT_Y, MT_TRACKING_ID = 47, 53, 54, 57
BTN_TOOL_DOUBLETAP = 333  # 表示两根手指，不是连续点击两次


def discover() -> dict[str, Path]:
    """只沿目标 I²C 设备的直接子树找两个 evdev 节点。"""
    if (DEVICE / "name").read_text().strip() != "SYNACEF5:00":
        raise RuntimeError("I²C 名称不匹配")
    if not (DEVICE / "driver").samefile(DRIVER):
        raise RuntimeError("当前驱动不是 i2c_hid_acpi")
    hids = list(DEVICE.glob("0018:06CB:CEF5.*"))
    if len(hids) != 1 or not (hids[0] / "driver").samefile(HID_DRIVER):
        raise RuntimeError("未找到唯一的 06CB:CEF5 hid-multitouch 实例")
    nodes = {}
    for node in hids[0].glob("input/input*/event[0-9]*"):
        name = (node.parent / "name").read_text().strip()
        role = name.removeprefix(PREFIX)
        if name != PREFIX + role or role not in ROLES or role in nodes:
            raise RuntimeError(f"发现意外或重复的输入接口：{name}")
        nodes[role] = node
    if set(nodes) != set(ROLES):
        raise RuntimeError("需要同一个 HID 实例的 Mouse 和 Touchpad 两个接口")
    return nodes


def describe(nodes):
    print(TARGET, "→", DRIVER.name, "→", nodes["Touchpad"].parents[2].name,
          "→", HID_DRIVER.name)
    for role in ROLES:
        print(f"{role:8} /dev/input/{nodes[role].name}")


@dataclass
class Counts:
    mouse_rel_xy: int = 0
    mt_xy: int = 0
    peak_contacts: int = 0
    two_finger_starts: int = 0
    two_finger_y_frames: int = 0
    slot: int = 0
    active: set[int] = field(default_factory=set)
    y_slots: set[int] = field(default_factory=set)

    def feed(self, role, kind, code, value):
        if kind == EV_SYN and code == SYN_DROPPED:
            raise RuntimeError("内核报告丢帧，统计无效。请重新采样")
        if role == "Mouse":
            if kind == EV_REL and code in (REL_X, REL_Y):
                self.mouse_rel_xy += 1
        elif kind == EV_ABS:
            if code == MT_SLOT:
                self.slot = value
            elif code == MT_TRACKING_ID:
                self.y_slots.discard(self.slot)
                if value >= 0:
                    self.active.add(self.slot)
                else:
                    self.active.discard(self.slot)
            elif code in (MT_X, MT_Y):
                self.mt_xy += 1
                if code == MT_Y:
                    self.y_slots.add(self.slot)
        elif kind == EV_KEY and code == BTN_TOOL_DOUBLETAP and value == 1:
            self.two_finger_starts += 1
        elif kind == EV_SYN and code == SYN_REPORT:
            # 一个同步帧中的多个槽位可能同时换人，必须在帧末统计。
            self.peak_contacts = max(self.peak_contacts, len(self.active))
            if len(self.active) == 2 and self.active & self.y_slots:
                self.two_finger_y_frames += 1
            self.y_slots.clear()

    def report(self):
        print(f"mouse_rel_xy={self.mouse_rel_xy} mt_xy={self.mt_xy} "
              f"peak_contacts={self.peak_contacts} "
              f"two_finger_starts={self.two_finger_starts} "
              f"two_finger_y_frames={self.two_finger_y_frames}")
        if self.peak_contacts >= 2:
            print("观察到多个触点。请在应用中单独确认滚动和右键。")
        elif self.mt_xy or self.peak_contacts or self.two_finger_starts:
            print("有触控数据，未观察到两个同时活动的槽位。请重复双指动作。")
        elif self.mouse_rel_xy:
            print("只看到相对移动。请确认采样期间操作的是内置触控板，并重复测试。")
        else:
            print("没有可判读的移动或触点数据。不能据此判断设备状态。")


def initial_slot(fd):
    # x86_64 Linux input.h: EVIOCGABS(ABS_MT_SLOT), EVIOCGMTSLOTS(len)
    info = fcntl.ioctl(fd, 0x80184540 + MT_SLOT, bytes(24))
    current, minimum, maximum, *_ = struct.unpack("6i", info)
    if minimum != 0 or not 0 <= current <= maximum < 64:
        raise RuntimeError("触点槽位范围异常")
    fmt = struct.Struct(f"I{maximum + 1}i")
    request = 0x8000450A | (fmt.size << 16)
    ids = fcntl.ioctl(fd, request, fmt.pack(MT_TRACKING_ID, *([-1] * (maximum + 1))))
    if any(track >= 0 for track in fmt.unpack(ids)[1:]):
        raise RuntimeError("请让手指离开触控板，再启动采样")
    return current


def sample(nodes, seconds):
    if EVENT.size != 24 or os.uname().machine != "x86_64":
        raise RuntimeError("采样器仅支持 x86_64 Linux 的 64 位 Python")
    with contextlib.ExitStack() as stack:
        devices = {}
        for role, node in nodes.items():
            path = Path("/dev/input") / node.name
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            expected = os.makedev(*map(int, (node / "dev").read_text().split(":")))
            # EVIOCGNAME(128)，防止重枚举期间编号被另一个设备复用。
            name = fcntl.ioctl(fd, 0x80804506, bytes(128)).split(b"\0")[0]
            if os.fstat(fd).st_rdev != expected or name != (PREFIX + role).encode():
                raise RuntimeError(f"{path} 身份发生变化，停止采样")
            devices[fd] = role
            if role == "Touchpad":
                counts = Counts(slot=initial_slot(fd))

        if os.geteuid() == 0:
            os.setgroups([])
            os.setgid(65534)
            os.setuid(65534)
        print(f"开始采样 {seconds} 秒。请单指移动，再双指上下滑动、双指轻点。", flush=True)
        end = time.monotonic() + seconds
        while (remaining := end - time.monotonic()) > 0:
            for fd in select.select(list(devices), [], [], remaining)[0]:
                data = os.read(fd, EVENT.size * 64)
                if not data or len(data) % EVENT.size:
                    raise RuntimeError("设备已断开或事件不完整，请重新采样")
                for _, _, kind, code, value in EVENT.iter_unpack(data):
                    counts.feed(devices[fd], kind, code, value)
        counts.report()


def ensure_bound():
    link = DEVICE / "driver"
    last_error = None
    for delay in (0.35, 0.8, 1.5):
        if link.exists():
            break
        time.sleep(delay)
        if not link.exists():
            try:
                (DRIVER / "bind").write_text(TARGET)
            except OSError as exc:
                last_error = exc
    if not link.exists():
        raise RuntimeError(f"重新绑定失败，设备仍未绑定。请参阅 docs/recovery.md。{last_error}")
    if not link.samefile(DRIVER):
        raise RuntimeError("设备已由其他驱动接管，停止操作")


def rebind(apply):
    describe(discover())
    if not apply:
        print(f"仅预览：将依次向 {DRIVER}/unbind 和 bind 写入 {TARGET}")
        return
    if os.geteuid() != 0:
        raise PermissionError("执行重绑需要管理员权限")
    if not all(os.access(DRIVER / name, os.W_OK) for name in ("unbind", "bind")):
        raise PermissionError("无法同时写入 unbind 和 bind，取消操作")
    print("正在重新绑定内置触控板…", flush=True)
    # 将常见中断推迟到完成 bind 尝试后，避免触控板停留在解绑状态。
    previous = signal.pthread_sigmask(signal.SIG_BLOCK,
                                      {signal.SIGINT, signal.SIGHUP, signal.SIGTERM})
    try:
        try:
            (DRIVER / "unbind").write_text(TARGET)
        finally:
            ensure_bound()
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)

    for _ in range(20):
        time.sleep(0.2)
        try:
            nodes = discover()
        except (OSError, RuntimeError) as exc:
            reason = str(exc)
            continue
        describe(nodes)
        print("两个输入接口已重新注册。请重新采样并在应用中验证手势。")
        return
    raise RuntimeError(f"I²C 驱动已绑定，未确认两个接口重新注册：{reason}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inspect", help="查看设备和当前节点")
    reader = commands.add_parser("sample", help="只读统计两条事件流")
    reader.add_argument("--seconds", type=int, default=20, help="采样秒数，1 到 120")
    reset = commands.add_parser("rebind", help="预览重新绑定", allow_abbrev=False)
    reset.add_argument("--apply", action="store_true", help="执行重绑，短暂断开内置触控板")
    args = parser.parse_args()
    if args.command == "rebind":
        rebind(args.apply)
    elif args.command == "sample":
        if not 1 <= args.seconds <= 120:
            parser.error("--seconds 必须在 1 到 120 之间")
        sample(discover(), args.seconds)
    else:
        describe(discover())


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as error:
        sys.exit(f"停止：{error}")
    except KeyboardInterrupt:
        sys.exit(130)
