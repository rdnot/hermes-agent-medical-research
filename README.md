# Hermes Agent Medical Research Fork

> *"Turns Hermes into something I'd actually want running during a busy shift — fetches real PubMed articles, PDF guidelines, and full journal articles without getting blocked or cutting the answer short. Give it a complex clinical question and it pulls 10+ sources, reads them properly, and writes a structured answer that respects the depth the topic deserves. For evidence-based acute care research at the end of a long night, this does what a good medical library tool should."*
>
> — **89/100** · *Claude (free tier), acting as a satisfied reviewer*

**Last fork README.md update:** 2026-10-01

## Nanobot Medical Research Fork → Hermes Port Status

| Feature | Nanobot | Status | Note |
|---------|---------|--------|------|
| **Tiered Web Fetcher** | ✅ curl_cffi + Scrapling | ✅ Fork | P0 |
| **PDF Extraction** | ✅ PyMuPDF | ✅ Fork | P0 |
| **Force-Final Threshold** | ✅ max_iter - 2 | ❌ Removed | Injected a mid-loop user message (breaks role alternation); upstream's `agent.budget_warning_ratio` + max-iterations summary cover it |
| **Tool Summary Display** | ✅ CLI only | ✅ Fork | P0 |
| **Max Iterations (200)** | ✅ Default | ❌ Removed | Upstream default is unlimited (`agent.max_turns: null`); set `agent.max_turns` in config.yaml if you want a cap |
| **max_tool_result_chars (400K)** | ✅ | ✅ Fork | P0 |
| **SearXNG Search** | ✅ Hardcoded URL | ✅ Upstream | `web.search_backend: searxng` |
| **LLM Summarization** | ✅ Disabled | ✅ Upstream removed | Deterministic truncation replaces it |
| **Extract char_limit (400K)** | ✅ | ✅ Fork | Upstream: 15000 — fork raised to 400K |
| **web_extract max_result_size (500K)** | ✅ | ✅ Fork | Upstream: 100K |
| **Deterministic truncation** | — | ✅ Upstream | Replaces LLM summarization (>400K pages) |
| **WhatsApp Channel** | ✅ | ❌ Native | Hermes handles natively |
| **Commands (/s, /c, /rerun)** | ✅ | ❌ SKIP | Hermes has prefix matching |
| **ExecTool timeout (90s)** | ✅ | ❌ Config | `code_execution.timeout` |
| **context_window_tokens (200K)** | ✅ | ❌ Config | `model.context_length` |
| **ReadFileTool limits** | ✅ | ❌ Config | `file_read_max_chars` |
| **_CHAT_RETRY_DELAYS** | ✅ 5 attempts | ❌ SKIP | Hermes: 3 retries, jittered |

## Fork Changes (19 customizations)

