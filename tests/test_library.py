"""Tests of hub\\library.py:   python tests\\test_library.py

hub\\ is copied to a temporary folder and run from there. The model caches are temporary folders with
small files, and Ollama is a fake on a random port: the real folders and port 11434 are never
touched, and no model is loaded.
"""
import gc
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import tkinter as tk
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = tempfile.mkdtemp(prefix="hub-library-")
shutil.copytree(os.path.join(PROJECT, "hub"), os.path.join(WORK, "hub"), ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, WORK)
sys.dont_write_bytecode = True

from hub import dialogs, library, ollama, profile_form, recyclebin, removal, theme  # noqa: E402
from hub.machine import Machine  # noqa: E402
from hub.profiles import Profile, ProfileStore, llama_command  # noqa: E402
from hub.runner import IDLE, READY, STARTING  # noqa: E402
from hub.system import LINUX  # noqa: E402
from hub.views import library as library_view, profiles as profiles_view  # noqa: E402

WINDOWS_ONLY = unittest.skipIf(LINUX, "the Recycle Bin's own rules")
BIN = removal.recyclebin  # recyclebin.py, or trash.py on Linux

ollama.PORT = 1  # until a fake is up: nothing here may reach the real one
REAL_MOVE = BIN.move


def no_bin(paths):
    raise AssertionError("a test reached the real Recycle Bin")


BIN.move = no_bin  # tests that delete files put their own fake bin here


def tearDownModule():
    shutil.rmtree(WORK, ignore_errors=True)


class FakeOllama:
    """Answers /api/tags and /api/ps from `tags` and `ps`, and remembers every request. DELETE
    /api/delete takes the name off the list and calls `deleted(name)`."""

    def __init__(self, tags=(), ps=(), deleted=lambda name: None):
        fake = self
        self.tags, self.ps, self.requests = list(tags), list(ps), []

        class Handler(BaseHTTPRequestHandler):
            def do_DELETE(self):
                name = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
                fake.requests.append((self.command, self.path, name))
                found = any(t["name"] == name for t in fake.tags)
                if found:
                    fake.tags = [t for t in fake.tags if t["name"] != name]
                    deleted(name)
                self.send_response(200 if found else 404)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def _answer(self):
                fake.requests.append((self.command, self.path))
                body = {"/api/tags": {"models": fake.tags}, "/api/ps": {"models": fake.ps}}.get(self.path)
                data = json.dumps(body or {"error": "not in the fake"}).encode()
                self.send_response(200 if body and self.command == "GET" else 404)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _answer

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def __enter__(self):
        self.old, ollama.PORT = ollama.PORT, self.server.server_address[1]
        return self

    def __exit__(self, *a):
        ollama.PORT = self.old
        self.server.shutdown()
        self.server.server_close()


def tag(name, size, digest=None, **more):
    return {"name": name, "model": name, "size": size, "digest": digest or name, **more}


