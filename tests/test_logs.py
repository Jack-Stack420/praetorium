"""Tests of the daily logs' rows and what History makes of them:   python tests\\test_logs.py

Made-up readings with made-up times in a temporary folder; no window, no model, nothing is measured.
"""
import csv
import datetime as dt
import os
import random
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)
sys.dont_write_bytecode = True

from hub import history  # noqa: E402
from hub.core import HubCore  # noqa: E402
from hub.dailycsv import SPARSE, DailyCsv, highest  # noqa: E402
from hub.gpu import GpuMonitor  # noqa: E402
from hub.hardware import HardwareMonitor  # noqa: E402
from hub.runner import IDLE, READY, STARTING  # noqa: E402
from hub.sampler import Monitor, holds_model  # noqa: E402

DAY = dt.date(2026, 3, 10)
START = dt.datetime(2026, 3, 10, 10).timestamp()


class Logs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="hub-logs-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def log(self, values, detailed=lambda i: False, start=START, close=True, **kw):
        """Offers a row a second with these values; returns [(second, value)] of the rows written."""
        log = DailyCsv(self.dir, "x", ["time", "v"], **kw)
        for i, v in enumerate(values):
            log.detailed = lambda: detailed(i)
            t = start + i
            log.write(t, lambda: [dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S"), v])
        if close:
            log.close()
            log = None
        found = []
        for name in sorted(os.listdir(self.dir)):
            with open(os.path.join(self.dir, name), encoding="utf-8", newline="") as f:
                found += [(round(history.seconds(r["time"]) - start), r["v"]) for r in csv.DictReader(f)]
        if log:
            log.close()
        return found


class Rows(Logs):
    def test_every_row_with_a_model_and_unless_told_otherwise(self):
        self.assertEqual(len(self.log(range(100), lambda i: True)), 100)
        self.assertTrue(DailyCsv(self.dir, "y", ["time"]).detailed())

    def test_one_in_ten_without_and_the_last_reading(self):
        self.assertEqual([i for i, _ in self.log([1] * 36)], [0, 10, 20, 30, 35])

    def test_a_row_without_a_model_is_on_the_drive_at_once(self):
        self.assertEqual([i for i, _ in self.log([1] * 25, close=False)], [0, 10, 20])

    def test_a_model_starts_and_stops(self):
        found = [i for i, _ in self.log([1] * 60, lambda i: 17 <= i < 40)]
        self.assertEqual(found, [0, 10, 16, *range(17, 40), 40, 50, 59])  # 16: how things were just before

    def test_a_new_high_is_written_with_the_row_before_it(self):
        values = [5] * 40
        values[14], values[25] = 90, 80  # 80 isn't a new high
        self.assertEqual([i for i, _ in self.log(values, highs={"v": 0})], [0, 10, 13, 14, 24, 34, 39])
        self.assertEqual(highest("Temperature #1:29;Temperature #2:55.5"), 55.5)
        self.assertEqual((highest("41"), highest(""), highest("a:;b:x")), (41, None, None))

    def test_midnight_and_sleep(self):
        night = dt.datetime(2026, 3, 11).timestamp()
        self.assertEqual([i for i, _ in self.log([1] * 30, start=night - 14)], [0, 10, 13, 14, 24, 29])
        log = DailyCsv(self.dir, "z", ["time"])
        log.detailed = lambda: False
        for t in (0, 1, 2, 3, 5000, 5001):  # the PC slept: how long it ran until then is kept
            log.write(START + t, lambda: [t])
        log.close()
        with open(log.path) as f:
            self.assertEqual(f.read().split(), ["time", "0", "3", "5000", "5001"])

    def test_the_clock_set_back(self):
        log = DailyCsv(self.dir, "z", ["time"])
        log.detailed = lambda: False
        for t in (100, 101, 40, 41):
            log.write(START + t, lambda: [t])
        self.assertEqual(log.rows, 2)
        log.close()

    def test_a_file_that_cannot_be_opened_is_tried_again(self):
        log = DailyCsv(self.dir, "z", ["time"])
        log.detailed = lambda: False
        with mock.patch("builtins.open", side_effect=PermissionError), self.assertRaises(PermissionError):
            log.write(START, lambda: [0])
        log.write(START + 1, lambda: [1])
        log.close()
        with open(log.path) as f:
            self.assertEqual(f.read().split(), ["time", "1"])


class WhenDetailed(unittest.TestCase):
    def row(self, name, vram=0, ram=50, llm=True):
        return {"pid": 1, "name": name, "cli": False, "llm": llm, "vram": vram, "shared": 0, "ram": ram}

    def test_what_holds_a_model(self):
        for name in ("llama-server", "Ollama runner"):
            self.assertTrue(holds_model(self.row(name)))  # from its first moment
        self.assertFalse(holds_model(self.row("ollama", ram=200)))  # the service alone
        self.assertFalse(holds_model(self.row("LM Studio", vram=100, ram=600)))
        self.assertTrue(holds_model(self.row("LM Studio", vram=4000)))
        self.assertFalse(holds_model(self.row("game", vram=6000, llm=False)))

    def test_the_monitor_says_whether_one_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            m = Monitor(sampler=object(), log_dir=folder)
            self.assertIsNone(m.model_running)
            for rows, runs in (([self.row("ollama")], False), ([self.row("ollama"), self.row("Ollama runner")], True)):
                m.record(START, {"gpu_ded": 1, "gpu_sh": 0, "ram_used": 1, "ram_total": 2, "procs": rows})
                self.assertIs(m.model_running, runs)
            m.csv.close()

    def test_the_core_joins_it_with_its_own_runner(self):
        for state, seen, full in ((IDLE, False, False), (IDLE, True, True), (IDLE, None, True), (STARTING, False, True),
                                  (READY, False, True)):
            core = types.SimpleNamespace(runner=types.SimpleNamespace(state=state),
                                         monitor=types.SimpleNamespace(model_running=seen))
            self.assertIs(HubCore.model_running(core), full)


class LiveReadings(Logs):
    def test_charts_and_alerts_get_every_reading(self):
        class Reader:
            def __init__(self):
                self.temp = 50

            def read(self):
                self.temp += 1
                return {"temp": self.temp, "power": 1, "gfx": 1, "mem": 1, "fan": 1, "util": 1, "reasons": 0}

        gpu = GpuMonitor(reader=Reader, log_dir=self.dir)
        gpu.csv.detailed = lambda: False
        gpu.csv._highs = []
        with mock.patch.object(gpu.alert, "update", return_value=None) as alert:
            for i in range(30):
                gpu.step(START + i)
        self.assertEqual((len(gpu.points), alert.call_count, gpu.csv.rows), (30, 30, 3))
        gpu.csv.close()


class InHistory(Logs):
    """The same made-up day logged a row a second and as it is now, added up by History."""

    def day(self, thin, model=lambda i: 3000 <= i < 4807 or 9000 <= i < 9003):
        folder = tempfile.mkdtemp(dir=self.dir)
        memory = Monitor(sampler=object(), log_dir=folder).csv
        gpu = GpuMonitor(log_dir=folder).csv
        hardware = HardwareMonitor(source=object(), log_dir=folder)
        rnd = random.Random(7)
        logs = {memory: {}, gpu: {}, hardware.csv: {}, hardware.sensor_csv: {}}
        for i in range(14400):
            if 6000 <= i < 7000:  # closed for a while
                continue
            busy = model(i)
            cpu = min(100, rnd.expovariate(1 / 6) + (40 if busy else 0))
            now = {"model_processes": "ollama;Ollama runner" if busy else "ollama",
                   "gpu_vram_used_mb": 5000 if busy else 700, "util_pct": round(cpu), "temp_c": 40 + round(cpu / 5),
                   "cpu_pct": round(cpu, 1), "ram_used_mb": 9000 + i // 10, "ram_available_mb": 23000 - i // 10,
                   "disk0_busy_pct": round(100 * rnd.random() ** 8, 1), "cpu_package_c": 45 + round(cpu / 4, 1),
                   "board_c": f"Temperature #1:30;Temperature #2:{35 + round(cpu / 10)}"}
            for log in logs:
                log.detailed = lambda: busy or not thin
                log.write(START + i, lambda: [dt.datetime.fromtimestamp(START + i).strftime("%Y-%m-%d %H:%M:%S")]
                          + [now.get(c, "") for c in log.columns[1:]])
        for log in logs:
            log.close()
        size = sum(os.path.getsize(os.path.join(folder, n)) for n in os.listdir(folder))
        return history.add_up(DAY, folder, profiles_path="", readers=[], now=START + 86400), size

    def test_totals_and_averages_stay_right(self):
        (full, before), (thin, after) = self.day(False), self.day(True)
        self.assertLess(after, before / 4)  # half an hour of it with a model
        self.assertEqual(full["hub_open_s"], 13400 + 4)  # the pause counts 5 seconds
        self.assertAlmostEqual(thin["hub_open_s"], full["hub_open_s"], delta=2)
        [a], [b] = full["models"], thin["models"]
        self.assertEqual((a["loaded_s"], b["loaded_s"]), (1807 + 3, 1807 + 3))
        self.assertEqual(full["hardware"]["temps"], thin["hardware"]["temps"])
        for key in ("cpu_pct", "gpu_pct", "ram_used_mb", "vram_used_mb"):
            a, b = full["hardware"][key], thin["hardware"][key]
            self.assertAlmostEqual(b["avg"], a["avg"], delta=0.05 * a["avg"], msg=key)
            self.assertAlmostEqual(b["max"], a["max"], delta=50 if key.endswith("_mb") else 0, msg=key)
            self.assertAlmostEqual(b["n"], a["n"], delta=2)  # so old and new days weigh the same over 7 or 30 days
        a, b = (x["hardware"]["disk_busy_pct"]["0"] for x in (full, thin))
        self.assertAlmostEqual(b["avg"], a["avg"], delta=1.5)
        self.assertEqual(b["max"], a["max"])

    def test_counting_rows_would_have_been_wrong(self):
        """The averages need the times: most rows of a day are those with a model."""
        thin, _ = self.day(True)
        vram = thin["hardware"]["vram_used_mb"]["avg"]
        self.assertAlmostEqual(vram, 700 + 4300 * 1810 / 13400, delta=10)

    def test_the_seconds_a_row_stands_for(self):
        for before, t, seconds in ((None, 5, 1), (4, 5, 1), (5, 5, 0), (9, 5, 0), (0, SPARSE + 2, SPARSE + 2), (0, 60, 5)):
            self.assertEqual(history.stands_for(before, t), seconds)
        self.assertEqual(history.stands_for(0, 10, history.GAP), 5)  # with a model there is a row a second


if __name__ == "__main__":
    unittest.main()
