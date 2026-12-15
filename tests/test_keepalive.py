"""在临时目录模拟 sysfs，不会访问或改写真实设备。"""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import keepalive as ka


class KeepaliveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        pci = root / "0000:00:15.0"
        controller = pci / "i2c_designware.0"
        self.power = controller / "power"
        self.power.mkdir(parents=True)
        (pci / "vendor").write_text("0x8086")
        (pci / "device").write_text("0x51e8")
        self.driver = root / "i2c_designware"
        self.driver.mkdir()
        (controller / "driver").symlink_to(self.driver)
        self.pad = controller / "i2c-7/i2c-SYNACEF5:00"
        interface = self.pad / "0018:06CB:CEF5.0042/input/input27"
        interface.mkdir(parents=True)
        self.name = interface / "name"
        self.name.write_text("SYNACEF5:00 06CB:CEF5 Touchpad")
        (self.pad / "name").write_text("SYNACEF5:00")
        (self.pad / "subsystem").symlink_to(root / "i2c")
        self.control = self.power / "control"
        self.control.write_text("auto\n")
        self.state = self.power / "runtime_status"
        self.state.write_text("active\n")
        for mock in [patch.object(ka, "PAD", self.pad),
                     patch.object(ka, "CONTROLLER", controller),
                     patch.object(ka.os, "geteuid", return_value=0),
                     patch.object(ka.time, "sleep")]:
            mock.start()
            self.addCleanup(mock.stop)

    def test_keep_awake_then_restore(self):
        ka.set_policy(ka.power_path(), "on")
        self.assertEqual(self.control.read_text().strip(), "on")
        self.name.unlink()
        ka.set_policy(ka.power_path(), "auto")
        self.assertEqual(self.control.read_text().strip(), "auto")

    def test_refuse_shared_adapter(self):
        other = self.pad.parent / "7-002a"
        other.mkdir()
        (other / "subsystem").symlink_to((self.pad / "subsystem").resolve())
        with self.assertRaises(RuntimeError):
            ka.set_policy(ka.power_path(), "on")
        self.assertEqual(self.control.read_text().strip(), "auto")

    def test_refuse_other_touchpad(self):
        self.name.write_text("other")
        with self.assertRaises(RuntimeError):
            ka.set_policy(ka.power_path(), "on")
        self.assertEqual(self.control.read_text().strip(), "auto")

    def test_timeout_rolls_back(self):
        self.state.write_text("suspended")
        with self.assertRaises(RuntimeError):
            ka.set_policy(ka.power_path(), "on")
        self.assertEqual(self.control.read_text().strip(), "auto")

    def test_unprivileged_read_and_rollback_when_unchanged(self):
        with patch.object(ka.os, "geteuid", return_value=1000):
            ka.set_policy(ka.power_path(), "auto")
            with self.assertRaises(PermissionError):
                ka.set_policy(ka.power_path(), "on")
        self.assertEqual(self.control.read_text().strip(), "auto")