class Folders(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(dir=WORK)
        self.hub = os.path.join(self.home, ".cache", "huggingface", "hub")
        self.local = os.path.join(self.home, "AppData", "Local")
        self.env = {"USERPROFILE": self.home, "LOCALAPPDATA": self.local}

    def put(self, path, size):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        return path

    def repo(self, repo, name, size, snapshot="abc", hub=None):
        folder = "models--" + repo.replace("/", "--")
        return self.put(os.path.join(hub or self.hub, folder, "snapshots", snapshot, name), size)

    def scan(self, tags=lambda: [], loaded=lambda: [], servers=lambda: []):
        return library.scan(self.env, self.home, tags, loaded, servers)

    def rows(self, **kw):
        return [(m.name, m.size) for m in self.scan(**kw).models]


class Caches(Folders):
    def test_nothing_there(self):
        found = self.scan()
        self.assertEqual((found.models, found.total, found.ollama_problem), ([], 0, ""))

    def test_addon_is_part_of_its_models_row(self):
        self.repo("org/Name-GGUF", "name-Q4_K_M.gguf", 1000)
        self.repo("org/Name-GGUF", "name-mmproj-BF16.gguf", 70)
        self.repo("org/Name-GGUF", "README.md", 5)
        found = self.scan()
        self.assertEqual([(m.name, m.size, len(m.addons)) for m in found.models],
                         [("org/Name-GGUF:Q4_K_M", 1070, 1)])
        self.assertEqual(found.total, 1070)

    def test_split_model_is_one_row(self):
        for part in (1, 2, 3):
            self.repo("org/big", f"Q8_0/big-Q8_0-0000{part}-of-00003.gguf", 100)
        self.assertEqual(self.rows(), [("org/big:Q8_0", 300)])

    def test_several_quants_share_one_addon_counted_once(self):
        self.repo("org/two", "two-Q4_K_M.gguf", 100)
        self.repo("org/two", "two-Q8_0.gguf", 200)
        self.repo("org/two", "mmproj-two.gguf", 10)
        self.assertEqual(self.rows(), [("org/two:Q4_K_M", 110), ("org/two:Q8_0", 200)])

    def test_same_quant_twice_keeps_the_file_names(self):
        self.repo("org/x", "a-Q4_K_M.gguf", 1)
        self.repo("org/x", "b-Q4_K_M.gguf", 2)
        self.assertEqual(self.rows(), [("org/x/a-Q4_K_M.gguf", 1), ("org/x/b-Q4_K_M.gguf", 2)])

    def test_addon_alone_still_shows(self):
        self.repo("org/lonely", "mmproj-lonely.gguf", 9)
        self.assertEqual(self.rows(), [("org/lonely/mmproj-lonely.gguf", 9)])

    def test_unfinished_and_other_files_are_left_out(self):
        self.repo("org/half", "half-Q4_K_M.gguf.incomplete", 50)
        self.put(os.path.join(self.hub, "models--org--half", "blobs", "0123"), 50)
        self.assertEqual(self.rows(), [])

    def test_links_to_blobs_count_once(self):
        repo = os.path.join(self.hub, "models--org--linked")
        blob = self.put(os.path.join(repo, "blobs", "0123"), 500)
        try:
            for snapshot in ("one", "two"):
                os.makedirs(os.path.join(repo, "snapshots", snapshot))
                os.symlink(blob, os.path.join(repo, "snapshots", snapshot, "m-Q4_0.gguf"))
        except OSError:
            self.skipTest("Windows won't let this account make links")
        self.assertEqual(self.rows(), [("org/linked:Q4_0", 500)])

    def test_llama_cpp_cache_and_variables(self):
        self.put(os.path.join(self.local, "llama.cpp", "org_repo_old-Q4_0.gguf"), 30)
        self.put(os.path.join(self.local, "llama.cpp", "mmproj-org_repo_old-f16.gguf"), 3)
        other = os.path.join(self.home, "elsewhere")
        self.repo("org/env", "env-Q4_0.gguf", 40, hub=os.path.join(other, "hub"))
        self.repo("org/usual", "usual-Q4_0.gguf", 60)
        self.env["HF_HOME"] = other
        self.env["HF_HUB_CACHE"] = os.path.join(other, "hub")  # the same folder twice
        found = self.scan()
        self.assertEqual([(m.name, m.source, m.size) for m in found.models],
                         [("org/env:Q4_0", library.HF, 40), ("org/usual:Q4_0", library.HF, 60),
                          ("org_repo_old-Q4_0.gguf", library.LLAMA_CPP, 33)])

    def test_sizes(self):
        self.assertEqual(library.size_text(16796015136), "15.6 GB")
        self.assertEqual(library.size_text(5 * 1024 ** 2), "5 MB")


class Ollama(Folders):
    TAGS = [tag("org/b:8b", 500, "d1"), tag("alias:latest", 500, "d1"), tag("hub-0123abcd:latest", 500),
            tag("big:cloud", 1, remote_host="https://example.invalid")]

    def test_list_without_loading_anything(self):
        with FakeOllama(self.TAGS) as fake:
            found = library.scan(self.env, self.home, servers=lambda: [])
        self.assertEqual([m.name for m in found.models], ["alias:latest", "org/b:8b"])
        self.assertEqual(found.total, 500)  # two names, one model
        self.assertEqual(fake.requests, [("GET", "/api/tags"), ("GET", "/api/ps")])  # lists only
        self.assertEqual(found.models[0].folder, os.path.join(self.home, ".ollama", "models"))

    def test_off_still_lists_the_files(self):
        self.repo("org/Name-GGUF", "name-Q4_K_M.gguf", 10)
        with socket.socket() as s:  # a port nothing listens on
            s.bind(("127.0.0.1", 0))
            free = s.getsockname()[1]
        old, ollama.PORT = ollama.PORT, free
        try:
            found = library.scan(self.env, self.home, servers=lambda: [])
        finally:
            ollama.PORT = old
        self.assertEqual(found.ollama_problem, library.OLLAMA_OFF)
        self.assertEqual([m.name for m in found.models], ["org/Name-GGUF:Q4_K_M"])
        self.assertIn("isn't running", library.listing(found))

    def test_a_bad_answer_is_said_not_raised(self):
        def broken():
            raise RuntimeError("Ollama answered 500")
        self.assertIn("didn't give its list", self.scan(tags=broken).ollama_problem)


def llama(model, name="L", **more):
    return Profile(name=name, kind="llama", model=model, **more)


class Use(Folders):
    def setUp(self):
        super().setUp()
        self.q4 = self.repo("Org/Two-GGUF", "two-Q4_K_M.gguf", 100)
        self.q8 = self.repo("Org/Two-GGUF", "two-Q8_0.gguf", 200)
        self.addon = self.repo("Org/Two-GGUF", "mmproj-two.gguf", 10)
        self.repo("org/one", "one-Q5_K_M.gguf", 5)

    def named(self, found, mapping):
        names = {m.key: m.name for m in found.models}
        return {names[k]: v for k, v in mapping.items()}

    def users(self, *profiles, **kw):
        found = self.scan(**kw)
        return self.named(found, library.used_by(found.models, list(profiles)))

    def test_repo_and_quant(self):
        self.assertEqual(self.users(llama("org/two-gguf:q8_0")), {"Org/Two-GGUF:Q8_0": ["L"]})

    def test_unclear_which_file(self):
        both = {"Org/Two-GGUF:Q4_K_M": ["maybe L"], "Org/Two-GGUF:Q8_0": ["maybe L"]}
        self.assertEqual(self.users(llama("Org/Two-GGUF")), both)
        self.assertEqual(self.users(llama("Org/Two-GGUF:Q2_K")), both)
        self.assertEqual(self.users(llama("org/one")), {"org/one:Q5_K_M": ["L"]})

    def test_path_and_extra_arguments(self):
        self.assertEqual(self.users(llama(self.q4)), {"Org/Two-GGUF:Q4_K_M": ["L"]})
        extra = llama("someone/else:Q4_0", extra_args=f'--mmproj "{self.addon}" -md {self.q8}')
        self.assertEqual(self.users(extra), {"Org/Two-GGUF:Q4_K_M": ["L"], "Org/Two-GGUF:Q8_0": ["L"]})
        by_file = llama("Org/Two-GGUF", extra_args="--hf-file two-Q8_0.gguf")
        self.assertEqual(self.users(by_file), {"Org/Two-GGUF:Q8_0": ["L"]})

    def test_not_downloaded_or_broken_arguments(self):
        self.assertEqual(self.users(llama("nobody/nothing:Q4_0"), llama(os.path.join(self.home, "no.gguf"))), {})
        self.assertEqual(self.users(llama("org/one", extra_args='"')), {"org/one:Q5_K_M": ["L"]})

    def test_ollama_names(self):
        tags = lambda: [tag("llama3:latest", 5), tag("spare:1b", 6)]
        profiles = [Profile(name="A", kind="ollama", model="llama3"),
                    Profile(name="B", kind="ollama", model="LLama3:latest")]
        self.assertEqual(self.users(*profiles, tags=tags), {"llama3:latest": ["A", "B"]})

    def test_running(self):
        p = Profile(name="O", kind="ollama", model="llama3", id="0123abcd", num_ctx=100)
        found = self.scan(tags=lambda: [tag("llama3:latest", 5), tag("other:1b", 6)],
                          loaded=lambda: ["hub-0123abcd:latest", "other:1b"],
                          servers=lambda: [["llama-server.exe", "-hf", "org/one", "--port", "1"]])

        def now(*a):
            return self.named(found, library.in_use(found, [p], *a))

        outside = {"llama3:latest": "Loaded", "other:1b": "Loaded", "org/one:Q5_K_M": "Running"}
        self.assertEqual(now(), outside)
        self.assertEqual(now(p, IDLE), outside)
        self.assertEqual(now(p, READY), {**outside, "llama3:latest": "Running"})
        self.assertEqual(now(llama("Org/Two-GGUF:Q8_0"), STARTING), {**outside, "Org/Two-GGUF:Q8_0": "Loading"})

    def test_nothing_loaded_is_asked_when_ollama_is_off(self):
        def off():
            raise ConnectionRefusedError

        found = self.scan(tags=off, loaded=self.fail)
        self.assertEqual((found.loaded, found.ollama_problem), ([], library.OLLAMA_OFF))


class NewProfile(Folders):
    def current(self, repo, commit="abc"):
        self.put_text(os.path.join(self.hub, "models--" + repo.replace("/", "--"), "refs", "main"), commit)

    def put_text(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="ascii") as f:
            f.write(text)

    def made(self, name, taken=(), **kw):
        found = self.scan(**kw)
        m = next(m for m in found.models if m.name == name)
        p = library.new_profile(m, found, taken)
        if p:  # the window accepts it as it is, and it then counts as using this model
            profile_form.apply(Profile(), profile_form.values(p))
            self.assertEqual(library.used_by(found.models, [p])[m.key], [p.name])
        return p

    def test_cache_file_is_written_as_repo_and_quant(self):
        self.repo("org/Name-GGUF", "name-Q4_K_M.gguf", 10)
        self.repo("org/Name-GGUF", "mmproj-name.gguf", 1)
        self.current("org/Name-GGUF")
        p = self.made("org/Name-GGUF:Q4_K_M")
        self.assertEqual((p.kind, p.model, p.name, p.no_mmproj),
                         ("llama", "org/Name-GGUF:Q4_K_M", "Name Q4_K_M", False))
        self.assertEqual(llama_command(p)[1:3], ["-hf", "org/Name-GGUF:Q4_K_M"])
        defaults = Profile()
        self.assertEqual((p.ngl, p.ctx, p.port, p.extra_args, p.tuning), (defaults.ngl, defaults.ctx, 9931, "", []))

    def test_no_addon_here_so_none_is_fetched(self):
        self.repo("org/plain", "plain-Q4_0.gguf", 1)
        self.current("org/plain")
        self.assertTrue(self.made("org/plain:Q4_0").no_mmproj)

    def test_full_path_when_hf_would_not_find_these_files(self):
        old = self.repo("org/old", "old-Q4_0.gguf", 1, snapshot="before")
        self.current("org/old", "newer")  # -hf would fetch the newer one
        no_ref = self.repo("org/noref", "noref-Q4_0.gguf", 1)
        flat = self.put(os.path.join(self.local, "llama.cpp", "org_repo_flat-Q4_0.gguf"), 1)
        twice = self.repo("org/x", "a-Q4_0.gguf", 1)
        self.repo("org/x", "b-Q4_0.gguf", 1)
        self.current("org/x")
        for name, path in (("org/old:Q4_0", old), ("org/noref:Q4_0", no_ref),
                           ("org_repo_flat-Q4_0.gguf", flat), ("org/x/a-Q4_0.gguf", twice)):
            p = self.made(name)
            self.assertEqual((p.model, p.no_mmproj, llama_command(p)[1]), (path, False, "-m"), name)

    def test_full_path_outside_the_cache_llama_server_reads(self):
        path = self.repo("org/usual", "usual-Q4_0.gguf", 1)
        self.current("org/usual")
        self.env["HF_HOME"] = os.path.join(self.home, "elsewhere")
        self.assertEqual(self.made("org/usual:Q4_0").model, path)
        del self.env["HF_HOME"]
        self.env["LLAMA_CACHE"] = os.path.join(self.home, "unsure")
        self.assertEqual(self.made("org/usual:Q4_0").model, path)

    def test_split_model_by_path_names_its_first_part(self):
        parts = [self.repo("org/big", f"big-Q8_0-0000{n}-of-00002.gguf", 1) for n in (1, 2)]
        self.assertEqual(self.made("org/big:Q8_0").model, parts[0])

    def test_ollama_and_names_already_taken(self):
        tags = lambda: [tag("someone/qwen3:8b-v2", 5), tag("llama3:latest", 6)]
        p = self.made("someone/qwen3:8b-v2", tags=tags)
        self.assertEqual((p.kind, p.model, p.name, p.num_ctx), ("ollama", "someone/qwen3:8b-v2",
                                                                "qwen3 8b-v2 (Ollama)", None))
        taken = ["Llama3 (ollama)", "llama3 2 (Ollama)"]
        self.assertEqual(self.made("llama3:latest", taken, tags=tags).name, "llama3 3 (Ollama)")

    def test_an_addon_alone_makes_no_profile(self):
        self.repo("org/lonely", "mmproj-lonely.gguf", 9)
        self.assertIsNone(self.made("org/lonely/mmproj-lonely.gguf"))


class AddButton(Folders):
    """The tab's button, with the New profile window answered by the test."""

    def setUp(self):
        super().setUp()
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.let_go)
        self.addCleanup(self.root.destroy)
        theme.apply(self.root)
        self.path = os.path.join(self.home, "profiles.json")
        store = ProfileStore(self.path)
        runner = types.SimpleNamespace(profile=None, state=IDLE)  # nothing here can be started
        core = types.SimpleNamespace(machine=Machine(), save_profile=store.upsert, command_text=str, found=None,
                                     model_problem=lambda p: None, models_found=store.detected)
        self.app = types.SimpleNamespace(store=store, runner=runner, core=core, panes=[],
                                         tips=types.SimpleNamespace(add=lambda *a: None, hide=lambda: None))
        self.models_tab = profiles_view.ProfilesPane(self.root, self.app)
        self.pane = library_view.LibraryPane(self.root, self.app)
        self.app.panes += [self.models_tab, self.pane]
        self.pane._show(self.scan(tags=lambda: [tag("spare:1b", 5)]))
        self.key = next(iter(self.pane.models))
        self.asked = []
        real = profiles_view.edit_profile
        self.addCleanup(setattr, profiles_view, "edit_profile", real)

    def let_go(self):
        """Python may tidy up a closed window later, on any thread, and Tcl ends the program if it is another one."""
        self.root = self.app = self.pane = self.models_tab = None
        gc.collect()

    def answer(self, save):
        def window(parent, profile, title, check=None):
            self.asked.append((title, profile.model, profile.name))
            return profile if save else None

        profiles_view.edit_profile = window
        self.pane.table.selection_set(self.key)
        self.pane.add_profile()

    def read(self):
        if not os.path.exists(self.path):  # nothing is written until something is saved
            return None
        with open(self.path, "rb") as f:
            return f.read()

    def test_delete_button_asks_with_the_state_of_the_moment(self):
        seen = []
        for module, name, value in (
                (removal, "delete", lambda key, now, ask: seen.append((key, now()[1:], ask("Q?")))
                 or (removal.REFUSED, "no")),
                (dialogs, "askdelete", lambda title, text, parent: seen.append(text) or False),
                (dialogs, "showinfo", lambda title, text, parent: seen.append((title, text)))):
            self.addCleanup(setattr, module, name, getattr(module, name))
            setattr(module, name, value)
        self.pane.refresh = lambda: seen.append("refreshed")
        self.assertIn("disabled", self.pane.btn_delete.state())
        self.pane.table.selection_set(self.key)
        self.pane._show_selected()
        self.assertNotIn("disabled", self.pane.btn_delete.state())
        self.app.tips.hide()
        self.pane.delete()
        self.assertEqual(seen, ["Q?", (self.key, (None, IDLE), False), (removal.REFUSED, "no"), "refreshed"])

    def test_cancel_writes_nothing_and_save_adds_one(self):
        self.assertIn("disabled", self.pane.btn_add.state())  # nothing selected yet
        before, count = self.read(), len(self.app.store.saved)
        self.answer(save=False)
        self.assertEqual((self.read(), len(self.app.store.saved)), (before, count))
        self.assertEqual(self.asked, [("New profile", "spare:1b", "spare 1b (Ollama)")])
        self.assertEqual(self.pane.table.set(self.key, "used"), library_view.NOT_USED)
        self.answer(save=True)
        self.assertEqual([p.model for p in ProfileStore(self.path).saved][count:], ["spare:1b"])
        self.assertEqual(self.pane.table.set(self.key, "used"), "spare 1b (Ollama)")
        self.assertEqual(self.models_tab.selected().name, "spare 1b (Ollama)")


