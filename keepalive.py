#!/usr/bin/python3 -I
"""Synaptics 06CB:CEF5 的 I²C 控制器保活实验。默认只查看状态。"""

import argparse
import os
from pathlib import Path
import re
import sys
import time

PAD = Path("/sys/bus/i2c/devices/i2c-SYNACEF5:00")
CONTROLLER = Path("/sys/bus/platform/devices/i2c_designware.0")


def power_path():
    """从物理触控板反查控制器，避免对错误的设备或共享总线改电源策略。"""
    pad = PAD.resolve(strict=True)
    adapter = pad.parent
    controller = adapter.parent
    if ((pad / "name").read_text().strip() != "SYNACEF5:00"
            or not re.fullmatch(r"i2c-\d+", adapter.name)
            or not controller.samefile(CONTROLLER)
            or (controller / "driver").resolve(strict=True).name != "i2c_designware"):
        raise RuntimeError("设备与预期的 I²C 控制器不匹配")
    pci = controller.parent
    if ((pci / "vendor").read_text().strip(), (pci / "device").read_text().strip()) != (
        "0x8086", "0x51e8"
    ):
        raise RuntimeError("上级 PCI 设备不是 Intel 8086:51e8")
    return controller / "power"


def check_target(power):
    # 只在开启前检查子设备。即使触控板接口掉线也应允许恢复 auto。
    pad = PAD.resolve(strict=True)
    clients = [p for p in pad.parent.iterdir() if (p / "subsystem").is_symlink()
               and (p / "subsystem").resolve().name == "i2c"]
    if clients != [pad] or pad.parent.parent != power.parent:
        raise RuntimeError("I²C 总线还有其他设备，取消保活")
    if not any(p.read_text().strip() == "SYNACEF5:00 06CB:CEF5 Touchpad"
               for p in pad.glob("0018:06CB:CEF5.*/input/input*/name")):
        raise RuntimeError("没有识别到指定的 06CB:CEF5 Touchpad")


def read(power, name):
    return (power / name).read_text().strip()


def status(power):
    print(power.parent)
    for key in ("control", "runtime_status", "autosuspend_delay_ms",
                "runtime_suspended_time", "runtime_active_time"):
        print(f"{key}={read(power, key)}")


def set_policy(power, policy):
    if policy not in ("auto", "on"):
        raise ValueError(policy)
    if policy == "on":
        check_target(power)
    before = read(power, "control")
    if before not in ("auto", "on"):
        raise RuntimeError(f"无法识别当前策略 {before!r}")
    if before == policy:
        if policy == "on" and read(power, "runtime_status") != "active":
            raise RuntimeError("策略已是 on，但控制器未处于 active，请检查驱动状态")
        return
    if os.geteuid() != 0:
        raise PermissionError("修改电源策略需要管理员权限，请用 sudo 执行")
    control = power / "control"
    try:
        control.write_text(policy + "\n")
        for _ in range(20):
            if read(power, "control") == policy:
                if policy == "auto" or read(power, "runtime_status") == "active":
                    return
            time.sleep(0.1)
        raise RuntimeError("控制器没有进入预期状态")
    except (OSError, RuntimeError, KeyboardInterrupt):
        if policy == "on" and read(power, "control") == "on":
            control.write_text(before + "\n")
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "on", "off"), nargs="?",
                        default="status", help="on 保活，off 恢复自动省电，status 查看")
    action = parser.parse_args().action
    power = power_path()
    if action == "status":
        check_target(power)
    else:
        set_policy(power, "on" if action == "on" else "auto")
    status(power)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as error:
        sys.exit(f"未完成：{error}")
