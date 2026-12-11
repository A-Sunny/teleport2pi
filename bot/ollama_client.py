"""
TelePort2PI — Ollama Client
Handles all communication with the local Ollama REST API.
"""

import json
import logging
import requests
from typing import Generator, Optional

logger = logging.getLogger(__name__)


class OllamaClient:
    """
    Lightweight client for the Ollama local AI API.
    Supports both blocking and streaming generation.
    """

    def __init__(
        self,
        base_url: str,
        default_model: str,
        request_timeout: int = 300,
        context_size: Optional[int] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model
        # Requests timeout: keep connect short, allow long read for inference.
        self._request_timeout = (10, request_timeout)
        # num_ctx passed in every /api/chat and /api/generate payload when set.
        self._context_size = context_size
        self._session = requests.Session()

    def _options(self) -> dict:
        """Build the Ollama 'options' dict from config. Empty dict if no overrides."""
        opts: dict = {}
        if self._context_size:
            opts["num_ctx"] = self._context_size
        return opts


    # ------------------------------------------------------------------
    # Public Methods
    # ------------------------------------------------------------------

    def chat(
        self,
        messages: list[dict],
        model: Optional[str] = None,
        stream: bool = False,
        tools: Optional[list[dict]] = None,
    ) -> str:
        """
        Send a conversation (list of messages) to Ollama and get a response.

        Args:
            messages: List of {"role": "user"|"assistant"|"system", "content": "..."}
            model:    Model name override (uses default_model if None)
            stream:   If True, streams tokens as they arrive (returns full text at end)
            tools:    Optional list of tool schemas in Ollama format. When provided,
                      the model may return tool calls. Use chat_with_tools() to get
                      both content and tool_calls in that case.

        Returns:
            The AI response as a plain string.
        """
        model = model or self.default_model
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": model,
            "messages": messages,
            "stream": stream,
        }
        if tools:
            payload["tools"] = tools
        opts = self._options()
        if opts:
            payload["options"] = opts

        logger.debug("Ollama chat | model=%s | messages=%d", model, len(messages))

        try:
            if stream:
                return self._stream_chat(url, payload)
            else:
                return self._blocking_chat(url, payload)
        except requests.exceptions.ConnectionError:
            raise OllamaConnectionError(
                f"Cannot connect to Ollama at {self.base_url}. "
                "Is Ollama running? Try: ollama serve"
            )
        except requests.exceptions.Timeout:
            raise OllamaTimeoutError("Ollama request timed out. The model may be loading.")

    def chat_with_tools(
        self,
        messages: list[dict],
        model: Optional[str] = None,
        tools: Optional[list[dict]] = None,
    ) -> tuple[str, list[dict]]:
        """
        Send a conversation with tool schemas and return both content and tool calls.

        Args:
            messages: Conversation history
            model:    Model name override
            tools:    Tool schemas in Ollama format

        Returns:
            Tuple of (content: str, tool_calls: list[dict])
            tool_calls is an empty list if the model chose not to call a tool.

        Raises:
            OllamaConnectionError, OllamaTimeoutError, OllamaToolError
        """
        model = model or self.default_model
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
        opts = self._options()
        if opts:
            payload["options"] = opts

        logger.debug(
            "Ollama chat_with_tools | model=%s | messages=%d | tools=%d",
            model, len(messages), len(tools) if tools else 0,
        )

        try:
            resp = self._session.post(url, json=payload, timeout=self._request_timeout)
            resp.raise_for_status()
        except requests.exceptions.ConnectionError:
            raise OllamaConnectionError(
                f"Cannot connect to Ollama at {self.base_url}. "
                "Is Ollama running? Try: ollama serve"
            )
        except requests.exceptions.Timeout:
            raise OllamaTimeoutError("Ollama request timed out. The model may be loading.")
        except requests.exceptions.HTTPError as e:
            raise OllamaToolError(f"Ollama returned an error: {e}")

        try:
            data = resp.json()
        except json.JSONDecodeError as e:
            raise OllamaToolError(f"Invalid JSON from Ollama: {e}")

        message = data.get("message", {})
        content = message.get("content", "") or ""
        content = content.strip()

        # Ollama returns tool_calls as a list of dicts inside the message object
        raw_tool_calls = message.get("tool_calls") or []
        tool_calls: list[dict] = []
        for tc in raw_tool_calls:
            # Normalize to a consistent internal format:
            # { "name": str, "arguments": dict }
            func = tc.get("function", tc)  # some versions nest under "function"
            tool_calls.append({
                "name": func.get("name", ""),
                "arguments": func.get("arguments", {}),
            })

        return content, tool_calls

    def generate(
        self,
        prompt: str,
        model: Optional[str] = None,
        system: Optional[str] = None,
    ) -> str:
        """
        Simple single-prompt generation (no conversation history).

        Args:
            prompt: The user prompt string
            model:  Model name override
            system: Optional system prompt

        Returns:
            The AI response as a plain string.
        """
        model = model or self.default_model
        url = f"{self.base_url}/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
        }
        if system:
            payload["system"] = system
        opts = self._options()
        if opts:
            payload["options"] = opts

        logger.debug("Ollama generate | model=%s", model)

        try:
            resp = self._session.post(url, json=payload, timeout=self._request_timeout)
            resp.raise_for_status()
            return resp.json().get("response", "").strip()
        except requests.exceptions.ConnectionError:
            raise OllamaConnectionError(
                f"Cannot connect to Ollama at {self.base_url}. "
                "Is Ollama running? Try: ollama serve"
            )
        except requests.exceptions.Timeout:
            raise OllamaTimeoutError("Ollama request timed out. The model may be loading.")

    def list_models(self) -> list[str]:
        """
        Return a list of model names currently available in Ollama.
        """
        url = f"{self.base_url}/api/tags"
        try:
            resp = self._session.get(url, timeout=10)
            resp.raise_for_status()
            models = resp.json().get("models", [])
            return [m["name"] for m in models]
        except requests.exceptions.ConnectionError:
            raise OllamaConnectionError(
                f"Cannot connect to Ollama at {self.base_url}."
            )

    def is_available(self) -> bool:
        """Ping Ollama to check if the service is running."""
        try:
            resp = self._session.get(f"{self.base_url}/api/tags", timeout=5)
            return resp.status_code == 200
        except Exception:
            return False

    def model_exists(self, model_name: str) -> bool:
        """Check if a specific model is available locally."""
        try:
            return model_name in self.list_models()
        except OllamaConnectionError:
            return False

    def list_running_models(self) -> list[dict]:
        """Return models currently loaded in memory (GET /api/ps).

        Each entry has at least ``name`` and ``size`` (bytes in RAM).
        Raises OllamaConnectionError if Ollama is unreachable.
        """
        url = f"{self.base_url}/api/ps"
        try:
            resp = self._session.get(url, timeout=10)
            resp.raise_for_status()
            return resp.json().get("models", []) or []
        except requests.exceptions.ConnectionError:
            raise OllamaConnectionError(
                f"Cannot connect to Ollama at {self.base_url}."
            )

    def running_model_names(self) -> list[str]:
        """Names of models currently loaded in memory (best-effort)."""
        try:
            return [m.get("name", "") for m in self.list_running_models() if m.get("name")]
        except OllamaConnectionError:
            return []

    def unload_model(self, model_name: str) -> bool:
        """Unload one model from memory (POST /api/generate, keep_alive=0).

        Returns True if Ollama acknowledged the unload. Best-effort:
        connection errors return False instead of raising.
        """
        url = f"{self.base_url}/api/generate"
        payload = {"model": model_name, "keep_alive": 0, "stream": False}
        try:
            resp = self._session.post(url, json=payload, timeout=30)
            resp.raise_for_status()
            return True
        except Exception as e:
            logger.warning("Failed to unload model %s: %s", model_name, e)
            return False

    def unload_all_models(self) -> list[str]:
        """Unload every model currently loaded in memory.

        Returns the names that were unloaded. Loading the replacement
        model stays lazy — Ollama loads it on the next chat request.
        """
        names = self.running_model_names()
        unloaded = []
        for name in names:
            if self.unload_model(name):
                unloaded.append(name)
        return unloaded

    # ------------------------------------------------------------------
    # Private Helpers
    # ------------------------------------------------------------------

    def _blocking_chat(self, url: str, payload: dict) -> str:
        """Send chat request and wait for full response."""
        resp = self._session.post(url, json=payload, timeout=self._request_timeout)
        resp.raise_for_status()
        data = resp.json()
        return data.get("message", {}).get("content", "").strip()

    def _stream_chat(self, url: str, payload: dict) -> str:
        """Stream chat response and return the full assembled text."""
        full_response = []
        with self._session.post(url, json=payload, stream=True, timeout=self._request_timeout) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if line:
                    try:
                        chunk = json.loads(line)
                        content = chunk.get("message", {}).get("content", "")
                        if content:
                            full_response.append(content)
                        if chunk.get("done"):
                            break
                    except json.JSONDecodeError:
                        continue
        return "".join(full_response).strip()


# ------------------------------------------------------------------
# Custom Exceptions
# ------------------------------------------------------------------

class OllamaError(Exception):
    """Base exception for Ollama client errors."""


class OllamaConnectionError(OllamaError):
    """Raised when Ollama service is unreachable."""


class OllamaTimeoutError(OllamaError):
    """Raised when Ollama takes too long to respond."""


class OllamaToolError(OllamaError):
    """Raised when tool calling fails or returns an unexpected response."""