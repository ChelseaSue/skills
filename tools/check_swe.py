"""Run the SWE skills against disposable fixtures on Windows or WSL2."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SKILLS = Path(__file__).resolve().parents[1] / "skills"
TEST = """#include "unity.h"
#include "foo.h"
#include "bar.h"
void setUp(void) {}
void tearDown(void) {}
/* SWIT: SWIT-00001 */
void test_foo(void) {
    TEST_ASSERT_EQUAL_INT(1,foo(1));
    TEST_ASSERT_EQUAL_INT(0,foo(0));
}
"""


class SWE(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="swe_")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def put(self, name, content):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        return p

    def read(self, name):
        return json.loads((self.root / name).read_text(encoding="utf-8"))

    def call(self, *cmd, cwd=None):
        r = subprocess.run(cmd, cwd=cwd or self.root, capture_output=True, encoding="utf-8",
                           errors="replace", timeout=240)
        if r.returncode:
            log = self.root / "ws/host/build/swit_ceedling.log"
            detail = log.read_text(encoding="utf-8")[-1500:] if log.exists() else ""
            self.fail(f"{cmd}\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}\n{detail}")
        return r.stdout

    def script(self, path, *args):
        return self.call(sys.executable, "-B", "-X", "utf8", SKILLS / path, *args)

    def test_docs(self):
        from docx import Document
        md = self.put("中文 测试/Demo/Demo_Software_Detailed_Design_Document_EN.md", """# 中文测试
