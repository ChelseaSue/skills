"""Regression tests with isolated inputs. No customer work products needed."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1] / "skills"
REQ = "HODM-SWRD-GEN-DEMO-BTN-00001"
COMP = REQ.replace("SWRD", "SWAD")
SRS = f"| 需求ID | {REQ} |\n|---|---|\n"
SAD = f"| 组件ID | 组件名 | 实现需求 |\n|---|---|---|\n| {COMP} | BTN | {REQ} |\n"


class Contract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)

    def write(self, name, data):
        (self.path / name).write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf8")

    def call(self, skill, script, *args, ok=True):
        r = subprocess.run([sys.executable, "-B", "-X", "utf8", BASE / skill / "scripts" / (script + ".py"),
                            *args], cwd=self.path, encoding="utf8", capture_output=True, timeout=60)
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        return r.stdout if ok else r.stdout + r.stderr

    def test_trace(self):
        for source, design, good in [
            ("# empty", SAD, False), (SRS, REQ, False),
            (SRS, SAD.replace(REQ, "—") + "\n# 待分配\n" + REQ, False),
            (SRS, SAD, True),
            (SRS, SAD.replace(REQ, "—") + f"\n| 需求 ID | 实现组件 |\n|---|---|\n| {REQ} | {COMP} |", True),
        ]:
            self.write("s.md", source)
            self.write("a.md", design)
            r = self.call("sad-generator", "trace_check", "--srs", "s.md", "--sad", "a.md",
                          "--reverse", "--json", ok=good)
            self.assertEqual(json.loads(r)["coverage_rate"] == 100, good)
            if not good:
                message = self.call("sad-generator", "trace_check", "--srs", "s.md", "--sad", "a.md",
                                    "--reverse", ok=False)
                self.assertNotIn("100%", message)
            self.assertEqual((self.path / "a.md").read_text("utf8"), design)

    def test_word_converted_srs_with_html_tables(self):
        """A Word SRS converted to Markdown keeps tables with merged cells as HTML (docconv / pandoc). Both the
        two-column field table and the one-row-per-requirement table count as definitions; a mention outside a
        table does not."""
        field = (f'<table><tr><th colspan="2">需求表</th></tr><tr><td>需求ID</td><td>{REQ}</td></tr>'
                 "<tr><td>标题</td><td>按键<br/>消抖</td></tr></table>")
        rows = (f'<table><tr><td>需求ID</td><td>标题</td></tr><tr><td>{REQ}</td><td>按键消抖</td></tr>'
                f'<tr><td colspan="2">说明</td></tr></table>')
        for source, good in ((field, True), (rows, True), (f"正文提到 {REQ}", False)):
            self.write("s.md", "# SRS\n" + source + "\n")
            self.write("a.md", SAD)
            r = json.loads(self.call("sad-generator", "trace_check", "--srs", "s.md", "--sad", "a.md",
                                     "--reverse", "--json", ok=good))
            self.assertEqual((r["srs_requirements"], r["coverage_rate"]), (1, 100.0) if good else (0, None))
        import runpy
        tc = runpy.run_path(str(BASE / "sad-generator/scripts/trace_common.py"))
        reqs = tc["parse_requirements"](field)
        self.assertEqual([(q.id, q.title) for q in reqs], [(REQ, "按键 消抖")])
        for skill in ("srs-generator", "swdd-generator", "code-generator"):     # the copies stay the same
            self.assertEqual((BASE / skill / "scripts/trace_common.py").read_bytes(),
                             (BASE / "sad-generator/scripts/trace_common.py").read_bytes(), skill)

    def test_unit_ids(self):
        def table(rows):
            return "| Unit ID | Unit Name |\n|---|---|\n" + "".join(
                f"| DEMO_unit_{idx:02d} | {name} |\n" for idx, name in rows)
        self.write("before.md", table([(1, "A"), (2, "B")]))
        for kind in ("incremental", "revise"):
            for number in (2, 1):
                self.write(kind + ".md", table([(number, "B")]))
                self.call("swdd-generator", "check_units", "before.md", kind + ".md", "--record", ok=number == 2)

    def test_empty_swdd(self):
        self.write("D.md", "# title")
        for args in (["--summary"], ["-o", "model.json"]):
            self.call("swuv", "parse_swdd", "D.md", *args, ok=False)
        self.assertFalse((self.path / "model.json").exists())

    def generate(self, names, value=20, ok=True):
        self.write("spec.json", {})
        self.write("m.json", {"component": "Demo", "functions": [
            {"name": n, "unit_id": "U_" + n, "branches": [],
             "chart_nodes": {"Start": "Start", "End": f"return {value}"},
             "chart_edges": [{"src": "Start", "dst": "End", "label": "", "number": None, "outcome": ""}]}
            for n in names]})
        self.call("swuv", "gen_cases", "--spec", "spec.json", "--model", "m.json", "-o", "cases.json", ok=ok)
        return json.loads((self.path / "cases.json").read_text("utf8"))["cases"]

    def test_migration_delete_append(self):
        self.write("cases.json", {"cases": [
            dict(unit_name=n, unit_id="U_" + n, case_id=f"SUT-{i:05d}", case_name=n+".001",
                 covers_branches=[]) for n, i in [("A", 17), ("B", 10)]]})
        b = self.generate("B")[0]
        self.assertEqual(b["case_id"], "SUT-00010")
        self.assertEqual(self.generate("B")[0], b)
        self.assertEqual(self.generate("BC")[1]["case_id"], "SUT-00018")

    def test_ambiguous_migration_preserves_original(self):
        c = dict(unit_name="A", unit_id="U_A", case_id="SUT-00010", case_name="A.001", covers_branches=[])
        self.write("cases.json", {"cases": [c, c]})
        before = (self.path / "cases.json").read_bytes()
        self.generate("A", ok=False)
        self.assertEqual((self.path / "cases.json").read_bytes(), before)

    def test_reconcile_reserves_retired_numbers(self):
        import runpy
        lib = runpy.run_path(str(BASE / "swuv/scripts/case_registry.py"))
        self.generate("ABC")
        self.generate("AB")
        old = json.loads((self.path / "cases.json").read_text("utf8"))
        name, cid = lib["next_ids"](old["cases"] + old["retired"], "B", {})
        self.assertEqual((name, cid), ("B.002", "SUT-00004"))

    def test_stale(self):
        self.generate("B")
        b = self.generate("B", 50)[0]
        self.assertEqual(b["text_status"], "stale")
        msg = self.call("swuv", "build_deliverables", "--cases", "cases.json", "--model", "m.json",
                        "--spec", "spec.json", "--only", "cases", ok=False)
        self.assertIn("review case text", msg)
        self.assertFalse(list(self.path.rglob("*.xlsx")))
        entry = {"steps": "call", "expected": "20"}
        self.write("text.json", {"B": {"whole": entry}})
        args = ("swuv", "apply_case_text", "--cases", "cases.json", "--text", "text.json")
        self.call(*args, ok=False)
        entry.update(expected="50", reviewed_fingerprint=b["fingerprint"])
        self.write("text.json", {"B": {"whole": entry}})
        self.call(*args)
        self.assertEqual(self.generate("B", 50)[0]["expected"], "50")
        self.write("spec.json", {"defines": ["FEATURE_X"]})
        error = self.call("swuv", "build_deliverables", "--cases", "cases.json", "--model", "m.json",
                          "--spec", "spec.json", "--only", "cases", ok=False)
        self.assertIn("configuration changed", error)


    def test_legacy_cases_are_confirmed_by_command(self):
        """cases.json without fingerprints (written before the registry): every case is stale once; a reviewer
        confirms the path text with --confirm instead of copying fingerprints, and a "*" default cannot."""
        self.write("cases.json", {"cases": [dict(unit_name="B", unit_id="U_B", case_id="SUT-00010",
                                                 case_name="B.001", covers_branches=[])]})
        b = self.generate("B")[0]
        self.assertEqual((b["case_id"], b["text_status"]), ("SUT-00010", "stale"))
        args = ("swuv", "apply_case_text", "--cases", "cases.json", "--text", "text.json")
        self.write("text.json", {"B": {"*": {"steps": "call", "expected": "20"}}})
        self.assertIn("has no path text to confirm", self.call(*args, "--confirm", "all", ok=False))
        self.write("text.json", {"B": {"whole": {"steps": "call", "expected": "20"}}})
        self.assertIn("--confirm SUT-00010", self.call(*args, ok=False))
        self.call(*args, "--confirm", "SUT-00010")
        saved = json.loads((self.path / "text.json").read_text("utf8"))["B"]["whole"]
        self.assertEqual(saved["reviewed_fingerprint"], b["fingerprint"])
        self.assertEqual(json.loads((self.path / "cases.json").read_text("utf8"))["cases"][0]["text_status"],
                         "filled")

    def test_retired_id_and_export(self):
        def table(num):
            return "| Unit ID | Unit Name |\n|---|---|\n| A_unit_01 | A |\n" + (
                f"| A_unit_02 | {num} |\n" if num else "")
        self.write("a.md", table("B"))
        self.write("b.md", table(""))
        self.call("swdd-generator", "check_units", "a.md", "b.md", "--record")
        self.write("c.md", table("C"))
        self.call("swdd-generator", "check_units", "b.md", "c.md", "--record", ok=False)
        from runpy import run_path
        md = run_path(str(BASE / "swdd-generator/scripts/md_to_docx.py"))
        blocks = md["parse_markdown_to_blocks"]((self.path / "b.md").read_text("utf8"), self.path)
        self.assertNotIn("swdd-retired", str(blocks))

    def test_design_to_cases(self):
        md = """# Demo
