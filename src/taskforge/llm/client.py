"""Multi-provider LLM client with SHA-256 disk cache, exponential backoff, and USD budget caps."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import typing as t
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from pydantic import BaseModel

from ..config import LLMSettings
from ..models.state import CostLedger, CostLedgerEntry
from .structured import parse_structured_model

TModel = t.TypeVar("TModel", bound=BaseModel)

# Approximate USD per 1M tokens (input, output) for budget enforcement
MODEL_PRICING_PER_M: dict[str, tuple[float, float]] = {
    "claude-sonnet-4-20250514": (3.0, 15.0),
    "claude-3-7-sonnet-20250219": (3.0, 15.0),
    "claude-3-5-sonnet-20241022": (3.0, 15.0),
    "claude-3-5-haiku-20241022": (0.8, 4.0),
    "gpt-4o": (2.5, 10.0),
    "gpt-4.1": (2.0, 8.0),
    "gpt-4o-mini": (0.15, 0.6),
    "gemini-2.5-pro": (1.25, 10.0),
    "gemini-2.5-flash": (0.15, 0.6),
    "gemini-3.1-pro-preview": (1.25, 10.0),
    "gemini-3-flash-preview": (0.15, 0.6),
    "gemini-3.5-flash": (0.15, 0.6),
    "gemini-3.6-flash": (0.15, 0.6),
    "gemini-3.5-flash-lite": (0.075, 0.3),
    "gemini-3.1-flash-lite": (0.075, 0.3),
    "gemini-3.1-flash-lite-preview": (0.075, 0.3),
    "gemini-flash-lite-latest": (0.075, 0.3),
    "gemini-4-hydrogen": (0.15, 0.6),
    "gemini-pro-latest": (1.25, 10.0),
    "gemini-flash-latest": (0.15, 0.6),
    "ollama/deepseek-r1:8b": (0.0, 0.0),
    "ollama/qwen2.5-coder:7b": (0.0, 0.0),
    "mock": (0.0, 0.0),
}

GEMINI_FALLBACK_CHAIN: tuple[str, ...] = (
    "gemini-3.5-flash",
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.1-flash-lite",
)


def load_dotenv_file(dotenv_path: Path | None = None) -> bool:
    """Load KEY=VALUE pairs from `.env` into `os.environ` (non-overwriting)."""
    candidates = (
        [dotenv_path]
        if dotenv_path is not None
        else [Path(".env"), Path("taskforge/.env"), Path(__file__).resolve().parents[3] / ".env"]
    )
    for path in candidates:
        if path is not None and path.is_file():
            for raw_line in path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
            return True
    return False


class LLMError(RuntimeError):
    """Raised on provider failures, missing credentials, or unrecoverable structured output errors."""


class BudgetExceededError(LLMError):
    """Raised when a run would exceed its configured USD budget ceiling."""


@dataclass(frozen=True)
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cached: bool = False


MockResponder = t.Callable[[str, str, str], str]


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    if model.startswith("ollama/"):
        return 0.0
    in_rate, out_rate = MODEL_PRICING_PER_M.get(model, (3.0, 15.0))
    return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0, 6)


def detect_available_provider() -> tuple[str, str]:
    """Detect the highest-priority configured LLM provider from environment/CLI."""
    load_dotenv_file()
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic", "ANTHROPIC_API_KEY"
    if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or shutil.which("claude"):
        return "claude_cli", "claude CLI"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai", "OPENAI_API_KEY"
    if os.environ.get("OPENROUTER_API_KEY"):
        return "openai", "OPENROUTER_API_KEY"
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini", "GEMINI_API_KEY"
    return "none", "none"


class LLMGateway:
    """Unified synchronous LLM gateway supporting Anthropic, OpenAI/OpenRouter, Gemini, Claude CLI, and Mock."""

    def __init__(
        self,
        settings: LLMSettings,
        *,
        ledger: CostLedger | None = None,
        mock_responder: MockResponder | None = None,
        cost_callback: t.Callable[[CostLedgerEntry], None] | None = None,
    ) -> None:
        self.settings = settings
        self.ledger = ledger or CostLedger(max_budget_usd=settings.max_budget_usd)
        self.cache_dir = Path(settings.cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._mock_responder = mock_responder
        self._cost_callback = cost_callback

    def resolve_provider(self) -> str:
        if self.settings.provider != "auto":
            return self.settings.provider
        provider, _ = detect_available_provider()
        if provider == "none":
            raise LLMError(
                "No LLM provider configured. Export ANTHROPIC_API_KEY, OPENAI_API_KEY, "
                "OPENROUTER_API_KEY, or GEMINI_API_KEY, install the `claude` CLI, or set "
                "llm.provider = 'mock' for offline pipeline testing."
            )
        return provider

    def _cache_key(self, provider: str, model: str, system: str, user: str, temperature: float) -> str:
        blob = json.dumps(
            {
                "provider": provider,
                "model": model,
                "system": system,
                "user": user,
                "temperature": temperature,
            },
            sort_keys=True,
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def _record_usage(
        self,
        *,
        task_slug: str,
        stage: str,
        resp: LLMResponse,
    ) -> None:
        entry = CostLedgerEntry(
            timestamp_utc=datetime.now(UTC).isoformat(),
            task_slug=task_slug,
            stage=stage,
            provider=resp.provider,
            model=resp.model,
            input_tokens=resp.input_tokens,
            output_tokens=resp.output_tokens,
            cost_usd=resp.cost_usd,
            cached=resp.cached,
        )
        self.ledger.entries.append(entry)
        if self._cost_callback is not None:
            self._cost_callback(entry)

    def complete(
        self,
        *,
        system: str,
        user: str,
        stage: str,
        task_slug: str = "portfolio",
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int = 16384,
        use_cache: bool = True,
        json_mode: bool = False,
        strict_model: bool = False,
    ) -> LLMResponse:
        resolved_model = model or self.settings.spec_model
        provider = (
            "ollama"
            if resolved_model.startswith("ollama/") or self.settings.provider == "ollama"
            else self.resolve_provider()
        )
        temp = self.settings.temperature if temperature is None else temperature

        if self.ledger.total_usd >= self.ledger.max_budget_usd and provider != "mock":
            raise BudgetExceededError(
                f"USD budget ceiling reached (${self.ledger.total_usd:.4f} >= ${self.ledger.max_budget_usd:.2f})"
            )

        key = self._cache_key(
            provider, resolved_model, system + ("|json" if json_mode else ""), user, temp
        )
        cache_file = self.cache_dir / f"{key}.json"
        if use_cache and provider != "mock" and cache_file.exists():
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            resp = LLMResponse(
                text=str(data["text"]),
                provider=str(data["provider"]),
                model=str(data["model"]),
                input_tokens=int(data.get("input_tokens", 0)),
                output_tokens=int(data.get("output_tokens", 0)),
                cost_usd=0.0,
                cached=True,
            )
            self._record_usage(task_slug=task_slug, stage=stage, resp=resp)
            return resp

        resp = self._dispatch_with_retry(
            provider=provider,
            model=resolved_model,
            system=system,
            user=user,
            stage=stage,
            temperature=temp,
            max_tokens=max_tokens,
            json_mode=json_mode,
            strict_model=strict_model,
        )
        self._record_usage(task_slug=task_slug, stage=stage, resp=resp)

        if use_cache and provider != "mock":
            cache_file.write_text(
                json.dumps(
                    {
                        "text": resp.text,
                        "provider": resp.provider,
                        "model": resp.model,
                        "input_tokens": resp.input_tokens,
                        "output_tokens": resp.output_tokens,
                        "cost_usd": resp.cost_usd,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        return resp

    def complete_structured(
        self,
        *,
        schema: type[TModel],
        system: str,
        user: str,
        stage: str,
        task_slug: str = "portfolio",
        model: str | None = None,
        max_retries: int = 2,
        max_tokens: int = 8192,
        use_cache: bool = True,
        strict_model: bool = False,
        temperature: float | None = None,
    ) -> TModel:
        """Request JSON conforming to a Pydantic model with automatic error-feedback repair."""
        schema_json = json.dumps(schema.model_json_schema(), indent=2)
        enriched_system = (
            f"{system.strip()}\n\n"
            "CRITICAL OUTPUT FORMAT:\n"
            "Return ONLY a single valid JSON object matching this exact JSON Schema "
            "(no markdown commentary outside the JSON):\n"
            f"```json\n{schema_json}\n```"
        )
        current_user = user
        last_err: Exception | None = None
        for attempt in range(max_retries + 1):
            resp = self.complete(
                system=enriched_system,
                user=current_user,
                stage=f"{stage}" if attempt == 0 else f"{stage}_json_repair_{attempt}",
                task_slug=task_slug,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                use_cache=(use_cache and attempt == 0),
                json_mode=True,
                strict_model=strict_model,
            )
            try:
                return parse_structured_model(resp.text, schema)
            except ValueError as exc:
                last_err = exc
                current_user = (
                    f"{user}\n\n"
                    f"PREVIOUS OUTPUT FAILED VALIDATION:\n{exc}\n\n"
                    "Return ONLY a corrected valid JSON object conforming strictly to the schema."
                )
        raise LLMError(f"Structured generation failed for {schema.__name__}: {last_err}")

    def _dispatch_with_retry(
        self,
        *,
        provider: str,
        model: str,
        system: str,
        user: str,
        stage: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool = False,
        strict_model: bool = False,
    ) -> LLMResponse:
        if provider == "mock":
            if self._mock_responder is None:
                raise LLMError("Mock provider selected but no mock_responder callback provided.")
            text = self._mock_responder(stage, system, user)
            return LLMResponse(
                text=text,
                provider="mock",
                model="mock",
                input_tokens=len(user) // 4,
                output_tokens=len(text) // 4,
                cost_usd=0.0,
                cached=False,
            )

        last_exc: Exception | None = None
        for attempt in range(5):
            try:
                if provider == "anthropic":
                    return self._call_anthropic(model, system, user, temperature, max_tokens)
                if provider == "openai":
                    return self._call_openai(model, system, user, temperature, max_tokens)
                if provider == "gemini":
                    return self._call_gemini(
                        model,
                        system,
                        user,
                        temperature,
                        max_tokens,
                        json_mode=json_mode,
                        strict_model=strict_model,
                    )
                if provider == "ollama":
                    return self._call_ollama(
                        model, system, user, temperature, max_tokens, json_mode=json_mode
                    )
                if provider == "claude_cli":
                    return self._call_claude_cli(model, system, user)
                raise LLMError(f"Unsupported LLM provider: {provider!r}")
            except (httpx.HTTPError, LLMError) as exc:
                last_exc = exc
                if attempt < 4:
                    time.sleep(min(25.0, 2.5 * (2**attempt)))
        raise LLMError(f"Provider {provider!r} failed after retries: {last_exc}")

    def _call_anthropic(
        self, model: str, system: str, user: str, temperature: float, max_tokens: int
    ) -> LLMResponse:
        api_key = os.environ.get("ANTHROPIC_API_KEY", "")
        if not api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set.")
        base_url = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
        resp = httpx.post(
            f"{base_url.rstrip('/')}/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
            timeout=self.settings.timeout_sec,
        )
        resp.raise_for_status()
        data = resp.json()
        blocks = data.get("content", [])
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        usage = data.get("usage", {})
        in_tok = int(usage.get("input_tokens", 0))
        out_tok = int(usage.get("output_tokens", 0))
        return LLMResponse(
            text=text,
            provider="anthropic",
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=estimate_cost_usd(model, in_tok, out_tok),
        )

    def _call_openai(
        self, model: str, system: str, user: str, temperature: float, max_tokens: int
    ) -> LLMResponse:
        api_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("OPENROUTER_API_KEY", "")
        if not api_key:
            raise LLMError("OPENAI_API_KEY / OPENROUTER_API_KEY is not set.")
        default_url = (
            "https://openrouter.ai/api/v1"
            if os.environ.get("OPENROUTER_API_KEY") and not os.environ.get("OPENAI_API_KEY")
            else "https://api.openai.com/v1"
        )
        base_url = os.environ.get("OPENAI_BASE_URL", default_url)
        resp = httpx.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=self.settings.timeout_sec,
        )
        resp.raise_for_status()
        data = resp.json()
        text = str(data["choices"][0]["message"]["content"])
        usage = data.get("usage", {})
        in_tok = int(usage.get("prompt_tokens", 0))
        out_tok = int(usage.get("completion_tokens", 0))
        return LLMResponse(
            text=text,
            provider="openai",
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=estimate_cost_usd(model, in_tok, out_tok),
        )

    def _call_gemini(
        self,
        model: str,
        system: str,
        user: str,
        temperature: float,
        max_tokens: int,
        *,
        json_mode: bool = False,
        strict_model: bool = False,
    ) -> LLMResponse:
        load_dotenv_file()
        api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY", "")
        if not api_key:
            raise LLMError("GEMINI_API_KEY / GOOGLE_API_KEY is not set.")
        gem_model = model if model.startswith("gemini") else "gemini-3.5-flash"
        candidates_chain = (
            [gem_model]
            if strict_model
            else [gem_model, *[m for m in GEMINI_FALLBACK_CHAIN if m != gem_model]]
        )
        last_err_msg = ""

        for active_model in candidates_chain:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{active_model}:generateContent"
            )
            gen_cfg: dict[str, t.Any] = {
                "temperature": temperature,
                "maxOutputTokens": max(32768, max_tokens),
            }
            if not active_model.startswith(("gemini-3.6", "gemini-3.7", "gemini-3.8", "gemini-4")):
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 2048}
            if json_mode:
                gen_cfg["responseMimeType"] = "application/json"

            resp = httpx.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "system_instruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user}]}],
                    "generationConfig": gen_cfg,
                },
                timeout=self.settings.timeout_sec,
            )
            if resp.status_code in (429, 503):
                last_err_msg = f"Gemini API {resp.status_code} for {active_model}: {resp.text[:300]}"
                continue
            if resp.status_code >= 400:
                raise LLMError(f"Gemini API {resp.status_code} for {active_model}: {resp.text[:400]}")
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                last_err_msg = f"Gemini returned no candidates for {active_model}: {str(data)[:300]}"
                continue
            finish_reason = candidates[0].get("finishReason", "")
            if finish_reason == "MAX_TOKENS":
                last_err_msg = f"Gemini response truncated (MAX_TOKENS) for {active_model}"
                continue
            parts = candidates[0].get("content", {}).get("parts", [])
            # Filter out internal thought traces from Gemini 2.5/3.x reasoning models
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            if not text:
                text = "".join(p.get("text", "") for p in parts)
            meta = data.get("usageMetadata", {})
            in_tok = int(meta.get("promptTokenCount", 0))
            out_tok = int(meta.get("candidatesTokenCount", 0))
            return LLMResponse(
                text=text,
                provider="gemini",
                model=active_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=estimate_cost_usd(active_model, in_tok, out_tok),
            )
        raise LLMError(last_err_msg or f"All Gemini fallback models failed for {gem_model}")

    def _call_ollama(
        self,
        model: str,
        system: str,
        user: str,
        temperature: float,
        max_tokens: int,
        *,
        json_mode: bool = False,
    ) -> LLMResponse:
        """Invoke a local open-weights Ollama model (zero USD cost, distinct non-Gemini family)."""
        base_url = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
        if not base_url.startswith(("http://", "https://")):
            base_url = f"http://{base_url}"
        ollama_tag = model.removeprefix("ollama/")
        num_ctx = int(os.environ.get("OLLAMA_NUM_CTX", "16384"))
        # Ensure prompt comfortably fits within num_ctx (~3.0 chars/token conservative budget)
        max_user_chars = max(6000, int(num_ctx * 2.8))
        clipped_user = (
            user
            if len(user) <= max_user_chars
            else (user[:max_user_chars] + "\n...[truncated for local context window]")
        )
        payload: dict[str, t.Any] = {
            "model": ollama_tag,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": clipped_user},
            ],
            "options": {
                "temperature": temperature,
                "num_ctx": num_ctx,
                "num_predict": min(max_tokens, 4096),
            },
        }
        if json_mode:
            payload["format"] = "json"
        resp = httpx.post(
            f"{base_url}/api/chat",
            json=payload,
            timeout=max(self.settings.timeout_sec, 300.0),
        )
        if resp.status_code >= 400:
            raise LLMError(f"Ollama API {resp.status_code} for {ollama_tag}: {resp.text[:400]}")
        data = resp.json()
        msg = data.get("message") or {}
        text = str(msg.get("content") or "").strip()
        if not text:
            text = str(msg.get("thinking") or "").strip()
        in_tok = int(data.get("prompt_eval_count", len(user) // 4))
        out_tok = int(data.get("eval_count", len(text) // 4))
        return LLMResponse(
            text=text,
            provider="ollama",
            model=f"ollama/{ollama_tag}",
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=0.0,
        )

    def _call_claude_cli(self, model: str, system: str, user: str) -> LLMResponse:
        claude = shutil.which("claude")
        if not claude:
            raise LLMError("`claude` CLI executable not found on PATH.")
        prompt = f"<system>\n{system}\n</system>\n\n{user}"
        proc = subprocess.run(
            [claude, "-p", "--output-format", "json", "--model", model],
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.settings.timeout_sec,
            check=False,
        )
        if proc.returncode != 0:
            raise LLMError(f"claude CLI failed (rc={proc.returncode}): {proc.stderr.strip()}")
        try:
            payload = json.loads(proc.stdout)
            text = str(payload.get("result", proc.stdout))
            cost = float(payload.get("total_cost_usd", 0.0))
        except json.JSONDecodeError:
            text = proc.stdout
            cost = 0.0
        return LLMResponse(
            text=text,
            provider="claude_cli",
            model=model,
            input_tokens=len(prompt) // 4,
            output_tokens=len(text) // 4,
            cost_usd=cost,
        )
