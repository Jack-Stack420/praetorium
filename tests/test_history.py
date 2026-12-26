"""Tests of hub\\history.py:   python tests\\test_history.py

hub\\ is copied to a temporary folder and run from there, and every log is a small fake one written
into a temporary folder: the real logs are never read.
"""
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import time
import tkinter as tk
import types
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = tempfile.mkdtemp(prefix="hub-history-")
shutil.copytree(os.path.join(PROJECT, "hub"), os.path.join(WORK, "hub"), ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, WORK)
sys.dont_write_bytecode = True

from hub import history  # noqa: E402
from hub.agents import CSV_COLUMNS as RUNS, CSV_NAME, AgentMonitor  # noqa: E402
from hub.claude_logs import ClaudeLogs  # noqa: E402
from hub.codex_logs import CodexLogs  # noqa: E402
from hub.gpu import CSV_COLUMNS as GPU  # noqa: E402
from hub.hardware import CSV_COLUMNS as HARDWARE, SENSOR_CSV_COLUMNS as SENSORS  # noqa: E402
from hub.machine import Machine  # noqa: E402
from hub.sampler import CSV_COLUMNS as MEMORY  # noqa: E402
from hub.system import LINUX  # noqa: E402
from hub.traffic import CSV_COLUMNS as REQUESTS  # noqa: E402
from hub.views import history as view  # noqa: E402

APP = types.SimpleNamespace(core=types.SimpleNamespace(machine=Machine()))

DAY = dt.date(2026, 3, 10)
history.agent_readers = lambda: []  # the real agent logs are never read; tests pass their own readers


def tearDownModule():
    shutil.rmtree(WORK, ignore_errors=True)


class Logs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=WORK)

    def write(self, name, columns, rows, tail=""):
        """rows: dicts; a column left out is empty."""
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(",".join(columns) + "\r\n")
            for row in rows:
                f.write(",".join(str(row.get(c, "")) for c in columns) + "\r\n")
            f.write(tail)
        return path

    def day_file(self, kind, columns, rows, day=DAY, **kw):
        return self.write(f"hub-{kind}-{day}.csv", columns, rows, **kw)


class Reading(Logs):
    def test_lines_across_pieces_and_a_half_written_last_line(self):
        path = self.write("a.csv", ["time", "x"], [{"time": f"t{i}", "x": i} for i in range(50)], tail="t50,5")
        pauses = []
        before, history.CHUNK = history.CHUNK, 7
        try:
            found = list(history.rows(path, lambda: pauses.append(1)))
        finally:
            history.CHUNK = before
        self.assertEqual([r["x"] for r in found], [str(i) for i in range(50)])
        self.assertGreater(len(pauses), 10)

    def test_a_byte_order_mark_is_not_part_of_the_first_heading(self):
        path = self.write("a.csv", [chr(0xFEFF) + "time", "x"], [{"x": 1}])
        self.assertEqual(list(history.rows(path)), [{"time": "", "x": "1"}])

    def test_missing_file_and_bad_lines(self):
        self.assertEqual(list(history.rows(os.path.join(self.dir, "none.csv"))), [])
        self.day_file("gpu", GPU, [{"time": "garbage", "temp_c": 99}, {"time": f"{DAY} 10:00:00", "temp_c": "x"},
                                   {"time": f"{DAY} 10:00:01", "temp_c": "nan"},
                                   {"time": f"{DAY} 10:00:02", "temp_c": 41, "util_pct": 10}],
                      tail="a,b,c,d,e,f,g,h,i,j,k\r\n\x00\x00\r\n")
        hw = history.hardware(self.dir, DAY, [])
        self.assertEqual(hw["temps"]["gpu_c"], 41)
        self.assertEqual(hw["gpu_pct"], {"avg": 10, "max": 10, "n": 1})