| Component ID | Unit ID | Unit Name |
|---|---|---|
| DEMO | DEMO_unit_01 | Check |

#### 2.7.1 Check
| Attribute | Value |
|---|---|
| Branch No | 1 |

```mermaid
flowchart TD
Start --> D{"x > 20"}
D -->|"1) Y"| Yes["return 1"]
D -->|"2) N"| No["return 0"]
```
"""
        self.write("spec.json", {})
        for n in (20, 50):
            self.write("d.md", md.replace("x > 20", f"x > {n}"))
            self.call("swuv", "parse_swdd", "d.md", "-o", "model.json")
            self.call("swuv", "gen_cases", "--model", "model.json", "--spec", "spec.json", "-o", "cases.json")
            cases = json.loads((self.path / "cases.json").read_text("utf8"))["cases"]
            self.assertEqual([c["case_id"] for c in cases], ["SUT-00001", "SUT-00002"])
            if n == 50:
                self.assertTrue(all(c["text_status"] == "stale" for c in cases))
        for bad in (md.replace("2) N", "3) N"), md.replace("2.7.1 Check", "2.7.1 Missing"),
                    md.replace("| DEMO |", "| DEMO | DEMO_unit_01 | Extra |\n| DEMO |")):
            self.write("d.md", bad)
            self.call("swuv", "parse_swdd", "d.md", "--summary", ok=False)

    def test_code_gate(self):
        self.write("layers.json", {"layers": ["Service"], "file_prefix": {}, "path_map": {"src": "Service"}})
        self.write("spec.json", {"modules": [{"name": n, "layer": "Service", "reuse": k}
                                              for n, k in [("Foo", "reusable"), ("Bar", "project-specific")]]})
        (self.path / "src").mkdir()
        self.write("src/Foo.c", f'/* @implements {REQ} */\n#include "Bar.h"\nint f(void){{return 1;}}')
        self.write("src/Bar.h", "")
        for source, good in [(SRS+"| 覆盖需求 | SR-01-001 |\n", True), ("# Empty", False), (SRS+"\n"+SRS, False)]:
            self.write("s.md", source)
            result = json.loads(self.call("code-generator", "conformance_check", "--root", ".",
                                         "--layers", "layers.json", "--spec", "spec.json", "--srs", "s.md",
                                         "--misra-addon", "missing.py", "--json", ok=False))
            auto = result["auto"]
            self.assertTrue(any("REUSE" in check["evidence"] for check in auto), auto)
            trace = [x["pass"] for x in auto if x["area"].startswith("F-")]
            self.assertTrue(trace)
            self.assertEqual(all(trace), good)
            self.assertTrue(any(x["area"] == "E-MISRA" and not x["pass"] and "违规" not in x["item"] for x in auto))

    def test_misra_without_cppcheck_is_not_run_not_failed(self):
        """No cppcheck on the machine: the MISRA item is 未运行 (to be checked by hand), not a failure; a tool that
        ran and broke still fails (test_code_gate)."""
        import os
        self.write("layers.json", {"layers": ["Service"], "file_prefix": {}, "path_map": {"src": "Service"}})
        (self.path / "src").mkdir()
        self.write("src/Foo.c", "int f(void){return 1;}")
        env = {**os.environ, "PATH": str(Path(sys.executable).parent)}        # no cppcheck, no gcc
        r = subprocess.run([sys.executable, "-B", "-X", "utf8", BASE / "code-generator/scripts/conformance_check.py",
                            "--root", ".", "--layers", "layers.json", "--json"], cwd=self.path, env=env,
                           encoding="utf8", capture_output=True, timeout=60)
        misra = next(x for x in json.loads(r.stdout)["auto"] if x["area"] == "E-MISRA")
        self.assertIsNone(misra["pass"], misra)
        self.assertIn("未运行", misra["item"])

    @unittest.skipUnless(shutil.which("cppcheck"), "cppcheck unavailable")
    def test_cppcheck_outcomes(self):
        self.write("sample.c", "int main(void) {int var = 1; if (var) return 0; return 1;}")
        args = ("code-generator", "run_misra", "--root", ".", "--json")
        error = json.loads(self.call(*args, "--misra-addon", "missing.py", ok=False))
        self.assertEqual(error["status"], "error")
        self.assertEqual(error["misra_findings"], [])
        real = json.loads(self.call(*args, ok=False))
        self.assertEqual(real["status"], "violations")
        self.assertIn("14.4", real["by_rule"])
        self.assertFalse((self.path / "cppcheck-addon-ctu-file-list").exists())

    def test_shared_parser(self):
        self.assertEqual(len({(BASE / (n+"-generator") / "scripts/trace_common.py").read_bytes()
                              for n in ("sad", "srs", "swdd", "code")}), 1)

    def test_regression(self):
        import runpy
        from types import SimpleNamespace
        mod = runpy.run_path(str(BASE / "swit/scripts/regress/select.py"))
        cfg = {"sources.component_dirs": {"A": ["src/A"]}}
        prj = SimpleNamespace(resolve=lambda _: BASE, get=cfg.get)
        args = SimpleNamespace(changed_files=None, svn=None, git="HEAD..HEAD")
        self.assertEqual(mod["changed_files"](prj, args), [])
        args.git = "INVALID_REVIEW_REF_9999..HEAD"
        with self.assertRaises(SystemExit):
            mod["changed_files"](prj, args)
        reg = {"cases": [dict(id=k, status="Active", component=k, category="interface", execution="host",
                              anchor_name="bus") for k in ("A", "B")]}
        model = {"interfaces": [dict(name="bus", consumers=["A"])]}
        selected, reasons, _, _ = mod["select"](prj, [], model, reg, ["src/A/file.c"], [], [], [])
        self.assertEqual(selected, ["A", "B"])
        self.assertIn("consumer changed", reasons["B"][0])


if __name__ == "__main__":
    unittest.main()
