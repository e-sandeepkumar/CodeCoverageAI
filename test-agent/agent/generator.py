"""LLM-driven generation of the missing JUnit test methods (Step 5, Step 7, Step 8).

``TestGenerator`` never sends whole files to the LLM. For each class it
sends only: the uncovered method bodies (per JaCoCo), the constructor
dependency list (to name mocks correctly), and the existing test class
(so naming/mocking style is matched) — see agent/prompts.py.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Optional, Protocol

from agent.config import AgentConfig
from agent.exceptions import LLMGenerationError
from agent.models import ClassInfo, GeneratedTestMethod, TestClassInfo
from agent.project_index import ProjectClassIndex
from agent.prompts import SYSTEM_PROMPT, build_test_generation_prompt, parse_generated_response

logger = logging.getLogger(__name__)


class LLMClient(Protocol):
    """Minimal interface the generator needs — implement this to plug in
    any provider (Copilot bridge, Anthropic, a local model, a test double)
    without changing generator.py."""

    def complete(self, system: str, user: str, max_tokens: int, temperature: float) -> str: ...


class CopilotBridgeLLMClient:
    """Talks to the local "Copilot Test Bridge" VS Code extension (see
    vscode-extension/copilot-test-bridge/), which is the only way to reach
    GitHub Copilot Chat's language models programmatically — there is no
    public Copilot REST API, and vscode.lm only runs inside a VS Code
    extension host.

    Strictly enforces the configured model family: if the bridge ever
    resolves and serves a response from a different model (e.g. because
    the pinned family became unavailable and VS Code silently substituted
    another one), this raises instead of silently using it.
    """

    def __init__(self, base_url: str, model_family: str, timeout_seconds: int = 120):
        self._base_url = base_url.rstrip("/")
        self._model_family = model_family
        self._timeout = timeout_seconds
        self._check_health()

    def _check_health(self) -> None:
        try:
            with urllib.request.urlopen(f"{self._base_url}/v1/health", timeout=5) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise LLMGenerationError(
                f"Could not reach the Copilot Test Bridge at {self._base_url}. Is VS Code running with the "
                f"'Copilot Test Bridge' extension active (see vscode-extension/copilot-test-bridge/)? ({exc})"
            ) from exc

        if payload.get("family") != self._model_family:
            logger.warning(
                "Copilot Test Bridge is configured for model family '%s', but the agent expects '%s'. "
                "Update the 'copilotTestBridge.modelFamily' VS Code setting (or llm.model in config) to match.",
                payload.get("family"),
                self._model_family,
            )

    def complete(self, system: str, user: str, max_tokens: int, temperature: float) -> str:
        body = json.dumps({"system": system, "user": user, "maxTokens": max_tokens}).encode("utf-8")
        request = urllib.request.Request(
            f"{self._base_url}/v1/generate",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise LLMGenerationError(f"Copilot Test Bridge returned HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise LLMGenerationError(f"Copilot Test Bridge request failed: {exc}") from exc

        if "error" in payload:
            raise LLMGenerationError(f"Copilot Chat error: {payload['error']}")

        served_family = payload.get("family")
        if served_family and served_family != self._model_family:
            raise LLMGenerationError(
                f"Copilot Test Bridge served a response from model family '{served_family}', not the "
                f"required '{self._model_family}'. Refusing to use it — check the bridge's "
                f"'copilotTestBridge.modelFamily' setting."
            )

        return payload.get("text", "")


class AnthropicLLMClient:
    """Alternative LLMClient backed by the Claude API directly (set
    llm.provider: anthropic in config to use this instead of Copilot)."""

    def __init__(self, model: str):
        try:
            import anthropic
        except ImportError as exc:
            raise LLMGenerationError(
                "The 'anthropic' package is required for llm.provider: anthropic. Install it with "
                "`pip install anthropic` or switch back to llm.provider: copilot."
            ) from exc
        self._client = anthropic.Anthropic()
        self._model = model

    def complete(self, system: str, user: str, max_tokens: int, temperature: float) -> str:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=max_tokens,
            temperature=temperature,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(block.text for block in response.content if getattr(block, "type", None) == "text")


def estimate_tokens(text: str) -> int:
    """Rough heuristic (~4 chars/token) used for the report's token-usage estimate."""
    return max(1, len(text) // 4)


# USD per 1M tokens, input/output. Copilot (the default provider) is a flat
# per-seat subscription with no metered per-token price, so it's deliberately
# absent here — "credits" for that provider means request count instead (see
# main.py's console summary). Anthropic pricing as of 2026-07; verify current
# rates at https://platform.claude.com/docs/en/pricing before trusting this
# for billing-sensitive use — it is an estimate, not an invoice.
ANTHROPIC_PRICING_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-opus-4-8": (5.00, 25.00),
    "claude-opus-4-7": (5.00, 25.00),
    "claude-opus-4-6": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),  # intro pricing through 2026-08-31 (list price $3/$15 after)
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> Optional[float]:
    """Returns an estimated USD cost for an Anthropic model, or None if the
    model isn't in the pricing table (e.g. unrecognized/future model, or a
    provider like Copilot that has no metered per-token price)."""
    rates = ANTHROPIC_PRICING_USD_PER_MTOK.get(model)
    if rates is None:
        return None
    input_rate, output_rate = rates
    return round((input_tokens / 1_000_000) * input_rate + (output_tokens / 1_000_000) * output_rate, 4)