def digest(letter):
    return letter * 64


class OllamaStore(Folders):
    """A fake Ollama folder (both kinds of manifest) behind a fake Ollama."""

    def setUp(self):
        super().setUp()
        self.models_dir = os.path.join(self.home, ".ollama", "models")
        self.manifest_files = {}  # name -> paths
        self.fake = FakeOllama(deleted=self.ollama_deletes)
        self.fake.__enter__()
        self.addCleanup(self.fake.__exit__)
        self.profiles, self.servers, self.running, self.state = [], [], None, IDLE
        self.keep_blobs = False

    def blob(self, letter):
        return os.path.join(self.models_dir, "blobs", "sha256-" + digest(letter))

    def model(self, name, weights, size=1000, others=(("f", 10),), listed=True):
        """A model `name` ("m:tag" or "ns/m:tag") with its weights blob and other blobs."""
        layers = [(weights, size, "application/vnd.ollama.image.model")]
        layers += [(letter, n, "application/vnd.ollama.image.template") for letter, n in others]
        for letter, n, _ in layers:
            self.put(self.blob(letter), n)
        body = {"layers": [{"digest": "sha256:" + digest(l), "mediaType": kind} for l, _, kind in layers]}
        base, version = name.split(":")
        namespace, model = base.split("/") if "/" in base else ("library", base)
        for sub, host in (("manifests", "registry.ollama.ai"), ("manifests-v2", "ollama.com")):
            path = os.path.join(self.models_dir, sub, host, namespace, model, version)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(body, f)
            self.manifest_files.setdefault(name, []).append(path)
        if listed:
            self.fake.tags.append(tag(name, size, weights))

    def ollama_deletes(self, name):
        """What Ollama does: the manifests go, then every blob no manifest names."""
        for path in self.manifest_files.pop(name):
            os.remove(path)
        if self.keep_blobs:
            return
        left = set().union(*(b for b, _ in removal.manifests(self.models_dir).values()), set())
        folder = os.path.join(self.models_dir, "blobs")
        for filename in os.listdir(folder):
            if os.path.normcase(os.path.join(folder, filename)) not in left:
                os.remove(os.path.join(folder, filename))

    def look(self):
        return dict(env=self.env, home=self.home, servers=lambda: self.servers)

    def now(self):
        return self.profiles, self.running, self.state

    def key(self, name):
        return f"{library.OLLAMA}|{name}"

    def delete(self, name, yes=True, ask=None):
        self.asked = []

        def answer(question):
            self.asked.append(question)
            if ask:
                ask()
            return yes

        return removal.delete(self.key(name), self.now, answer, **self.look())

    def deletes(self):
        return [r for r in self.fake.requests if r[0] != "GET"]

    def assert_refused(self, name, *words, **kw):
        title, text = self.delete(name, **kw)
        self.assertEqual(title, removal.REFUSED, text)
        for word in words:
            self.assertIn(word, text)
        self.assertEqual(self.deletes(), [])


