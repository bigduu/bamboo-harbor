"""Summarize Harbor 0.28 ACP failures without copying trial text or credentials."""

import hashlib
import json
from pathlib import Path
import re
import signal


_TYPES = frozenset("""
RequestError RuntimeError TimeoutError ConnectionError ConnectionResetError
BrokenPipeError FileNotFoundError PermissionError ProcessLookupError ValueError
OSError EOFError JSONDecodeError ValidationError CancelledError ExceptionGroup
NonZeroAgentExitCodeError UnknownApiError ApiConnectionClosedError ApiRateLimitError
NetworkConnectionError ApiResponseStalledError ApiOverloadedError AgentTimeoutError
AgentSetupTimeoutError AgentAuthenticationError ModelNotFoundError AgentSetupError
""".split())
_HINTS = {
    "timeout": r"timeout|timed out|deadline_ms=",
    "connection": r"broken pipe|connection (?:closed|reset|refused|lost)|unexpected eof",
    "stream": r"stream (?:closed|ended|error)|error decoding response body",
    "dns": r"getaddrinfo|name or service not known|name resolution",
    "tls": r"certificate verify failed|sslerror|tls handshake",
    "rate_limit": r"rate limit|too many requests",
    "authentication": r"unauthorized|authentication required|missing harbor or bamboo",
    "unsupported_model": r"model-selection mechanism|no compatible acp session model",
    "internal_error": r"internal error",
    "invalid_params": r"invalid params|invalid request",
    "permission": r"permission denied|operation not permitted",
    "memory": r"out of memory|cannot allocate memory",
    "storage": r"no space left on device|read-only file system",
    "release_checksum": r"bamboo release sha-256 mismatch",
    "empty_reply": r"empty assistant response",
    "output_limit": r"output token limit",
    "reasoning_loop": r"repeated its reasoning",
    "context_limit": r"llm overflow|context window",
    "panic": r"panicked at|segmentation fault",
}


def _dict(x):
    return x if isinstance(x, dict) else {}


def _pick(value, allowed):
    if value is None:
        return None
    return value if isinstance(value, str) and value in allowed else "other"


def _read(root, pattern, limit=2**20):
    # Agents write into these directories. Do not follow links, open devices,
    # mix multiple trials or consume unbounded trajectories.
    try:
        if root.is_symlink():
            return b""
        files = root.glob(pattern)
        path = next(files, None)
        if path is None or next(files, None) or not path.is_file():
            return b""
        if any(p.is_symlink() for p in (path, *path.parents) if root in p.parents):
            return b""
        with path.open("rb") as f:
            return f.read(limit)
    except OSError:
        return b""


def _json(data):
    try:
        return _dict(json.loads(data))
    except (ValueError, RecursionError):
        return {}


def _hints(text):
    return [name for name, pattern in _HINTS.items() if re.search(pattern, text, re.I)]


def _error(value):
    if not value:
        return None
    obj = _dict(value)
    message = obj.get("message", value)
    message = message if isinstance(message, str) else ""
    detail = _dict(obj.get("data")).get("detail")
    if isinstance(detail, str):
        message += "\n" + detail
    code = obj.get("code")
    return {
        "type": _pick(obj.get("type"), _TYPES),
        "rpc_code": code if type(code) is int and -32768 <= code <= -32000 else None,
        "hints": _hints(message[:65536]),
        "fingerprint": hashlib.sha256(message.encode(errors="replace")).hexdigest()[:16],
    }


def collect(work: Path, trial: dict) -> dict:
    """Return a JSON-safe record even for scored failures and incomplete runs."""
    root = work / "tb41"
    usage = _dict(trial.get("agent_result"))
    metadata = _dict(_dict(usage.get("metadata")).get("acp"))
    summary = _json(_read(root, "*/agent/acp-summary.json"))
    acp = {**metadata, **summary}
    run = _json(_read(root, "*/agent/bamboo/*/*/run.json"))
    info = _dict(trial.get("exception_info"))
    # Harbor's exception_message can contain the entire instruction and output.
    # Only parse the fixed command prefix. This is the runner, not Bamboo's PID.
    message = info.get("exception_message")
    prefix = message[:40] if isinstance(message, str) else ""
    match = re.match(r"Command failed \(exit (-?\d{1,3})\):", prefix)
    code = int(match[1]) if match else None
    signal_name = None
    if code is not None and (code < 0 or 128 < code <= 255):
        try:
            signal_name = signal.Signals(-code if code < 0 else code - 128).name
        except ValueError:
            pass
    initialized = acp.get("initialize") is not None
    resolved = acp.get("resolved_session_model_id")
    prompt = acp.get("prompt_response")
    # acp.txt also contains agent messages after initialization. Only inspect
    # launcher hints before initialization, never retain its contents.
    startup = []
    if not initialized and (info or acp.get("error")):
        startup = _hints(_read(root, "*/agent/acp.txt", 32768).decode(errors="replace"))
    return {
        "summary_present": bool(summary),
        "harbor_error": _pick(info.get("exception_type"), _TYPES),
        "runner_exit": code,
        "possible_signal": signal_name,
        "initialized": initialized,
        "session_created": acp.get("session") is not None if summary else None,
        "model_matched": resolved == acp.get("requested_model") if resolved else None,
        "model_error": _error(acp.get("set_model_error")),
        "acp_error": _error(acp.get("error")),
        "prompt_returned": prompt is not None,
        "stop_reason": _pick(_dict(prompt).get("stopReason"), {
            "end_turn", "max_tokens", "max_turn_requests", "refusal", "cancelled",
        }),
        "bamboo_status": _pick(run.get("status"), {
            "running", "error", "finished", "timed_out", "cancelled", "paused",
        }),
        "startup_hints": startup,
    }