class TestGenerator:
    __test__ = False  # not a pytest test class, just named Test*

    def __init__(self, config: AgentConfig, client: Optional[LLMClient] = None):
        self.config = config
        self._client = client  # lazily created on first use if None
        self._project_index = ProjectClassIndex(config.main_source_dir)
        self.llm_calls_made = 0
        self.input_tokens_estimated = 0
        self.output_tokens_estimated = 0

    def _get_client(self) -> LLMClient:
        if self._client is None:
            provider = self.config.get("llm.provider", "copilot")
            if provider == "copilot":
                self._client = CopilotBridgeLLMClient(
                    base_url=self.config.get("llm.copilot_bridge_url", "http://127.0.0.1:4319"),
                    model_family=self.config.get("llm.model", "gpt-5-mini"),
                )
            elif provider == "anthropic":
                self._client = AnthropicLLMClient(model=self.config.get("llm.model", "claude-sonnet-5"))
            else:
                raise LLMGenerationError(
                    f"Unknown llm.provider '{provider}' in config — expected 'copilot' or 'anthropic'."
                )
        return self._client

    def generate_missing_tests(
        self,
        class_info: ClassInfo,
        test_class_info: TestClassInfo,
        uncovered_method_names: list[str],
    ) -> tuple[list[GeneratedTestMethod], list[str], int]:
        """Returns (new_test_methods, new_imports_needed, tokens_estimated)."""
        candidates = [
            m
            for m in class_info.methods
            if m.name in uncovered_method_names and m.is_testable
        ]
        if not candidates:
            logger.info("No testable uncovered methods for %s; skipping generation", class_info.qualified_name)
            return [], [], 0

        edge_cases = self.config.get("generation.edge_cases", [])
        prompt = build_test_generation_prompt(class_info, test_class_info, candidates, edge_cases)

        tokens_estimated = estimate_tokens(SYSTEM_PROMPT) + estimate_tokens(prompt)
        max_context = self.config.get("llm.max_context_tokens", 6000)
        if tokens_estimated > max_context and len(candidates) > 1:
            # Trim to the single highest-complexity method and let the
            # caller loop again next pass rather than blow the budget.
            candidates = sorted(candidates, key=lambda m: m.branch_count, reverse=True)[:1]
            prompt = build_test_generation_prompt(class_info, test_class_info, candidates, edge_cases)
            tokens_estimated = estimate_tokens(SYSTEM_PROMPT) + estimate_tokens(prompt)
            logger.info("Trimmed generation context for %s to stay under token budget", class_info.qualified_name)

        try:
            response_text = self._get_client().complete(
                system=SYSTEM_PROMPT,
                user=prompt,
                max_tokens=self.config.get("llm.max_tokens", 4096),
                temperature=self.config.get("llm.temperature", 0.2),
            )
        except LLMGenerationError:
            raise
        except Exception as exc:
            raise LLMGenerationError(f"LLM call failed for {class_info.qualified_name}: {exc}") from exc

        self.llm_calls_made += 1
        self.input_tokens_estimated += tokens_estimated
        output_tokens = estimate_tokens(response_text)
        self.output_tokens_estimated += output_tokens
        tokens_estimated += output_tokens
        generated, new_imports = parse_generated_response(response_text)

        existing_names = set(test_class_info.existing_test_method_names)
        deduped: list[GeneratedTestMethod] = []
        seen_names: set[str] = set()
        for method in generated:
            if method.name in existing_names or method.name in seen_names:
                logger.warning("Skipping duplicate generated test method: %s", method.name)
                continue
            seen_names.add(method.name)
            deduped.append(method)

        if not deduped:
            logger.warning("LLM produced no usable new test methods for %s", class_info.qualified_name)

        # The LLM only ever sees this one class + the existing test file, so
        # a new import for some other project type it wasn't shown is a
        # guess — usually right, but "sounds like it belongs in package X"
        # guesses do happen. Correct it against where the class actually
        # lives rather than trusting the guess and shipping a compile error.
        corrected_imports = [self._project_index.correct_import(imp) for imp in new_imports]

        existing_imports = set(test_class_info.imports)
        filtered_imports = [imp for imp in corrected_imports if imp not in existing_imports]

        return deduped, filtered_imports, tokens_estimated