class DeleteOllama(OllamaStore):
    def setUp(self):
        super().setUp()
        self.model("spare:1b", "a", 3 * 1024 ** 2)
        self.model("org/keep:2b", "b")  # shares the template blob "f"

    def test_confirm_names_model_and_space_then_only_api_delete(self):
        title, text = self.delete("spare:1b")
        self.assertIn('"spare:1b"', self.asked[0])
        self.assertIn("Frees 3 MB", self.asked[0])  # not the template (blob f) the other model shares
        self.assertIn("permanent", self.asked[0])
        self.assertEqual((title, text), (removal.TITLE, 'Deleted "spare:1b". Freed 3 MB.'))
        self.assertEqual(self.deletes(), [("DELETE", "/api/delete", "spare:1b")])
        self.assertTrue(os.path.exists(self.blob("f")) and os.path.exists(self.blob("b")))

    def test_no_means_nothing_happens(self):
        self.assertIsNone(self.delete("spare:1b", yes=False))
        self.assertEqual(self.deletes(), [])
        self.assertTrue(os.path.exists(self.blob("a")))

    def test_used_by_a_profile(self):
        self.profiles = [Profile(name="Mine", kind="ollama", model="spare:1b")]
        self.assert_refused("spare:1b", "profile: Mine")
        self.assertEqual(self.asked, [])

    def test_llama_profile_or_server_reading_a_blob(self):
        self.profiles = [llama("x/y", extra_args=f'-m "{self.blob("a")}"', name="Direct")]
        self.assert_refused("spare:1b", "Direct")
        self.profiles, self.servers = [], [["llama-server", "-m", self.blob("a")]]
        self.assert_refused("spare:1b", "running llama-server")

    def test_the_hubs_running_model(self):
        self.running, self.state = Profile(name="Was", kind="ollama", model="spare:1b"), STARTING
        self.assert_refused("spare:1b", "running (Was)")

    def test_loaded_in_ollama_under_any_name(self):
        self.model("hub-0123abcd:latest", "a", 3 * 1024 ** 2, listed=False)
        for loaded in ("spare:1b", "hub-0123abcd:latest"):
            self.fake.ps = [{"name": loaded}]
            self.assert_refused("spare:1b", "loaded now")
        self.fake.ps = [{"name": "mystery:latest"}]
        self.assert_refused("spare:1b", "can't tell")

    def test_checked_again_after_the_yes(self):
        def load():
            self.fake.ps = [{"name": "spare:1b"}]

        def add_profile():
            self.profiles = [Profile(name="Late", kind="ollama", model="spare:1b")]

        for change, word in ((load, "loaded now"), (add_profile, "Late")):
            self.fake.ps, self.profiles = [], []
            self.assert_refused("spare:1b", word, ask=change)
            self.assertEqual(len(self.asked), 1)

    def test_files_changed_while_asking(self):
        self.assert_refused("spare:1b", "changed", ask=lambda: self.model("other:1b", "a", 3 * 1024 ** 2))

    def test_weights_held_by_an_old_hub_copy(self):
        self.model("hub-0123abcd:latest", "a", 3 * 1024 ** 2, listed=False)
        title, text = self.delete("spare:1b")
        self.assertIn("Frees 0 MB", self.asked[0])
        self.assertIn("Praetorium's own copy hub-0123abcd:latest", self.asked[0])
        self.assertTrue(os.path.exists(self.blob("a")))
        self.assertEqual(title, removal.TITLE)

    def test_says_what_ollama_really_freed(self):
        self.keep_blobs = True
        self.assertIn("Ollama kept 3 MB", self.delete("spare:1b")[1])
        self.assertTrue(os.path.exists(self.blob("a")))  # the Hub removes none itself

    def test_cannot_tell_so_refuses(self):
        self.fake.tags.append(tag("nofiles:1b", 5))
        self.assert_refused("nofiles:1b", "can't find")
        with open(self.manifest_files["org/keep:2b"][0], "w") as f:
            f.write("not json")
        self.assert_refused("spare:1b", "can't read")
        self.profiles = [llama("x/y", extra_args='"', name="Broken")]
        self.assert_refused("spare:1b", "Broken")

    def test_ollama_off(self):
        old, ollama.PORT = ollama.PORT, 1
        try:
            self.assert_refused("spare:1b", "isn't running")
        finally:
            ollama.PORT = old


