#!/usr/bin/env python3
"""Turn the app's own os_log capture (app-log.ndjson) into metrics.json for one persona run.

Usage: python3 scripts/app_metrics.py results/<persona>
       python3 scripts/app_metrics.py --csv results/<persona>   (print the metrics columns of the findings sheet's Runs rows)

Reads  results/<persona>/app-log.ndjson   (xcrun simctl spawn <udid> log stream --style ndjson ...)
       results/<persona>/launch-epoch.txt (unix time just before the first `simctl launch`)
       results/<persona>/01.png, warmup optional (only for the screenshot fallback)
Writes results/<persona>/metrics.json

Only the app's own log lines and timestamps are used, never the tester model's words.
A metric with no marker in the log is null (never a guess); `missing_markers` says which.
Timings come from the Simulator running on the Mac's CPU/GPU, so they do not represent an iPhone.
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

NOTE = ("Simulator timings run on this Mac's CPU/GPU and do not represent iPhone timings; "
        "use them to compare runs on this machine, not as device performance.")

# Exact message shapes (Mull dev 2908f2c9), subsystem com.ishani.mull:
#   WhisperEngine         load_begin <folder> path=<p> engine=<e>
#   WhisperEngine         load <folder> ms=<n> ok=true|false           (path=immediate may sit before ms=)
#   WhisperEngine         speech_load <modelID> ms=<n> ok=true|false units=<cpuAndGPU|...> device=<id> os=<ver>
#   WhisperEngine         handoff <folder> ok=true|false
#   SpeechModelPrewarm    prewarm <modelID> trigger=foreground|download ms=<n> ok=true|false
#   SpeechNeuralPrep      neural <id> ok=true|false
#   AudioRecorder (Debug) AudioRecorder stop id=<id> captureMode=<m> source=<s> duration=<sec> m4a=<sec> live=on|off ...
#   LiveCapture (Debug)   LiveSTT result id=<UUID> source=<s> live=... status=text|error|timeout stop_to_text_ms=<n> chars=<n> ...
RE_LOAD_BEGIN = re.compile(r"^load_begin (?P<model>\S+) path=(?P<path>\S+) engine=(?P<engine>\S+)")
RE_LOAD = re.compile(r"^load (?P<model>\S+)(?: path=(?P<path>\S+))? ms=(?P<ms>\d+) ok=(?P<ok>true|false)")
RE_SPEECH_LOAD = re.compile(r"^speech_load (?P<model>\S+) ms=(?P<ms>\d+) ok=(?P<ok>true|false) units=(?P<units>\S+)"
                            r"(?: device=(?P<device>\S+))?(?: os=(?P<os>\S+))?")
RE_HANDOFF = re.compile(r"^handoff (?P<model>\S+) ok=(?P<ok>true|false)")
RE_PREWARM = re.compile(r"^prewarm (?P<model>\S+) trigger=(?P<trigger>\S+) ms=(?P<ms>\d+) ok=(?P<ok>true|false)")
RE_NEURAL = re.compile(r"^neural (?P<model>\S+) ok=(?P<ok>true|false)")
RE_STOP = re.compile(r"^AudioRecorder stop id=(?P<id>\S+) captureMode=(?P<mode>\S+) source=(?P<source>\S+) "
                     r"duration=(?P<duration>[\d.]+)(?: m4a=(?P<m4a>\S+))?(?: live=(?P<live>\S+))?")
RE_LIVE = re.compile(r"^LiveSTT result id=(?P<id>\S+) source=(?P<source>\S+) (?P<rest>.*?)status=(?P<status>\S+) "
                     r"stop_to_text_ms=(?P<ms>\d+) chars=(?P<chars>\d+)")


def parse_ts(s):
    for fmt in ("%Y-%m-%d %H:%M:%S.%f%z", "%Y-%m-%d %H:%M:%S%z"):
        try:
            return datetime.strptime(s, fmt).timestamp()
        except (ValueError, TypeError):
            pass
    return None


def read_lines(path):
    out = []
    if not path.is_file():
        return out
    for raw in path.read_text(errors="replace").splitlines():
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        ts = parse_ts(d.get("timestamp"))
        msg = d.get("eventMessage")
        if ts is None or not isinstance(msg, str):
            continue
        out.append({"ts": ts, "msg": msg, "category": d.get("category") or "", "subsystem": d.get("subsystem") or "",
                    "type": d.get("messageType") or "", "pid": d.get("processID")})
    out.sort(key=lambda x: x["ts"])
    return out


def build(run_dir):
    run_dir = Path(run_dir)
    lines = [l for l in read_lines(run_dir / "app-log.ndjson") if l["subsystem"].startswith("com.ishani")]
    epoch = None
    ep = run_dir / "launch-epoch.txt"
    if ep.is_file():
        try:
            epoch = float(ep.read_text().strip())
        except ValueError:
            epoch = None
    # Without launch-epoch.txt the first app log line stands in (the run never launched through run_agent.sh).
    base = epoch if epoch is not None else (lines[0]["ts"] if lines else None)
    base_source = "simctl_launch" if epoch is not None else ("first_app_log_line" if lines else None)

    def rel(ts):
        return None if base is None or ts is None else round((ts - base) * 1000)

    m = {"schema": 1, "run_dir": str(run_dir), "note": NOTE, "time_base": base_source,
         "log_lines": len(lines), "app_pids": sorted({l["pid"] for l in lines if l["pid"] is not None})}
    missing = []

    if not lines:
        missing.append("app-log.ndjson empty or missing: no app log lines at all")
    m["first_app_log_ms_after_launch"] = rel(lines[0]["ts"]) if lines and epoch is not None else None
    if lines and epoch is None:
        missing.append("launch-epoch.txt missing: launch-relative values use the first app log line as time zero")

    # Fallback for "first screen": the first screenshot file time. The app has no first-screen marker.
    shot = run_dir / "01.png"
    m["first_screenshot_ms_after_launch"] = (round((shot.stat().st_mtime - epoch) * 1000)
                                             if epoch is not None and shot.is_file() else None)
    m["first_screenshot_source"] = "mtime of 01.png (the tester's first capture, an upper bound, not an app marker)" \
        if m["first_screenshot_ms_after_launch"] is not None else None
    missing.append("app launch / first screen: no app log marker; use first_app_log_ms_after_launch "
                   "(first line the app logs) or first_screenshot_ms_after_launch (upper bound)")

    loads, speech_loads, begins, prewarms, neurals, handoffs, recs, lives, errors = [], [], {}, [], [], [], {}, [], []
    for l in lines:
        msg, cat = l["msg"], l["category"]
        if l["type"] in ("Error", "Fault"):
            errors.append({"ms_after_launch": rel(l["ts"]), "category": cat, "type": l["type"], "message": msg[:300]})
        if cat == "WhisperEngine":
            mt = RE_LOAD_BEGIN.match(msg)
            if mt:
                begins[mt["model"]] = {"ts": l["ts"], "path": mt["path"], "engine": mt["engine"]}
                continue
            mt = RE_LOAD.match(msg)
            if mt:
                b = begins.get(mt["model"], {})
                loads.append({"model": mt["model"], "path": mt["path"] or b.get("path"), "engine": b.get("engine"),
                              "begin_ms_after_launch": rel(b.get("ts")), "end_ms_after_launch": rel(l["ts"]),
                              "load_ms": int(mt["ms"]), "ok": mt["ok"] == "true"})
                if mt["ok"] == "false":
                    errors.append({"ms_after_launch": rel(l["ts"]), "category": cat, "type": "load_failed", "message": msg[:300]})
                continue
            mt = RE_SPEECH_LOAD.match(msg)
            if mt:
                speech_loads.append({"model_id": mt["model"], "load_ms": int(mt["ms"]), "ok": mt["ok"] == "true",
                                     "compute_units": mt["units"], "device": mt["device"], "os": mt["os"],
                                     "end_ms_after_launch": rel(l["ts"])})
                continue
            mt = RE_HANDOFF.match(msg)
            if mt:
                handoffs.append({"model": mt["model"], "ok": mt["ok"] == "true", "ms_after_launch": rel(l["ts"])})
        elif cat == "SpeechModelPrewarm":
            mt = RE_PREWARM.match(msg)
            if mt:
                prewarms.append({"model": mt["model"], "trigger": mt["trigger"], "ms": int(mt["ms"]),
                                 "ok": mt["ok"] == "true", "end_ms_after_launch": rel(l["ts"])})
                if mt["ok"] == "false":
                    errors.append({"ms_after_launch": rel(l["ts"]), "category": cat, "type": "prewarm_failed", "message": msg[:300]})
        elif cat == "SpeechNeuralPrep":
            mt = RE_NEURAL.match(msg)
            if mt:
                neurals.append({"model": mt["model"], "ok": mt["ok"] == "true", "ms_after_launch": rel(l["ts"])})
        elif cat == "AudioRecorder":
            mt = RE_STOP.match(msg)
            if mt:
                dur = float(mt["duration"])
                recs[mt["id"]] = {"id": mt["id"], "source": mt["source"], "capture_mode": mt["mode"],
                                  "live": mt["live"], "duration_s": dur,
                                  "stop_ms_after_launch": rel(l["ts"]),
                                  "start_ms_after_launch_derived": rel(l["ts"] - dur)}
        elif cat == "LiveCapture":
            mt = RE_LIVE.match(msg)
            if mt:
                lives.append({"id": mt["id"].lower(), "status": mt["status"], "stop_to_text_ms": int(mt["ms"]),
                              "chars": int(mt["chars"]), "text_ms_after_launch": rel(l["ts"])})
                if mt["status"] in ("error", "timeout"):
                    errors.append({"ms_after_launch": rel(l["ts"]), "category": cat,
                                   "type": "transcription_" + mt["status"], "message": msg[:200]})
    m["speech_model_loads"] = loads or None
    m["speech_model_load_telemetry"] = speech_loads or None
    m["speech_model_prewarms"] = prewarms or None
    m["speech_neural_prep"] = neurals or None
    m["speech_model_handoffs"] = handoffs or None
    ready = [x["end_ms_after_launch"] for x in loads if x["ok"]] + [x["end_ms_after_launch"] for x in prewarms if x["ok"]] \
        + [x["end_ms_after_launch"] for x in speech_loads if x["ok"]]
    ready = [r for r in ready if r is not None]
    m["speech_model_first_ready_ms_after_launch"] = min(ready) if ready else None
    if not loads:
        missing.append("WhisperEngine 'load_begin' / 'load ... ms= ok=' never logged in this run (no on-device speech model load)")
    if not prewarms:
        missing.append("SpeechModelPrewarm 'prewarm ... ms= ok=' never logged in this run")
    missing.append("ParakeetEngine load: no log line (Shared/LocalSpeech/ParakeetEngine.swift)")
    missing.append("SpeechModelActivity begin/endPreparing (the banner states): no log line (Shared/LocalSpeech/SpeechModelPhase.swift)")

    m["llm_model_load"] = None
    missing.append("on-device LLM/summary model load: no log line (Shared/LocalTextProvider.swift loadContainer)")

    # Recordings: one row per 'AudioRecorder stop'; the text arrival joins by id when the Debug trace has it.
    live_by_id = {x["id"]: x for x in lives}
    rec_rows = []
    for r in sorted(recs.values(), key=lambda r: r["stop_ms_after_launch"] or 0):
        row = dict(r)
        lv = live_by_id.get(r["id"].lower())
        row["text_status"] = lv["status"] if lv else None
        row["stop_to_text_ms"] = lv["stop_to_text_ms"] if lv else None
        rec_rows.append(row)
    m["recordings"] = rec_rows or None
    starts = [r["start_ms_after_launch_derived"] for r in rec_rows if r["start_ms_after_launch_derived"] is not None]
    m["first_recording_start_ms_after_launch_derived"] = min(starts) if starts else None
    if not rec_rows:
        missing.append("no 'AudioRecorder stop' line: no completed recording in this run (or a Release build)")
    missing.append("recording START: no log line; first_recording_start_ms_after_launch_derived = stop time minus the app's own duration=")
    m["transcriptions"] = ({"count": len(lives), "stop_to_text_ms": [x["stop_to_text_ms"] for x in lives],
                            "statuses": [x["status"] for x in lives]} if lives else None)
    if not lives:
        missing.append("no 'LiveSTT result' line: no transcription result logged (the non-live pipeline and summaries have no start/end markers: Shared/RecordingPipeline.swift)")
    m["errors"] = errors or None
    m["missing_markers"] = missing
    return m


CSV_HEADER = ["App log launch to first line (s)", "Speech model load (s, app log)", "Speech model ready after launch (s)",
              "Prewarm (s / ok)", "LLM/summary model load", "First recording start after launch (s, derived)",
              "Transcription stop to text (s)", "App log errors", "Metrics path"]


def _sec(ms):
    return "" if ms is None else "%.1f" % (ms / 1000)


def csv_cells(run_dir):
    run_dir = Path(run_dir)
    f = run_dir / "metrics.json"
    if not f.is_file():
        return ["not measured (run has no app log)"] + [""] * (len(CSV_HEADER) - 1)
    m = json.loads(f.read_text())
    loads = ", ".join("%s %s%s" % (x["model"], _sec(x["load_ms"]), "" if x["ok"] else " FAILED") for x in m["speech_model_loads"] or [])
    pre = ", ".join("%s / %s" % (_sec(x["ms"]), "ok" if x["ok"] else "failed") for x in m["speech_model_prewarms"] or [])
    tx = ", ".join(_sec(x) for x in (m["transcriptions"] or {}).get("stop_to_text_ms", []))
    err = "; ".join("%s: %s" % (e["type"], e["message"][:80]) for e in m["errors"] or [])
    return [_sec(m["first_app_log_ms_after_launch"]), loads, _sec(m["speech_model_first_ready_ms_after_launch"]), pre,
            "no marker in the app", _sec(m["first_recording_start_ms_after_launch_derived"]), tx, err, str(f)]


def main(argv):
    if len(argv) == 3 and argv[1] == "--csv":
        import csv
        csv.writer(sys.stdout).writerow(csv_cells(argv[2]))
        return 0
    if len(argv) != 2:
        print(__doc__)
        return 2
    run_dir = Path(argv[1])
    m = build(run_dir)
    (run_dir / "metrics.json").write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("metrics.json written: %d app log lines, ready=%s, recordings=%s" % (
        m["log_lines"], m["speech_model_first_ready_ms_after_launch"], len(m["recordings"] or [])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
