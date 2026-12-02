# Models: Claude, OpenAI and local servers

Choose a plain model name for Claude (default), `model=openai:<model-id>`, or
`model=local:<model-id>`. Android, iOS
and web testers use the same briefs, screenshots and encrypted CI results with
each runner. OpenAI and local runs use a Python tool loop directly, with no
Claude installation or subscription. They require a model that supports **both
image input and function calling**. Text-only models cannot test the screen.

## OpenAI API key

Run `./setup.sh` (Windows: `./setup.ps1`) and choose OpenAI to create the result
encryption keys and save your model key. For a repo already set up, add the key:

```bash
gh secret set OPENAI_API_KEY
gh workflow run agent-testers.yml -f model=openai:gpt-4.1 \
  -f android_personas=anna -f ios_personas=none
```

Leave `llm_base_url` empty to use OpenAI. Choose the model explicitly: the
default `sonnet` is a Claude alias. The runner calls `/v1/chat/completions` with
image messages and function tools; use a model supporting that API and those
features ([OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)).
The runner removes the `openai:` or `local:` prefix before calling the API.
For a fixed repository default you can instead set the `AGENT` repository
variable to `openai` or `local`, then use plain model identifiers. Local script
runs select the runner with the `AGENT` environment variable.

For another hosted OpenAI-compatible provider, set `llm_base_url` to its HTTPS
base URL, including `/v1` when required, and use `LLM_API_KEY`. Custom endpoints
never receive `OPENAI_API_KEY` or Claude credentials.

## LM Studio on your machine

1. Load a model with image input and tool calling in LM Studio. Copy its model
   identifier from the Developer tab. Both capabilities matter: a vision model
   without tool calling cannot drive the phone.