class FileDelete(Folders):
    """Cached files, with a fake Recycle Bin (a folder) and fake drive settings."""

    def setUp(self):
        super().setUp()
        self.bin = tempfile.mkdtemp(dir=WORK)
        self.moved = []
        self.profiles, self.servers, self.running, self.state = [], [], None, IDLE
        self.capacity, self.held, self.nuke, self.drive = 10 ** 9, 0, False, 3
        self.fake(BIN, "move", self.move)
        self.fake(BIN, "problem", BIN.problem if not LINUX else lambda items: self.no_trash)
        self.no_trash = ""
        self.fake(recyclebin, "turned_off", lambda: False)
        self.fake(recyclebin, "volume", lambda path: ("X:\\", self.drive, "{fake}"))
        self.fake(recyclebin, "bin_settings", lambda guid: (self.capacity, self.nuke))
        self.fake(recyclebin, "bin_bytes", lambda root: self.held)

    def fake(self, module, name, value):
        self.addCleanup(setattr, module, name, getattr(module, name))
        setattr(module, name, value)

    def move(self, paths):
        for path in paths:
            self.assertTrue(os.path.normcase(path).startswith(os.path.normcase(os.path.realpath(self.home))), path)
            self.moved.append(os.path.relpath(path, os.path.realpath(self.home)))
            shutil.move(path, os.path.join(self.bin, str(len(self.moved))))

    def delete(self, name, yes=True, ask=lambda: None):
        found = self.scan()
        key = next(m.key for m in found.models if m.name == name)
        self.asked = []

        def answer(question):
            self.asked.append(question)
            ask()
            return yes

        look = dict(env=self.env, home=self.home, tags=lambda: [], loaded=lambda: [],
                    servers=lambda: self.servers)
        return removal.delete(key, lambda: (self.profiles, self.running, self.state), answer, **look)

    def assert_refused(self, name, *words, **kw):
        title, text = self.delete(name, **kw)
        self.assertEqual(title, removal.REFUSED, text)
        for word in words:
            self.assertIn(word, text)
        self.assertEqual(self.moved, [])

    def in_hub(self, *parts):
        return os.path.join(".cache", "huggingface", "hub", *parts)