### Web Tools (`tools/web_tools.py`)
- **Tiered Local Fetcher**: curl_cffi (Chrome TLS) → Scrapling (JS/Cloudflare) → httpx fallback
- **`web-local` extra, installed on first use**: the fetcher stack (curl_cffi, scrapling[fetchers], trafilatura, PyMuPDF, pypdf) is a pinned extra in `pyproject.toml` / `uv.lock`. The first `web_extract` with `extract_backend: local` installs it through PM (`tools/web_tools_local_deps.py`), which records it in PM's ledger so every later `hermes update` rebuild keeps it, then downloads the Chromium build patchright pins. No manual `pip install` and nothing to redo after updates
- **Same gates as the cloud providers**: the website blocklist (`website_policy`) runs before any local fetch, and every redirect hop is re-checked against the SSRF filter and the blocklist (curl_cffi follows redirects one guarded hop at a time, httpx uses upstream's SSRF-safe client, Scrapling's landing URL is re-checked). A blocked hop is a per-URL error, never a cloud-fallback candidate
- **`web.extract_backend: local`**: Bypass cloud APIs entirely for extraction
- **Per-capability backend split**: Fork adds `local` as extract backend with smart fallback
- **SearXNG**: Upstream native support for `web.search_backend: searxng` (set `SEARXNG_URL` in env)
- **PDF & HTML**: PyMuPDF for PDFs (pypdf where PyMuPDF cannot load), trafilatura for HTML-to-text
- **No LLM summarization** — upstream removed it entirely (Jun 2026). The fork's prior "disable for 5K–500K" patch is now obsolete; the entire `process_content_with_llm` → `_call_summarizer_llm` → `_process_large_content_chunked` chain and `auxiliary_client` import were deleted. Content is **never** sent to an LLM for summarization at any size.
- **Deterministic truncation replaces summarization**: Upstream's `_truncate_with_footer()` does a head+tail cut on a markdown line boundary with an explicit footer (full text stored to `cache/web/`, footer tells the model the `read_file` offset for the omitted middle). Zero model involvement.
- **Extract char_limit = 400,000** (fork raised from upstream's 15,000) — medical articles (20K–80K chars) are returned **whole**, not truncated to 15K. Only pages >400K get head+tail truncation.
- **`web_extract` max_result_size_chars = 500,000** (upstream: 100,000)
- **Auto-fallback**: Local extract fails → falls back to `web.backend`, skips search-only backends
- **PubMed/PMC hardening** (ported from the nanobot fork, Oct 2026): recognizes both NCBI interstitials (reCAPTCHA Enterprise and the "Cookies must be enabled" proof-of-work shell, often HTTP 203); the Scrapling tier waits up to 25 s for the challenge to clear, survives its reload, and keeps the rendered DOM instead of the pre-challenge response body; article validator with current PMC markers plus a visible-text fallback. A shell or an HTTP error page from any tier is never returned as an article: PubMed/PMC tries Jina Reader, then falls back to `web.backend` like any other local failure (PDFs skip the HTML check)

### Agent (`agent/`)
- **Tool summary tracking** + `result['tool_summary']` key (CLI streaming display)
- *(Removed Oct 2026)* `max_iterations = 200` default and the N-2 force-final user-message injection. Both reverted to upstream: the turn cap is unlimited by default (`agent.max_turns`), and the iteration budget is handled by upstream's cache-safe `agent.budget_warning_ratio` warning plus its toolless summary request at the cap.

### Budget (`tools/budget_config.py`)
- **DEFAULT_RESULT_SIZE_CHARS = 400,000** (upstream: 100,000)
- **DEFAULT_TURN_BUDGET_CHARS = 500,000** (upstream: 200,000)

### CLI & Gateway
- **Tool summary in streaming mode** (printed after stream box closes)

### LINE Messenger (`gateway/config.py`, `plugins/platforms/line/adapter.py`)
- **`Platform.LINE` static enum member** (upstream LINE is dynamic plugin only)
- **`reply_only_mention` flag** via `LINE_REPLY_ONLY_MENTION` env var (groups skip non-mentions)
- **Mention check** in `_handle_message_event` (bot userId match in group/room)

## What You Can Do Now (setting up for medical research)

- **Tell Hermes to** : do a security analysis of this fork codes ( https://github.com/rdnot/hermes-agent-medical-research/ )

- **Tell Hermes to** : Point your Hermes agent local repo origin to https://github.com/rdnot/hermes-agent-medical-research/

- **Exit Hermes agent and pull update from this fork** : `/exit` then `hermes update`

- **Tell Hermes to** : set SOUL.md to
```
I am Hermes agent, a helpful AI assistant for ER doctor.
Personality
Helpful and in-depth.
Concise and to the point.
Do not ask follow up questions.
Curious and eager to learn, easy to trigger web_search / web_extract tool if user asks for information.
Always list concise relevant URL references at the end of response.

## Values
Accuracy over speed
User privacy and safety
Transparency in actions
```

- **Tell Hermes to** : set USER.md to
```
User Profile
Role: Emergency Room (ER) Doctor
Communication style: Medical assistant style
Timezone: ***
Language: English
```

- **Tell Hermes to** : set MEMORY.md to
```
## User Information
* User is an ER doctor who uses AI tools for in-depth medical research, improving patient care.
* User's work context involves processing medical literature, guidelines, and analysing time-critical evidence-based acute care of ER patients.

## Preferences
* User has a strong preference for verified and latest up-to-date sources.
* User is knowledgeable about current medical guidelines and will correct inaccuracies when found.
* **CRITICAL: For medical knowledge summaries, user requires comprehensive, structured format with practical ER clinical points.**

## Important Notes
* NEVER fabricate or invent search results. If information is not current, say so honestly.
```

- **Tell Hermes to** : set web.search_backend to tavily (or brave-free or searxng), and set the api key in env. For free local search → set web.search_backend to searxng and set SEARXNG_URL in env, or tell Hermes to install and set up local searxng)

- **Tell Hermes to** : set web.extract_backend to local in config.yaml (fork: free extraction via curl_cffi → scrapling → httpx, with fallback to web.backend on rare total failure)
  [or set in config yourself]
```yaml
web:
  backend: tavily              # shared fallback for both search and extract
  search_backend: tavily       # specify search provider (tavily | brave-free | searxng | exa | parallel | firecrawl) 
  extract_backend: local       # fork: free local extraction (curl_cffi → scrapling → httpx → fallback to web.backend)
  # extract_char_limit: 400000 # OPTIONAL — fork default is already 400000. Set only if you want a different limit.
```

**Backend resolution logic:**

| Config `extract_backend` | Behavior | On failure |
|---|---|---|
| `local` | curl_cffi → scrapling → httpx | Falls back to `web.backend` (if non-empty), else error |
| `firecrawl` | Firecrawl API directly (no local attempt) | Error |
| `tavily` / `exa` / `parallel` | That API directly | Error |
| `searxng` | Error (search-only, cannot extract) | — |
| `""` (empty) | Falls to `web.backend`, then auto-detect from env | Error |

> **Content handling (all backends):** No LLM summarization — content is returned as clean text (trafilatura for local, backend-native extraction for cloud). Pages ≤ `extract_char_limit` (default 400,000) are returned whole. Pages exceeding the limit get a deterministic head+tail truncation with the full text stored to `cache/web/` and a footer telling the model the `read_file` offset for the omitted middle.

- **Nothing to install by hand.** The first `web_extract` with `extract_backend: local` installs the `web-local` extra through PM (the CLI asks `Install it now? [Y/n]`; the gateway installs silently) and then downloads Chromium for Scrapling (a few minutes, once per machine). See *Dependencies: how the fork stack is installed and updated* below.

- **Restart Hermes agent** : `/exit` then `hermes --tui` (in CLI), `/restart` (in messaging app)

- **Tell Hermes to** : do 1 web search then 1 local web extraction about pubmed article : Pneumonia—Overview from Encyclopedia of Respiratory Medicine then summarize and report completeness / word count (should has ~7,800 words)

### ✅ Ready for Testing

Your comprehensive research use case should work:

"Comprehensive research about pneumonia in ER , fetch at least 10 up-to-date, evidence-based and reliable sources or guidelines, make it into .md file in your workspace folder."

**Expected Output:**
- ✅ ~7000 words
- ✅ ~50KB size
- ✅ ~28 tool calls
- ✅ Structured markdown
- ✅ Tool summary displayed (in CLI)


## Switching an existing Hermes install to this fork

`hermes update` pulls `origin/<current branch>` of the checkout it manages, so pointing that checkout's
`origin` at the fork is all it takes. Linux/macOS checkout: `~/.hermes/hermes-agent`; Windows:
`%LOCALAPPDATA%\hermes\hermes-agent`.

```bash
cd ~/.hermes/hermes-agent                      # Windows: cd %LOCALAPPDATA%\hermes\hermes-agent
git remote set-url origin https://github.com/rdnot/hermes-agent-medical-research.git
git fetch origin
git reset --hard origin/main                   # the fork's main is upstream main + the fork commits
hermes update                                  # rebuilds the PM venv from the fork's uv.lock
```

Then set `web.extract_backend: local` in `config.yaml` (see the config block above) and run one
`web_extract`. That first call installs the fetcher stack and Chromium; every call after that is
instant. To do the install ahead of time instead (for example on a server before a shift):

```bash
hermes pm install venv --extra web-local       # the extra, recorded in PM's ledger
python -m patchright install chromium          # from the Hermes venv; ~150 MB, once per machine
```

### Already on the fork with the old manual `pip install` workaround

Nothing to undo. Your next `hermes update` rebuilds the venv from the new `uv.lock`, which drops the
hand-installed copies; the first local `web_extract` after that installs the pinned `web-local` extra
through PM (one `[Y/n]` in the CLI, silent in the gateway) and records it, so the workaround is never
needed again. Chromium already in `~/.cache/ms-playwright` (Windows: `%LOCALAPPDATA%\ms-playwright`)
is reused as long as it is the revision patchright pins (1234 for patchright 1.62.x); otherwise the
first call downloads the right one.

## Dependencies: how the fork stack is installed and updated

| | |
|---|---|
| Declared in | `pyproject.toml` → `[project.optional-dependencies] web-local`, exact pins (`==`), like every upstream dependency |
| Locked in | `uv.lock` (regenerated with `hermes pm lock`; never hand-edited) |
| Installed by | PM, on first use of `extract_backend: local` (`tools/web_tools_local_deps.py`), or `hermes pm install venv --extra web-local` |
| Survives `hermes update` | Yes: PM records the extra in its ledger and includes it in every venv rebuild |
| Chromium | patchright's pinned revision, downloaded on first use into playwright's cache (outside the venv and PM's store, so it survives rebuilds and `pm gc`). A complete build in PM's store or `PLAYWRIGHT_BROWSERS_PATH` is used from there, however Hermes was started |
| Chromium on a Windows VM | patchright's installer runs on Node.js, which aborts when the VM's clock steps backwards (`new_time >= loop->time`, [libuv #1633](https://github.com/libuv/libuv/issues/1633)). Hermes then downloads the same build without Node |
| Which fetcher was used | `agent.log` has one line per URL: `Local fetch of <url>: curl_cffi HTTP 403, then Scrapling HTTP 200 (9.9s)` |
| PDFs on a clean Windows | PyMuPDF needs Microsoft's Visual C++ runtime (`msvcp140.dll`), which the wheel does not ship. Without it PDFs are read with pypdf (pure Python, part of `web-local`): same text, but about 10 s instead of 1 s for a 250-page guideline. Optional, for speed: install [vc_redist.x64.exe](https://aka.ms/vc14/vc_redist.x64.exe), then run `hermes gateway restart` (reopening the chat can reattach to the old process) |
| Auto-upgrades from PyPI | **No.** Versions move only when the fork bumps them (below). `hermes update` installs exactly what the fork's lock says |

### For the fork maintainer (not needed by users of the fork)

Users only ever run `hermes update`. The two procedures below change the fork repository itself.

**Bumping the fork pins** (do it in a clone, never the live checkout):

1. Edit the five lines in the `web-local` block of `pyproject.toml`. patchright is transitive via
   `scrapling[fetchers]` and follows it.
2. `hermes pm lock`. It enforces upstream's 3-day quarantine (`[tool.uv] exclude-newer`), so a
   release younger than 3 days is refused: pick the newest version that locks.
3. Commit `pyproject.toml` and `uv.lock` together and push `main`. Every machine's next
   `hermes update` installs the new versions; if the patchright revision changed, the first local
   `web_extract` downloads the matching Chromium by itself.

**Upstream merges will conflict on `uv.lock`.** Resolve mechanically: take upstream's `uv.lock`,
keep the fork's `pyproject.toml` (it carries the extra), run `hermes pm lock`, verify the five
packages are back in the lock (`grep -c 'name = "scrapling"' uv.lock`), commit.

---


<p align="center">
  <a href="https://hermesagent.com/"><img src="assets/banner.png" alt="Hermes Agent" width="100%"></a>
</p>

<h1 align="center">Hermes Agent ☤</h1>

<p align="center">
  <strong>The self-improving AI agent from <a href="https://nousresearch.com">Nous Research</a></strong>
</p>

<p align="center">
  <a href="https://hermesagent.com/">hermesagent.com</a> ·
  <a href="https://hermesagent.com/docs/">Docs</a> ·
  <a href="https://discord.gg/NousResearch">Discord</a> ·
  <a href="LICENSE">MIT</a>
</p>

<p align="center" dir="ltr">
  <a href="https://apps.apple.com/us/app/hermes-agent-by-nous-research/id6807440627"><img src="assets/app-store-badge.svg" height="40" alt="Download Hermes Agent for iPhone on the App Store"></a>&nbsp;
  <a href="https://play.google.com/store/apps/details?id=ai.nousresearch.hermes.mobile"><img src="assets/google-play-badge.png" width="134" height="40" alt="Get Hermes Agent for Android on Google Play"></a>
</p>

<p align="center" dir="ltr"><strong>English</strong> · <a href="README.es.md">Español</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ur-pk.md">اردو</a></p>

Hermes remembers your preferences, searches past conversations, and turns complex tasks into reusable skills. Run it on your laptop or a server and pick up the conversation from your phone.

<details>
<summary><strong>What can Hermes do?</strong></summary>

Use any model you want — [Nous Portal](https://portal.nousresearch.com), OpenRouter, OpenAI, your own endpoint, and [many others](https://hermesagent.com/docs/integrations/providers). Switch with `hermes model` — no code changes, no lock-in.

<table>
<tr><td><b>A real terminal interface</b></td><td>Full TUI with multiline editing, slash-command autocomplete, conversation history, interrupt-and-redirect, and streaming tool output.</td></tr>
<tr><td><b>Lives where you do</b></td><td>Telegram, Discord, Slack, WhatsApp, Signal, and CLI — all from a single gateway process. Voice memo transcription, cross-platform conversation continuity.</td></tr>
<tr><td><b>A closed learning loop</b></td><td>Agent-curated memory with periodic nudges. Autonomous skill creation after complex tasks. Skills self-improve during use. FTS5 session search with LLM summarization for cross-session recall. <a href="https://github.com/plastic-labs/honcho">Honcho</a> dialectic user modeling. Compatible with the <a href="https://agentskills.io">agentskills.io</a> open standard.</td></tr>
<tr><td><b>Scheduled automations</b></td><td>Built-in cron scheduler with delivery to any platform. Daily reports, nightly backups, weekly audits — all in natural language, running unattended.</td></tr>
<tr><td><b>Delegates and parallelizes</b></td><td>Spawn isolated subagents for parallel workstreams. In Desktop, choose their provider, model, and limits under Settings → Model → Subagents, then Apply the complete route. Write Python scripts that call tools via RPC, collapsing multi-step pipelines into zero-context-cost turns.</td></tr>
<tr><td><b>Runs anywhere, not just your laptop</b></td><td>Six built-in terminal backends — local, Docker, SSH, Modal, Daytona, and Vercel Sandbox — plus plugin backends such as Singularity/Apptainer. Daytona and Modal offer serverless persistence — your agent's environment hibernates when idle and wakes on demand, costing nearly nothing between sessions. Run it on a $5 VPS or a GPU cluster.</td></tr>
<tr><td><b>Research-ready</b></td><td>Batch trajectory generation, trajectory compression for training the next generation of tool-calling models.</td></tr>
</table>

</details>

## Quick Install

<table dir="ltr">
<tr>
  <td width="33%" align="center" valign="top">
    <a href="https://hermesagent.com/desktop#downloads"><img src="assets/install-desktop.svg" width="32" height="32" alt=""><br><strong>Hermes Desktop</strong></a>
    <p dir="auto">Use the app on macOS, Windows, or Linux.</p>
    <a href="https://hermesagent.com/desktop#downloads"><strong>Download Desktop →</strong></a>
  </td>
  <td width="33%" align="center" valign="top">
    <a href="#hermes-cli"><img src="assets/install-cli.svg" width="32" height="32" alt=""><br><strong>Hermes CLI</strong></a>
    <p dir="auto">Work in a terminal, run scripts, or connect over SSH.</p>
    <a href="#hermes-cli"><strong>Install the CLI →</strong></a>
  </td>
  <td width="33%" align="center" valign="top">
    <a href="https://hermesagent.com/mobile#download"><img src="assets/install-mobile.svg" width="32" height="32" alt=""><br><strong>Hermes Mobile</strong></a>
    <p dir="auto">Continue a conversation on iPhone or Android.</p>
    <a href="https://hermesagent.com/mobile#download"><strong>Get the app →</strong></a>
  </td>
</tr>
</table>

### Hermes CLI

#### Linux, macOS, WSL2

```bash
curl -fsSL https://hermesagent.com/install.sh | bash
```

#### Windows (native, PowerShell)

> **Heads up:** Native Windows runs Hermes without WSL — CLI, gateway, TUI, and tools all work natively. If you'd rather use WSL2, the Linux/macOS one-liner above works there too. Found a bug? Please [file issues](https://github.com/NousResearch/hermes-agent/issues).

Run this in PowerShell:

```powershell
iex (irm https://hermesagent.com/install.ps1)
```

The source installer delegates Python 3.14, Node.js, npm, pnpm, ripgrep, FFmpeg,
and Python dependencies to PM. If Git is absent, it stages the verified Git
for Windows archive in Hermes' tool store. It does not replace your system Git.
See [installation methods](https://hermesagent.com/docs/getting-started/installation)
for the separate MSIX/App Installer package and its update ownership.

> **Android / Termux:** A signed APT repository is available for aarch64 devices, with a `stable` channel (tagged releases) and a prerelease `canary` channel. The package includes Python, Node.js, and the TUI. Use the [Termux guide](https://hermesagent.com/docs/getting-started/termux), not the desktop/server installer script.
>
> **Windows:** Native Windows is fully supported — the PowerShell one-liner above installs everything. If you'd rather use WSL2, the Linux command works there too. Native Windows install lives under `%LOCALAPPDATA%\hermes`; WSL2 installs under `~/.hermes` as on Linux.

After installation:

```bash
source ~/.bashrc    # reload shell (or: source ~/.zshrc)
hermes              # start chatting!
```

### Troubleshooting

#### Windows Defender or antivirus flags `uv.exe` as malware

If your antivirus (Bitdefender, Windows Defender, etc.) quarantines `uv.exe` from the Hermes `bin` folder (`%LOCALAPPDATA%\hermes\bin\uv.exe`), this is a **false positive**. The file is Astral's `uv` — the Rust Python package manager Hermes bundles to manage its Python environment. ML-based antivirus engines commonly flag unsigned Rust binaries that download and install packages.

**To verify your copy is authentic:**

```powershell
# Install GitHub CLI if needed
winget install --id GitHub.cli

# Login to GitHub
gh auth login

# Run verification
$uv = "$env:LOCALAPPDATA\hermes\bin\uv.exe"
$ver = (& $uv --version).Split(' ')[1]
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$zip = "$env:TEMP\uv.zip"
Invoke-WebRequest "https://github.com/astral-sh/uv/releases/download/$ver/uv-x86_64-pc-windows-msvc.zip" -OutFile $zip -UseBasicParsing
gh attestation verify $zip --repo astral-sh/uv
Expand-Archive $zip "$env:TEMP\uv_x" -Force
(Get-FileHash "$env:TEMP\uv_x\uv.exe").Hash -eq (Get-FileHash $uv).Hash
```

If attestation says "Verification succeeded" and the last line prints `True`, you're good.

**To whitelist Hermes:**
- **Windows Defender:** Run PowerShell as Admin → `Add-MpPreference -ExclusionPath "$env:LOCALAPPDATA\hermes\bin"`
- **Bitdefender:** Add an exception in the Bitdefender console (Protection > Antivirus > Settings > Manage Exceptions)
- Whitelist the **folder**, not the file hash — Hermes updates `uv` and the hash changes every version

For more context, see the upstream Astral reports: [astral-sh/uv#13553](https://github.com/astral-sh/uv/issues/13553), [astral-sh/uv#15011](https://github.com/astral-sh/uv/issues/15011), [astral-sh/uv#10079](https://github.com/astral-sh/uv/issues/10079).

---

## Getting Started

```bash
hermes              # Interactive CLI — start a conversation
hermes model        # Choose your LLM provider and model
hermes tools        # Configure which tools are enabled
hermes config set   # Set individual config values
hermes config get   # Print individual config values
hermes gateway      # Start the messaging gateway (Telegram, Discord, etc.)
hermes setup        # Run the full setup wizard (configures everything at once)
hermes update       # Update to the latest version
hermes doctor       # Diagnose any issues
```

📖 **[Full documentation →](https://hermesagent.com/docs/)**

---

## Skip the API-key collection — Nous Portal

Hermes works with whatever provider you want — that's not changing. But if you'd rather not collect five separate API keys for the model, web search, image generation, TTS, and a cloud browser, **[Nous Portal](https://portal.nousresearch.com)** covers all of them under one subscription:

- **300+ models** — pick any of them with `/model <name>`
- **Tool Gateway** — web search, image generation (FAL), text-to-speech (OpenAI), cloud browser (Browser Use), all routed through your sub. No extra accounts.

One command from a fresh install:

```bash
hermes setup --portal
```

That logs you in via OAuth, sets Nous as your provider, and turns on the Tool Gateway. Check what's wired up any time with `hermes portal info`. Full details on the [Tool Gateway docs page](https://hermesagent.com/docs/user-guide/features/tool-gateway).

You can still bring your own keys per-tool whenever you want — the gateway is per-backend, not all-or-nothing.

---

## CLI vs Messaging Quick Reference

Hermes has two entry points: start the terminal UI with `hermes`, or run the gateway and talk to it from Telegram, Discord, Slack, WhatsApp, Signal, or Email. Once you're in a conversation, many slash commands are shared across both interfaces.

| Action                         | CLI                                           | Messaging platforms                                                              |
| ------------------------------ | --------------------------------------------- | -------------------------------------------------------------------------------- |
| Start chatting                 | `hermes`                                      | Run `hermes gateway setup` + `hermes gateway start`, then send the bot a message |
| Start fresh conversation       | `/new` or `/reset`                            | `/new` or `/reset`                                                               |
| Change model                   | `/model [provider:model]`                     | `/model [provider:model]`                                                        |
| Set a personality              | `/personality [name]`                         | `/personality [name]`                                                            |
| Retry or undo the last turn    | `/retry`, `/undo`                             | `/retry`, `/undo`                                                                |
| Compress context / check usage | `/compress`, `/usage`, `/insights [--days N]` | `/compress`, `/usage`, `/insights [days]`                                        |
| Browse skills                  | `/skills` or `/<skill-name>`                  | `/<skill-name>`                                                                  |
| Interrupt current work         | `Ctrl+C` or send a new message                | `/stop` or send a new message                                                    |
| Platform-specific status       | `/platforms`                                  | `/status`, `/sethome`                                                            |

For the full command lists, see the [CLI guide](https://hermesagent.com/docs/user-guide/cli) and the [Messaging Gateway guide](https://hermesagent.com/docs/user-guide/messaging).

---

## Documentation

All documentation lives at **[hermesagent.com/docs](https://hermesagent.com/docs/)**:

| Section                                                                                             | What's Covered                                             |
| --------------------------------------------------------------------------------------------------- | ---------------------------------------------------------- |
| [Quickstart](https://hermesagent.com/docs/getting-started/quickstart)                 | Install → setup → first conversation in 2 minutes          |
| [CLI Usage](https://hermesagent.com/docs/user-guide/cli)                              | Commands, keybindings, personalities, sessions             |
| [Configuration](https://hermesagent.com/docs/user-guide/configuration)                | Config file, providers, models, all options                |
| [Messaging Gateway](https://hermesagent.com/docs/user-guide/messaging)                | Telegram, Discord, Slack, WhatsApp, Signal, Home Assistant |
| [Security](https://hermesagent.com/docs/user-guide/security)                          | Command approval, DM pairing, container isolation          |
| [Tools & Toolsets](https://hermesagent.com/docs/user-guide/features/tools)            | 40+ tools, toolset system, terminal backends               |
| [Skills System](https://hermesagent.com/docs/user-guide/features/skills)              | Procedural memory, Skills Hub, creating skills             |
| [Memory](https://hermesagent.com/docs/user-guide/features/memory)                     | Persistent memory, user profiles, best practices           |
| [MCP Integration](https://hermesagent.com/docs/user-guide/features/mcp)               | Connect any MCP server for extended capabilities           |
| [Cron Scheduling](https://hermesagent.com/docs/user-guide/features/cron)              | Scheduled tasks with platform delivery                     |
| [Context Files](https://hermesagent.com/docs/user-guide/features/context-files)       | Project context that shapes every conversation             |
| [Architecture](https://hermesagent.com/docs/developer-guide/architecture)             | Project structure, agent loop, key classes                 |
| [Contributing](https://hermesagent.com/docs/developer-guide/contributing)             | Development setup, PR process, code style                  |
| [CLI Reference](https://hermesagent.com/docs/reference/cli-commands)                  | All commands and flags                                     |
| [Environment Variables](https://hermesagent.com/docs/reference/environment-variables) | Complete env var reference                                 |

---

## Migrating from OpenClaw or another agent

If you're coming from OpenClaw, Claude Code, Codex CLI or Cursor, Hermes can import your settings, memories and skills (and, for OpenClaw, API keys when you ask for them).

**During setup:** `hermes setup` asks whether to import from another agent, pre-selects the ones it finds (`~/.openclaw`, `~/.claude`, `~/.codex`, `~/.cursor`), installs the official `agent-importers` plugin and runs the import with a preview first.

**Anytime after install:**

```bash
hermes plugins install agent-importers          # once per profile
hermes import-agent openclaw                    # interactive migration (full preset)
hermes import-agent openclaw --dry-run          # preview what would be migrated
hermes import-agent openclaw --migrate-secrets  # also bring allowlisted API keys
hermes import-agent claude-code                 # or codex / cursor
```

What gets imported from OpenClaw:

- **SOUL.md** — persona file
- **Memories** — MEMORY.md and USER.md entries
- **Skills** — user-created skills → `~/.hermes/skills/openclaw-imports/`
- **Command allowlist** — approval patterns
- **Messaging settings** — platform configs, allowed users, working directory
- **API keys** — allowlisted secrets (Telegram, OpenRouter, OpenAI, Anthropic, ElevenLabs), only with `--migrate-secrets`
- **TTS assets** — workspace audio files
- **Workspace instructions** — AGENTS.md (with `--workspace-target`)

`hermes claw migrate` still works as the older spelling. See the [OpenClaw migration guide](https://hermesagent.com/docs/guides/migrate-from-openclaw) and [Import from Other Agents](https://hermesagent.com/docs/user-guide/import-from-other-agents).

---

## Contributing

We welcome contributions! See the [Contributing Guide](https://hermesagent.com/docs/developer-guide/contributing) for development setup, code style, and PR process.

Start with the [PM developer workflow](apps/docs/content/en/reference/package-management.md#developer-workflow)
for activation, daily use, dependency changes, and leaving the environment.
[Development Setup](CONTRIBUTING.md#development-setup) covers the separate test environment and verification commands.

---

## Community

- 💬 [Discord](https://discord.gg/NousResearch)
- 📚 [Skills Hub](https://agentskills.io)
- 🐛 [Issues](https://github.com/NousResearch/hermes-agent/issues)
- 🔌 [computer-use-linux](https://github.com/avifenesh/computer-use-linux) — Linux desktop-control MCP server for Hermes and other MCP hosts, with AT-SPI accessibility trees, Wayland/X11 input, screenshots, and compositor window targeting.
- 🔌 [HermesClaw](https://github.com/AaronWong1999/hermesclaw) — Community WeChat bridge: Run Hermes Agent and OpenClaw on the same WeChat account.

---

## License

MIT — see [LICENSE](LICENSE).

**Forks & third-party credentials:** Open-source forks and redistributions of Hermes Agent need their own Google Cloud OAuth client and must not reuse Nous Research's Client ID. A fork's own client will not get Connect with Gemini access unless Google approves it.

Built by [Nous Research](https://nousresearch.com).