## 2.4.1 Static Diagram
```mermaid
flowchart LR
A[开始] --> B[完成]
```
**Figure 2.4.1: Static Diagram**
```plantuml
@startuml
Alice -> Bob: 测试
@enduml
```
**Figure 2.4.2: Dynamic Behavior**
""")
        base = md.parent.parent
        for key in ("sad", "srs"):
            with self.subTest(skill=key):
                scripts = f"{key}-generator/scripts/"
                rendered = base / (key + ".md")
                log = self.script(scripts + "render_diagrams.py", md, "--outdir", base / key,
                                  "--rendered-md", rendered)
                dest = rendered.with_suffix(".docx")
                self.script(scripts + f"build_{key}_docx.py", rendered, "--out", dest)
                self.assertEqual(len(Document(dest).inline_shapes), 2, log)
        log = self.script("swdd-generator/scripts/extract_diagrams.py", "--swdd-root", base, "--module", "Demo")
        self.script("swdd-generator/scripts/md_to_docx.py", "--swdd-root", base, "Demo")
        self.assertEqual(len(Document(md.with_suffix(".docx")).inline_shapes), 2, log)

    def test_render_failure(self):
        good = "# Demo\n## 2.4.1 Static Diagram\n```mermaid\nflowchart LR\nA[开始] --> B[完成]\n```\n**Figure 2.4.1: Static Diagram**\n"
        bad = good.replace("A[开始] --> B[完成]", "A[开始 --> ((")
        md = self.put("swdd/Demo/Demo_Software_Detailed_Design_Document_EN.md", good)
        png = md.parent / "img/Demo_Static_Diagram.png"
        extract = ["swdd-generator/scripts/extract_diagrams.py", "--swdd-root", md.parent.parent, "--module", "Demo"]
        self.script(*extract)
        self.assertTrue(png.exists())
        md.write_text(bad, encoding="utf-8")
        def run(path, *args):
            return subprocess.run([sys.executable, "-X", "utf8", SKILLS / path, *args], cwd=self.root,
                                  capture_output=True, encoding="utf-8", errors="replace", timeout=240)
        r = run(*extract)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse(png.exists(), "an outdated PNG must not survive a failed render")
        for key in ("sad", "srs"):
            with self.subTest(skill=key):
                r = run(f"{key}-generator/scripts/render_diagrams.py", md, "--outdir", self.root / key,
                        "--rendered-md", self.root / (key + ".md"))
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("```mermaid", (self.root / (key + ".md")).read_text(encoding="utf-8"))

    def test_autosar(self):
        script = "sad-generator/scripts/draw_autosar_arch.py"
        cfg = self.put("arch.json", self.script(script, "--example"))
        self.script(script, cfg, "--out", "arch.png")
        self.assertTrue((self.root / "arch.png").read_bytes().startswith(b"\x89PNG"))

    def sources(self):
        self.put("src/foo.h", "int foo(int x);\n")
        self.put("src/foo.c", '#include "foo.h"\n#include "bar.h"\nint foo(int x){if(x) return bar(); return 0;}\n')
        self.put("bar/bar.h", "int bar(void);\n")
        self.put("bar/bar.c", '#include "bar.h"\nint bar(void){return 1;}\n')
        self.put("spec.json", {"source_dirs": ["src"], "include_dirs": ["bar"],
                               "component": "Foo", "output_dir": "ut"})

    def test_misra(self):
        self.sources()
        self.put("model.json", {})
        self.script("swuv/scripts/run_static.py", "--spec", "spec.json", "--model", "model.json", "-o", "static.json")
        self.assertTrue(any(f["misra_level"] for f in self.read("static.json")["findings"]))

    def test_missing_addon(self):
        self.sources()
        spec = self.read("spec.json")
        spec["static"] = {"misra_addon": "missing/misra.py"}
        self.put("spec.json", spec)
        self.put("model.json", {})
        r = subprocess.run([sys.executable, SKILLS / "swuv/scripts/run_static.py", "--spec", "spec.json",
                            "--model", "model.json", "-o", "static.json"], cwd=self.root, capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(b"misra.py", r.stderr)
        self.assertFalse((self.root / "static.json").exists())

    def test_swuv(self):
        self.sources()
        exe = shutil.which("ceedling")
        self.assertTrue(exe and not (sys.platform == "linux" and exe.startswith("/mnt/")),
                        f"Install native Ruby and Ceedling. Current launcher: {exe}")
        self.put("ut/support/.keep", "")
        self.put("ut/test/test_foo.c", TEST.replace("foo.h", "foo.c") + "int bar(void){return 1;}\n")
        self.script("swuv/scripts/gen_project_yml.py", "--spec", "spec.json")
        self.call(exe, "gcov:all", cwd=self.root / "ut")
        self.script("swuv/scripts/collect_coverage.py", "--spec", "spec.json", "--build", "ut/build", "-o", "cov.json")
        cov = self.read("cov.json")
        self.assertEqual((cov["passed"], cov["statement"], cov["branch"]), (1, 1, 1))
        self.assertEqual([f["file"] for f in cov["coverage_files"]], ["src/foo.c"])

    def test_swit(self):
        from docx import Document
        self.sources()
        doc = Document()
        doc.add_heading("Software Components", 1)
        for i, name in enumerate(("Foo", "Bar"), 1):
            doc.add_heading(name + " module", 2)
            doc.add_heading(name + " C-" + name.upper(), 3)
            table = doc.add_table(rows=2, cols=2)
            table.cell(0, 0).text, table.cell(0, 1).text = "ID", "Prototype"
            table.cell(1, 0).text = f"IF-{i:03d}"
            table.cell(1, 1).text = (self.root / ("src/foo.h" if i == 1 else "bar/bar.h")).read_text()
        doc.save(self.root / "sad.docx")
        project = {"sad": {"path": "sad.docx"}, "workspace": "ws", "sources": {"root": "."}}
        self.put("project.json", project)
        def swit(step, *args):
            return self.script("swit/scripts/swit.py", step, "--project", "project.json", *args)
        swit("ingest")
        model = self.read("ws/sad/arch_model.json")
        self.assertEqual([i["name"] for i in model["interfaces"]], ["foo", "bar"])
        foo, bar = [c["short"] for c in model["components"]]
        project["sources"]["component_dirs"] = {foo: "src", bar: "bar"}
        self.put("project.json", project)
        case = {"id": "SWIT-00001", "category": "interface", "component": foo, "execution": "host", "status": "Active"}
        self.put("ws/cases/cases.json", {"cases": [case]})
        swit("host", "yml")
        self.put("ws/host/test/test_foo.c", TEST)
        swit("run", "--round", "1", "--ceedling")
        result = self.read("ws/results/round_1.json")
        self.assertEqual(result["results"][case["id"]]["verdict"], "pass")
        counts = result["coverage"]["total"]
        self.assertEqual((counts["functions_hit"], counts["calls_hit"], counts["calls_total"]), (2, 1, 1))

    def test_release(self):
        """swit's delivery mode on the made-up template library: init / facts / build / check, the agent's part filled."""
        sys.path.insert(0, str(SKILLS / "swit/scripts/release"))
        import rutil
        import sample
        lib = sample.build(self.root)
        jd = self.root / "job"
        job = jd / "release_job.json"
        def release(*args):
            return self.script("swit/scripts/swit.py", "release", *args)
        release("init", "--job-dir", jd, "--kind", "大版本", "--version", "V260101202", "--prev-ref", "main",
                "--prev-commit", lib["prev_commit"], "--templates", lib["library"], "--repo", lib["repo"],
                "--file", lib["hex"], "--out", jd / "out", "--prev-dir", lib["library"] / "大版本",
                "--set", "app=A260101202")
        release("facts", "--job", job)
        content = jd / "release_content.json"
        def fill(node, key=""):
            if isinstance(node, dict):
                return {k: fill(v, k) for k, v in node.items()}
            if isinstance(node, list):
                return [fill(v, key) for v in node]
            if isinstance(node, str) and node.startswith(rutil.TODO):
                if key == "transfer_type":
                    return {"checked": ["变更"]}
                return "Y-通过adopt" if key == "result" else "修复 DEF-12 风扇堵转不报故障"
            return node
        content.write_text(json.dumps(fill(json.loads(content.read_text(encoding="utf-8"))), ensure_ascii=False),
                           encoding="utf-8")
        release("build", "--job", job)
        self.assertIn("PASS", release("check", "--job", job))
        self.assertEqual(len(list((jd / "out").iterdir())), 4)


if __name__ == "__main__":
    print(sys.platform, sys.executable, flush=True)
    unittest.main(verbosity=2)