class Hardware(Logs):
    def test_nothing_recorded_is_none_never_zero(self):
        result = history.add_up(DAY, self.dir, profiles_path="")
        self.assertIsNone(result["hub_open_s"])
        self.assertIsNone(result["traffic"])
        self.assertIsNone(result["models"])
        hw = result["hardware"]
        self.assertIsNone(hw["cpu_pct"])
        self.assertEqual(hw["disk_busy_pct"], {})
        self.assertEqual(set(hw["temps"].values()), {None})
        self.assertIn("not recorded", history.describe(result))

    def test_hub_open_counts_a_gap_as_5_seconds_at_most(self):
        times = ["10:00:00", "10:00:01", "10:00:02", "11:00:00", "11:00:01"]
        self.day_file("memory", MEMORY, [{"time": f"{DAY} {t}", "gpu_vram_used_mb": 1000} for t in times])
        result = history.add_up(DAY, self.dir, profiles_path="")
        self.assertEqual(result["hub_open_s"], 1 + 1 + 1 + 5 + 1)
        self.assertEqual(result["hardware"]["vram_used_mb"], {"avg": 1000, "max": 1000, "n": 5})

    def test_older_memory_log_without_the_last_column(self):
        self.day_file("memory", MEMORY[:-1], [{"time": f"{DAY} 10:00:00", "model_processes": "llama-server"}])
        self.assertEqual(history.memory_samples(self.dir, DAY)[0][2], {"llama-server"})

    def test_average_highest_and_temperatures(self):
        self.day_file("hardware", HARDWARE, [
            {"time": f"{DAY} 10:00:00", "cpu_pct": 10, "ram_used_mb": 8000, "ram_available_mb": 24000,
             "disk0_busy_pct": 0},
            {"time": f"{DAY} 10:00:01", "cpu_pct": 30, "ram_used_mb": 10000, "ram_available_mb": 22000,
             "disk0_busy_pct": 50}])
        self.day_file("sensors", SENSORS, [
            {"time": f"{DAY} 10:00:00", "cpu_package_c": 50, "ram_stick_c": "1:30.75;3:41.5",
             "board_c": "Temperature #1:29;Temperature #2:55", "disk0_c": 38},
            {"time": f"{DAY} 10:00:01", "cpu_package_c": 61, "cpu_hottest_core_c": 70, "ram_stick_c": "1:33"}])
        hw = history.hardware(self.dir, DAY, [])
        self.assertEqual(hw["cpu_pct"], {"avg": 20, "max": 30, "n": 2})
        self.assertEqual(hw["ram_used_mb"]["max"], 10000)
        self.assertEqual(hw["ram_total_mb"], 32000)
        self.assertEqual(list(hw["disk_busy_pct"]), ["0"])
        self.assertEqual(hw["disk_busy_pct"]["0"]["avg"], 25)
        self.assertEqual((hw["temps"]["cpu_package_c"], hw["temps"]["cpu_hottest_core_c"]), (61, 70))
        self.assertEqual((hw["temps"]["ram_stick_c"], hw["temps"]["board_c"]), (41.5, 55))
        self.assertEqual((hw["temps"]["disk0_c"], hw["temps"]["disk1_c"]), (38, None))

    def test_only_rows_of_the_day(self):
        self.day_file("gpu", GPU, [{"time": "2026-03-09 23:59:59", "temp_c": 90},
                                   {"time": f"{DAY} 00:00:00", "temp_c": 40},
                                   {"time": "2026-03-11 00:00:00", "temp_c": 95}])
        self.assertEqual(history.hardware(self.dir, DAY, [])["temps"]["gpu_c"], 40)


class Traffic(Logs):
    def row(self, time, program="Chrome", status="ok"):
        return {"time": time, "server": "llama.cpp", "model": "m", "program": program, "status": status}

    def test_counts_programs_and_midnight(self):
        self.day_file("requests", REQUESTS, [
            self.row(f"{DAY} 10:00:00"), self.row(f"{DAY} 10:01:00", "curl + Chrome", "cancelled"),
            self.row(f"{DAY} 10:02:00", "", "error 500"), self.row(f"{DAY} 10:03:00", status="truncated"),
            self.row("2026-03-09 23:59:00")])  # written after midnight, started the day before
        next_day = DAY + dt.timedelta(days=1)
        self.day_file("requests", REQUESTS, [self.row(f"{DAY} 23:59:30", status="cut off"),
                                             self.row(f"{next_day} 00:00:05")], day=next_day)
        t = history.add_up(DAY, self.dir, profiles_path="")["traffic"]
        self.assertEqual((t["requests"], t["cancelled"], t["failed"]), (5, 1, 2))
        self.assertEqual(t["programs"], {"Chrome": 4, "curl": 1, "unknown": 1})
        before = history.add_up(DAY - dt.timedelta(days=1), self.dir, profiles_path="")["traffic"]
        self.assertEqual(before["requests"], 1)


