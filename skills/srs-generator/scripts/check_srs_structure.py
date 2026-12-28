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
import zipfile
from html import unescape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from docx_builder import parse_table_block, split_history, split_title  # noqa: E402
from trace_common import split_cover  # noqa: E402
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


def interface_figure(sec: dict, folder: Path | None):
    """(texts, {(from, to)} or None) of the interface figure: a PlantUML block, or the .vsdx beside the PNG shown.
    A Visio drawing gives its texts only, not what its lines connect. None: no readable figure."""
    body = "\n".join(sec["lines"])
    m = re.search(r"```\s*plantuml(.*?)```", body, re.S)
    if m:
        src = m.group(1)
        names = {a: re.sub(r"\\n|\s+", "", t) for t, a in re.findall(r'"([^"]+)"\s+as\s+(\w+)', src)}
        pairs = set()
        for a, arrow, b in re.findall(r"^\s*(\w+)\s+(<?-[\w\[\]#,-]*->?|<-[\w\[\]#,-]*-)\s+(\w+)", src, re.M):
            x, y = names.get(a, a), names.get(b, b)
            pairs |= ({(x, y)} if arrow.endswith(">") else set()) | ({(y, x)} if arrow.startswith("<") else set())
        return src.replace("\\n", " "), pairs
    for link in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", body):
        f = (folder / link).with_suffix(".vsdx") if folder else None
        if f and f.is_file():
            with zipfile.ZipFile(f) as z:
                xml = "\n".join(z.read(n).decode("utf-8") for n in z.namelist()
                                if re.fullmatch(r"visio/pages/page\d+\.xml", n))
            return "\n".join(unescape(re.sub(r"<[^>]+>", "", x)) for x in re.findall(r"<Text[^>]*>(.*?)</Text>", xml, re.S)), None
    return None


def figure_hints(secs: list[dict], feats: dict, links: dict, folder: Path | None) -> list[str]:
    """The interface figure against the input / output tables: features, pins, message IDs, and (PlantUML) the lines."""
    sec = next((s for s in secs if s["key"] == "feature_if"), None)
    rows = [r for f in feats.values() for r in f["rows"]]
    if not sec or not rows:
        return []
    fig = interface_figure(sec, folder)
    if fig is None:
        return ["功能间接口图没有可读的图源（PlantUML 代码块，或与 PNG 同名、同目录的 .vsdx），与输入输出表的对应关系要人工逐项核对"]
    text, pairs = fig
    flat, hints = re.sub(r"\s+", "", text), []
    word = lambda x, t: re.search(rf"(?<![A-Za-z0-9_]){re.escape(x)}(?![A-Za-z0-9_])", t)  # noqa: E731
    pins = {r[0].strip() for r in rows if "HW" in (r[-2].strip(), r[-1].strip())}
    ids = {x.upper() for r in rows for c in r[-2:] if re.match(r"\s*(CAN|LIN|UART)\b", c) for x in re.findall(r"0x[0-9A-Fa-f]+", c)}

    def shown(pin):
        parts = re.findall(r"[A-Za-z]\w*_\w+", pin)
        return all(word(p, text) for p in parts) if parts else re.sub(r"\s+|（.*?）", "", pin) in flat

    lost = {"功能": sorted(n for n in feats if n not in flat), "引脚 / 通道": sorted(p for p in pins if not shown(p)),
            "报文": sorted(i for i in ids if not word(i, text.upper()))}
    for k, v in lost.items():
        if v:
            hints.append(f"输入输出表里有、功能间接口图上没有的{k}：" + "、".join(v))
    cells = "\n".join(" ".join(r) for r in rows)
    extra = sorted({x for x in re.findall(r"(?<!\w)[A-Z][A-Za-z0-9]*_\w+", text) if not word(x, cells)}
                   | {x for x in re.findall(r"(?<!\w)0x[0-9A-Fa-f]{2,3}(?!\w)", text) if x.upper() not in ids})
    if extra:
        hints.append("功能间接口图上有、输入输出表里没有的引脚、信号或报文：" + "、".join(extra))
    want = {(a, b) for a, b, _ in links}
    if pairs is None:
        if want:
            hints.append(f"功能间接口图是 Visio 图，脚本只核对文字；{len(want)} 对功能间接口的连线和方向要对照输入输出表人工核对")
    else:
        drawn = {(re.sub("^功能", "", a), re.sub("^功能", "", b)) for a, b in pairs}
        miss = sorted(want - drawn)
        more = sorted(p for p in drawn - want if p[0] in feats and p[1] in feats and want
                      and not any("通信" in x for x in p))
        if miss:
            hints.append("输入输出表里有、功能间接口图上没有的连线：" + "、".join(f"{a} → {b}" for a, b in miss))
        if more:
            hints.append("功能间接口图上有、输入输出表里没有的连线：" + "、".join(f"{a} → {b}" for a, b in more))
    return hints


