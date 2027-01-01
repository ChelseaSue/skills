"""Regression tests with isolated inputs. No customer work products needed."""
import json
import os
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

    # ---------------------------------------------------------- srs-generator: where a cover link comes from
    SYSTEM = ("# 系统需求\n\n## 6 功能需求\n\n### 模块正常（SYS-0018）\n"
              "初始化完成后周期检测，未检测到 TOUCH 模块故障（200ms 内 1 次）、SOSC 时钟监控异常（200ms 内累计 3 次）。\n\n"
              "### CPU 故障（SYS-0020）\n初始化完成后自检一次：连续 3 次 ADC 数据转换时间 ≥2ms，设置 ErrSts_CAN=0x4。\n\n"
              "标定要求（SYS-0058）\n加热场景下的温度补偿需重新标定。\n\n## 7 非功能需求\n")
    REQS = ("# SRS\n\n**P-MCU-00006　运行期 MCU 安全监控**\n\n| 字段 | 值 |\n|---|---|\n| 需求ID | P-MCU-00006 |\n"
            "| 标题 | 运行期 MCU 安全监控 |\n| 描述 | 周期监控 TOUCH 模块故障（200ms 内 1 次）与 SOSC 时钟监控异常（200ms 内累计 3 次）。 |\n"
            "| 覆盖需求 | SYS-0018, SYS-0020, SYS-0099 |\n\n**P-HOD-00010　加热场景温度补偿**\n\n| 字段 | 值 |\n|---|---|\n"
            "| 需求ID | P-HOD-00010 |\n| 标题 | 加热场景温度补偿 |\n| 描述 | 加热时按 MAT 温度对感应数据做温度补偿。 |\n"
            "| 覆盖需求 | SYS-0058 |\n")

    def sources(self, system, reqs, ok=True):
        self.write("sys" + (".pdf" if system is None else ".md"), self.SYSTEM if system is None else system)
        self.write("srs.md", reqs)
        r = self.call("srs-generator", "check_trace_sources", "sys" + (".pdf" if system is None else ".md"),
                      "srs.md", "--json", ok=ok)
        return json.loads(r) if ok else r

    def test_a_link_by_topic_only_is_listed_for_review_and_a_real_source_is_not(self):
        """A requirement once linked a MCU monitoring requirement to an unrelated CPU self-test: such links share
        no signal, value or rare term with their source and are listed for review."""
        res = self.sources(self.SYSTEM, self.REQS)
        self.assertEqual((res["system_sections"], res["requirements"]), (3, 2))   # a paragraph-titled one too
        weak = {(w["req"], w["sys"]) for w in res["weak"]}
        self.assertIn(("P-MCU-00006", "SYS-0020"), weak)
        self.assertNotIn(("P-MCU-00006", "SYS-0018"), weak)
        self.assertNotIn(("P-HOD-00010", "SYS-0058"), weak)
        self.assertEqual(res["unknown"], [{"req": "P-MCU-00006", "sys": "SYS-0099"}])

    def test_source_check_reads_a_word_converted_srs_and_never_reports_clean_over_nothing(self):
        html = ("# SRS\n<table><tr><td colspan=\"2\">需求表</td></tr><tr><td>需求ID</td><td>P-MCU-00006</td></tr>"
                "<tr><td>标题</td><td>运行期 MCU 安全监控</td></tr><tr><td>覆盖需求</td><td>SYS-0020</td></tr></table>\n")
        res = self.sources(self.SYSTEM, html)
        self.assertEqual((res["requirements"], res["links"]), (1, 1))
        self.assertIn("没有解析到需求定义", self.sources(self.SYSTEM, "# SRS\n只有正文 P-MCU-00006\n", ok=False))
        self.assertIn("不能核对", self.sources(None, self.REQS, ok=False))     # a PDF without a PDF reader

    def test_the_matrix_warns_when_the_appendix_column_and_the_cover_fields_disagree(self):
        import openpyxl
        wb = openpyxl.Workbook()
        wb.active.title = "封面Cover"
        wb.active["A11"] = "追溯矩阵"
        rv = wb.create_sheet("修订履历Revision History")
        for c, v in zip("BCDEF", ("日期", "版本", "作者", "变更履历", "文档状态")):
            rv[f"{c}4"] = v
        for name in ("与系统需求正向Fwd", "与系统需求反向Bwd", "与系统架构正向Fwd", "与系统架构反向Bwd"):
            ws = wb.create_sheet(name)
            for c, v in zip("BCDEFG", ("序号", "左 ID", "左名称", "右 ID", "右名称", "备注")):
                ws[f"{c}3"] = v
            for c, v in zip("BCDEF", (1, "EX-1", "示例", "EX-2", "示例")):
                ws[f"{c}4"] = v
        wb.save(self.path / "056.xlsx")
        req = "| 字段 | 值 |\n|---|---|\n| 需求ID | {0} |\n| 标题 | {1} |\n| 覆盖需求 | {2} |\n\n"
        srs = (req.format("P_SRS_PWR_001", "休眠", "SR-01-001, SR-01-002")
               + req.format("P_SRS_PWR_002", "唤醒", "SR-01-002")
               + "| 系统需求 ID | 系统需求名称 | 软件需求 | 状态 |\n|---|---|---|---|\n"
               + "| SR-01-001 | 电源管理 | {0} | ✅ |\n| SR-01-002 | 唤醒 | {1} | ✅ |\n")
        for listed, warned in ((("P_SRS_PWR_001", "P_SRS_PWR_001, P_SRS_PWR_002"), []),
                               (("P_SRS_PWR_001, P_SRS_PWR_002", "P_SRS_PWR_001"),
                                ["SR-01-001 附录多列 P_SRS_PWR_002", "SR-01-002 附录漏列 P_SRS_PWR_002"])):
            self.write("srs.md", srs.format(*listed))
            res = json.loads(self.call("srs-generator", "build_trace_matrix", "srs.md", "--template", "056.xlsx",
                                       "--out", "out.xlsx", "--json"))
            got = [w for w in res["warnings"] if "附录「软件需求」列" in w]
            self.assertEqual(len(got), len(warned), got)
            for (rid, part), w in zip((x.split(" ", 1) for x in warned), sorted(got)):
                self.assertTrue(w.startswith(rid) and part in w, w)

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

    # ---- swdd-generator/call_graph.py
    def call_graph(self, sources, *extra, module="src/Mod", ok=True):
        for name, text in sources.items():
            (self.path / name).parent.mkdir(parents=True, exist_ok=True)
            self.write(name, text)
        self.write("cs.files", "\n".join((self.path / n).as_posix() for n in sources if n.endswith((".c", ".h"))))
        out = self.call("swdd-generator", "call_graph", "--files", "cs.files", "--db", "cs.out", "--rebuild", "--module", module,
                        "--root", ".", "--out", "g.json", *extra, ok=ok)
        if not ok:
            return out
        return {f["name"]: f for f in json.loads((self.path / "g.json").read_text("utf8"))["functions"]}

    EWP = ("<project>{}<file><name>$PROJ_DIR$\\src\\Mod\\mod.c</name></file><file><name>$PROJ_DIR$\\src\\app.c</name></file></project>")
    CONFIG = "<configuration><name>{}</name><option><name>CCDefines</name>{}</option></configuration>"

    @unittest.skipUnless(shutil.which("cscope"), "cscope is not installed")
    def test_call_graph(self):
        config = lambda n, *d: self.CONFIG.format(n, "".join(f"<state>{x}</state>" for x in d))  # noqa: E731
        src = {
            "app.ewp": self.EWP.format(config("Debug", "FEATURE=1", "LEVEL=1") + config("Release", "FEATURE=1", "LEVEL=2")),
            "src/Mod/mod.h": "#ifndef MOD_H\n#define MOD_H\n#define OPTION 0\nvoid Mod_Init(void);\nvoid Mod_Off(void);\n"
                             "void Mod_Level(void);\nvoid Mod_Cb(void);\nvoid Mod_Alias(void);\n#endif\n",
            "src/Mod/mod.c": '#include "mod.h"\n'
                             "static void helper(void)\n{\n    if (1) { return; }\n}\n"
                             "void Mod_Init(void)\n{\n    helper();   /* Mod_Dead(); */\n    LowInit();\n}\n"
                             "void Mod_Off(void)\n{\n}\n"
                             "void Mod_Level(void)\n{\n}\n"
                             "void Mod_Cb(void)\n{\n}\n"
                             "void Mod_Alias(void)\n{\n}\n"
                             "void Mod_Dead(void)\n{\n}\n"
                             "#if (OPTION == 1)\nvoid Mod_Unbuilt(void)\n{\n}\n#endif\n",
            "src/rte.h": "#define RTE_Alias HAL_Alias\n#define HAL_Alias \\\n    Mod_Alias\n#define Low_Do() LowInit()\n",
            "src/app.c": '#include "Mod/mod.h"\n#include "rte.h"\n'
                         "typedef void (*fp)(void);\nstatic const fp kTable[] = {\n    Mod_Cb,\n};\n"
                         "static void helper(void)\n{\n}\n"
                         "void LowInit(void)\n{\n}\n"
                         "int main(void)\n{\n    helper();\n#if defined(FEATURE) && (FEATURE > 0)\n    Mod_Init();\n#else\n    Mod_Dead();\n#endif\n"
                         "#if 0\n    Mod_Off();\n#endif\n#if (LEVEL == 2)\n    Mod_Level();\n#endif\n"
                         "    RTE_Alias();\n    kTable[0]();\n    return 0;\n}\n",
            "src/unused.c": "void Old(void)\n{\n    Mod_Dead();\n}\n",         # not in the project file
        }
        g = self.call_graph(src)
        scope = {n: f["scope"] for n, f in g.items()}
        self.assertEqual(scope, {"helper": "Internal", "Mod_Init": "External", "Mod_Off": "", "Mod_Level": "", "Mod_Cb": "External",
                                 "Mod_Alias": "External", "Mod_Dead": "", "Mod_Unbuilt": ""})
        self.assertEqual({n for n, f in g.items() if f["dead"]}, {"Mod_Off", "Mod_Dead"})
        self.assertEqual(g["Mod_Unbuilt"]["state"], "inactive")
        self.assertEqual({n for n, f in g.items() if f["review"]}, {"Mod_Level"})          # Debug and Release differ
        self.assertIn("LEVEL == 2", g["Mod_Level"]["review"][0])
        self.assertEqual([c["file"] for c in g["helper"]["callers"]], ["src/Mod/mod.c"])    # not app.c's own helper
        self.assertEqual(g["Mod_Alias"]["callers"][0]["via"], ["HAL_Alias", "RTE_Alias"])
        self.assertEqual([x["func"] for x in g["Mod_Cb"]["callers"][0]["used_in"]], ["main"])
        self.assertEqual([(c["name"], c["outside"]) for c in g["Mod_Init"]["callees"]], [("helper", False), ("LowInit", True)])
        self.assertEqual({c["state"] for c in g["Mod_Dead"]["callers"]}, {"inactive"})

        # without a project file nothing says what FEATURE is: not guessed; given, it is known
        (self.path / "app.ewp").unlink()
        del src["app.ewp"]
        self.assertEqual(self.call_graph(src)["Mod_Init"]["scope"], "")
        self.assertEqual(self.call_graph(src, "--define", "FEATURE=1", "--define", "LEVEL=2")["Mod_Level"]["scope"], "External")

    @unittest.skipUnless(shutil.which("cscope"), "cscope is not installed")
    def test_call_graph_checks_the_document(self):
        self.call_graph({
            "src/Mod/mod.c": "static void Step(void)\n{\n}\nvoid Mod_Run(void)\n{\n    Step();\n}\nvoid Mod_Get(void)\n{\n}\n",
            "src/app.c": "int main(void)\n{\n    Mod_Run();\n    Mod_Get();\n    return 0;\n}\n"}, "--define", "X")
        doc = ("#### 2.4.1 Static Diagram Picture\n```mermaid\nflowchart LR\n    subgraph A[\"x\"]\n    APP[\"app.c\"]\n    end\n"
               "    Run[\"Mod_Run\"]\n    Get[\"Mod_Get\"]\n    Step[\"Step\"]\n    APP -->|\"100 ms\"| Run\n    APP --> Get\n    Run --> Step\n```\n"
               "#### 2.4.2 Component Overview Table\n| Component ID | Unit ID | Unit name | External/Internal Function |\n|---|---|---|---|\n"
               "| M | M_unit_01 | Mod_Run | External |\n| M | M_unit_02 | Step | Internal |\n| M | M_unit_03 | Mod_Get | External |\n")
        run = lambda ok: self.call("swdd-generator", "call_graph", "--check", "d.md", "--graph", "g.json", "--json", ok=ok)  # noqa: E731
        self.write("d.md", doc)
        r = json.loads(run(True))
        self.assertEqual((r["errors"], r["hints"]), ([], []))
        self.write("d.md", doc.replace("Mod_Get | External", "Mod_Get | Internal").replace("    APP --> Get\n", "")
                   .replace("| M | M_unit_02 | Step | Internal |\n", "| M | M_unit_02 | Gone | Internal |\n").replace("    Run --> Step\n", ""))
        r = json.loads(run(False))
        text = "\n".join(r["errors"])
        self.assertEqual(len(r["errors"]), 4)
        for part in ("Mod_Get：总览表写 Internal，按源码是 External", "Mod_Get：静态图里没有画出模块外的调用方", "Step：src/Mod/mod.c:1", "Gone：总览表列为单元"):
            self.assertIn(part, text)
        self.assertIn("Mod_Run → Step", r["hints"][0])

    def test_call_graph_reads_the_answers_of_both_cscope_versions(self):
        import io
        sys.path.insert(0, str(BASE / "swdd-generator/scripts"))
        try:
            import call_graph
        finally:
            sys.path.pop(0)
        for end, nothing in ((b"\r\n", b"cscope: 0 lines"), (b"\n", b"Unable to search database")):       # 15.8a, 15.9
            cs = object.__new__(call_graph.Cscope)
            cs.db, cs.cache, cs.p = Path("x.out"), {}, type("P", (), {"stdin": io.BytesIO(), "kill": lambda s: None})()
            cs.p.stdout = io.BytesIO(b">> " + nothing + end + b">> cscope: 1 lines" + end + b"a.c A 4 B();" + end + b">> ")
            self.assertEqual((cs.ask(0, "NoSuch"), cs.ask(0, "B")), ([], [("a.c", 4)]))
            with self.assertRaises(call_graph.GraphError):                                # it ended: said, not waited for
                cs.ask(0, "C")

    def test_call_graph_stops_without_cscope(self):
        self.write("cs.files", "a.c")
        r = subprocess.run([sys.executable, "-B", "-X", "utf8", BASE / "swdd-generator/scripts/call_graph.py", "--files", "cs.files",
                            "--db", "x", "--module", ".", "--out", "g.json", "--json"], cwd=self.path, encoding="utf8",
                           capture_output=True, env={**os.environ, "PATH": str(self.path)})
        self.assertEqual(r.returncode, 2)
        self.assertIn("找不到 cscope", json.loads(r.stdout)["error"])

    def test_source_facts(self):
        """The compiler of the project, not that of a library it links; what cannot be read is said."""
        for name, data in {"app.map": "IAR ELF Linker V9.10.2.100/W32 for ARM", "touch.h": "/* Touch library version: v1.2.3 */\n"}.items():
            self.write(name, data)
        (self.path / "app.out").write_bytes(b"IAR ANSI C/C++ Compiler V9.10.2.100\0" * 2 + b"IAR ANSI C/C++ Compiler V9.50.1.7\0")
        (self.path / "touch.a").write_bytes(b"IAR ANSI C/C++ Compiler V9.50.1.7\0")
        (self.path / "old.doc").write_bytes(b"x")
        for skill in ("srs-generator", "sad-generator"):
            got = json.loads(self.call(skill, "source_facts", "--code", ".", "--doc", "old.doc", "--json"))
            tools = {r["version"]: r["name"] for r in got["tools"]}
            self.assertEqual(set(tools), {"9.10.2.100", "9.50.1.7"})
            self.assertIn("只是这个库", tools["9.50.1.7"])
            self.assertEqual([r["version"] for r in got["libraries"]], ["1.2.3"])
            self.assertEqual([r["file"] for r in got["unread"]], ["old.doc"])

    def test_tbd_check(self):
        """A TBD is for what somebody else has to say."""
        self.write("facts.json", {"tools": [{"name": "IAR C/C++ Compiler for Arm", "version": "9.10.2", "from": "map"}]})
        bad = ["IAR 编译器版本", "各任务执行时间的实测值", "协议栈的缺陷清单", "数据区是否支持 ECC"]
        self.write("bad.md", "# 5 设计\n" + "\n".join(f"【TBD-待补充：{x}】" for x in bad))
        self.write("good.md", "# 5 设计\n【TBD-待补充：故障恢复的判定条件】【TBD-待 HARA：组件的 ASIL】【TBD-待评审：CPU 负载】\n")
        for skill in ("srs-generator", "sad-generator"):
            out = json.loads(self.call(skill, "tbd_check", "bad.md", "--facts", "facts.json", "--json", ok=False))
            self.assertEqual(len(out["errors"]), len(bad), out["errors"])
            self.call(skill, "tbd_check", "bad.md", "--baseline", "bad.md")       # they were there before
            self.assertIn("TBD 3 处", self.call(skill, "tbd_check", "good.md"))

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

    SCOPE_SAD = """# 软件架构设计

## 7.2.3 组件定义

| 组件ID | 组件名 | 层 | 实现需求 |
|---|---|---|---|
| AB-SWAD-P1-APP-00001 | 应用 `app` | 应用层 | AB-SWRD-P1-APP-00001 |
| AB-SWAD-P1-SPI-00001 | 总线驱动 `spi` | MCAL层 | AB-SWRD-P1-SPI-00001 |
| AB-SWAD-P1-WDG-00001 | 看门狗驱动 `wdg` | MCAL层 | AB-SWRD-P1-WDG-00001 |
| AB-SWAD-P1-NVM-00001 | 存储管理 `nvm` | 服务层 | AB-SWRD-P1-NVM-00001 |
| AB-SWAD-P1-STK-00001 | 协议栈 `stk` | 服务层 | AB-SWRD-P1-STK-00001 |

## 8 软件组件 Software Components

### 8.1 应用层

#### 8.1.1 应用 AB-SWAD-P1-APP-00001

| 接口ID | 接口名 | 原型 | 说明 |
|---|---|---|---|
| AB-SWAD-P1-APP-00002 | App_Run | `void App_Run(u8 *pu8Data, u8 *pu8Err)` | 周期任务 |

### 8.2 服务层

#### 8.2.1 复用：存储管理 AB-SWAD-P1-NVM-00001

##### 使用的APIs Used APIs

| 接口ID | 接口名 | 原型 | 说明 | 状态Status |
|---|---|---|---|---|
| AB-SWAD-P1-NVM-00002 | Nvm_Read | `u8 Nvm_Read(u8 id)` | 读 | 未改变 |

#### 8.2.2 COTS：协议栈 AB-SWAD-P1-STK-00001

##### 使用的APIs Used APIs

| 接口ID | 接口名 | 原型 | 说明 | 状态Status |
|---|---|---|---|---|
| AB-SWAD-P1-STK-00002 | Stk_Send | `u8 Stk_Send(u8 id)` | 发送 | 未改变 |

### 8.3 MCAL层

#### 8.3.1 复用：总线驱动 AB-SWAD-P1-SPI-00001

##### 使用的APIs Used APIs

| 接口ID | 接口名 | 原型 | 说明 | 状态Status |
|---|---|---|---|---|
| AB-SWAD-P1-SPI-00002 | Spi_Write | `u8 Spi_Write(u8 ch)` | 写 | 未改变 |

#### 8.3.2 复用：看门狗驱动 AB-SWAD-P1-WDG-00001

##### 使用的APIs Used APIs

| 接口ID | 接口名 | 原型 | 说明 | 状态Status |
|---|---|---|---|---|
| AB-SWAD-P1-WDG-00002 | Wdg_Trigger | `void Wdg_Trigger(void)` | 喂狗 | 修改 |
| AB-SWAD-P1-WDG-00003 | Wdg_Reset | `void Wdg_Reset(void)` | 复位 | 未改变 |

##### 新建/修改APIs New/Modified APIs

###### Wdg_Test AB-SWAD-P1-WDG-00004

| 项目 | 内容 |
|---|---|
| 接口ID | AB-SWAD-P1-WDG-00004 |
| 语法Syntax | `void Wdg_Test(void)` |
| 描述Description | 潜伏故障诊断 |
"""

    def test_integration_scope_follows_the_architecture(self):
        """User decision 2026-12-31: BSW / MCAL and bought components that are only configured are stubbed; of the ones
        the architecture changes only the new and modified interfaces are tested."""
        self.write("sad.md", self.SCOPE_SAD)
        cfg = {"project": {"name": "demo"}, "workspace": "ws", "content_language": "zh", "sad": {"path": "sad.md"}}

        def run(*steps, **scope):
            self.write("p.json", {**cfg, "scope": scope})
            return [self.call("swit", "swit", s, "--project", "p.json") for s in steps]

        def cases(status="Active"):
            reg = json.loads((self.path / "ws/cases/cases.json").read_text(encoding="utf8"))["cases"]
            return {c["anchor_name"]: c for c in reg if c["category"] == "interface" and c["status"] == status}
        run("ingest", "design", "docs")
        model = json.loads((self.path / "ws/sad/arch_model.json").read_text(encoding="utf8"))
        self.assertEqual({c["short"]: c["design"] for c in model["components"]},
                         {"APP": "", "NVM": "own", "STK": "config", "SPI": "config", "WDG": "changed"})
        sig = {i["name"]: i["signature"] for i in model["interfaces"]}
        self.assertIn("u8 *pu8Data, u8 *pu8Err", sig["App_Run"])              # a pointer is no emphasis
        self.assertEqual(set(cases()), {"App_Run", "Nvm_Read", "Wdg_Trigger", "Wdg_Test"})
        text = (self.path / "ws/docs/strategy_content.json").read_text(encoding="utf8")
        for want in ("不在集成测试范围的组件", "外购件，只配置", "AB-SWRD-P1-SPI-00001", "WDG: Wdg_Reset"):
            self.assertIn(want, text)
        ids = {k: c["id"] for k, c in cases().items()}
        # a person leaves one out and takes another in: the SAD is the same, the mode is sad-change all the same
        run("baseline")
        self.assertIn("execute", run("status")[0])
        out = [{"component": "NVM", "reason": "人工排除"}]
        self.assertIn("sad-change", run("status", components=["APP", "WDG", "SPI"], exclusions=out)[0])
        reg = self.path / "ws/cases/cases.json"                               # its text was written meanwhile
        data = json.loads(reg.read_text(encoding="utf8"))
        for c in data["cases"]:
            c["text_status"] = "filled"
        self.write("ws/cases/cases.json", data)
        run("design", components=["APP", "WDG", "SPI"], exclusions=out)
        self.assertEqual(set(cases()), {"App_Run", "Spi_Write", "Wdg_Trigger", "Wdg_Test"})
        self.assertIn("人工排除", cases("Obsolete")["Nvm_Read"]["obsolete_reason"])
        run("design")                                                         # back in: the same ID and text
        self.assertEqual({k: c["id"] for k, c in cases().items()}, ids)
        self.assertEqual(cases()["Nvm_Read"]["text_status"], "filled")
        self.assertNotIn("obsolete_reason", cases()["Nvm_Read"])

    def test_pointers_stay_in_the_word_document(self):
        import runpy
        for skill in ("sad-generator", "srs-generator"):
            sys.path.insert(0, str(BASE / skill / "scripts"))
            try:
                strip = runpy.run_path(str(BASE / skill / "scripts/docx_builder.py"))["strip_inline"]
            finally:
                sys.path.pop(0)
            self.assertEqual(strip("`f(u8 *a, u8 *b)`"), "f(u8 *a, u8 *b)")
            self.assertEqual(strip("f(u8 *a, u8 *b) **粗** *斜*"), "f(u8 *a, u8 *b) 粗 斜")


if __name__ == "__main__":
    unittest.main()
