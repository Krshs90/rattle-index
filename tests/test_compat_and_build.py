import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import build  # noqa: E402
import compat  # noqa: E402


class TestCompatAndBuild(unittest.TestCase):
    def provide(self, module, repos, modules=None, files=None, url="https://github.com/Ann/app", branch=True):
        """Run provide_modules on a project with this MODULE.bazel, where only these repositories exist."""
        from unittest import mock
        tried = []

        def fake_clone(repo, ref, dest, env):
            tried.append((repo, ref))
            if (repo, ref) not in repos:
                return 128, "not found", 0
            for name, text in repos[repo, ref].items():
                (dest / name).parent.mkdir(parents=True, exist_ok=True)
                (dest / name).write_text(text, encoding="utf-8")
            return 0, "", 0

        with tempfile.TemporaryDirectory() as td:
            work = pathlib.Path(td)
            root = work / "repo"
            root.mkdir()
            for name, text in {"MODULE.bazel": module, **(files or {})}.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            with mock.patch.object(compat, "clone_repo", fake_clone), mock.patch.object(compat, "sh", lambda *a: (0 if branch else 1, "", 0)):
                resolved = compat.provide_modules(root, root, url, work, {}, modules or {})
            out = (root / "MODULE.bazel").read_text(encoding="utf-8")
            return resolved, out.replace(work.resolve().as_posix(), "WORK"), tried

    def test_neighbours_come_from_the_same_author(self):
        def dep(name, path):
            return f'bazel_dep(name = "{name}")\nlocal_path_override(\n    module_name = "{name}",\n    path = "{path}",  # "a" (b)\n)\n'
        json = {"MODULE.bazel": 'module(name = "rattle_json")\nbazel_dep(name = "rattle")\n'}
        repos = {
            ("https://github.com/Ann/rattle-json", None): json,
            ("https://github.com/bob/rattle-json", "main"): json,
            ("https://github.com/Ann/web", None): {"http/MODULE.bazel": 'module(name = "rattle_http")\n' + dep("rattle_bytes", "../../bytes")
                                                   + 'bazel_dep(name = "tests", dev_dependency = True)\n'},
            ("https://github.com/Ann/bytes", None): {"MODULE.bazel": 'module(name = "rattle_bytes")\n'},
        }
        mods = {"rattle_json": [("https://github.com/bob/rattle-json", "main", None, None)]}
        module = ('module(name = "app")\n' + dep("rattle", "../rattle/rattle") + dep("rattle_json", "../rattle-json") + dep("rattle_http", "../web/http")
                  + dep("unknown", "../x") + dep("local", "third_party/local") + 'bazel_dep(name = "platforms", version = "1.0.0")\n')
        resolved, out, tried = self.provide(module, repos, mods, {"third_party/local/MODULE.bazel": 'module(name = "local")\n'})
        self.assertEqual(resolved, ["rattle_json", "rattle_http", "rattle_bytes"])
        self.assertNotIn(("https://github.com/bob/rattle-json", "main"), tried)
        self.assertFalse([t for t in tried if "platforms" in t[0] or "tests" in t[0]])
        self.assertIn('local_path_override(module_name = "rattle_http", path = "WORK/deps/rattle_http/http")', out)
        self.assertIn('local_path_override(module_name = "rattle_bytes", path = "WORK/deps/rattle_bytes")', out)
        for kept in ('path = "../x"', 'path = "third_party/local"', 'bazel_dep(name = "rattle")'):
            self.assertIn(kept, out)
        for gone in ('path = "../rattle/rattle"', 'path = "../rattle-json"', 'path = "../web/http"'):
            self.assertNotIn(gone, out)

    def test_modules_without_an_override(self):
        tls = {"MODULE.bazel": 'module(name = "tls_crypto")\n'}
        # Named with no version, as the author passes --override_module: the author's repository of that name.
        self.assertEqual(self.provide('bazel_dep(name = "tls_crypto")\n', {("https://github.com/Ann/tls-crypto", None): tls})[0], ["tls_crypto"])
        # A repository of that name that holds another module is not it.
        self.assertEqual(self.provide('bazel_dep(name = "tls")\n', {("https://github.com/Ann/tls", None): tls})[0], [])
        # In no registry, with a version: that release of the author's own project, and never of somebody else's.
        mods = {"tls_crypto": [("https://github.com/bob/tls", "v9", "b" * 40, None), ("https://github.com/ann/tls-crypto", "v2", "a" * 40, None)]}
        dep = 'bazel_dep(name = "tls_crypto", version = "1.0.0")\n'
        resolved, _, tried = self.provide(dep, {("https://github.com/ann/tls-crypto", "v1.0.0"): tls}, mods, branch=False)
        self.assertEqual((resolved, tried), (["tls_crypto"], [("https://github.com/ann/tls-crypto", "v1.0.0")]))
        resolved, out, tried = self.provide(dep, {}, mods, branch=False)
        self.assertEqual((resolved, out), ([], dep))
        self.assertEqual(tried[1:], [("https://github.com/ann/tls-crypto", "a" * 40)])

    def build_failure(self, log, targets=("//:app",), rc=1):
        from unittest import mock
        with mock.patch.object(compat, "sh", lambda *a: (rc, log, 1.0)):
            r = compat._bazel_steps({}, "main", None, {}, ["bazel"], list(targets), True, False, {}, None)
        return r["status"], r["stage"], "index entry" in r["detail"]

    def test_who_is_blamed_for_a_failed_build(self):
        no = "ERROR: /repo/BUILD.bazel:3:1: no such target '//{0}': target not declared\n"
        self.assertEqual(self.build_failure(no.format(":app")), ("fail", "plan", True))
        self.assertEqual(self.build_failure("ERROR: no such package 'lib': BUILD file not found\n", ["//lib"]), ("fail", "plan", True))
        # The project's own files name a label that is not there.
        self.assertEqual(self.build_failure(no.format("sync:sync")), ("fail", "code-build", False))
        self.assertEqual(self.build_failure("ERROR: no such package 'tr/checks': BUILD file not found\n"), ("fail", "code-build", False))
        # The label is missing because the BUILD file that declares it is wrong.
        self.assertEqual(self.build_failure("ERROR: Traceback (most recent call last):\nError in fail: proofs/ may have only .antt files\n" + no.format(":app")),
                         ("fail", "code-build", False))
        self.assertEqual(self.build_failure("ERROR: /repo/BUILD.bazel:4:1: //:app: no such attribute 'stands_in' in '_library' rule\n" + no.format(":app")),
                         ("fail", "code-build", False))
        self.assertEqual(compat.first_error("ERROR: /repo/BUILD.bazel:4:1: Running the step failed: (Exit 1): rattle failed: error executing X\n"
                                            "\nerror: nothing named `alloc` is in scope\n"), "error: nothing named `alloc` is in scope")
        goal = "error: 1 goal is open\n    otherwise answer each goal in proofs/, like this:\n"
        self.assertEqual(self.build_failure(goal), ("proof-fail", "prove", False))
        self.assertEqual(self.build_failure("error: has no field `some`\n   --> proofs/A.antt:453:32\n"), ("proof-fail", "prove", False))
        self.assertEqual(self.build_failure("error: expected `T`\n   --> src/a.rt:1:2\n"), ("fail", "code-build", False))
        self.assertEqual(self.build_failure("Loading:\n(timed out after 900s)", rc=-1), ("timeout", "code-build", False))

    def test_mounts_in_the_rattle_tree(self):
        with tempfile.TemporaryDirectory() as td:
            home = pathlib.Path(td)
            for d in ("reference/mounts/core", "reference/mounts/generated", "logic/semantics/language"):
                (home / "rattle" / d).mkdir(parents=True)
                (home / "rattle" / d / "antt-project.json").write_text("{}")
            (home / "rattle" / "examples").mkdir()

            def found(name, path):
                got = compat.rattle_mount(name, path, home)
                return got and pathlib.Path(got).relative_to(home / "rattle").as_posix()
            self.assertEqual(found("RattleLanguage", "../rattle/rattle/logic/semantics/language"), "logic/semantics/language")
            self.assertEqual(found("Rattle.core.specs", ".cache/core"), "reference/mounts/core")
            self.assertEqual(found("RattleGenerated", ".cache/prelude"), "reference/mounts/generated")
            self.assertIsNone(found("svm", "../svm-antt"))
            self.assertIsNone(found("examples", "../rattle/rattle/examples"))
            self.assertIsNone(compat.rattle_mount("RattleGenerated", "x", None))

            p = home / "antt-project.json"
            for src, want in (("specs", "specs"), ("gone", None), (["specs"], None)):
                (home / "specs").mkdir(exist_ok=True)
                p.write_text(__import__("json").dumps({"name": "x", "src": src}))
                self.assertEqual(compat.antt_source(p), want)

    def test_logo_loop_has_no_visible_end(self):
        css = (compat.ROOT / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn('<use href="#reel-mark" y="97.31"/>', build.REEL_SVG)
        self.assertIn("100% { transform: translateY(-97.31px); }", css)
        colours = [c for c in build.REEL_SVG.split('class="')[1:] if c.startswith("m-")]
        self.assertEqual([c[:3] for c in colours], ["m-a", "m-b"] * 3)

    def test_force_rmtree_read_only(self):
        import os
        import stat
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td) / "out" / "ro"
            d.mkdir(parents=True)
            f = d / "file"
            f.write_text("x", encoding="utf-8")
            os.chmod(f, stat.S_IREAD)
            os.chmod(d, stat.S_IREAD | stat.S_IEXEC)
            compat.force_rmtree(pathlib.Path(td) / "out")
            self.assertFalse((pathlib.Path(td) / "out").exists())

    def test_proof_rotation_and_preservation(self):
        prev = {
            "a": {compat.OS: {"proof_checked_at": "2026-12-20T00:00:00Z"}},
            "b": {compat.OS: {"proof_checked_at": "2026-12-01T00:00:00Z"}},
        }
        self.assertEqual(compat.proof_order(["a", "b", "c"], prev), ["c", "b", "a"])
        proved = {"status": "proved", "stage": "prove", "ref": "main", "commit": "a" * 40, "toolchain": "0.1.0"}
        code = {"status": "code", "stage": "code-build", "ref": "main", "commit": "a" * 40, "toolchain": "0.1.0"}
        self.assertTrue(compat.keep_proof_result(proved, code))
        self.assertFalse(compat.keep_proof_result(proved, dict(code, ref="v2")))
        # The branch kept its name but moved, or nobody recorded what was proved: the old result says nothing.
        self.assertFalse(compat.keep_proof_result(proved, dict(code, commit="b" * 40)))
        no_commit = {k: v for k, v in proved.items() if k != "commit"}
        self.assertFalse(compat.keep_proof_result(no_commit, {k: v for k, v in code.items() if k != "commit"}))
        self.assertFalse(compat.keep_proof_result(proved, dict(code, status="fail")))
        self.assertFalse(compat.keep_proof_result(None, code))

    def run_all(self, entries, run_bazel, **kw):
        """Run compat.run_all over stub entries and return (results file, exception that stopped the run)."""
        import json
        m = {"exists": True, "default_branch": "main", "latest_tag": None}
        stubs = {
            "load_entries": lambda: {i: (None, {"kind": "crate", "repo": f"https://github.com/a/{i}"}) for i in entries},
            "load_meta": lambda: {i: m for i in entries},
            "toolchain_info": lambda: (None, "0.1.0", "abc"),
            "find_antt_bin": lambda home: None,
            "find_antt_lib": lambda home: None,
            "run_bazel": run_bazel,
        }
        real = {k: getattr(compat, k) for k in (*stubs, "BASE", "CACHE_DIR")}
        with tempfile.TemporaryDirectory() as td:
            out, stopped = pathlib.Path(td) / "out.json", None
            try:
                for k, v in stubs.items():
                    setattr(compat, k, v)
                compat.CACHE_DIR = pathlib.Path(td) / "cache"
                compat.run_all(out, **kw)
            except BaseException as ex:
                stopped = ex
            finally:
                for k, v in real.items():
                    setattr(compat, k, v)
            return json.loads(out.read_text(encoding="utf-8"))["results"], stopped

    def test_a_stopped_run_keeps_the_results_it_has(self):
        def run_bazel(e, *a, **k):
            if e["repo"].endswith("/c"):
                raise KeyboardInterrupt
            return {"status": "proved", "stage": "prove"}
        results, stopped = self.run_all(["a", "b", "c", "d"], run_bazel)
        self.assertIsInstance(stopped, KeyboardInterrupt)
        self.assertEqual({k: r["status"] for k, r in results.items()}, {"a": "proved", "b": "proved"})
        self.assertIn("proof_checked_at", results["a"])

    def test_a_runner_error_costs_one_entry_and_blames_no_project(self):
        def run_bazel(e, *a, **k):
            if e["repo"].endswith("/b"):
                raise OSError("disk full")
            return {"status": "code", "stage": "code-build"}
        results, stopped = self.run_all(["a", "b", "c"], run_bazel)
        self.assertIsNone(stopped)
        self.assertEqual(sorted(results), ["a", "c"])
        _, stopped = self.run_all(["b"], run_bazel)
        self.assertIsInstance(stopped, SystemExit)

    def generate(self, files, entry, name="My-Crate"):
        with tempfile.TemporaryDirectory() as td:
            for path, text in files.items():
                p = pathlib.Path(td) / path
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
            pkg, crate = compat.generate_package(pathlib.Path(td) / entry, name)
            rel = pkg.relative_to(td).as_posix()
            return rel, crate, (pkg / "BUILD.bazel").read_text(encoding="utf-8"), (pkg / "MODULE.bazel").read_text(encoding="utf-8")

    def test_generated_build_files(self):
        proofs = "from Rattle.core.crate.x use a\nfrom Rattle.bank.crate.needs use b\n"
        pkg, crate, text, module = self.generate(
            {"app/src/main.rt": "use os::linux;\nuse std::os::fd;\n// heap::x\nfn main() {}\n", "app/proofs/Lib.antt": proofs},
            "app/src/main.rt")
        self.assertEqual((pkg, crate), ("app", "bank"))  # the name its proofs import
        self.assertIn('rattle_binary(\n    name = "bank",\n    root = "src/main.rt",', text)
        self.assertIn('deps = ["@rattle//library/std", "@rattle//library/os"]', text)
        self.assertNotIn("const_eval", text)
        self.assertIn('bazel_dep(name = "rattle")', module)

        pkg, crate, text, _ = self.generate(
            {"src/lib.rt": "mod a;\n", "src/a.rt": "static N: AtomicUsize = AtomicUsize::new(0);\n"}, "src/lib.rt")
        self.assertEqual((pkg, crate), (".", "my_crate"))
        self.assertIn("rattle_library(", text)
        self.assertIn("const_eval = True", text)

        pkg, _, text, _ = self.generate({"check/main.rt": "fn main() {}\n"}, "check/main.rt")
        self.assertEqual(pkg, "check")
        self.assertIn('srcs = glob(["**/*.rt", "**/*.rs"], allow_empty = True)', text)
        self.assertEqual(self.generate({"src/lib.rt": ""}, "src/lib.rt", "std")[1], "crate_std")

    def test_generated_build_files_never_blame_the_project(self):
        def r(status, has_proofs=False):
            return compat.generated_result({"status": status, "stage": "prove", "detail": "error: x"}, has_proofs)
        self.assertEqual(r("proved")["status"], "proved")
        self.assertTrue(r("proved")["generated_build"])
        self.assertEqual(r("fail")["status"], "skip")
        self.assertIn("generates", r("fail")["reason"])
        self.assertEqual((r("proof-fail")["status"], r("proof-fail", True)["status"]), ("code", "code"))
        self.assertIn("ships no proofs", r("proof-fail")["detail"])
        self.assertIn("not accepted", r("proof-fail", True)["detail"])

    def test_a_generated_build_of_a_part_is_not_called_proved(self):
        files = {
            "app/src/main.rt": "mod a;\n// mod gone;\n#[path = \"x/odd.rt\"]\nmod b;\nfn main() {}\n",
            "app/src/a.rt": "pub(crate) mod c;\n", "app/src/a/c.rt": "", "app/src/x/odd.rt": "",
            "app/src/gone.rt": "", "app/src/old.rs": "", "other/src/lib.rt": "",
            "host/main.rs": "", "tests/t.rt": "", "examples/e/src/main.rt": "",
        }
        with tempfile.TemporaryDirectory() as td:
            for path, text in files.items():
                p = pathlib.Path(td) / path
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
            coverage = compat.crate_coverage(td, pathlib.Path(td) / "app/src/main.rt")
        self.assertEqual(coverage, (4, ["app/src/gone.rt", "app/src/old.rs", "host/main.rs", "other/src/lib.rt"]))
        r = compat.generated_result({"status": "proved", "stage": "prove"}, False, coverage)
        self.assertEqual(r["status"], "partial")
        self.assertIn("4 of the project's 8 source files", r["detail"])
        self.assertEqual(compat.generated_result({"status": "proved"}, False, (4, []))["status"], "proved")

    def test_compat_entry_selects_a_generated_build(self):
        m = {"exists": True, "default_branch": "main", "latest_tag": None}
        e = {"kind": "app", "repo": "https://github.com/a/b", "build": {"system": "none"}, "compat": {"entry": "src/main.rt"}}
        self.assertEqual(compat.plan(e, m), ("rattle-cli", "main"))

    def test_workflow_shards_match_the_matrix(self):
        import re
        text = (compat.ROOT / ".github" / "workflows" / "compat.yml").read_text(encoding="utf-8")
        n = int(re.search(r"^  SHARDS: (\d+)$", text, re.M)[1])
        shards = re.search(r"^        shard: \[(.*)\]$", text, re.M)[1]
        self.assertEqual([int(s) for s in shards.split(",")], list(range(n)))

    def test_antt_dependency_mounts_are_rewritten(self):
        import json
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            root = td / "repo"
            root.mkdir()
            lib = td / "lib"
            (lib / "native").mkdir(parents=True)
            (root / "antt-project.json").write_text(json.dumps({"name": "perc", "mounts": {"std": "../s", "svm": "../svm-antt"}}))

            def fake_clone(repo, ref, dest, env):
                dest.mkdir(parents=True)
                (dest / "antt-project.json").write_text(json.dumps({"name": "svm", "mounts": {"std": "../rattle-src/std", "svm": "."}}))
                return 0, "", 0

            real = compat.clone_repo
            compat.clone_repo = fake_clone
            try:
                resolved = []
                compat.rewrite_antt_project(root / "antt-project.json", lib, {"svm": ("https://x/svm", "main", None)}, td, {}, resolved)
            finally:
                compat.clone_repo = real
            self.assertEqual(resolved, ["svm"])
            dep = json.loads((td / "deps" / "svm" / "antt-project.json").read_text())["mounts"]
            self.assertEqual(dep["std"], str(lib))
            self.assertEqual(dep["svm"], ".")

    def prove(self, files, targets, log="", rc=0, native=None, in_tree=""):
        """Run the Bazel steps with a stubbed Bazel whose code build passes and proof build returns rc and log."""
        with tempfile.TemporaryDirectory() as td:
            for name, text in files.items():
                p = pathlib.Path(td) / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
            gaps = compat.proof_gaps(td, in_tree)
        runs = iter([(0, "", 1.0), (rc, log, 1.0)])
        real, compat.sh = compat.sh, lambda *a, **k: next(runs)
        try:
            return compat._bazel_steps({"native": native or {}}, "main", ".", {}, ["bazel"], targets, True, False, {}, gaps)
        finally:
            compat.sh = real

    def test_proof_build_that_excludes_code_is_not_proved(self):
        lib = 'rattle_library(name = "a")\n'
        off = 'rattle_library(name = "b", proved = False)\n'
        self.assertEqual(self.prove({"BUILD.bazel": lib}, ["//..."])["status"], "proved")
        r = self.prove({"BUILD.bazel": lib, "net/BUILD.bazel": off}, ["//..."])
        self.assertEqual((r["status"], r["proved_false_targets"]), ("partial", ["//net:b"]))
        r = self.prove({"BUILD.bazel": 'rattle_library(name = "a", unproved = ["io"])'}, ["//:a"])
        self.assertEqual((r["status"], r["unproved_modules"]), ("partial", ["io"]))
        # Nothing that was built was proved: all targets opt out, or the one asked for does.
        self.assertEqual(self.prove({"BUILD.bazel": off}, ["//..."])["status"], "code")
        self.assertEqual(self.prove({"BUILD.bazel": lib, "b/BUILD.bazel": off}, ["//b"])["status"], "code")
        self.assertEqual(self.prove({"BUILD.bazel": lib, "b/BUILD.bazel": off}, ["//lib/x/b:b"], in_tree="lib/x")["status"], "code")
        commented = 'rattle_library(\n    name = "a",  # was proved = False\n)\n# rattle_library(name = "old", proved = False)\n'
        self.assertEqual(self.prove({"BUILD.bazel": commented}, ["//..."])["status"], "proved")

    def test_axioms_come_from_shims_sources_or_the_log(self):
        lib = {"BUILD.bazel": 'rattle_library(name = "a")\n'}
        for log in ("checked 12 modules, 0 axioms used", "accepted, no axioms", "axioms: []", "axioms used: none", ""):
            self.assertEqual(self.prove(lib, ["//:a"], log)["status"], "proved", log)
        for log in ("accepted:with-axioms", "10 axioms used", "axioms: [Foo.bar]", "0 axioms in a; b uses axiom Foo"):
            self.assertEqual(self.prove(lib, ["//:a"], log)["status"], "axioms", log)
        self.assertEqual(self.prove(lib, ["//:a"], native={"foreign_shims": True})["status"], "axioms")
        self.assertEqual(self.prove({"BUILD.bazel": 'rattle_library(name = "a", shims = ":c")'}, ["//:a"])["status"], "axioms")
        self.assertEqual(self.prove(dict(lib, **{"proofs/L.antt": "axiom choice : Empty\n"}), ["//:a"])["status"], "axioms")
        self.assertEqual(self.prove(dict(lib, **{"tests/L.antt": "axiom choice : Empty\n"}), ["//:a"])["status"], "proved")

    def test_failed_proof_build_is_not_reported_as_not_run(self):
        r = self.prove({"BUILD.bazel": 'rattle_library(name = "a")'}, ["//:a"], "error: postcondition rejected", rc=1)
        self.assertEqual((r["status"], r["stage"], r["detail"]), ("proof-fail", "prove", "error: postcondition rejected"))
        self.assertEqual(self.prove({}, ["//:a"], "", rc=-1)["status"], "timeout")

    def test_every_status_has_a_label_icon_and_schema_value(self):
        import json
        schema = json.loads((compat.ROOT / "schema" / "index.schema.json").read_text(encoding="utf-8"))
        text = json.dumps(schema)
        for st in ("proved", "axioms", "partial", "code", "proof-fail", "fail", "timeout"):
            self.assertIn(st, build.README_CI)
            self.assertIn(st, build.CI_ICON)
            self.assertIn(f'"{st}"', text)

    def test_every_readme_line_icon_has_a_small_file(self):
        small = compat.ROOT / build.README_ICON / "small"
        names = {"star", "warn", "archived", *build.README_TIER_SHORT, *(build.CI_ICON[c] for c in build.README_CI)}
        self.assertEqual({n for n in names if not (small / f"{n}.svg").exists()}, set())

    def test_plan_modes(self):
        m = {"exists": True, "default_branch": "main", "latest_tag": None}
        e_bazel = {"kind": "crate", "repo": "https://github.com/a/b", "build": {"system": "bazel"}}
        e_antt = {"kind": "proof-lib", "repo": "https://github.com/a/c", "build": {"system": "antt"}}
        e_ed = {"kind": "editor", "repo": "https://github.com/a/d"}
        self.assertEqual(compat.plan(e_bazel, m), ("bazel", "main"))
        self.assertEqual(compat.plan(e_antt, m), ("antt", "main"))
        self.assertEqual(compat.plan(e_ed, m)[0], "skip")

    def test_build_snippets(self):
        e_b = {
            "name": "rattly",
            "repo": "https://github.com/boracomet/rattly",
            "build": {"system": "bazel", "module": "rattle_web", "targets": ["//:rattle_web"]},
        }
        m_b = {"default_branch": "main", "latest_tag": None}
        sn = build.build_snippet(e_b, m_b)
        self.assertIn('bazel_dep(name = "rattle_web")', sn)
        self.assertIn('@rattle_web//:rattle_web', sn)

        e_a = {
            "name": "percolator-antt",
            "repo": "https://github.com/aeyakovenko/percolator-antt",
            "build": {"system": "antt", "mount": "perc"},
        }
        sn_a = build.build_snippet(e_a, m_b)
        self.assertIn('"perc": "../percolator-antt"', sn_a)


if __name__ == "__main__":
    unittest.main()
