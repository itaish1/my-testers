"""OpenAI/local tester: offline API, tool boundaries, images and CLI dispatch."""
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import urllib.error

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import openai_agent as agent
import agent_status
import ecr_trace


def call(name, **args):
    return {"id": "call_" + name, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def reply(*calls, text=None):
    return {"choices": [{"message": {"role": "assistant", "content": text, "tool_calls": list(calls)}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3}}


class Configuration(unittest.TestCase):
    def test_openai_key_and_default_endpoint(self):
        self.assertEqual(agent.configuration({"MODEL": "gpt-4.1", "OPENAI_API_KEY": "private"}),
                         ("https://api.openai.com/v1/chat/completions", "private", "gpt-4.1"))

    def test_lm_studio_needs_no_key_and_does_not_get_openai_key(self):
        self.assertEqual(agent.configuration({"AGENT": "local", "MODEL": "local-model", "OPENAI_API_KEY": "private",
                                             "LLM_BASE_URL": "http://localhost:1234/v1/"}),
                         ("http://localhost:1234/v1/chat/completions", "", "local-model"))

    def test_custom_endpoint_uses_only_llm_key(self):
        for provider in ("openai", "local"):
            self.assertEqual(agent.configuration({"AGENT": provider, "MODEL": "vision", "OPENAI_API_KEY": "private",
                                                 "LLM_BASE_URL": "https://models.example/v1", "LLM_API_KEY": "custom"})[1], "custom")

    def test_invalid_configuration_does_not_echo_secrets(self):
        cases = [{"AGENT": "local"}, {"MODEL": "sonnet", "OPENAI_API_KEY": "secret"},
                 {"LLM_BASE_URL": "https://user:secret@models.example/v1"},
                 {"LLM_BASE_URL": "https://models.example/v1?key=secret"},
                 {"LLM_BASE_URL": "http://models.example/v1"}, {"AGENT": "bogus"}]
        for env in cases:
            with self.subTest(env=env), self.assertRaises(agent.AgentError) as caught:
                agent.configuration(env)
            self.assertNotIn("secret", str(caught.exception))

    def test_no_redirect(self):
        self.assertIsNone(agent.NoRedirect().redirect_request(None, None, 307, "", {}, "https://other.example"))

    def test_http_transport_and_redacted_errors(self):
        client = agent.Client({"MODEL": "gpt-4.1", "OPENAI_API_KEY": "private"})
        client.opener = Mock()
        client.opener.open.return_value.__enter__ = Mock(return_value=io.BytesIO(json.dumps(reply(text="done")).encode()))
        client.opener.open.return_value.__exit__ = Mock(return_value=False)
        self.assertEqual(client.complete([], agent.TOOLS)["choices"][0]["message"]["content"], "done")
        request = client.opener.open.call_args[0][0]
        self.assertEqual(request.headers["Authorization"], "Bearer private")
        self.assertEqual(json.loads(request.data)["tools"], agent.TOOLS)
        for status, body, expected in ((401, b"private", "API error: 401"), (429, b"insufficient_quota private", "insufficient_quota"),
                                       (503, b"private", "API error: 503")):
            client.opener.open.side_effect = lambda *a, **k: (_ for _ in ()).throw(
                urllib.error.HTTPError(client.url, status, "", {}, io.BytesIO(body)))
            with patch.object(agent.time, "sleep"), self.assertRaises(agent.AgentError) as caught:
                client.complete([], [])
            self.assertEqual(str(caught.exception), expected)


class ToolsAndLoop(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / "briefs").mkdir()
        (self.root / "AGENT_BRIEF.md").write_text("Test the app")
        (self.root / "personas.json").write_text("[]")
        self.env = {"PERSONA": "anna", "PATH": os.environ["PATH"], "OPENAI_API_KEY": "private",
                    "LLM_API_KEY": "custom", "CLAUDE_CODE_OAUTH_TOKEN": "oauth", "WEB_PORT": "9333", "APP_ID": "com.test.app"}
        self.device = agent.DeviceTools(self.root, "results/anna", "android", self.env)

    def fake_run(self, args):
        if args[1] == "scripts/android/screen.py":
            (Path(args[2]) / (args[3] + ".png")).write_bytes(b"fake-png")
        return "screenshot and element list"

    def test_screen_contains_real_image_bytes_and_number(self):
        with patch.object(self.device, "run", side_effect=self.fake_run):
            text, images = self.device.screen()
        self.assertIn("element list", text)
        self.assertEqual(images[0]["image_url"]["url"], "data:image/png;base64,ZmFrZS1wbmc=")
        self.assertTrue((self.device.out / "01.png").exists())

    def test_model_cannot_read_keys_or_other_personas(self):
        (self.root / "private.pem").write_text("secret")
        (self.root / "briefs" / "link.md").symlink_to(self.root / "private.pem")
        for path in ("private.pem", "briefs/link.md", "../private.pem", ".git/config", "results/bob/report.md"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.device.execute("read_file", {"path": path})
        self.assertEqual(self.device.execute("read_file", {"path": "AGENT_BRIEF.md"})[0], "Test the app")

    def test_only_reports_can_be_written_and_symlinks_are_refused(self):
        for path in ("scripts/agent.sh", "results/bob/report.md", "results/anna/../../AGENT_BRIEF.md", "results/anna/run.sh"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.device.execute("write_file", {"path": path, "content": "bad"})
        (self.device.out / "report.md").symlink_to(self.root / "AGENT_BRIEF.md")
        with self.assertRaises(ValueError):
            self.device.execute("write_file", {"path": "results/anna/report.md", "content": "bad"})
        self.assertEqual((self.root / "AGENT_BRIEF.md").read_text(), "Test the app")

    def test_device_commands_have_no_shell_and_receive_no_provider_keys(self):
        self.assertNotIn("OPENAI_API_KEY", self.device.env)
        self.assertNotIn("LLM_API_KEY", self.device.env)
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", self.device.env)
        self.assertEqual(self.device.env["WEB_PORT"], "9333")
        self.assertEqual(self.device.gesture("tap", ["10", "20"]), ["adb", "shell", "input", "tap", "10", "20"])
        for action, args in (("tap", ["1; id", "20"]), ("shell", ["id"]), ("back", [";id"]), ("swipe", ["0", "0", "1", "1", "1;id"])):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.device.gesture(action, args)
        with patch.object(agent.subprocess, "run", return_value=Mock(returncode=0, stdout="ok")) as run:
            self.device.run(["adb", "shell", "input", "tap", "10", "20"])
        self.assertNotIn("shell", run.call_args.kwargs)
        self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])

    def test_each_platform_dispatches_its_own_tools(self):
        for platform in ("ios", "web"):
            device = agent.DeviceTools(self.root, "results/anna", platform, self.env)
            self.assertEqual(device.gesture("tap", ["10", "20"]), ["bash", "scripts/%s/gesture.sh" % platform, "tap", "10", "20"])
            with self.assertRaises(ValueError):
                device.gesture("shell", [])
        with self.assertRaises(ValueError):
            self.device.execute("type_text", {"text": "x\nid"})

    def test_full_loop_generates_reports_delivers_images_and_keeps_status_compatible(self):
        client = Mock(model="local-vision")
        responses = iter([
            reply(call("read_file", path="AGENT_BRIEF.md")),
            reply(call("screen")),
            reply(call("gesture", action="tap", args=["10", "20"])),
            reply(call("write_file", path="results/anna/report.md", content="Private app text"),
                  call("write_file", path="results/anna/findings.json", content='{"score": 7, "issues": []}')),
            reply(text="done")])
        sent = []
        def complete(messages, tools):
            sent.append(copy.deepcopy(messages))
            return next(responses)
        client.complete.side_effect = complete
        with patch.object(self.device, "run", side_effect=self.fake_run):
            result = agent.explore(client, self.device, "Read the mission", 10)
        self.assertEqual(result["subtype"], "success")
        self.assertEqual(result["num_turns"], 5)
        self.assertEqual(result["usage"], {"input_tokens": 60, "output_tokens": 15})
        self.assertTrue(any(isinstance(m.get("content"), list) for m in sent[2]))
        # Earlier images are retired after a new screen; tool messages keep element lists.
        self.assertEqual(sum(isinstance(m.get("content"), list) for m in sent[3]), 1)
        output = self.root / "output.json"
        output.write_text(json.dumps(result))
        self.assertEqual(agent_status.classify(output, self.root / "errors.txt")[0], "finished")
        self.assertEqual(ecr_trace.model_of(output), "local-vision")

    def test_finish_requires_reports_and_turn_limit_stops_loop(self):
        client = Mock(model="local-vision")
        client.complete.return_value = reply(text="done")
        result = agent.explore(client, self.device, "mission", 2)
        self.assertEqual(result["subtype"], "error_max_turns")
        # 2 exploration turns, then 4 report-only turns; the model never writes, so a labelled fallback does.
        self.assertEqual(client.complete.call_count, 6)
        self.assertTrue(result["report_fallback"])
        self.assertTrue((self.device.out / "findings.json").is_file())
        self.assertIn("Incomplete run", (self.device.out / "report.md").read_text())

    def test_last_turns_are_reserved_for_the_report(self):
        client = Mock(model="local-vision")
        offered = []
        def complete(messages, tools):
            offered.append([t["function"]["name"] for t in tools])
            n = len(offered)
            if n <= 2:
                return reply(call("screen"))
            return reply(
                call("write_file", path="results/anna/report.md", content="# report"),
            ) if n == 3 else reply(
                call("write_file", path="results/anna/findings.json", content='{"score": 5, "issues": []}'))
        client.complete.side_effect = complete
        with patch.object(self.device, "run", side_effect=self.fake_run):
            result = agent.explore(client, self.device, "mission", agent.REPORT_TURNS + 2)
        self.assertIn("gesture", offered[0])
        self.assertEqual(offered[2], ["read_file", "write_file"])  # turn 3 is inside the reserve
        self.assertTrue(self.device.reports_complete())
        self.assertFalse(result["is_error"])

    def test_multiple_device_actions_are_refused_until_image_is_seen(self):
        client = Mock(model="local-vision")
        client.complete.return_value = reply(call("gesture", action="back", args=[]), call("type_text", text="skip"))
        with patch.object(self.device, "execute", return_value=("done", [])) as execute, \
                patch.object(agent, "write_report", return_value=False), patch.object(agent, "fallback_report"):
            agent.explore(client, self.device, "mission", 1)
        self.assertEqual(execute.call_count, 1)

    def test_api_failure_still_writes_structured_error(self):
        client = Mock(model="local-vision")
        client.complete.side_effect = agent.AgentError("API error: 401")
        result = agent.explore(client, self.device, "mission", 2)
        self.assertEqual(result["result"], "API error: 401")
        self.assertTrue(result["is_error"])

    def test_stale_reports_do_not_count_as_completed_work(self):
        (self.device.out / "report.md").write_text("old report")
        (self.device.out / "findings.json").write_text('{"issues": []}')
        self.assertFalse(self.device.reports_complete())

    def test_malformed_api_responses_are_structured_errors(self):
        for response in (None, {}, {"choices": []}, reply(None),
                         {"choices": [{"message": None}]},
                         {"choices": [{"message": {"tool_calls": "broken"}}]}):
            client = Mock(model="local-vision")
            client.complete.return_value = response
            result = agent.explore(client, self.device, "mission", 2)
            self.assertEqual(result["subtype"], "error_during_execution")
            self.assertTrue(result["is_error"])


class Dispatch(unittest.TestCase):
    def test_stand_in_clis_and_default_claude_arguments(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("claude", "python3"):
                p = Path(folder) / name
                p.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
                p.chmod(0o755)
            env = {"PATH": folder + ":" + os.environ["PATH"], "PERSONA": "anna", "PLATFORM": "android", "MODEL": "gpt-4.1"}
            script = 'source scripts/agent.sh && run_agent "mission with spaces" 7 "Read,Write"'
            for provider in (None, "openai", "local", "unknown"):
                runenv = dict(env, **({"AGENT": provider} if provider else {}))
                if provider == "local":
                    runenv["LLM_BASE_URL"] = "http://localhost:1234/v1"
                done = subprocess.run(["bash", "-c", script], cwd=ROOT, env=runenv, text=True, capture_output=True)
                if provider == "unknown":
                    self.assertNotEqual(done.returncode, 0)
                elif provider is None:
                    self.assertEqual(done.stdout.splitlines(), ["-p", "mission with spaces", "--model", "gpt-4.1", "--max-turns", "7",
                                                               "--output-format", "json", "--allowedTools", "Read,Write"])
                else:
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertIn("scripts/openai_agent.py", done.stdout)
                    self.assertIn("results/anna", done.stdout)
                    self.assertNotIn("--allowedTools", done.stdout)

    def test_model_prefixes_and_repository_default_are_normalized(self):
        script = 'source scripts/agent_config.sh && printf "%s\\n%s\\n" "$AGENT" "$MODEL"'
        for env, expected in (({"MODEL": "sonnet"}, ["claude", "sonnet"]),
                              ({"MODEL": "sonnet[1m]"}, ["claude", "sonnet[1m]"]),
                              ({"MODEL": "openai:gpt-4.1"}, ["openai", "gpt-4.1"]),
                              ({"MODEL": "local:org/vision:latest", "LLM_BASE_URL": "http://localhost:1234/v1"}, ["local", "org/vision:latest"]),
                              ({"AGENT": "openai", "MODEL": "gpt-4.1"}, ["openai", "gpt-4.1"])):
            done = subprocess.run(["bash", "-c", script], cwd=ROOT, env={"PATH": os.environ["PATH"], **env},
                                  text=True, capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(done.stdout.splitlines(), expected)

    def test_invalid_model_or_local_configuration_stops_before_device_work(self):
        for model, extra in (("openai:", {}), ("openai:sonnet", {}), ("local:vision", {}),
                             ("openai:gpt\nagent=claude", {}), ("local:vision", {"REPAIR": "3", "LLM_BASE_URL": "http://localhost/v1"})):
            done = subprocess.run(["bash", "-c", "source scripts/agent_config.sh"], cwd=ROOT,
                                  env={"MODEL": model, **extra}, capture_output=True, text=True)
            self.assertNotEqual(done.returncode, 0)


class LocalEndpoint(unittest.TestCase):
    def test_cli_against_a_local_openai_compatible_server_with_fake_device_tools(self):
        requests = []
        responses = iter([
            reply(call("read_file", path="AGENT_BRIEF.md")),
            reply(call("screen")),
            reply(call("gesture", action="tap", args=["10", "20"])),
            reply(call("write_file", path="results/anna/report.md", content="Local test report"),
                  call("write_file", path="results/anna/findings.json", content='{"score": 7, "issues": []}')),
            reply(text="done")])

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requests.append((self.path, self.headers.get("Authorization"),
                                 json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                body = json.dumps(next(responses)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            screen_dir = root / "scripts" / "android"
            screen_dir.mkdir(parents=True)
            (screen_dir / "screen.py").write_text(
                'import base64, pathlib, sys\n'
                'p = pathlib.Path(sys.argv[1]) / (sys.argv[2] + ".png")\n'
                'p.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2sGQAAAAASUVORK5CYII="))\n'
                'print("screenshot:", p, "element list: Button centre=(10,20)")\n')
            (root / "AGENT_BRIEF.md").write_text("Explore and write both reports")
            adb = root / "adb"
            adb.write_text('#!/bin/sh\necho done\n')
            adb.chmod(0o755)
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                env = {"PATH": str(root) + ":" + os.environ["PATH"], "AGENT": "local", "MODEL": "fake-vision",
                       "PERSONA": "anna", "OPENAI_API_KEY": "never-forward-this",
                       "LLM_BASE_URL": "http://127.0.0.1:%s/v1" % server.server_port}
                done = subprocess.run([sys.executable, str(ROOT / "scripts/openai_agent.py"), "--platform", "android",
                                       "--out", "results/anna", "--prompt", "Test the mission", "--max-turns", "10"],
                                      cwd=root, env=env, capture_output=True, text=True, timeout=15)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(json.loads(done.stdout)["subtype"], "success")
            self.assertEqual((root / "results/anna/report.md").read_text(), "Local test report")
            self.assertEqual(len(list((root / "results/anna").glob("*.png"))), 2)
            self.assertEqual(len(requests), 5)
            self.assertTrue(all(path == "/v1/chat/completions" and auth is None for path, auth, _ in requests))
            self.assertIn("data:image/png;base64,", json.dumps(requests[2][2]))
            self.assertNotIn("never-forward-this", json.dumps(requests))


if __name__ == "__main__":
    unittest.main()
