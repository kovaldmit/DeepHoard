"""python -m unittest discover -s tests"""
import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

from deephoard import gpu

FULL = "76.50, 73, 1487, 4096, 36.43, Not Active, Active, NVIDIA GeForce RTX 3050, Laptop"


def answer(text, code=0):
    return SimpleNamespace(returncode=code, stdout=text)


class Sensors(unittest.TestCase):
    def test_line(self):
        d = gpu.parse(FULL, True)
        self.assertEqual((d["temp"], d["load"], d["used"], d["total"], d["power"]), (76.5, 73, 1487, 4096, 36.43))
        self.assertEqual((d["hot"], d["name"]), (True, "NVIDIA GeForce RTX 3050, Laptop"))

    def test_missing_sensors_are_not_zero(self):
        d = gpu.parse("[N/A], [Not Supported], 10, 4096, [Unknown Error], [N/A], [N/A], Card", True)
        self.assertEqual((d["temp"], d["load"], d["power"], d["hot"], d["used"]), (None, None, None, None, 10))
        self.assertIsNone(gpu.number("nan"))

    def test_reading(self):
        with mock.patch.object(gpu.shutil, "which", return_value="nvidia-smi"):
            asked = []

            def old_driver(cmd, **kw):
                asked.append(cmd)
                return answer("", 2) if "thermal" in cmd[1] else answer("50, 1, 2, 3, 4, Card\n60, 1, 2, 3, 4, Second\n")
            with mock.patch.dict(gpu.os.environ, {"CUDA_VISIBLE_DEVICES": "1,0"}):
                self.assertEqual((gpu.read(old_driver)["name"], asked[-1][-2:]), ("Card", ["-i", "1"]))
            self.assertIsNone(gpu.read(old_driver)["hot"])
            self.assertIsNone(gpu.read(lambda *a, **k: answer("")))
            self.assertIsNone(gpu.read(mock.Mock(side_effect=subprocess.TimeoutExpired("nvidia-smi", 10))))
        with mock.patch.object(gpu.shutil, "which", return_value=None):
            self.assertIsNone(gpu.read(lambda *a, **k: self.fail("asked")))


class Watching(unittest.TestCase):
    def setUp(self):
        self.t, self.asked, self.next = 1000.0, 0, {"temp": 50, "load": 10, "used": 5, "hot": False}

        def ask():
            self.asked += 1
            return self.next
        self.m = gpu.Monitor(ask, lambda: self.t)

    def test_one_question_for_many_pages(self):
        self.m.look()
        self.t += 5
        self.m.look()
        self.assertEqual(self.asked, 1)
        self.t += 5
        self.m.look()
        self.assertEqual(self.asked, 2)

    def test_last_hour(self):
        self.m.look()
        self.t, self.next = self.t + 1800, {"temp": 80, "load": None, "used": 9, "hot": True}
        d = self.m.state(False)
        self.assertEqual((d["state"], d["hour"]), ("ok", {"temp_max": 80, "load_avg": 10, "used_max": 9, "hot": True, "minutes": 30}))
        self.t, self.next = self.t + 3000, {"temp": 60, "load": 0, "used": 1, "hot": False}
        self.assertEqual(self.m.state(False)["hour"]["temp_max"], 80)
        self.t += 3000
        self.assertEqual(self.m.state(False)["hour"]["temp_max"], 60)

    def test_no_card(self):
        self.next = None
        self.assertEqual((self.m.state(True)["state"], self.m.state(False)["state"]), ("cpu", "none"))
        self.assertEqual(self.m.state(False)["hour"]["temp_max"], None)


if __name__ == "__main__":
    unittest.main()