def junction(target, path):
    """A folder that is really another one, made without rights."""
    if LINUX:
        os.symlink(target, path)
    else:
        import _winapi
        _winapi.CreateJunction(target, path)


class DeleteFiles(FileDelete):
    def setUp(self):
        super().setUp()
        self.file = self.repo("org/solo", "solo-Q4_0.gguf", 2 * 1024 ** 2)
        self.addon = self.repo("org/solo", "mmproj-solo.gguf", 1024 ** 2)
        self.put(os.path.join(self.hub, "models--org--solo", "refs", "main"), 3)
        self.lock = self.put(os.path.join(self.hub, ".locks", "models--org--solo", "ff.lock"), 0)
        self.other = self.repo("org/other", "other-Q4_0.gguf", 7)

    def test_last_model_takes_the_repo_folder_to_the_bin(self):
        title, text = self.delete("org/solo:Q4_0")
        question = self.asked[0]
        for words in ('"org/solo:Q4_0"', "3 MB", removal.BIN, "solo-Q4_0.gguf", "mmproj-solo.gguf", "empty"):
            self.assertIn(words, question)
        self.assertEqual((title, self.moved), (removal.TITLE, [self.in_hub("models--org--solo"),
                                                               self.in_hub(".locks", "models--org--solo")]))
        self.assertTrue(os.path.exists(self.other) and os.path.isdir(self.hub))

    def test_no_means_nothing_moves(self):
        self.assertIsNone(self.delete("org/solo:Q4_0", yes=False))
        self.assertEqual(self.moved, [])

    def test_other_files_keep_the_repo_folder(self):
        readme = self.repo("org/solo", "README.md", 5)
        self.delete("org/solo:Q4_0")
        self.assertEqual(sorted(self.moved), sorted(os.path.relpath(p, self.home) for p in (self.file, self.addon)))
        self.assertTrue(os.path.exists(readme) and os.path.exists(self.lock))

    def test_shared_addon_goes_with_the_last_file(self):
        second = self.repo("org/solo", "solo-Q8_0.gguf", 9)
        self.delete("org/solo:Q4_0")
        self.assertIn("add-on stays", self.asked[0])
        self.assertEqual(self.moved, [os.path.relpath(self.file, self.home)])
        self.assertTrue(os.path.exists(self.addon) and os.path.exists(second))
        self.moved = []
        self.delete("org/solo:Q8_0")
        self.assertEqual(self.moved[0], self.in_hub("models--org--solo"))

    def test_flat_llama_cpp_cache(self):
        flat = os.path.join(self.local, "llama.cpp")
        self.put(os.path.join(flat, "o_r_old-Q4_0.gguf"), 30)
        keep = self.put(os.path.join(flat, "o_r_new-Q4_0.gguf"), 30)
        self.delete("o_r_old-Q4_0.gguf")
        self.assertEqual(self.moved, [os.path.join("AppData", "Local", "llama.cpp", "o_r_old-Q4_0.gguf")])
        self.assertTrue(os.path.exists(keep))

    def test_used_or_running(self):
        self.profiles = [llama("org/solo", name="Mine")]
        self.assert_refused("org/solo:Q4_0", "Mine")
        self.profiles = [llama("x/y", name="Extra", extra_args=f'--mmproj "{self.addon}"')]
        self.assert_refused("org/solo:Q4_0", "Extra")
        self.profiles, self.running, self.state = [], llama("org/solo:Q4_0", name="Now"), READY
        self.assert_refused("org/solo:Q4_0", "running (Now)")

    def test_running_servers(self):
        for servers, words in (([["llama-server", "-hf", "org/solo:Q4_0"]], "has it open"),
                               ([None], "can't look into"),
                               ([["llama-server", "--port", "1"]], "doesn't say"),
                               ([["llama-server", "-hf", "a/b", "--models-dir", "d"]], "doesn't say")):
            self.servers = servers
            self.assert_refused("org/solo:Q4_0", words)
        self.servers = [["llama-server", "-hf", "org/other:Q4_0"]]
        self.assertEqual(self.delete("org/solo:Q4_0")[0], removal.TITLE)

    def test_profiles_the_hub_cannot_read(self):
        self.profiles = [llama("x/y", name="Router", extra_args="--models-dir d")]
        self.assert_refused("org/solo:Q4_0", "Router")
        self.profiles = [llama("x/y", name="Broken", extra_args='"')]
        self.assert_refused("org/solo:Q4_0", "Broken")

    def test_checked_again_after_the_yes(self):
        def add_profile():
            self.profiles = [llama("org/solo", name="Late")]

        def start_server():
            self.servers = [["llama-server", "-m", self.file]]

        def bin_fills():
            self.held, self.no_trash = self.capacity, "Too big"

        def file_grows():
            self.put(self.file, 5 * 1024 ** 2)

        for change, word in ((add_profile, "Late"), (start_server, "has it open"), (bin_fills, "Too big"),
                             (file_grows, "changed")):
            self.profiles, self.servers, self.held, self.no_trash = [], [], 0, ""
            self.assert_refused("org/solo:Q4_0", word, ask=change)
            self.assertEqual(len(self.asked), 1)

    @WINDOWS_ONLY
    def test_what_cannot_be_binned_stays(self):
        def refused(word):
            self.assert_refused("org/solo:Q4_0", "never deletes it for good", word)
            self.assertEqual(self.asked, [])

        self.capacity = 1024 ** 2
        refused("Too big")
        self.capacity, self.held = 10 * 1024 ** 2, 9 * 1024 ** 2  # fits alone, not beside what is there
        refused("Too big")
        self.held, self.nuke = 0, True
        refused("delete files at once")
        self.nuke, self.drive = False, 4  # a network drive
        refused("not a built-in drive")
        self.drive = 3
        self.fake(recyclebin, "bin_settings", lambda guid: None)
        refused("doesn't say")
        self.fake(recyclebin, "turned_off", lambda: True)
        refused("not to use")

    @WINDOWS_ONLY
    def test_a_file_in_use_stops_all_of_them(self):
        with open(self.addon, "rb"):
            self.assert_refused("org/solo:Q4_0", "has this file open")

    @WINDOWS_ONLY
    def test_too_long_a_path(self):
        self.fake(recyclebin, "LONGEST", 20)
        self.assert_refused("org/solo:Q4_0", "too long")

    def test_a_bin_that_fails_is_reported_and_nothing_else_deletes(self):
        def fails(paths):
            raise OSError("fake failure")

        self.fake(BIN, "move", fails)
        title, text = self.delete("org/solo:Q4_0")
        self.assertEqual(title, removal.FAILED)
        self.assertIn("fake failure", text)
        self.assertTrue(os.path.exists(self.file) and os.path.exists(self.addon))

    def test_no_trash_there(self):
        """Linux: a drive without a trash, or no python3-gi."""
        self.fake(BIN, "problem", lambda items: "no trash here")
        self.assert_refused("org/solo:Q4_0", "never deletes it for good", "no trash here")
        self.assertEqual(self.asked, [])

    def test_linked_folder_is_not_followed(self):
        outside = os.path.join(self.home, "outside")
        kept = self.put(os.path.join(outside, "far-Q4_0.gguf"), 5)
        snapshots = os.path.join(self.hub, "models--org--far", "snapshots")
        os.makedirs(snapshots)
        junction(outside, os.path.join(snapshots, "abc"))  # needs no rights
        if LINUX:  # a linked snapshot isn't even listed there
            self.assertNotIn("org/far:Q4_0", [m.name for m in self.scan().models])
        else:
            self.assert_refused("org/far:Q4_0", "touches nothing outside")
        junction(outside, os.path.join(self.hub, "models--org--away"))
        self.put(os.path.join(outside, "snapshots", "abc", "away-Q4_0.gguf"), 5)
        self.assert_refused("org/away:Q4_0", "touches nothing outside")
        os.makedirs(os.path.join(self.hub, "models--org--solo", "blobs"))
        junction(outside, os.path.join(self.hub, "models--org--solo", "blobs", "j"))
        self.assert_refused("org/solo:Q4_0", "linked folder")
        self.assertTrue(os.path.exists(kept))