class Models(Logs):
    GEMMA, QWEN = "org/gemma-GGUF:Q4", "someone/qwen:8b"

    def profiles(self, qwen_tuning=()):
        path = os.path.join(self.dir, "profiles.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"profiles": [
                {"name": "Gemma (tuned)", "kind": "llama", "model": self.GEMMA, "tuning": []},
                {"name": "Qwen", "kind": "ollama", "model": self.QWEN, "tuning": list(qwen_tuning)}]}, f)
        return path

    def loaded(self, first, count, process, day=DAY):
        """`count` one-second memory rows from the time `first` on."""
        t = dt.datetime.fromisoformat(f"{day} {first}")
        return [{"time": f"{t + dt.timedelta(seconds=i):%Y-%m-%d %H:%M:%S}", "model_processes": process}
                for i in range(count)]

    def server_log(self, name, command, last="1.40.000.000"):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            f.write(f"> {command}\n\n0.00.100.000 I start\nchat text\n999.00.000.000 of it\n{last} I srv idle\n")

    def request(self, time, server, model, seconds, tokens="", speed=""):
        return {"time": time, "server": server, "model": model, "duration_s": seconds, "reply_tokens": tokens,
                "write_tps": speed, "status": "ok"}

    def add_up(self, path, day=DAY):
        return history.add_up(day, self.dir, profiles_path=path)["models"]

    def test_llama_run_named_by_its_server_log(self):
        self.day_file("memory", MEMORY, self.loaded("10:00:00", 100, "llama-server"))
        self.server_log("server-gemma-tuned-20260310-100000.log",
                        rf"C:\Some Folder\llama-server.EXE -hf {self.GEMMA} -ngl 99 --port 9931")
        self.day_file("requests", REQUESTS, [self.request(f"{DAY} 10:00:10", "llama.cpp", self.GEMMA, 10, 100, 25),
                                             self.request(f"{DAY} 10:00:30", "llama.cpp", self.GEMMA, 30, 300, 15)])
        [m] = self.add_up(self.profiles())
        self.assertEqual((m["name"], m["server"], m["loaded_s"], m["answering_s"]),
                         ("Gemma (tuned)", "llama.cpp", 100, 40))
        self.assertEqual((m["write_tps"], m["from_run_record"]), (16.7, False))  # 400 tokens in 24 s

    def test_an_idle_server_that_stops_writing_keeps_its_name(self):
        self.day_file("memory", MEMORY, self.loaded("10:00:00", 600, "llama-server")
                      + self.loaded("11:00:00", 20, "llama-server"))  # a later one with no log
        self.server_log("server-gemma-tuned-20260310-100000.log", f"llama-server -hf {self.GEMMA}",
                        last="0.40.000.000")
        found = {m["name"]: m["loaded_s"] for m in self.add_up(self.profiles())}
        self.assertEqual(found, {"Gemma (tuned)": 600, "name not recorded": 24})

    def test_a_newer_log_takes_over_within_one_stretch(self):
        self.day_file("memory", MEMORY, self.loaded("10:00:00", 200, "llama-server"))
        self.server_log("server-gemma-tuned-20260310-100000.log", f"llama-server -hf {self.GEMMA}")
        self.server_log("server-other-20260310-100200.log", "llama-server -hf org/other:Q4")
        found = {m["name"]: m["loaded_s"] for m in self.add_up(self.profiles())}
        self.assertEqual(found, {"Gemma (tuned)": 115, "org/other:Q4": 85})

    def test_model_file_with_a_space_and_only_real_time_stamps(self):
        self.server_log("server-gone-20260310-100000.log", r"llama-server -m C:\My Models\a b.gguf -ngl 1")
        [log] = history.server_logs(self.dir, DAY)
        self.assertEqual(log[2], r"C:\My Models\a b.gguf")
        self.assertEqual(round(log[1] - log[0]), 100)

    def test_ollama_named_by_its_tuning_line_with_speed_from_it(self):
        self.day_file("memory", MEMORY, self.loaded("12:00:00", 120, "Ollama runner"))
        path = self.profiles([{"date": f"{DAY} 12:02", "note": "ran 2 min", "write_tps": 70.0}])
        [m] = self.add_up(path)
        self.assertEqual((m["name"], m["loaded_s"], m["answering_s"]), ("Qwen", 120, None))
        self.assertEqual((m["write_tps"], m["from_run_record"]), (70.0, True))

    def test_ollama_named_by_a_request_else_not_recorded(self):
        rows = self.loaded("12:00:00", 60, "Ollama runner") + self.loaded("14:00:00", 30, "Ollama runner")
        self.day_file("memory", MEMORY, rows)
        self.day_file("requests", REQUESTS, [self.request(f"{DAY} 12:00:50", "Ollama", "other:latest", 2),
                                             self.request(f"{DAY} 14:00:05", "Ollama", "unknown (sha256-ab)", 1)])
        found = {m["name"]: m for m in self.add_up(self.profiles())}
        self.assertEqual(found["other:latest"]["loaded_s"], 60)
        unnamed = found["name not recorded"]
        self.assertEqual((unnamed["loaded_s"], unnamed["answering_s"]), (34, 1))  # the gap before it: 5 s

    def test_other_process_names_are_not_a_loaded_model(self):
        self.day_file("memory", MEMORY, self.loaded("10:00:00", 50, "ollama app")
                      + self.loaded("11:00:00", 5, "ollama;ollama CLI"))
        self.assertIsNone(self.add_up(self.profiles()))

    def test_both_servers_in_one_sample(self):
        self.day_file("memory", MEMORY, self.loaded("10:00:00", 10, "Ollama runner;llama-server;ollama app"))
        self.assertEqual(sorted((m["server"], m["loaded_s"]) for m in self.add_up(self.profiles())),
                         [("Ollama", 10), ("llama.cpp", 10)])

    def test_across_midnight(self):
        before = DAY - dt.timedelta(days=1)
        self.day_file("memory", MEMORY, self.loaded("23:59:30", 30, "llama-server", before), day=before)
        self.day_file("memory", MEMORY, self.loaded("00:00:00", 45, "llama-server"))
        self.server_log("server-gemma-tuned-20260309-235930.log", f"llama-server -hf {self.GEMMA}",
                        last="1.15.000.000")
        # written when it ended, in the new day's file
        self.day_file("requests", REQUESTS, [self.request(f"{before} 23:59:50", "llama.cpp", self.GEMMA, 25, 50, 10)])
        path = self.profiles()
        [first], [second] = self.add_up(path, before), self.add_up(path)
        self.assertEqual((first["loaded_s"], first["answering_s"], first["write_tps"]), (30, 10, 10.0))
        self.assertEqual((second["loaded_s"], second["answering_s"], second["write_tps"]), (45, 15, None))
        self.assertEqual(second["name"], "Gemma (tuned)")

    def test_missing_or_damaged_profiles_are_not_written(self):
        path = os.path.join(self.dir, "profiles.json")
        self.assertEqual(history.read_profiles(path), [])
        self.assertFalse(os.path.exists(path))
        with open(path, "w") as f:
            f.write("{")
        self.assertEqual(history.read_profiles(path), [])