2. Start the server from that tab, or run `lms server start`. Its usual base URL
   is `http://localhost:1234/v1`. See LM Studio's
   [OpenAI compatibility](https://lmstudio.ai/docs/developer/openai-compat) and
   [tool use](https://lmstudio.ai/docs/developer/openai-compat/tools) documentation.
3. Run the tester on the same machine. Here is a web test using the existing
   mobile-browser tools; it needs no Android emulator or iOS Simulator:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install playwright==1.58.0 pillow
python3 -m playwright install webkit chromium

export AGENT=local
export LLM_BASE_URL=http://localhost:1234/v1
export MODEL='your-loaded-model-identifier'
export PERSONA=tom WEB_DEVICE='iPhone SE' DEVICE='iPhone SE, Safari (WebKit)'
export THEME=light LOCALE=en-GB GEO=51.5072,-0.1276
export WEB_URL=https://example.com BRIEF=AGENT_BRIEF.md
bash scripts/web/run_agent.sh
```

Linux may also need `python3 -m playwright install-deps`. If you enabled LM Studio
authentication, set `LLM_API_KEY` in your environment. Otherwise no key is needed.
The local runner never falls back to OpenAI or Claude. Reports and screenshots
are in `results/tom/`; local script runs leave these files **unencrypted on your
machine**. CI encrypts them before uploading, as before.

For an already running Android emulator with the app installed and open, you can
use the model loop directly (install Pillow and ensure `adb` is on `PATH`):

```bash
PERSONA=anna APP_ID=com.you.app python3 scripts/openai_agent.py \
  --platform android --out results/anna \
  --prompt 'Read AGENT_BRIEF.md and personas.json. Test as anna. PLATFORM=android.'
```

This direct command does not provision a phone or apply persona settings. The
platform `run_agent.sh` scripts and CI apply them. For iOS, the direct loop also
needs AXe, Pillow and `UDID`/`APP_ID` set for a booted simulator with the app open.

### Local iOS run against a local model (no GitHub Actions)

For a private app, or LM Studio on this Mac, run one persona directly:

```bash
brew install cameroncooke/axe/axe && python3 -m venv .venv && .venv/bin/pip install pillow
# build the app for the Simulator (arm64), then:
bash scripts/run_local_ios.sh noah /path/to/Debug-iphonesimulator/App.app
```

`MODEL` defaults to `thinkingmachines_inkling-2-mini`; set `MODEL` and `LLM_BASE_URL` to change them.
`MULL_LAUNCH_ARGS` passes launch arguments to the app (for Mull: `MULL_LAUNCH_ARGS=-MullTestSkipSignIn`).
Load the model with a large context (at least 32k): screenshots fill a small window quickly.

### Local server with GitHub Actions

`localhost` in a GitHub-hosted job is the runner itself, not your laptop. Use a
server reachable from that runner, or adapt the tester job's `runs-on` to your
self-hosted runner with the required device tools. Then run:

```bash
gh workflow run agent-testers.yml -f model=local:your-model \
  -f llm_base_url=https://your-reachable-server/v1 \
  -f android_personas=anna -f ios_personas=none
```

An authenticated server uses the `LLM_API_KEY` GitHub secret. The workflow does
not install LM Studio or download a local model. Ollama and other servers can
use the same runner when they implement Chat Completions with base64 images and
function calls; set their base URL and model identifier.

### Current scope

The OpenAI/local loop exposes structured device actions, screen capture, mission
file reads, and writes to this persona's `report.md` and `findings.json`. It
captures a screenshot after each action and keeps the latest image in context.
Custom briefs must use those tools and keep readable mission files in `briefs/`.
No general shell is exposed to the model. Token counts and model names are
recorded; dollar cost is unknown rather than estimated.

Android trace repair (`repair`), optional summary grouping and map-card merging
still use Claude Code. Exploration, robot+agent mapping, report collection and
trace recording work without it. Offline tests cover the API/tool loop; validate
real findings on your chosen model before relying on them.

Each agent drives a phone by looking at screenshots and deciding what to do next, for about 30 actions. Two abilities of the model decide what a run is worth:

- **Reading images.** Every screenshot reaches the model as an image. A model that reads them poorly misses cut text, hidden buttons and untranslated labels, or reports ones that aren't there. A model with no image input gets a text placeholder instead of the screen: the agent is blind and the run is worthless.
- **Reasoning.** The agent has to plan, notice that a tap did nothing, try another way, and tell a bug in the app from a quirk of the emulator. A weaker model gives up sooner, repeats itself and reports more false positives.

So a cheaper model is a trade: more phones or more runs for the same money, and fewer, less reliable findings per phone. Open the screenshots before you file anything.

## 1. Claude Haiku: same setup, smaller bill

Run with `-f model=haiku`. Nothing else changes: same tools, same screenshots, same secrets (Claude subscription or API key).

At API list prices (November 2026), Claude Haiku costs $0.10 per million input tokens and $0.50 per million output tokens for requests up to 100K tokens, and $0.50 / $2.50 beyond, against $2 / $10 for Claude Sonnet, the default. An agent sends its history again with every action, so long sessions go past 100K tokens: expect 4 to 20 times less than Sonnet, depending on the length of the session. On a subscription, Haiku uses less of your plan's limits.

Good for many phones on an app you already know, a quick check before a release, or a second reproduction pass. Keep Sonnet or Opus for a first look at an app, for complex features and for anything you will file.

## 2. Any Anthropic-compatible API

Claude Code can talk to any API that speaks Anthropic's Messages format. Several providers offer one, often for less, and some are easier to pay for in China.

1. Create a key with the provider and add it as the `LLM_API_KEY` secret: `gh secret set LLM_API_KEY`.
2. Run with `-f llm_base_url=<base URL> -f model=<the provider's model name>`. Start with one persona:

```bash
gh workflow run agent-testers.yml -f llm_base_url=https://openrouter.ai/api -f model=<a model with image input> \
  -f android_personas=anna -f ios_personas=none
```

| Provider | `llm_base_url` | Image input |
|---|---|---|
| OpenRouter | `https://openrouter.ai/api` | One key for hundreds of models (Gemini, Qwen, GLM, Kimi...): pick one that takes images |
| DeepSeek | `https://api.deepseek.com/anthropic` | Depends on the model: some replace images with a text placeholder |
| Moonshot (Kimi) | `https://api.moonshot.ai/anthropic` | Check the model you pick |
| Z.ai (GLM) | `https://api.z.ai/api/anthropic` | Check the model you pick |
| MiniMax | `https://api.minimax.io/anthropic` | Some models only |
| Alibaba Cloud (Qwen) | `https://dashscope-intl.aliyuncs.com/apps/anthropic` | Check the model you pick |

Model names, prices and image support change often, and mainland China has its own endpoints: check the provider's documentation before a run.

With the Claude runner and `llm_base_url` set, [scripts/llm_env.sh](../scripts/llm_env.sh) sends every request of the agent to that URL with your key, uses your model for Claude Code's small background requests too, and leaves your Claude secrets out of that run. The key never appears in the logs.

Then open that persona's screenshots and report. Did it see the screen? Did it get past the onboarding? Are the findings real? Claude Code is built and tested with Claude models, and OpenRouter's own guide warns that other models may not work as well: one may stop early, loop, or fail a tool call. That is a limit of the model, not of your setup.

## 3. Spend less with any model

- Fewer phones: pick the devices that matter to you (`-f android_personas=anna,malik`).
- Shorter sessions: your brief can lower the budget of about 30 actions.
- The summary calls no model by default. With `SUMMARY_GROUPING=1` it groups duplicates with your local `claude` CLI, and `SUMMARY_MODEL=haiku` makes that call cheaper.