class DeleteLinked(FileDelete):
    """The layout with links to blobs\\. Skipped where Windows won't let this account make links."""

    def link(self, target, repo, name):
        path = os.path.join(self.hub, "models--" + repo.replace("/", "--"), "snapshots", "abc", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            os.symlink(target, path)
        except OSError:
            self.skipTest("Windows won't let this account make links")
        return path

    def test_link_blob_and_lock_go_together(self):
        repo = os.path.join(self.hub, "models--org--l")
        blob = self.put(os.path.join(repo, "blobs", "beef"), 50)
        other = self.put(os.path.join(repo, "blobs", "cafe"), 60)
        link = self.link(blob, "org/l", "l-Q4_0.gguf")
        self.link(other, "org/l", "l-Q8_0.gguf")
        lock = self.put(os.path.join(self.hub, ".locks", "models--org--l", "beef.lock"), 0)
        self.delete("org/l:Q4_0")
        self.assertEqual(self.moved, [os.path.relpath(p, self.home) for p in (link, blob, lock)])
        self.assertTrue(os.path.exists(other))

    def test_link_to_outside_is_left_alone(self):
        far = self.put(os.path.join(self.home, "far.gguf"), 50)
        self.link(far, "org/out", "out-Q4_0.gguf")
        self.assert_refused("org/out:Q4_0", "touches nothing outside")


class DeleteSimulatedLinks(FileDelete):
    """The same logic with links only pretended: plain files that realpath() sends to a blob."""

    def setUp(self):
        super().setUp()
        self.links = {}  # long form of the link -> its blob
        real, islink = os.path.realpath, os.path.islink
        self.long = real
        self.fake(os.path, "realpath", lambda p, **kw: self.links.get(os.path.normcase(real(p)), real(p, **kw)))
        self.fake(os.path, "islink", lambda p: os.path.normcase(real(p)) in self.links or islink(p))
        self.repo_dir = os.path.join(self.hub, "models--org--l")

    def link(self, target, name, snapshot="abc"):
        path = self.put(os.path.join(self.repo_dir, "snapshots", snapshot, name), 0)
        self.links[os.path.normcase(self.long(path))] = self.long(target)
        return path

    def test_every_link_the_blob_and_its_lock_go_together(self):
        blob = self.put(os.path.join(self.repo_dir, "blobs", "beef"), 2 * 1024 ** 2)
        other = self.put(os.path.join(self.repo_dir, "blobs", "cafe"), 60)
        links = [self.link(blob, "l-Q4_0.gguf", s) for s in ("abc", "older")]
        self.link(other, "l-Q8_0.gguf")
        lock = self.put(os.path.join(self.hub, ".locks", "models--org--l", "beef.lock"), 0)
        self.assertEqual(self.delete("org/l:Q4_0")[0], removal.TITLE)
        self.assertIn("2 MB", self.asked[0])  # the blob, once
        self.assertEqual(self.moved, [os.path.relpath(p, self.home) for p in (*links, blob, lock)])
        self.assertTrue(os.path.exists(other))

    def test_a_link_to_outside_is_left_alone(self):
        far = self.put(os.path.join(self.home, "far.gguf"), 50)
        self.link(far, "l-Q4_0.gguf")
        self.assert_refused("org/l:Q4_0", "touches nothing outside")

    def test_a_blob_also_linked_from_another_repo_stays(self):
        blob = self.put(os.path.join(self.repo_dir, "blobs", "beef"), 50)
        self.link(blob, "l-Q4_0.gguf")
        self.repo_dir = os.path.join(self.hub, "models--org--z")
        self.link(blob, "z-Q4_0.gguf")
        self.assert_refused("org/l:Q4_0", "linked from outside")


@WINDOWS_ONLY
@unittest.skipUnless(os.environ.get("HUB_TEST_RECYCLE"), "uses the real Recycle Bin: set HUB_TEST_RECYCLE=1")
class RealBin(unittest.TestCase):
    """Windows itself, with tiny files made here. Leaves them in the Recycle Bin."""

    def make(self):
        path = os.path.join(tempfile.mkdtemp(dir=WORK), "bin-check.gguf")
        with open(path, "wb") as f:
            f.write(b"fake")
        return path

    def test_a_delete_that_is_not_to_the_bin_is_stopped(self):
        path = self.make()
        with self.assertRaises(OSError):
            REAL_MOVE([path], flags=recyclebin.FOF_NO_UI | recyclebin.FOFX_EARLYFAILURE)
        self.assertTrue(os.path.exists(path))

    def test_move(self):
        root = tk.Tk()  # the Hub calls it from its window's thread
        self.addCleanup(root.destroy)
        root.update()
        path = self.make()
        self.assertEqual(recyclebin.problem([path]), "")
        REAL_MOVE([path])
        self.assertFalse(os.path.exists(path))


class DeleteDialog(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)  # as AddButton.let_go()

    def test_cancel_is_the_default(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        theme.apply(root)
        seen = {}

        def press(event_name):
            box = dialogs.current()
            if box is None or not box.winfo_viewable():
                root.after(20, press, event_name)
                return
            focus = box.focus_get()
            seen["focus"] = focus.cget("text") if focus else None
            box.focus_force()
            box.update()
            box.event_generate(event_name)

        for event_name in ("<Return>", "<Escape>"):
            root.after(100, press, event_name)
            self.assertIs(dialogs.askdelete("Delete model", "Delete \"x\"?", root), False, event_name)


if __name__ == "__main__":
    unittest.main()