class Agents(Logs):
    NOW = dt.datetime(2026, 3, 12, 12).timestamp()

    def setUp(self):
        super().setUp()
        self.claude, self.codex = os.path.join(self.dir, "claude"), os.path.join(self.dir, "codex")

    def readers(self):
        return [ClaudeLogs(self.claude, alive=lambda *a: False), CodexLogs(self.codex, running=lambda: False)]

    def iso(self, time, day=DAY):
        return dt.datetime.fromisoformat(f"{day} {time}").astimezone().isoformat()

    def claude_log(self, session, *runs, day=DAY):
        """runs: (start, end, output tokens). Written as a prompt and a final reply each."""
        folder = os.path.join(self.claude, "projects", "p")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{session}.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for i, (start, end, tokens) in enumerate(runs):
                for record in (
                        {"type": "user", "timestamp": self.iso(start, day), "sessionId": session,
                         "message": {"content": "SECRET PROMPT"}},
                        {"type": "assistant", "timestamp": self.iso(end, day), "sessionId": session,
                         "message": {"id": f"{session}-{i}", "stop_reason": "end_turn",
                                     "usage": {"input_tokens": 1, "output_tokens": tokens}}}):
                    f.write(json.dumps(record) + "\n")
        return path

    def codex_log(self, session, start, end):
        folder = os.path.join(self.codex, "sessions", "2026", "03", "10")
        os.makedirs(folder, exist_ok=True)
        records = [{"type": "session_meta", "payload": {"id": session}}] + [
            {"type": "event_msg", "timestamp": self.iso(at), "payload": {"type": kind}}
            for at, kind in ((start, "task_started"), (end, "task_complete"))]
        with open(os.path.join(folder, f"rollout-{session}.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r, separators=(",", ":")) + "\n" for r in records)

    def csv(self, *rows):
        """rows: (agent, session, start, end, seconds, output tokens)."""
        self.write(CSV_NAME, RUNS, [
            {"agent": a, "session": s, "started": f"{DAY} {start}", "ended": f"{DAY} {end}", "duration_s": took,
             "input_tokens": 1 if tokens else 0, "cache_write_tokens": 0, "cache_read_tokens": 0,
             "output_tokens": tokens} for a, s, start, end, took, tokens in rows])

    def add_up(self, day=DAY, now=NOW):
        return history.add_up(day, self.dir, profiles_path="", readers=self.readers(), now=now)

    def test_a_run_in_both_is_counted_once_and_gaps_are_filled(self):
        self.csv(("Claude Code", "s1", "10:00:00", "10:01:00", 60.0, 5))
        self.claude_log("s1", ("10:00:00.700", "10:01:00", 5), ("11:00:00", "11:00:30", 7))
        result = self.add_up()
        self.assertEqual(result["agents"], {"Claude Code": {
            "runs": 2, "from_hub_list": 1, "from_agent_logs": 1, "input": 2, "cache_write": 0,
            "cache_read": 0, "output": 12}})
        self.assertNotIn("SECRET", json.dumps(result))

    def test_repeats_merged_and_empty_runs_skipped(self):
        empty = ("Codex", "x", "00:46:08", "00:46:08", 0.0, 0)
        self.csv(empty, empty, ("Codex", "y", "09:00:00", "09:00:10", 10.0, 3),
                 ("Codex", "y", "09:00:00", "09:00:20", 20.0, 4), ("Codex", "z", "09:30:00", "09:30:00", 0.0, 2),
                 ("Codex", "w", "09:40:00", "09:40:09", 9.0, 0))
        self.codex_log("copied", "00:46:09", "00:46:09")  # the same kind of empty run, from the logs
        result = self.add_up()
        a = result["agents"]["Codex"]
        self.assertEqual((a["runs"], a["from_agent_logs"], a["output"]), (3, 0, 6))  # y, z, w
        self.assertEqual(result["agent_notes"], {"empty_rows_skipped": 2, "repeats_merged": 1, "unread": []})

    def test_a_run_belongs_to_the_day_it_ended(self):
        before = DAY - dt.timedelta(days=1)
        path = self.claude_log("s1", ("23:59:00", "23:59:30", 1), day=before)
        with open(path, "a", encoding="utf-8") as f:
            for kind, time_, day, message in (
                    ("user", "23:59:50", before, {"content": "q"}),
                    ("assistant", "00:00:20", DAY, {"id": "late", "stop_reason": "end_turn",
                                                    "usage": {"output_tokens": 9}})):
                f.write(json.dumps({"type": kind, "timestamp": self.iso(time_, day), "sessionId": "s1",
                                    "message": message}) + "\n")
        self.assertEqual(self.add_up(before)["agents"]["Claude Code"]["output"], 1)
        self.assertEqual(self.add_up()["agents"]["Claude Code"]["output"], 9)

    def test_looks_back_31_days_at_most_and_the_agents_tab_still_7(self):
        self.claude_log("s1", ("10:00:00", "10:00:30", 5))
        later = dt.datetime.combine(DAY, dt.time(12))
        for days, found in ((20, True), (40, False)):
            self.assertEqual(bool(self.add_up(now=(later + dt.timedelta(days=days)).timestamp())["agents"]), found)
        readers = self.readers()
        history.log_runs(DAY, (later + dt.timedelta(days=300)).timestamp(), readers)
        self.assertEqual([r.scan_days for r in readers], [31, 31])
        self.assertEqual([r.scan_days for r in self.readers()], [7, 7])

    def test_logs_that_cant_be_read_are_named_without_their_text(self):
        class Broken(ClaudeLogs):
            def update(self, now, stop):
                raise RuntimeError("SECRET PROMPT")
        result = history.add_up(DAY, self.dir, profiles_path="", readers=[Broken(self.claude)], now=self.NOW)
        self.assertEqual(result["agent_notes"]["unread"], ["Claude Code (RuntimeError)"])
        self.assertNotIn("SECRET", history.describe(result))

    def test_the_run_list_and_the_agent_logs_are_not_changed(self):
        self.csv(("Codex", "x", "00:46:08", "00:46:08", 0.0, 0))
        paths = [os.path.join(self.dir, CSV_NAME), self.claude_log("s1", ("10:00:00", "10:00:30", 5))]

        def snapshot():
            found = []
            for path in paths:
                with open(path, "rb") as f:
                    found.append((f.read(), os.stat(f.fileno()).st_mtime_ns))
            return found

        before = snapshot()
        self.add_up()
        self.assertEqual(snapshot(), before)


    def test_an_agent_with_logs_but_no_runs_says_none(self):
        path = self.claude_log("s1", ("10:00:00", "10:00:30", 5))
        began = dt.datetime.combine(DAY, dt.time(11)).timestamp()
        os.utime(path, (began, began))
        quiet, earlier = DAY + dt.timedelta(days=1), DAY - dt.timedelta(days=1)
        summary = self.add_up(quiet)
        self.assertEqual(summary["agent_logs"], ["Claude Code"])  # Codex has no logs here
        self.assertEqual(view.agent_rows(summary), [("Claude Code", "none", "", "", "", "")])
        self.assertEqual(history.day_line(quiet, summary)[4], "none")
        self.assertIn("Claude Code: none", history.describe(summary))
        self.assertEqual(view.agent_rows(history.combine([summary])), view.agent_rows(summary))
        before = self.add_up(earlier)  # from before the logs began: nothing is known
        self.assertEqual((before["agent_logs"], view.agent_rows(before)), ([], []))
        self.assertEqual(history.day_line(earlier, before)[4], "not recorded")


class EmptyRuns(Agents):
    """Runs of 0 s and 0 tokens, as Codex Desktop writes when it copies earlier conversations."""

    def event(self, at, kind, **payload):
        return json.dumps({"type": "event_msg", "timestamp": self.iso(at), "payload": {"type": kind, **payload}},
                          separators=(",", ":")) + "\n"

    def rollout(self, *lines, mode="w"):
        folder = os.path.join(self.codex, "sessions", "2026", "03", "10")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "rollout-c.jsonl"), mode, encoding="utf-8") as f:
            if mode == "w":
                f.write(json.dumps({"type": "session_meta", "payload": {"id": "c"}}, separators=(",", ":")) + "\n")
            f.writelines(lines)

    def monitor(self, running=False):
        claude = ClaudeLogs(self.claude, alive=lambda *a: False)
        codex = CodexLogs(self.codex, running=lambda: running)
        return AgentMonitor(claude=claude, codex=codex, log_dir=self.dir, since=0)

    def written(self):
        return [r["duration_s"] for r in history.rows(os.path.join(self.dir, CSV_NAME))]

    def test_not_written_listed_or_alerted_and_other_runs_are(self):
        copied = [self.event(f"10:00:00.00{i}", kind) for i, kind in
                  enumerate(("task_started", "task_complete", "task_started", "turn_aborted"))]
        total = {"info": {"total_token_usage": {"total_tokens": 500}, "last_token_usage": {}}}
        self.rollout(*copied, self.event("10:00:00.005", "task_started"), self.event("10:00:00.006", "token_count", **total),
                     self.event("10:00:00.007", "task_complete"),
                     self.event("11:00:00", "task_started"), self.event("11:00:30", "task_complete"))
        monitor = self.monitor()
        monitor.poll(self.NOW)
        self.assertEqual([r["duration"] for r in monitor.data()["runs"]], [30.0])
        self.assertEqual(self.written(), ["30.0"])
        self.assertTrue(monitor.alerts.empty())

    def test_one_seen_in_progress_does_not_alert(self):
        self.rollout(self.event("10:00:00", "task_started"))
        monitor = self.monitor(running=True)
        now = dt.datetime.combine(DAY, dt.time(10, 0, 5)).timestamp()
        monitor.poll(now)
        self.rollout(self.event("10:00:00", "turn_aborted"), mode="a")
        monitor.poll(now + 2)
        self.assertEqual((monitor.data()["runs"], self.written()), ([], []))
        self.assertTrue(monitor.alerts.empty())


