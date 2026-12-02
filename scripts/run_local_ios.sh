#!/usr/bin/env bash
# Run ONE iOS persona on this Mac against a local OpenAI-compatible server (LM Studio).
# The GitHub workflow cannot do this: its runners cannot reach your localhost, and a
# private app repo is not checked out there.
# Usage: bash scripts/run_local_ios.sh <persona> <path/to/Simulator/App.app>
# Env:   MODEL (LM Studio model id, default thinkingmachines_inkling-2-mini)
#        LLM_BASE_URL (default http://localhost:1234/v1), MAX_TURNS (default 400; a local model
#        needs ~1-2 min per turn, so 40 is a sensible first run)
#        MULL_LAUNCH_ARGS (launch arguments for the app, e.g. -MullTestSkipSignIn for a Mull Simulator build
#        without Firebase; used for the first launch and the agent's open/relaunch gestures)
# Output: results/<persona>/{report.md, app-log.ndjson, metrics.json} (metrics from the app's own logs; Simulator timings
#        run on this Mac and do not represent an iPhone).
# Needs: Xcode, axe (brew install cameroncooke/axe/axe), Pillow (.venv or system python).
set -euo pipefail
cd "$(dirname "$0")/.."
PERSONA=${1:?persona id from personas.json}; APP_SRC=${2:?path to a Simulator .app}
[ -d "$APP_SRC" ] || { echo "not a .app directory: $APP_SRC" >&2; exit 1; }
[ ! -d .venv ] || export PATH="$PWD/.venv/bin:$PATH"
export DEVELOPER_DIR=${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}
export AGENT=local MODEL=${MODEL:-thinkingmachines_inkling-2-mini} LLM_BASE_URL=${LLM_BASE_URL:-http://localhost:1234/v1}
curl -sf -m 5 "$LLM_BASE_URL/models" | grep -q "\"$MODEL\"" || { echo "LM Studio is not serving model '$MODEL' at $LLM_BASE_URL (lms server start; lms load)" >&2; exit 1; }
command -v axe >/dev/null || { echo "axe missing: brew install cameroncooke/axe/axe" >&2; exit 1; }
python3 -c "import PIL" 2>/dev/null || { echo "Pillow missing: python3 -m venv .venv && .venv/bin/pip install pillow" >&2; exit 1; }

eval "$(PERSONA=$PERSONA python3 - <<'PY'
import json, os, shlex
d = json.load(open("personas.json")); d = d if isinstance(d, list) else d["personas"]
p = next(x for x in d if x["id"] == os.environ["PERSONA"])
dev = p.get("device") or {}
geo = p.get("geo") or [0, 0]
for k, v in {"SIMULATOR": dev.get("simulator", "iPhone 16 Pro"), "IOS_MAJOR": dev.get("ios", 18),
             "TEXT_SIZE": dev.get("text_size", "large"), "THEME": dev.get("theme", "light"),
             "LOCALE": p.get("locale", "en-US"), "GEO": "%s,%s" % tuple(geo)}.items():
    print("%s=%s" % (k, shlex.quote(str(v))))
PY
)"

WORK=$(mktemp -d /tmp/my-testers-run.XXXXXX)
export MULL_LAUNCH_ARGS=${MULL_LAUNCH_ARGS:-}
export TEXT_SIZE THEME LOCALE GEO RUNNER_TEMP=$WORK PERSONA BLOCK_HOSTS="" BRIEF=${BRIEF:-AGENT_BRIEF.md} MULL_TESTERS_LOCAL=1
export DEVICE="$SIMULATOR (local simulator)"
rm -rf app && mkdir app && cp -R "$APP_SRC" app/   # run_agent.sh installs the .app found in ./app
# The Simulator refuses to install Background Assets downloader extensions ("Invalid placeholder
# attributes"): drop them from this throwaway copy, turn off asset packs and ad-hoc re-sign.
for x in app/*.app/PlugIns/*.appex; do
  [ "$(/usr/libexec/PlistBuddy -c 'Print :EXAppExtensionAttributes:EXExtensionPointIdentifier' "$x/Info.plist" 2>/dev/null)" = com.apple.background-asset-downloader-extension ] \
    && { echo "removing $x (not installable in the Simulator)"; rm -rf "$x"; DROPPED=1; }
done
if [ -n "${DROPPED:-}" ]; then
  # Without the extension the app must not opt into Apple-hosted asset packs (it would crash at launch).
  for k in BAUsesAppleHosting BAHasManagedAssetPacks; do /usr/libexec/PlistBuddy -c "Delete :$k" app/*.app/Info.plist 2>/dev/null || true; done
  codesign --force -s - app/*.app
fi

python3 scripts/ios/create_sim.py "$SIMULATOR" "$IOS_MAJOR" > "$WORK/sim.env"
UDID=$(grep '^UDID=' "$WORK/sim.env" | cut -d= -f2); export UDID
STREAM_PID=""
cleanup() {
  # Stop the app-log capture, then turn it into results/<persona>/metrics.json (never fails the run).
  if [ -n "$STREAM_PID" ]; then sleep 2; kill "$STREAM_PID" 2>/dev/null || true; wait "$STREAM_PID" 2>/dev/null || true; fi
  [ ! -f "results/$PERSONA/app-log.ndjson" ] || python3 scripts/app_metrics.py "results/$PERSONA" || echo "metrics: parser failed (app-log.ndjson kept)" >&2
  xcrun simctl shutdown "$UDID" 2>/dev/null || true; xcrun simctl delete "$UDID" 2>/dev/null || true; rm -rf app
}
trap cleanup EXIT
xcrun simctl boot "$UDID" && xcrun simctl bootstatus "$UDID" -b >/dev/null
d() { xcrun simctl spawn "$UDID" defaults write "$@"; }
d -g AppleLanguages -array "$LOCALE"; d -g AppleLocale -string "${LOCALE/-/_}"
d -g AppleKeyboards -array "en_US@sw=QWERTY;hw=US"
for k in KeyboardAutocapitalization KeyboardAutocorrection KeyboardPrediction KeyboardCheckSpelling; do d com.apple.Preferences $k -bool NO; done
xcrun simctl shutdown "$UDID" && xcrun simctl boot "$UDID" && xcrun simctl bootstatus "$UDID" -b >/dev/null
open -a Simulator --args -CurrentDeviceUDID "$UDID" 2>/dev/null || true
export APP_ID=${APP_ID:-com.ishani.mull}
# The app's own os_log lines (model load, recording, transcription) go to results/<persona>/app-log.ndjson;
# scripts/app_metrics.py turns them into metrics.json when the run ends. Started before the app launches.
mkdir -p "results/$PERSONA" && rm -f "results/$PERSONA/metrics.json" "results/$PERSONA/launch-epoch.txt"
xcrun simctl spawn "$UDID" log stream --style ndjson --level debug --predicate 'subsystem BEGINSWITH "com.ishani"' \
  > "results/$PERSONA/app-log.ndjson" 2> "$WORK/log-stream.err" &
STREAM_PID=$!
sleep 2
bash scripts/ios/run_agent.sh
echo "Results: $PWD/results/$PERSONA (and results/agent-output.json)"
