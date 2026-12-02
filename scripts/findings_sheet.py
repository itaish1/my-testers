#!/usr/bin/env python3
"""Helpers for the findings Google Sheet (tabs Findings / Runs / Notes) and its screenshots.

The Drive/Sheets calls themselves are MCP tools (user-Google-drive), so this script does the
deterministic parts around them. See docs/findings-sheet.md for the full routine steps.

  stage    PICKS.json OUTDIR     copy the chosen screenshots to OUTDIR/F##-persona-turnNN.png (+ map.json)
                                 PICKS.json: {"F29": ["sven/10", "giulia/22"], "F30": ["archive/<run dir>/07"]}
  links    MAP.json UPLOADS.tsv  print {"F29": "sven 10: https://drive.google.com/file/d/<id>/view\\n..."}
                                 UPLOADS.tsv: <file name without .png><TAB><Drive file id>, one per upload
  run-row  PERSONA               print the Runs row for results/<persona> as JSON (18 cells, header in 'header')
  local    ROWS.json             append {"findings": [[13 cells]...], "runs": [[18 cells]...]} to
                                 results/findings-sheet.csv (Findings kept sorted by priority then ID)
Run with the repo's .venv python (stdlib only).
"""
import csv, io, json, re, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"
sys.path.insert(0, str(ROOT / "scripts"))
import app_metrics

FIND_HDR = ["ID", "Priority", "Area/screen", "Finding", "Steps / what happens", "Expected", "Personas", "Device/locale",
            "Severity as the tester stated it", "Type", "Likely test artifact?", "Report path / turn refs", "Screenshot(s)"]
RUN_HDR = ["Persona", "Device", "Locale", "Text size / theme", "Turns", "Duration", "Score", "Report path", "Notes"] + app_metrics.CSV_HEADER
LINK = "https://drive.google.com/file/d/%s/view"


def shot_path(item):
    d, n = item.rsplit("/", 1)
    return RES / d / ("%02d.png" % int(n))


def persona_ids():
    pj = json.loads((ROOT / "personas.json").read_text())
    return [x["id"] for x in (pj if isinstance(pj, list) else pj["personas"])]


def stage(picks_file, out):
    picks = json.loads(Path(picks_file).read_text())
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    mp = {}
    for fid, items in picks.items():
        for it in items:
            persona = it.split("/")[0]
            if persona == "archive":   # archive/<run dir>/NN: the persona id is part of the run dir name
                persona = next(i for i in persona_ids() if i in it.split("/")[1])
            name = "%s-%s-turn%02d.png" % (fid, persona, int(it.rsplit("/", 1)[1]))
            shutil.copy(shot_path(it), out / name)
            mp.setdefault(fid, []).append(name)
    (out / "map.json").write_text(json.dumps(mp, indent=1))
    print("staged %d files in %s" % (sum(map(len, mp.values())), out))


def links(map_file, uploads):
    mp = json.loads(Path(map_file).read_text())
    ids = dict(l.split("\t") for l in Path(uploads).read_text().split("\n") if l.strip())
    res = {}
    for fid, names in mp.items():
        lines = []
        for n in names:
            m = re.match(r"F\d+-(\w+)-turn(\d+)\.png", n)
            lines.append("%s %s: %s" % (m[1], m[2], LINK % ids[n[:-4]]))
        res[fid] = "\n".join(lines)
    print(json.dumps(res, ensure_ascii=False, indent=1))


def run_row(persona):
    d = RES / persona
    pj = json.loads((ROOT / "personas.json").read_text()); pj = pj if isinstance(pj, list) else pj["personas"]
    p = next(x for x in pj if x["id"] == persona); dev = p.get("device") or {}
    out = json.loads((d / "agent-output.json").read_text()) if (d / "agent-output.json").is_file() else {}
    fnd = json.loads((d / "findings.json").read_text()) if (d / "findings.json").is_file() else {}
    mins = out.get("duration_ms")
    row = [persona, "%s, iOS %s" % (dev.get("simulator", ""), dev.get("ios", "")), p.get("locale", ""),
           "%s / %s" % (dev.get("text_size", ""), dev.get("theme", "")), str(out.get("num_turns", "not recorded")),
           "agent %.1f min" % (mins / 60000) if mins else "not recorded", str(fnd.get("score", "")),
           "results/%s/report.md" % persona, ""] + app_metrics.csv_cells(d)
    print(json.dumps({"header": RUN_HDR, "row": row}, ensure_ascii=False))


def sections(path):
    rows = list(csv.reader(open(path, newline="")))
    idx = {n: next(i for i, r in enumerate(rows) if r == [n]) for n in ("Findings", "Runs", "Notes")}
    def body(n, nxt):
        end = idx[nxt] if nxt else len(rows)
        return [r for r in rows[idx[n] + 2:end] if r]
    return rows[:idx["Findings"]], body("Findings", "Runs"), body("Runs", "Notes"), body("Notes", None), \
        [rows[idx[n] + 1] for n in ("Findings", "Runs", "Notes")]


def local(rows_file):
    new = json.loads(Path(rows_file).read_text())
    path = RES / "findings-sheet.csv"
    top, finds, runs, notes, hdrs = sections(path)
    for r in new.get("findings", []):   # a row with an existing ID replaces it (merged finding)
        finds = [x for x in finds if x[0] != r[0]] + [r]
    finds = sorted(finds, key=lambda r: (int(r[1]), r[0]))
    for r in new.get("runs", []):
        runs = [x for x in runs if x[0] != r[0]] + [r]
    out = io.StringIO(); w = csv.writer(out, lineterminator="\n")
    for r in top: w.writerow(r)
    w.writerow(["Findings"]); w.writerow(hdrs[0]); w.writerows(finds); w.writerow([])
    w.writerow(["Runs"]); w.writerow(hdrs[1]); w.writerows(runs); w.writerow([])
    w.writerow(["Notes"]); w.writerow(hdrs[2]); w.writerows(notes)
    tmp = path.with_suffix(".csv.new"); tmp.write_text(out.getvalue()); tmp.replace(path)
    print("findings-sheet.csv: %d findings, %d runs" % (len(finds), len(runs)))


if __name__ == "__main__":
    a = sys.argv[1:]
    cmds = {"stage": (stage, 2), "links": (links, 2), "run-row": (run_row, 1), "local": (local, 1)}
    if not a or a[0] not in cmds or len(a) != cmds[a[0]][1] + 1:
        print(__doc__); sys.exit(2)
    cmds[a[0]][0](*a[1:])