class Store(Logs):
    NOW = dt.datetime(2026, 3, 11, 12).timestamp()  # half a day after DAY ended

    def build(self, now=NOW, **kw):
        return history.build(self.dir, profiles_path="", readers=[], now=now, **kw)

    def temp(self, value=40, day=DAY):
        self.day_file("gpu", GPU, [{"time": f"{day} 10:00:00", "temp_c": value}], day=day)

    def stored_temp(self, day=DAY):
        return history.load(self.dir)[str(day)]["hardware"]["temps"]["gpu_c"]

    def snapshot(self):
        found = {}
        for name in os.listdir(self.dir):
            if name != history.STORE:
                with open(os.path.join(self.dir, name), "rb") as f:
                    found[name] = (f.read(), os.stat(f.fileno()).st_mtime_ns)
        return found

    def test_missing_file_is_built_without_today_and_the_logs_are_unchanged(self):
        today, old = dt.date(2026, 3, 11), dt.date(2026, 1, 5)
        self.temp(40)
        self.temp(50, today)
        self.temp(60, old)
        before = self.snapshot()
        seen = []
        self.build(today_too=True, on_day=lambda date, s: seen.append(date))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(seen[:2], [str(today), str(DAY)])  # today first, then newest first
        days = history.load(self.dir)
        self.assertNotIn(str(today), days)
        self.assertEqual(len(days), 29 + 1)  # the last 29 finished days and the older one with a log
        self.assertEqual((self.stored_temp(), self.stored_temp(old)), (40, 60))
        self.assertEqual(days[str(DAY)]["logs"], ["gpu"])
        self.assertEqual(sorted(os.listdir(self.dir)), sorted([history.STORE, *before]))

    def test_a_second_build_reads_and_writes_nothing(self):
        self.temp()
        self.build()
        path = os.path.join(self.dir, history.STORE)
        before = os.stat(path).st_mtime_ns
        calls = []
        keep, history.log_runs = history.log_runs, lambda *a: calls.append(a)
        try:
            self.assertEqual(self.build()[1], [])
        finally:
            history.log_runs = keep
        self.assertEqual((calls, os.stat(path).st_mtime_ns), ([], before))

    def test_added_up_once_more_24_hours_after_the_day_ended(self):
        self.temp(40)
        self.build()
        self.temp(45)  # a late row
        self.assertNotIn(str(DAY), self.build(self.NOW + 3600)[1])
        self.assertIn(str(DAY), self.build(self.NOW + 86400)[1])
        self.assertEqual(self.stored_temp(), 45)
        self.temp(47)
        self.assertNotIn(str(DAY), self.build(self.NOW + 3 * 86400)[1])
        self.assertEqual(self.stored_temp(), 45)

    def test_a_damaged_file_is_rebuilt(self):
        self.temp()
        for text in ("{", "[]", '{"days": []}', '{"days": {"x": {}}}', ""):
            with open(os.path.join(self.dir, history.STORE), "w") as f:
                f.write(text)
            self.assertEqual(history.load(self.dir), {})
            self.build()
            self.assertEqual(self.stored_temp(), 40)

    def test_a_new_version_rebuilds_but_keeps_days_whose_logs_are_gone(self):
        gone = DAY - dt.timedelta(days=1)
        self.temp(40)
        self.temp(30, gone)
        self.build()
        os.remove(os.path.join(self.dir, f"hub-gpu-{gone}.csv"))
        self.temp(41)
        before, history.VERSION = history.VERSION, history.VERSION + 1
        try:
            added = self.build()[1]
        finally:
            history.VERSION = before
        self.assertIn(str(DAY), added)
        self.assertNotIn(str(gone), added)
        self.assertEqual((self.stored_temp(), self.stored_temp(gone)), (41, 30))

    def test_agent_runs_older_than_the_look_back_are_not_lost(self):
        self.temp()
        self.build()
        days = history.load(self.dir)
        days[str(DAY)].update(agents={"Codex": {"runs": 3}}, built=0)
        history.save(self.dir, days)
        self.assertIn(str(DAY), self.build(self.NOW + 60 * 86400)[1])
        self.assertEqual(history.load(self.dir)[str(DAY)]["agents"], {"Codex": {"runs": 3}})

    def test_worker_gives_today_and_the_finished_days_and_starts_only_when_asked(self):
        self.temp(40)
        self.temp(50, dt.date(2026, 3, 11))
        made = []
        worker = history.Worker(self.dir, profiles_path="", readers=lambda: made.append(1) or [],
                                clock=lambda: self.NOW)
        self.assertEqual((made, worker.busy), ([], False))
        worker.ask()
        events = [worker.events.get(timeout=30)]
        while events[-1] != ("done",):
            events.append(worker.events.get(timeout=30))
        found = {e[1]: e[2] for e in events if e[0] == "day"}
        self.assertEqual(found["2026-03-11"]["hardware"]["temps"]["gpu_c"], 50)
        self.assertEqual(found[str(DAY)]["hardware"]["temps"]["gpu_c"], 40)
        self.assertFalse(worker.busy)

    def test_worker_reports_an_error_without_its_text(self):
        def readers():
            raise RuntimeError("SECRET PROMPT")
        worker = history.Worker(self.dir, readers=readers)
        worker.ask()
        events = [worker.events.get(timeout=30) for _ in range(3)]
        self.assertEqual(events[1:], [("error", "RuntimeError"), ("done",)])