def io_hints(secs: list[dict], folder: Path | None = None) -> list[str]:
    """What the input / output tables may lack: an interface only one of its two features lists, and a signal the
    requirements of a feature name that only other features list. Hints to confirm, not differences."""
    feats, name = {}, None
    for s in secs:
        if s["key"] == "f_context":
            name = None
        idx = secs.index(s)
        if s["key"] in PARTS and name is None:
            up = next((p for p in reversed(secs[:idx]) if p["level"] == s["level"] - 1), None)
            name = re.sub(r"^功能|Feature.*$|\s+", "", up["title"]) if up else None
        if s["key"] not in PARTS or not name:
            continue
        f = feats.setdefault(name, {"rows": [], "text": ""})
        for header, rows in tables_of(s["lines"]):
            if s["key"] == "f_io" and len(header) >= 4:
                f["rows"] += rows
            elif s["key"] == "f_req" and is_requirement(header, rows):
                f["text"] += "\n".join(r[1] for r in rows if len(r) > 1 and field_concept(r[0]) == "description") + "\n"
    links, listed, hints = {}, {}, []
    for n, f in feats.items():
        listed[n] = {x for r in f["rows"] if "signal" in r[1].lower()
                     for x in re.findall(r"[A-Za-z]\w*[A-Za-z0-9](?!\w)", r[0]) if len(x) > 6}
        for r in f["rows"]:
            src = re.sub(r"^功能", "", r[-2].strip())
            for d in (re.sub(r"^功能", "", x.strip()) for x in r[-1].split(" / ")):
                if src in feats and d in feats and src != d:
                    links.setdefault((src, d, r[0].strip()), set()).add(n)
    for (a, b, x), sides in links.items():
        if len(sides) == 1:
            hints.append(f"功能间接口「{x}」（{a} → {b}）只在「{next(iter(sides))}」的输入输出表里，另一侧没有")
    known = set().union(*listed.values()) if listed else set()
    for n, f in feats.items():
        cells = "\n".join(" ".join(r) for r in f["rows"])
        wild = [w[:-1] for w in re.findall(r"\w+_\*", cells)]
        lost = sorted(x for x in known if re.search(rf"(?<!\w){re.escape(x)}(?!\w)", f["text"])
                      and not re.search(rf"(?<!\w){re.escape(x)}(?!\w)", cells) and not any(x.startswith(w) for w in wild))
        if lost and f["rows"]:
            hints.append(f"「{n}」的需求提到、输入输出表没有列的信号：" + "、".join(lost))
    return hints + figure_hints(secs, feats, links, folder)


def check(text: str, spec: dict, folder: Path | None = None) -> dict:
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
    wrong_cover, code_state, with_arch, without_arch = [], [], [], []
    for s in secs:
        for header, rows in tables_of(s["lines"]):
            if is_requirement(header, rows):
                n_req += 1
                pairs = [r for r in [header] + rows if len(r) > 1]
                rid = next((r[1].strip() for r in pairs if field_concept(r[0]) == "id"), f"第 {n_req} 条")
                covers = [split_cover(r[1]) for r in pairs if field_concept(r[0]) == "covered" and "架构" not in r[0]]
                if any(not system.upper().startswith("NA") and SAFETY_ID.search(system) for system, _ in covers):
                    wrong_cover.append(rid)
                if covers:
                    (with_arch if any(arch for _, arch in covers) else without_arch).append(rid)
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
    if with_arch and without_arch:
        errors.append("「覆盖需求」有的写了系统架构、有的没写，应统一补上「系统架构：」一行：" + "、".join(without_arch))
    if code_state:
        errors.append("需求里写了代码实现状态（代码未实现 / 待决策），应只写需求本身：" + "、".join(code_state))
    n = len(re.findall(r"^```\s*mermaid", text, re.M))
    if n:
        errors.append(f"有 {n} 张图用 mermaid，应改用 plantuml")
    return {"errors": errors, "notes": notes, "hints": io_hints(secs, folder), "requirements": n_req}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("srs", type=Path)
    ap.add_argument("--template", help="用户模板；不给时按默认结构检查")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        spec = load(a.template)
        res = check(a.srs.read_text(encoding="utf-8"), spec, a.srs.parent)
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
        for x in res["hints"]:
            print(f"  ? 待确认：{x}")
    return 1 if res["errors"] else 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
