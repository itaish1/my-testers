"""app_metrics: the app's os_log capture becomes metrics.json (null where the log has no marker)."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import app_metrics

EPOCH = 1_764_658_530.0  # unix time of the fake `simctl launch`


def line(offset, category, msg, kind="Info", pid=100):
    from datetime import datetime, timezone
    ts = datetime.fromtimestamp(EPOCH + offset, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f+0000")
    return json.dumps({"timestamp": ts, "subsystem": "com.ishani.mull", "category": category,
                       "messageType": kind, "processID": pid, "eventMessage": msg})


def run(lines, epoch=EPOCH):
    d = Path(tempfile.mkdtemp())
    if lines is not None:
        (d / "app-log.ndjson").write_text("\n".join(["Filtering the log data using ..."] + lines) + "\n")
    if epoch is not None:
        (d / "launch-epoch.txt").write_text(str(epoch))
    return app_metrics.build(d)


class AppMetricsTest(unittest.TestCase):
    def test_loads_prewarm_recording_and_transcription(self):
        m = run([
            line(4.9, "WhisperEngine", "load_begin turbo path=immediate engine=shared"),
            line(25.2, "SpeechModelPrewarm", "prewarm phone-whisper-large-v3-turbo trigger=foreground ms=20248 ok=false"),
            line(34.6, "WhisperEngine", "speech_load phone-whisper-large-v3-turbo ms=29677 ok=true units=cpuAndGPU device=arm64 os=27.2.0"),
            line(34.6, "WhisperEngine", "load turbo path=immediate ms=29626 ok=true"),
            line(60.0, "SpeechNeuralPrep", "neural phone-whisper-large-v3-turbo ok=true"),
            line(90.0, "AudioRecorder", "AudioRecorder stop id=ABC captureMode=engine source=app duration=12.50 m4a=12.49 live=on mem=1"),
            line(91.5, "LiveCapture", "LiveSTT result id=ABC source=app live=used live_segments=3 status=text stop_to_text_ms=1500 chars=120 mem=1"),
        ])
        self.assertEqual(m["first_app_log_ms_after_launch"], 4900)
        self.assertEqual(m["speech_model_loads"][0]["load_ms"], 29626)
        self.assertEqual(m["speech_model_loads"][0]["begin_ms_after_launch"], 4900)
        self.assertEqual(m["speech_model_loads"][0]["end_ms_after_launch"], 34600)
        self.assertEqual(m["speech_model_load_telemetry"][0]["compute_units"], "cpuAndGPU")
        self.assertFalse(m["speech_model_prewarms"][0]["ok"])
        self.assertEqual(m["speech_model_first_ready_ms_after_launch"], 34600)
        self.assertTrue(m["speech_neural_prep"][0]["ok"])
        rec = m["recordings"][0]
        self.assertEqual((rec["duration_s"], rec["stop_to_text_ms"], rec["text_status"]), (12.5, 1500, "text"))
        self.assertEqual(m["first_recording_start_ms_after_launch_derived"], 77500)
        self.assertEqual(m["transcriptions"]["stop_to_text_ms"], [1500])
        self.assertEqual([e["type"] for e in m["errors"]], ["prewarm_failed"])
        self.assertIsNone(m["llm_model_load"])
        self.assertTrue(any("LLM" in x for x in m["missing_markers"]))

    def test_failed_load_and_transcription_timeout_are_errors(self):
        m = run([
            line(1, "WhisperEngine", "load_begin turbo path=idle engine=shared"),
            line(9, "WhisperEngine", "load turbo ms=8000 ok=false"),
            line(20, "LiveCapture", "LiveSTT result id=X source=app live=off reason=setting_off live_segments=0 status=timeout stop_to_text_ms=60000 chars=0 mem=1"),
            line(21, "AudioRecorder", "engine restart failed", kind="Error"),
        ])
        self.assertIsNone(m["speech_model_first_ready_ms_after_launch"])
        self.assertEqual({e["type"] for e in m["errors"]}, {"load_failed", "transcription_timeout", "Error"})

    def test_no_markers_means_null_never_a_guess(self):
        m = run([line(2, "account", "something unrelated")])
        for key in ("speech_model_loads", "speech_model_prewarms", "recordings", "transcriptions",
                    "llm_model_load", "first_recording_start_ms_after_launch_derived",
                    "speech_model_first_ready_ms_after_launch", "errors", "first_screenshot_ms_after_launch"):
            self.assertIsNone(m[key], key)

    def test_missing_log_and_missing_epoch(self):
        m = run(None, epoch=None)
        self.assertEqual(m["log_lines"], 0)
        self.assertIsNone(m["first_app_log_ms_after_launch"])
        self.assertTrue(any("empty or missing" in x for x in m["missing_markers"]))
        m = run([line(3, "WhisperEngine", "load_begin turbo path=p engine=e"), line(8, "WhisperEngine", "load turbo ms=5000 ok=true")], epoch=None)
        self.assertEqual(m["time_base"], "first_app_log_line")
        self.assertIsNone(m["first_app_log_ms_after_launch"])
        self.assertEqual(m["speech_model_loads"][0]["end_ms_after_launch"], 5000)

    def test_other_subsystems_and_garbage_are_ignored(self):
        d = Path(tempfile.mkdtemp())
        (d / "app-log.ndjson").write_text("not json\n{broken\n" + json.dumps(
            {"timestamp": "2026-12-02 09:00:00.000000+0200", "subsystem": "com.apple.x", "category": "c",
             "eventMessage": "load turbo ms=1 ok=true"}) + "\n")
        self.assertEqual(app_metrics.build(d)["log_lines"], 0)

    def test_csv_cells_match_header_and_say_when_nothing_was_measured(self):
        d = Path(tempfile.mkdtemp())
        self.assertEqual(len(app_metrics.csv_cells(d)), len(app_metrics.CSV_HEADER))
        self.assertIn("not measured", app_metrics.csv_cells(d)[0])
        (d / "app-log.ndjson").write_text(line(2, "WhisperEngine", "load turbo ms=5000 ok=true") + "\n")
        (d / "launch-epoch.txt").write_text(str(EPOCH))
        (d / "metrics.json").write_text(json.dumps(app_metrics.build(d)))
        cells = app_metrics.csv_cells(d)
        self.assertEqual((len(cells), cells[0], cells[1]), (len(app_metrics.CSV_HEADER), "2.0", "turbo 5.0"))


if __name__ == "__main__":
    unittest.main()
