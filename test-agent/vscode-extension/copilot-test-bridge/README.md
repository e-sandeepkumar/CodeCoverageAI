# Copilot Test Bridge

A minimal VS Code extension that exposes `vscode.lm` (the Copilot Chat
language model API) over a local HTTP endpoint, pinned to one model family
(GPT-5 mini by default), so the Intelligent Test Case Agent — a standalone
Python CLI — can use it as an LLM backend. This exists because there is no
public Copilot REST API; `vscode.lm` only runs inside a VS Code extension
host, so something has to bridge the two processes.

## Prerequisites

- VS Code 1.93+
- The **GitHub Copilot Chat** extension installed and signed in, with a
  plan that includes GPT-5 mini in its model picker.
- Node.js + npm (to build this extension).

## Build & run

```bash
cd vscode-extension/copilot-test-bridge
npm install
npm run compile
```

Then either:
- Press **F5** in VS Code with this folder open to launch an Extension
  Development Host (fastest for testing), or
- Package it (`npx vsce package`) and install the `.vsix` via **Extensions:
  Install from VSIX...** for regular day-to-day use.

The bridge auto-starts on VS Code startup (`onStartupFinished`) and listens
on `http://127.0.0.1:4319` by default.

## Verify the model family string before relying on it

"GPT-5 mini" as exposed in the Copilot Chat model picker may not map to the
literal id `gpt-5-mini` in `vscode.lm` — GitHub controls that catalog and it
changes independently of this extension. Before running the agent:

1. Run **Copilot Test Bridge: List Available Models** from the Command
   Palette.
2. Check the **"Copilot Test Bridge"** output channel for a line like:
   ```
   vendor=copilot family=gpt-5-mini id=copilot-gpt-5-mini name=GPT-5 mini
   ```
3. If the `family` value differs from `gpt-5-mini`, update the
   `copilotTestBridge.modelFamily` VS Code setting (and the agent's
   `llm.model` in `config/default_config.yaml`) to match exactly.

The bridge deliberately **refuses to silently use a different model** — if
the resolved model's family doesn't match what you configured, the Python
side raises an error rather than generating tests with the wrong model.

## First-run consent

The first time the bridge calls `vscode.lm.sendRequest`, VS Code shows a
one-time permission prompt asking whether this extension may use Copilot
Chat's language model. You must click **Allow**.

## Endpoints

- `GET /v1/health` → `{"status": "ok", "vendor": "copilot", "family": "gpt-5-mini"}`
- `POST /v1/generate` with `{"system": "...", "user": "...", "maxTokens": 4096}`
  → `{"text": "...", "model": "...", "family": "gpt-5-mini", "vendor": "copilot"}`
  or `{"error": "..."}` with HTTP 500 on failure.

## Settings

| Setting | Default | Purpose |
|---|---|---|
| `copilotTestBridge.port` | `4319` | Must match `llm.copilot_bridge_url` in the agent's config. |
| `copilotTestBridge.vendor` | `copilot` | Passed to `vscode.lm.selectChatModels()`. |
| `copilotTestBridge.modelFamily` | `gpt-5-mini` | Pins generation to exactly this model family — see verification steps above. |
