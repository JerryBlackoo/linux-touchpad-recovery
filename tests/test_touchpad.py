"""仅使用合成事件和临时目录，测试不会打开真实触控板。"""

import contextlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import touchpad as tp


class InputTests(unittest.TestCase):
    def setUp(self):
        self.c = tp.Counts()

    def touch(self, *events):
        for kind, code, value in events:
            self.c.feed("Touchpad", kind, code, value)
        self.c.feed("Touchpad", tp.EV_SYN, tp.SYN_REPORT, 0)

    def test_relative_motion_is_not_a_contact(self):
        for axis in (tp.REL_X, tp.REL_Y, 8):  # ignore REL_WHEEL
            self.c.feed("Mouse", tp.EV_REL, axis, 4)
        self.assertEqual(self.c.mouse_rel_xy, 2)
        self.assertEqual((self.c.mt_xy, self.c.peak_contacts), (0, 0))

    def test_two_y_updates_make_one_frame_and_slot_persists(self):
        self.touch((3, 57, 0), (3, 54, 400), (3, 47, 1), (3, 57, 1),
                   (3, 54, 420), (1, 333, 1))
        self.touch((3, 54, 402))  # still in slot 1
        self.touch((3, 57, -1), (3, 47, 0), (3, 54, 380), (1, 333, 0))
        self.assertEqual(self.c.active, {0})
        self.assertEqual(self.c.peak_contacts, 2)
        self.assertEqual(self.c.two_finger_starts, 1)
        self.assertEqual(self.c.two_finger_y_frames, 2)
        self.assertEqual(self.c.mt_xy, 4)

    def test_replacement_in_one_frame_is_not_two_fingers(self):
        self.touch((3, 57, 123))
        self.touch((3, 47, 1), (3, 57, 124), (3, 54, 9), (3, 47, 0), (3, 57, -1))
        self.assertEqual(self.c.peak_contacts, 1)
        self.assertEqual(self.c.two_finger_y_frames, 0)

    def test_dropped_report_invalidates_counts(self):
        with self.assertRaisesRegex(RuntimeError, "丢帧"):
            self.c.feed("Touchpad", 0, 3, 0)

    def test_empty_sample_is_inconclusive(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.c.report()
        self.assertIn("不能据此判断", out.getvalue())


class BindingTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        for attr in ("DEVICE", "DRIVER", "HID_DRIVER"):
            path = root / attr
            path.mkdir()
            stack.enter_context(patch.object(tp, attr, path))
        (tp.DEVICE / "name").write_text("SYNACEF5:00\n")
        self.link = tp.DEVICE / "driver"
        self.link.symlink_to(tp.DRIVER)
        self.hid = tp.DEVICE / "0018:06CB:CEF5.00AF"
        self.hid.mkdir()
        (self.hid / "driver").symlink_to(tp.HID_DRIVER)
        for i, role in enumerate(("Mouse", "Touchpad"), 41):
            node = self.hid / "input" / f"input{i}" / f"event{i}"
            node.mkdir(parents=True)
            (node.parent / "name").write_text(f"SYNACEF5:00 06CB:CEF5 {role}\n")
        for name in ("bind", "unbind"):
            (tp.DRIVER / name).touch()
        stack.enter_context(patch.object(tp.time, "sleep"))
        stack.enter_context(patch.object(tp.os, "geteuid", return_value=0))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def test_preview_with_new_numbers_leaves_binding_alone(self):
        self.assertEqual(tp.discover()["Touchpad"].name, "event42")
        tp.rebind(False)
        for name in ("bind", "unbind"):
            self.assertEqual((tp.DRIVER / name).read_bytes(), b"")

    def test_unknown_driver_is_rejected_before_unbind(self):
        self.link.unlink()
        self.link.symlink_to(tp.HID_DRIVER)
        with self.assertRaises(RuntimeError):
            tp.rebind(True)
        self.assertEqual((tp.DRIVER / "unbind").read_bytes(), b"")

    def test_ambiguous_device_is_rejected(self):
        (tp.DEVICE / "0018:06CB:CEF5.0002").mkdir()
        with self.assertRaises(RuntimeError):
            tp.rebind(True)
        self.assertEqual((tp.DRIVER / "unbind").read_bytes(), b"")

    def test_missing_bind_control_prevents_detach(self):
        (tp.DRIVER / "bind").unlink()
        with self.assertRaises(PermissionError):
            tp.rebind(True)
        self.assertEqual((tp.DRIVER / "unbind").read_bytes(), b"")

    def test_retry_after_transient_failure_and_find_new_instance(self):
        writes = []

        def sysfs_write(path, value):
            self.assertEqual(value, "i2c-SYNACEF5:00")
            writes.append(path.name)
            if path.name == "unbind":
                self.link.unlink()
            elif len(writes) == 2:
                raise OSError("busy")
            else:
                self.link.symlink_to(tp.DRIVER)
                self.hid.rename(tp.DEVICE / "0018:06CB:CEF5.00B0")

        with patch.object(Path, "write_text", sysfs_write):
            tp.rebind(True)
        self.assertEqual(writes, ["unbind", "bind", "bind"])
        self.assertTrue(self.link.exists())

    def test_error_after_detach_still_attempts_bind(self):
        def sysfs_write(path, value):
            if path.name == "unbind":
                self.link.unlink()
                raise OSError("interrupted")
            self.link.symlink_to(tp.DRIVER)

        with patch.object(Path, "write_text", sysfs_write):
            with self.assertRaisesRegex(OSError, "interrupted"):
                tp.rebind(True)
        self.assertTrue(self.link.exists())

    def test_failure_to_reattach_is_reported(self):
        self.link.unlink()
        with patch.object(Path, "write_text", side_effect=OSError("busy")) as write:
            with self.assertRaisesRegex(RuntimeError, "仍未绑定"):
                tp.ensure_bound()
        self.assertEqual(write.call_count, 3)