class View(Logs):
    NOW = dt.datetime(2026, 3, 11, 12).timestamp()

    def test_only_drives_with_readings_are_shown(self):
        self.day_file("hardware", HARDWARE, [{"time": f"{DAY} 10:00:00", "disk0_busy_pct": 4}])
        self.day_file("sensors", SENSORS, [{"time": f"{DAY} 10:00:00", "disk1_c": 33}])
        summary = history.add_up(DAY, self.dir, profiles_path="")
        self.assertEqual([r[0] for r in view.busy_rows(summary)[4:]], ["Drive 0 busy", "Drive 1 busy"])
        rows = view.temp_rows(summary)
        self.assertEqual(rows[4:6] if not LINUX else rows,  # Linux leaves out what has no reading
                         [("Drive 0", view.NONE), ("Drive 1", "33 °C")][LINUX:])
        text = history.describe(summary) + str(view.temp_rows(summary))
        self.assertNotIn("Drive 2", text)
        self.assertNotIn("Drive 3", text)

    def test_a_day_with_nothing(self):
        summary = history.add_up(DAY, self.dir, profiles_path="")
        self.assertEqual(view.busy_rows(summary)[-1], ("Drives busy", view.NONE, view.NONE))
        self.assertEqual(view.traffic_line(summary), view.NONE)
        self.assertEqual((view.model_rows(summary), view.agent_rows(summary), view.agent_note(summary)), ([], [], ""))
        self.assertEqual(view.hardware_title(summary), "Hardware")

    def test_the_pane_opens_on_today_steps_days_and_reads_nothing_before(self):
        self.day_file("gpu", GPU, [{"time": f"{DAY} 10:00:00", "temp_c": 40}])
        self.day_file("gpu", GPU, [{"time": "2026-03-11 10:00:00", "temp_c": 50}], day=dt.date(2026, 3, 11))
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        worker = history.Worker(self.dir, profiles_path="", readers=lambda: [], clock=lambda: self.NOW)
        pane = view.HistoryPane(root, APP, worker)
        self.assertFalse(worker.busy)
        self.assertEqual(os.listdir(self.dir).count(history.STORE), 0)
        pane.on_show()
        self.assertEqual(pane.foot.cget("text"), view.ADDING)
        until = time.time() + 30
        while pane.adding and time.time() < until:
            time.sleep(0.02)
            pane.take()
        pane._draw()

        def gpu():
            return pane.hot.item(pane.hot.get_children()[0], "values")[1]

        self.assertEqual((gpu(), pane.btn_next.instate(["disabled"])), ("50 °C", True))
        self.assertIn("Today so far", pane.when.cget("text"))
        pane.step(-1)
        self.assertEqual((gpu(), pane.shown(), pane.btn_next.instate(["disabled"])), ("40 °C", DAY, False))
        pane.step(-99)
        self.assertEqual(pane.shown(), dt.date(2026, 3, 11) - dt.timedelta(days=29))
        self.assertTrue(pane.btn_prev.instate(["disabled"]))
        pane.step(99)
        self.assertIsNone(pane.day)

    def test_every_date_fits_and_the_buttons_stay_put_at_any_text_size(self):
        for percent in (100, 125, 150, 200):
            root = tk.Tk()
            self.addCleanup(root.destroy)
            root.geometry("+-3000+0")
            root.tk.call("tk", "scaling", 96 / 72 * percent / 100)
            view.theme.apply(root)
            worker = history.Worker(self.dir, profiles_path="", readers=lambda: [], clock=lambda: self.NOW)
            pane = view.HistoryPane(root, APP, worker)
            pane.pack(fill="both", expand=True)
            root.update()
            width, places = pane.when.winfo_width(), set()
            for i in range(366):
                day = dt.date(2026, 1, 1) + dt.timedelta(days=i)
                pane.when.configure(text=view.day_name(day, day), width=0)
                needed = pane.when.winfo_reqwidth()
                self.assertLessEqual(needed, width, (percent, day))
            pane.when.configure(width=view.day_width(view.tkfont.Font(root, font=view.theme.FONT_BOLD)))
            for text in (view.day_name(DAY, DAY), view.day_name(DAY, None)):
                pane.when.configure(text=text)
                root.update()
                places.add((pane.btn_prev.winfo_x(), pane.btn_next.winfo_x(), pane.when.winfo_width()))
            self.assertEqual(len(places), 1, percent)


