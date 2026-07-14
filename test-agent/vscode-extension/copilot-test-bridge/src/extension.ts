import * as http from "http";
import * as vscode from "vscode";

// There is no public REST API for GitHub Copilot Chat — the only way to
// reach its language models programmatically is vscode.lm, which only
// runs inside a VS Code extension host. This extension is that bridge: it
// listens on localhost and forwards prompts to vscode.lm.selectChatModels(),
// pinned to a single model family (GPT-5 mini by default), so the
// standalone Python test-generation agent can call it like any other LLM
// provider over HTTP.

let server: http.Server | undefined;
let statusBarItem: vscode.StatusBarItem;
let outputChannel: vscode.OutputChannel;

function config() {
  return vscode.workspace.getConfiguration("copilotTestBridge");
}

function getPort(): number {
  return config().get<number>("port", 4319);
}

function getVendor(): string {
  return config().get<string>("vendor", "copilot");
}

function getModelFamily(): string {
  return config().get<string>("modelFamily", "gpt-5-mini");
}

function setStatus(text: string, isError = false): void {
  statusBarItem.text = `$(${isError ? "error" : "check"}) Copilot Bridge: ${text}`;
  statusBarItem.tooltip = "Click for status / commands";
  statusBarItem.command = "copilotTestBridge.status";
  statusBarItem.show();
}

async function resolveModel(): Promise<vscode.LanguageModelChat> {
  const models = await vscode.lm.selectChatModels({ vendor: getVendor(), family: getModelFamily() });
  if (!models || models.length === 0) {
    throw new Error(
      `No Copilot chat model found for vendor="${getVendor()}" family="${getModelFamily()}". ` +
        `Run "Copilot Test Bridge: List Available Models" to see the exact family ids available in your ` +
        `Copilot Chat model picker, then update the "copilotTestBridge.modelFamily" setting to match.`
    );
  }
  return models[0];
}

async function handleGenerate(req: http.IncomingMessage, res: http.ServerResponse): Promise<void> {
  let body = "";
  req.on("data", (chunk) => (body += chunk));
  req.on("end", async () => {
    try {
      const payload = JSON.parse(body || "{}");
      const system: string = payload.system ?? "";
      const user: string = payload.user ?? "";
      if (!user) {
        throw new Error('Request body must include a non-empty "user" prompt.');
      }

      const model = await resolveModel();
      outputChannel.appendLine(`--> [${new Date().toISOString()}] request to ${model.vendor}/${model.family} (${user.length} chars)`);

      const messages: vscode.LanguageModelChatMessage[] = [];
      if (system) {
        messages.push(vscode.LanguageModelChatMessage.User(system));
      }
      messages.push(vscode.LanguageModelChatMessage.User(user));

      const cancellation = new vscode.CancellationTokenSource();
      const chatResponse = await model.sendRequest(messages, {}, cancellation.token);

      let text = "";
      for await (const fragment of chatResponse.text) {
        text += fragment;
      }
      outputChannel.appendLine(`<-- [${new Date().toISOString()}] response from ${model.family} (${text.length} chars)`);

      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ text, model: model.id, family: model.family, vendor: model.vendor }));
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      outputChannel.appendLine(`!!! error: ${message}`);
      res.writeHead(500, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: message }));
    }
  });
}

function handleHealth(res: http.ServerResponse): void {
  res.writeHead(200, { "Content-Type": "application/json" });
  res.end(JSON.stringify({ status: "ok", vendor: getVendor(), family: getModelFamily() }));
}

function startServer(): void {
  if (server) {
    return;
  }
  const port = getPort();
  server = http.createServer((req, res) => {
    if (req.method === "POST" && req.url === "/v1/generate") {
      void handleGenerate(req, res);
      return;
    }
    if (req.method === "GET" && req.url === "/v1/health") {
      handleHealth(res);
      return;
    }
    res.writeHead(404, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: "not found" }));
  });

  server.on("error", (err) => {
    setStatus(`failed to start (${err.message})`, true);
    vscode.window.showErrorMessage(`Copilot Test Bridge failed to start on port ${port}: ${err.message}`);
    server = undefined;
  });

  server.listen(port, "127.0.0.1", () => {
    setStatus(`listening on ${port} (${getVendor()}/${getModelFamily()})`);
    outputChannel.appendLine(`Bridge listening on http://127.0.0.1:${port}, pinned to ${getVendor()}/${getModelFamily()}`);
  });
}

function stopServer(): void {
  if (server) {
    server.close();
    server = undefined;
  }
  setStatus("stopped");
  outputChannel.appendLine("Bridge stopped.");
}

export function activate(context: vscode.ExtensionContext): void {
  outputChannel = vscode.window.createOutputChannel("Copilot Test Bridge");
  statusBarItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  context.subscriptions.push(outputChannel, statusBarItem);

  context.subscriptions.push(
    vscode.commands.registerCommand("copilotTestBridge.start", startServer),
    vscode.commands.registerCommand("copilotTestBridge.stop", stopServer),
    vscode.commands.registerCommand("copilotTestBridge.status", () => {
      const message = server
        ? `Copilot Test Bridge is running on port ${getPort()}, pinned to ${getVendor()}/${getModelFamily()}.`
        : "Copilot Test Bridge is not running.";
      vscode.window.showInformationMessage(message);
      outputChannel.show();
    }),
    vscode.commands.registerCommand("copilotTestBridge.listModels", async () => {
      const models = await vscode.lm.selectChatModels({});
      outputChannel.appendLine(`Found ${models.length} available chat model(s):`);
      for (const m of models) {
        outputChannel.appendLine(`  vendor=${m.vendor} family=${m.family} id=${m.id} name=${m.name}`);
      }
      outputChannel.show();
      vscode.window.showInformationMessage(`Found ${models.length} model(s) — see the "Copilot Test Bridge" output channel.`);
    })
  );

  context.subscriptions.push(
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration("copilotTestBridge.port")) {
        stopServer();
        startServer();
      }
    })
  );

  startServer();
}

export function deactivate(): void {
  stopServer();
}
