"""Request times, Ollama speeds and which programs count as model runners:   python tests\\test_traffic.py

Made-up log lines, a temporary folder and no server: no model is loaded and nothing real is read.
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hub import runner, sampler  # noqa: E402
from hub.profiles import Profile  # noqa: E402
from hub.traffic import TrafficMonitor  # noqa: E402

T = 1_800_000_000.0
BLOB = "sha256-" + "a" * 64
LOAD = f'time=x msg="starting llama-server" cmd="--model {BLOB}"'
START = "slot launch_slot_: id  0 | task {0} | processing task, is_child = 0"
PROMPT = "slot   operator(): id  0 | task {0} | new prompt, n_ctx_slot = 4096, n_keep = 4, task.n_tokens = 40"
WRITING = "slot print_timing: id  0 | task {0} | n_gen =    100, tg =  25.00 t/s, tg_3s =  25.00 t/s"
END = ["slot print_timing: id  0 | task {0} | prompt eval time =   20000.00 ms /    40 tokens (x)",
       "slot print_timing: id  0 | task {0} |        eval time =    5000.00 ms /   150 tokens (x)",
       "slot      release: id  0 | task {0} | stop processing: n_tokens = 190, truncated = 0"]
QUICK = [END[0].replace("20000", "112"), END[1].replace("5000", "541").replace("150 tokens", "120 tokens"), END[2]]


def gin(took, path="/api/generate", status=200):
    return f'[GIN] 2026/03/10 - 10:00:00 | {status} | {took} |       127.0.0.1 | POST     "{path}"'


class Callers:
    error = None

    def sample(self, now, ports):
        pass

    def callers(self, port, start, end):
        return "curl"


class OllamaLog(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="hub-traffic-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.log = os.path.join(self.dir, "server.log")
        open(self.log, "w").close()
        self.traffic = TrafficMonitor(ollama_log=self.log, resolve=lambda blob: "small:1b", log_dir=self.dir,
                                      since=T, callers=Callers())
        self.at(0)

    def at(self, seconds, *lines, task=0):
        """These lines are in the log at the poll `seconds` after T."""
        with open(self.log, "a", encoding="utf-8") as f:
            f.writelines(line.replace("{0}", str(task)) + "\n" for line in lines)
        self.traffic.poll(T + seconds)

    def rows(self):
        return [(r["status"], r["duration"], r["reply"]) for r in self.traffic.rows]


class Times(OllamaLog):
    def test_a_chat_window_opening_as_the_request_starts(self):
        # as Ollama wrote it: the window's empty request in the same moment, the real line 29 s later
        self.at(1, LOAD, START, PROMPT, gin("47.89ms", "/api/show"), gin("2.08ms"))
        self.at(30, *END, gin("43.04s"))
        self.assertEqual(self.rows(), [("ok", 43.04, 150)])
        self.assertEqual(self.traffic.rows[0]["start"], T + 30 - 43.04)

    def test_a_chat_window_opening_later_or_after_a_long_load(self):
        self.at(1, LOAD, START, PROMPT)
        self.at(9, gin("2.08ms"))
        self.at(30, *END, gin("43.04s"))
        self.at(40, START, PROMPT, gin("22s"), task=7)  # it waited for the model to load
        self.at(70, *END, gin("30.1s"), task=7)
        self.assertEqual([r[1] for r in self.rows()], [43.04, 30.1])

    def test_a_chat_window_opening_during_a_quick_request(self):
        # all within one poll or two: only the runner's own times (0.65 s) tell the lines apart
        for at, together in ((1, True), (10, False)):
            self.at(at, LOAD, START, PROMPT, gin("5.27ms"), *(QUICK if together else ()), task=at)
            self.at(at + 0.25, *(() if together else QUICK), gin("1.32s"), task=at)
        self.assertEqual(self.rows(), [("ok", 1.32, 120)] * 2)

    def test_between_the_end_and_its_line(self):
        self.at(1, LOAD, START, PROMPT)
        self.at(30, *END, gin("2.08ms"), gin("29.5s"))
        self.assertEqual(self.rows(), [("ok", 29.5, 150)])

    def test_without_its_line_the_runner_s_time_counts(self):
        self.at(1, LOAD, START, PROMPT, gin("2.08ms"))
        self.at(30, *END)
        self.at(36)
        self.assertEqual(self.rows(), [("ok", 29.0, 150)])

    def test_given_up_by_the_client(self):
        self.at(1, LOAD, START, PROMPT, gin("2.08ms"))
        self.at(11, gin("10.1s", status=499))
        self.at(15, "srv stop: cancel task, id_task = 0", END[-1])  # the runner stops later
        self.assertEqual(self.rows(), [("cancelled", 10.1, 150)])

    def test_short_requests_and_embeddings(self):
        self.at(1, LOAD, START, PROMPT, *QUICK, gin("700ms"))
        self.at(2, gin("12ms", "/api/embed"), gin("2ms"))
        self.assertEqual(self.rows(), [("ok", 0.7, 120), ("ok", 0.01, None)])


class Speeds(OllamaLog):
    def run_ollama(self, during):
        r = runner.Runner()
        r.ollama_tally = self.traffic.tally
        p = Profile(name="Small", kind="ollama", model="small:1b")
        with mock.patch.object(runner.ollama, "exe", return_value="ollama.exe"), \
                mock.patch.object(runner.ollama, "is_up", return_value=True), \
                mock.patch.object(runner, "ollama_runner_pids", return_value=set()), \
                mock.patch.object(r, "_watch_ollama"):
            r._begin_ollama(p)
        r.peaks.ready()
        r.peaks.add([{"pid": 1, "name": "Ollama runner", "vram": 1200, "ram": 900, "shared": 0}])
        during()
        r._end_run(p)
        while (event := r.events.get_nowait())[0] != "tuning":
            pass
        return {k: v for k, v in event[2].items() if k in ("write_tps", "read_tps", "read_tokens")}

    def request(self, at, task):
        self.at(at, LOAD, START, PROMPT, task=task)
        self.at(at + 25, *END, gin("25.1s"), task=task)

    def test_all_requests_of_this_run_only(self):
        self.request(1, 0)  # an earlier run's
        entry = self.run_ollama(lambda: (self.request(100, 5), self.request(200, 9)))
        self.assertEqual(entry, {"write_tps": 30.0, "read_tps": 2.0, "read_tokens": 80})

    def test_a_request_cut_off_by_stop(self):
        entry = self.run_ollama(lambda: self.at(1, LOAD, START, PROMPT, WRITING))
        self.assertEqual(entry, {"write_tps": 25.0})

    def test_a_run_without_requests(self):
        self.assertEqual(self.run_ollama(lambda: None), {})


class Runners(unittest.TestCase):
    def test_ollamas_tray_app_is_none(self):
        self.assertEqual([n for n in ("ollama.exe", "ollama app.exe", "Ollama App.exe", "llama-server.exe",
                                      "LM Studio.exe", "chrome.exe") if sampler.is_llm(n)],
                         ["ollama.exe", "llama-server.exe", "LM Studio.exe"])


if __name__ == "__main__":
    unittest.main()