class Range(Logs):
    NOW = dt.datetime(2026, 3, 11, 12).timestamp()
    TODAY = dt.date(2026, 3, 11)

    def two_days(self):
        """DAY and the day before it, as add_up() gives them."""
        before = DAY - dt.timedelta(days=1)
        for day, cpu, seconds, speed in ((before, [10, 10, 10], 4, 10), (DAY, [50], 6, 30)):
            self.day_file("memory", MEMORY, [{"time": f"{day} 10:00:0{i}", "model_processes": "llama-server"}
                                             for i in range(len(cpu))], day=day)
            self.day_file("hardware", HARDWARE, [{"time": f"{day} 10:00:0{i}", "cpu_pct": v}
                                                 for i, v in enumerate(cpu)], day=day)
            self.day_file("gpu", GPU, [{"time": f"{day} 10:00:00", "temp_c": cpu[0] + 20}], day=day)
            self.day_file("requests", REQUESTS, [
                {"time": f"{day} 10:00:00", "server": "llama.cpp", "model": "m", "program": "curl", "status": "ok",
                 "duration_s": seconds, "reply_tokens": 60, "write_tps": speed}], day=day)
        return [history.add_up(d, self.dir, profiles_path="") for d in (before, DAY)]

    def test_sums_highest_of_highs_and_weighted_averages(self):
        total = history.combine(self.two_days())
        self.assertEqual((total["hub_open_s"], total["hub_days"]), (4, 2))
        self.assertEqual(total["hardware"]["cpu_pct"], {"avg": 20, "max": 50, "n": 4})
        self.assertEqual(total["hardware"]["temps"]["gpu_c"], 70)
        [m] = total["models"]
        self.assertEqual((m["loaded_s"], m["answering_s"], m["write_tps"], m["from_run_record"]),
                         (4, 10, 15.0, False))  # 120 tokens in 6 + 2 s
        self.assertEqual(total["traffic"], {"requests": 2, "cancelled": 0, "failed": 0, "programs": {"curl": 2}})
        self.assertIsNone(total["agents"])

    def test_a_day_the_hub_was_off_says_so_and_nothing_missing_is_zero(self):
        off = history.add_up(DAY, self.dir, profiles_path="")
        line = history.day_line(DAY, off)
        self.assertEqual(line[1], "Praetorium off")
        self.assertEqual(set(line[2:]), {"not recorded"})
        off["agents"] = {"Codex": {"runs": 3}}  # the agents' own logs know of runs
        self.assertEqual(history.day_line(DAY, off)[4], "3")
        total = history.combine([history.add_up(DAY, self.dir, profiles_path="")])
        self.assertEqual((total["hub_open_s"], total["models"], total["agents"], total["traffic"]),
                         (None, None, None, None))
        self.assertIsNone(total["hardware"]["cpu_pct"])
        self.assertEqual(view.open_title(total, 7), "Hardware · Praetorium was not open")
        self.assertEqual(view.part_rows(total)[0][1], view.NONE)
        self.assertEqual(view.part_columns(total), ["what", "cpu", "ram", "gpu", "vram", "d0", "board"])

    def test_printout(self):
        days = {s["date"]: s for s in self.two_days()}
        text = history.describe_range(days, self.TODAY, 7)
        self.assertIn("2026-03-05 to 2026-03-11", text)
        self.assertIn("Days with Praetorium open: 2 of 7", text)
        self.assertIn("Tue 10 Mar", text)
        self.assertIn("2 requests", text)

    def test_the_range_views_and_a_click_on_a_day(self):
        self.two_days()
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry("980x600+-3000+0")
        worker = history.Worker(self.dir, profiles_path="", readers=lambda: [], clock=lambda: self.NOW)
        pane = view.HistoryPane(root, APP, worker)
        pane.pack(fill="both", expand=True)
        pane.on_show()
        until = time.time() + 30
        while pane.adding and time.time() < until:
            time.sleep(0.02)
            pane.take()
        for span in (30, 7):
            pane.span_buttons[span].invoke()
            self.assertEqual(len(pane.day_table.get_children()), span)
        self.assertEqual(str(pane.span_buttons[7].cget("style")), "SegOn.TButton")
        self.assertTrue(pane.btn_prev.instate(["disabled"]) and pane.btn_next.instate(["disabled"]))
        self.assertEqual(pane.total_programs.item(pane.total_programs.get_children()[0], "values")[1], "2")
        self.assertEqual(pane.day_table.item(str(self.TODAY), "values")[1], "Praetorium off")
        root.update()
        x, y, width, height = pane.day_table.bbox(str(DAY))
        pane.day_table.event_generate("<Button-1>", x=x + 5, y=y + height // 2)
        pane.day_table.event_generate("<ButtonRelease-1>", x=x + 5, y=y + height // 2)
        root.update()
        self.assertEqual((pane.span, pane.shown()), (1, DAY))
        self.assertTrue(pane.one_day.winfo_ismapped())
        self.assertFalse(pane.range.winfo_ismapped())


class Midnight(Logs):
    def pane(self, start):
        self.now = dt.datetime.fromisoformat(start).timestamp()
        self.asked = []
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        worker = history.Worker(self.dir, profiles_path="", readers=lambda: [], clock=lambda: self.now)
        worker.ask = self.asked.append
        return view.HistoryPane(root, APP, worker)

    def at(self, pane, time_):
        self.now = dt.datetime.fromisoformat(time_).timestamp()
        pane.on_tick()
        return self.asked

    def test_builds_once_a_few_minutes_after_each_midnight_and_not_at_startup(self):
        pane = self.pane("2026-03-10 23:59:00")
        self.assertEqual(self.at(pane, "2026-03-10 23:59:59"), [])
        self.assertEqual(self.at(pane, "2026-03-11 00:04:59"), [])
        self.assertEqual(self.at(pane, "2026-03-11 00:05:00"), [False])  # hidden: not today
        self.assertEqual(self.at(pane, "2026-03-11 12:00:00"), [False])
        self.assertEqual(self.at(pane, "2026-03-13 09:00:00"), [False, False])  # the PC slept

    def test_started_just_after_midnight_waits_for_the_next(self):
        pane = self.pane("2026-03-11 00:02:00")
        self.assertEqual(self.at(pane, "2026-03-11 00:06:00"), [])
        self.assertEqual(self.at(pane, "2026-03-12 00:05:00"), [False])


class Untouched(Logs):
    def test_adding_up_changes_no_file(self):
        self.day_file("gpu", GPU, [{"time": f"{DAY} 10:00:00", "temp_c": 40}], tail="half")

        def snapshot():
            found = {}
            for name in os.listdir(self.dir):
                with open(os.path.join(self.dir, name), "rb") as f:
                    found[name] = (f.read(), os.stat(f.fileno()).st_mtime_ns)
            return found

        before = snapshot()
        history.describe(history.add_up(DAY, self.dir, profiles_path=""))
        self.assertEqual(snapshot(), before)


if __name__ == "__main__":
    unittest.main()
