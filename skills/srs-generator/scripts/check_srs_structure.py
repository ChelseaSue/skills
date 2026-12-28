#!/usr/bin/env python3
"""Does the SRS follow the structure it has to follow — the template the user gave, or the skill's default?

Compared: chapters (missing, extra, renamed, order, level), the three parts of every feature, table headers,
requirement fields, and diagrams (PlantUML only). Also reported: safety-document IDs (TSR / FSR …) in the covered
field, which traces to system requirements only, and remarks about the code's state in a requirement. Feature names inside the functional-requirements chapter are the
project's own and are not compared. A chapter title that only corrects a slip of the template (「产品辩题」→「产品变体」)
is reported as a note.

    python check_srs_structure.py <srs.md> [--template <模板.docx|.doc>] [--json]
Exit code 0: follows it; 1: differences; 3: the template cannot be adapted to (the reason is printed).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from docx_builder import parse_table_block, split_history, split_title  # noqa: E402
from template_spec import (SpecError, _md_features, _norm_row, feature_range, feature_titles, field_concept,  # noqa: E402
                           find_table, is_requirement, load, norm, parse_md, requirement_table, similar)

# IDs of the safety documents; "NA（…）" values explain a missing source and may name them
SAFETY_ID = re.compile(r"(?<![A-Za-z])(?:TSR|FSR|TSC|SM)(?:[-_][A-Za-z]+)*[-_]?\d+", re.I)
CODE_STATE = re.compile(r"代码(?:中)?(?:尚|还|暂)?(?:未|没有)实现|待决策")
PARTS = ("f_context", "f_io", "f_req")


def tables_of(lines: list[str]):
    i, fence = 0, False
    while i < len(lines):
        if lines[i].lstrip().startswith("```"):
            fence = not fence
        if not fence and lines[i].lstrip().startswith("|"):
            header, rows, i = parse_table_block(lines, i)
            yield header, rows
            continue
        i += 1


def check(text: str, spec: dict) -> dict:
    """{"errors": [...], "notes": [...]}"""
    errors, notes = [], []
    _, body = split_history(split_title(text)[1])
    _, secs = parse_md(body)
    tpl = spec["sections"]
    fa, fb = feature_range(spec)
    ma, mb = _md_features(secs)

    # chapters outside the features, in order
    want = [s for i, s in enumerate(tpl) if not fa < i < fb]
    have = [s for j, s in enumerate(secs) if not ma < j < mb]
    used, last = set(), -1
    for s in want:
        exact = next((k for k, m in enumerate(have) if k not in used and norm(m["title"]) == norm(s["title"])
                      and m["level"] == s["level"]), None)
        k = exact
        if k is None:
            k = next((k for k, m in enumerate(have) if k not in used and m["level"] == s["level"]
                      and similar(m["title"], s["title"]) >= 0.75), None)
            if k is not None:
                notes.append(f"标题笔误更正：模板「{s['title']}」→「{have[k]['title']}」")
        if k is None:
            k = next((k for k, m in enumerate(have) if k not in used and s["key"] and m["key"] == s["key"]), None)
            if k is not None:
                errors.append(f"标题与模板不同：模板「{s['title']}」，SRS「{have[k]['title']}」")
                if have[k]["level"] != s["level"]:
                    errors.append(f"层级与模板不同：「{s['title']}」模板为 {s['level']} 级，SRS 为 {have[k]['level']} 级")
        if k is None:
            errors.append(f"缺少模板章节「{s['title']}」")
            continue
        used.add(k)
        if k < last:
            errors.append(f"章节顺序与模板不同：「{have[k]['title']}」")
        last = max(last, k)
    for k, m in enumerate(have):
        if k not in used:
            errors.append(f"模板没有的章节「{(m['number'] + ' ' + m['title']).strip()}」")

    # inside the features: every feature ends in the template's three parts, nothing else below
    names = feature_titles(spec)
    if names and ma < len(secs):
        inner = secs[ma + 1:mb]
        base = secs[ma]["level"]
        if not inner:
            errors.append("功能需求章里没有任何功能")
        i = 0
        while i < len(inner):
            s = inner[i]
            if s["key"] in PARTS:
                errors.append(f"「{s['number']} {s['title']}」不在任何功能下面")
                i += 1
                continue
            nxt = inner[i + 1] if i + 1 < len(inner) else None
            if nxt is not None and nxt["level"] == s["level"] + 1 and nxt["key"] not in PARTS:
                i += 1                               # a grouping level (功能 → 模块 → 子功能), as in the template
                continue
            group, j = [], i + 1
            while j < len(inner) and inner[j]["level"] > s["level"]:
                group.append(inner[j])
                j += 1
            got = [g["key"] for g in group if g["level"] == s["level"] + 1]
            if got != [p for p in PARTS if p in names]:
                errors.append(f"功能「{s['number']} {s['title']}」的小节应为 "
                              + "、".join(names[p] for p in PARTS if p in names)
                              + f"，现为 {'、'.join(g['title'] for g in group) or '（无）'}")
            for g in group:
                if g["key"] in names and norm(g["title"]) != norm(names[g["key"]]) \
                        and similar(g["title"], names[g["key"]]) < 0.9:
                    errors.append(f"小节标题与模板不同：模板「{names[g['key']]}」，SRS「{g['number']} {g['title']}」")
                if g["level"] > s["level"] + 1:
                    errors.append(f"模板没有的小节「{g['number']} {g['title']}」")
            i = j
        bilingual = all(re.search(r"[A-Za-z]{3}", s["title"]) and re.search(r"[\u4e00-\u9fff]", s["title"])
                        for s in tpl if s["level"] <= base + 1)
        if bilingual:
            for s in inner:
                if s["key"] not in PARTS and not (re.search(r"[A-Za-z]{3}", s["title"])
                                                  and re.search(r"[\u4e00-\u9fff]", s["title"])):
                    errors.append(f"模板标题为中英双语，「{s['number']} {s['title']}」不是")

    # tables
    req = requirement_table(spec)
    allowed = {field_concept(f) for f in req["fields"]} if req else set()
    bad_fields: dict[str, int] = {}
    lost_fields: dict[str, int] = {}
    n_req = 0
    title_of = {norm(s["title"]): s for s in tpl}
    wrong_cover, code_state = [], []
    for s in secs:
        for header, rows in tables_of(s["lines"]):
            if is_requirement(header, rows):
                n_req += 1
                pairs = [r for r in [header] + rows if len(r) > 1]
                rid = next((r[1].strip() for r in pairs if field_concept(r[0]) == "id"), f"第 {n_req} 条")
                if any(field_concept(r[0]) == "covered" and "架构" not in r[0] and not r[1].strip().upper().startswith("NA")
                       and SAFETY_ID.search(r[1]) for r in pairs):
                    wrong_cover.append(rid)
                if any(CODE_STATE.search(r[1]) for r in pairs):
                    code_state.append(rid)
                if req:
                    labels = [r[0] for r in ([] if norm(header[0]) in ("字段", "field") else [header]) + rows]
                    got = {field_concept(x) for x in labels}
                    for x in labels:
                        if field_concept(x) not in allowed or (field_concept(x) == "covered" and "架构" in x) \
                                or re.search(r"需求版本|变更\s*ID|FDTI", x):
                            bad_fields[x] = bad_fields.get(x, 0) + 1
                    for k in allowed - got:
                        name = next(f for f in req["fields"] if field_concept(f) == k)
                        lost_fields[name] = lost_fields.get(name, 0) + 1
                continue
            ref = title_of.get(norm(s["title"])) or next(
                (t for t in tpl if s["key"] and t["key"] == s["key"]), None)
            own = [t for t in (ref or {}).get("tables", []) if t["kind"] == "table"]
            if not own:
                continue                             # the template gives this chapter no table to follow
            found = find_table({"sections": [ref]}, ref["title"], header)
            if found is None:
                if s["key"] in PARTS:                # rule tables and the like may follow the input / output table
                    continue
                want_row = max(own[0]["rows"][:2], key=lambda r: len({norm(x) for x in r if x.strip()}), default=[])
                errors.append(f"「{s['number']} {s['title']}」的表头与模板不同：模板 {' | '.join(want_row)}；"
                              f"SRS {' | '.join(header)}")
            elif found[1] >= 0 and _norm_row(header) != _norm_row(found[0]["rows"][found[1]]):
                errors.append(f"「{s['number']} {s['title']}」的表头与模板不同：模板 {' | '.join(found[0]['rows'][found[1]])}；"
                              f"SRS {' | '.join(header)}")
            elif found[1] < 0:
                labels = [header[0]] + [r[0] for r in rows]
                if [norm(x) for x in labels] != [norm(x) for x in found[0]["labels"]]:
                    errors.append(f"「{s['number']} {s['title']}」的表格项目与模板不同：模板 {'、'.join(found[0]['labels'])}；"
                                  f"SRS {'、'.join(labels)}")
    for x, n in bad_fields.items():
        errors.append(f"需求表多了模板没有的字段「{x}」（{n} 条需求）")
    for x, n in lost_fields.items():
        errors.append(f"需求表缺少模板字段「{x}」（{n} 条需求）")
    if wrong_cover:
        errors.append("「覆盖需求」只写系统需求，不写 TSR / FSR / 安全机制编号：" + "、".join(wrong_cover))
    if code_state:
        errors.append("需求里写了代码实现状态（代码未实现 / 待决策），应只写需求本身：" + "、".join(code_state))
    n = len(re.findall(r"^```\s*mermaid", text, re.M))
    if n:
        errors.append(f"有 {n} 张图用 mermaid，应改用 plantuml")
    return {"errors": errors, "notes": notes, "requirements": n_req}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("srs", type=Path)
    ap.add_argument("--template", help="用户模板；不给时按默认结构检查")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        spec = load(a.template)
        res = check(a.srs.read_text(encoding="utf-8"), spec)
    except SpecError as e:
        print(f"不能对照：{e}", file=sys.stderr)
        return 3
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print(f"对照 {spec.get('source') or '默认结构'}：需求表 {res['requirements']} 张，差异 {len(res['errors'])} 处")
        for e in res["errors"]:
            print(f"  ✗ {e}")
        for x in res["notes"]:
            print(f"  · {x}")
    return 1 if res["errors"] else 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
