from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional

from gateway.config import Platform
from gateway.platforms.base import BasePlatformAdapter, MessageEvent, MessageType, SendResult

logger = logging.getLogger(__name__)

BACKOFF_START = 1.0
BACKOFF_MAX = 60.0
DEFAULT_RELAY_URL = "wss://api.copod.ai/relay/agent"
DEFAULT_HOST_API_URL = "https://api.copod.ai"

HOST_TOOL_DESCRIPTIONS = {
    "lookup_knowledge": "Search the owner's CoPod knowledge base for relevant information.",
    "evaluate_policy": "Evaluate a CoPod policy or rule against the current conversation context.",
    "create_approval": "Create a CoPod approval request for the owner.",
    "notify_owner": "Send a notification to the CoPod owner.",
    "emit_ui": "Emit CoPod UI blocks or UI events for the visitor session.",
    "recall_owner_facts": "Recall stored facts about the CoPod owner.",
    "record_owner_fact": "Store a new fact about the CoPod owner.",
    "find_artifacts": "Find artifacts/files associated with the CoPod.",
    "share_artifact": "Share a CoPod artifact into the current conversation.",
    "contact_card_share": "Share a contact card from CoPod.",
    "list_configuration_chapters": "List available CoPod configuration chapters.",
    "get_configuration": "Fetch a CoPod configuration chapter or configuration data.",
    "propose_owner_observation": "Propose a new owner observation for CoPod memory/review.",
}
HOST_API_TOOLS = list(HOST_TOOL_DESCRIPTIONS.keys())

_current_turn: contextvars.ContextVar[Optional["TurnContext"]] = contextvars.ContextVar(
    "copod_current_turn", default=None
)


@dataclass
class TurnState:
    turn_id: str
    ws: Any
    sent_text: str = ""
    done: bool = False


@dataclass
class TurnContext:
    adapter: "CoPodAdapter"
    turn_id: str
    conversation_id: str
    copod_id: str
    host_callback_token: str
    host_api_url: str
    payload: Dict[str, Any]


class CoPodAdapter(BasePlatformAdapter):
    def __init__(self, config, **kwargs):
        super().__init__(config=config, platform=Platform("copod"))
        extra = getattr(config, "extra", {}) or {}
        self.relay_url = (os.getenv("COPOD_RELAY_URL") or extra.get("relay_url") or DEFAULT_RELAY_URL).strip()
        self.registration_token = (os.getenv("COPOD_REGISTRATION_TOKEN") or extra.get("registration_token") or "").strip()
        self.host_api_url = (os.getenv("COPOD_HOST_API_URL") or extra.get("host_api_url") or DEFAULT_HOST_API_URL).rstrip("/")
        self.offline_message = (os.getenv("COPOD_OFFLINE_MESSAGE") or extra.get("offline_message") or "").strip()
        self._session_task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._turns: dict[str, TurnState] = {}
        self._ws: Any = None
        self._agent_id = f"hermes-copod-{int(time.time())}"

    @property
    def name(self) -> str:
        return "CoPod"

    async def connect(self) -> bool:
        if not self.registration_token:
            self._set_fatal_error("config_missing", "COPOD_REGISTRATION_TOKEN is missing", retryable=False)
            return False
        self._stop_event.clear()
        self._session_task = asyncio.create_task(self._maintain_connection(), name="copod-relay")
        self._mark_connected()
        return True

    async def disconnect(self) -> None:
        self._stop_event.set()
        self._mark_disconnected()
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
        if self._session_task is not None:
            self._session_task.cancel()
            try:
                await self._session_task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.debug("copod session task exit", exc_info=True)
        self._session_task = None
        self._ws = None
        self._turns.clear()

    async def send(self, chat_id: str, content: str, reply_to: Optional[str] = None, metadata: Optional[Dict[str, Any]] = None) -> SendResult:
        state = self._turns.get(str(chat_id))
        if state is None:
            return SendResult(success=False, error=f"No active CoPod turn for chat {chat_id}")
        await self._send_text_delta(state, content)
        await self._send_frame(
            state.ws,
            {
                "type": "done",
                "turnId": state.turn_id,
                "reply": content,
            },
        )
        state.done = True
        self._turns.pop(str(chat_id), None)
        return SendResult(success=True, message_id=state.turn_id)

    async def edit_message(self, chat_id: str, message_id: str, content: str, *, finalize: bool = False) -> SendResult:
        state = self._turns.get(str(chat_id))
        if state is None:
            return SendResult(success=False, error=f"No active CoPod turn for chat {chat_id}")
        await self._send_text_delta(state, content)
        if finalize:
            await self._send_frame(
                state.ws,
                {
                    "type": "done",
                    "turnId": state.turn_id,
                    "reply": content,
                },
            )
            state.done = True
            self._turns.pop(str(chat_id), None)
        return SendResult(success=True, message_id=state.turn_id)

    async def send_typing(self, chat_id: str, metadata=None) -> None:
        return None

    async def get_chat_info(self, chat_id: str) -> Dict[str, Any]:
        return {"name": f"CoPod conversation {chat_id}", "type": "dm"}

    async def _maintain_connection(self) -> None:
        attempt = 0
        while not self._stop_event.is_set():
            try:
                await self._run_relay_session()
                attempt = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                delay = compute_backoff(attempt)
                logger.warning("CoPod relay disconnected: %s; retrying in %.1fs", exc, delay)
                attempt += 1
                await asyncio.sleep(delay)

    async def _run_relay_session(self) -> None:
        import websockets

        headers = {"Authorization": f"Bearer {self.registration_token}"}
        connect_kwargs = {"ping_interval": 20, "ping_timeout": 20}

        ws_cm = None
        try:
            ws_cm = websockets.connect(self.relay_url, additional_headers=headers, **connect_kwargs)
        except TypeError:
            ws_cm = websockets.connect(self.relay_url, extra_headers=headers, **connect_kwargs)

        async with ws_cm as ws:
            self._ws = ws
            await self._send_descriptor(ws)
            logger.info("CoPod relay connected: %s", self.relay_url)
            async for raw in ws:
                frame = json.loads(raw)
                frame_type = frame.get("type")
                if frame_type == "ping":
                    await self._send_frame(ws, {"type": "pong"})
                    continue
                if frame_type != "inbound":
                    logger.debug("Ignoring CoPod frame: %s", frame_type)
                    continue
                payload = frame.get("payload") or {}
                await self._handle_inbound_turn(ws, payload)

    async def _send_descriptor(self, ws: Any) -> None:
        descriptor = {
            "type": "descriptor",
            "agentId": self._agent_id,
            "providerType": "hermes",
            "version": os.getenv("HERMES_VERSION", "unknown"),
            "capabilities": ["text", "tool_calls"],
        }
        if self.offline_message:
            descriptor["offlineMessage"] = self.offline_message
        await self._send_frame(ws, descriptor)

    async def _handle_inbound_turn(self, ws: Any, payload: Dict[str, Any]) -> None:
        message = str(payload.get("message") or "").strip()
        turn_id = str(payload.get("turnId") or "")
        conversation_id = str(((payload.get("conversation") or {}).get("id")) or turn_id)
        copod = payload.get("copod") or {}
        visitor = payload.get("visitor") or {}
        if not message or not turn_id:
            logger.warning("Ignoring malformed CoPod inbound payload")
            return

        self._turns[conversation_id] = TurnState(turn_id=turn_id, ws=ws)

        source = self.build_source(
            chat_id=conversation_id,
            chat_name=f"copod:{copod.get('handle') or copod.get('id') or 'conversation'}",
            chat_type="dm",
            user_id=str(visitor.get("id") or conversation_id),
            user_name=visitor.get("displayName") or visitor.get("email") or "Visitor",
            thread_id=turn_id,
        )
        event = MessageEvent(
            text=message,
            message_type=MessageType.TEXT,
            source=source,
            message_id=turn_id,
            timestamp=datetime.now(),
        )

        host_api_url = str(payload.get("hostCallbackBaseUrl") or self.host_api_url).rstrip("/")
        token = _current_turn.set(
            TurnContext(
                adapter=self,
                turn_id=turn_id,
                conversation_id=conversation_id,
                copod_id=str(copod.get("id") or ""),
                host_callback_token=str(payload.get("hostCallbackToken") or ""),
                host_api_url=host_api_url,
                payload=payload,
            )
        )
        try:
            await self.handle_message(event)
        finally:
            _current_turn.reset(token)

    async def _send_text_delta(self, state: TurnState, full_text: str) -> None:
        text = full_text or ""
        if text.startswith(state.sent_text):
            delta = text[len(state.sent_text):]
        else:
            delta = text
        if delta:
            await self._send_frame(
                state.ws,
                {
                    "type": "text",
                    "turnId": state.turn_id,
                    "delta": delta,
                },
            )
        state.sent_text = text

    async def _send_frame(self, ws: Any, frame: Dict[str, Any]) -> None:
        await ws.send(json.dumps(frame))

    def fire_and_forget(self, frame: Dict[str, Any]) -> None:
        loop = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._send_context_frame(frame))

    async def _send_context_frame(self, frame: Dict[str, Any]) -> None:
        ctx = _current_turn.get()
        if ctx is None:
            return
        state = self._turns.get(ctx.conversation_id)
        if state is None:
            return
        payload = dict(frame)
        payload.setdefault("turnId", ctx.turn_id)
        await self._send_frame(state.ws, payload)


def compute_backoff(attempt: int) -> float:
    return min(BACKOFF_START * (2 ** attempt), BACKOFF_MAX)


def _tool_available() -> bool:
    return _current_turn.get() is not None


def _tool_schema(name: str, description: str) -> dict:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {},
            "additionalProperties": True,
        },
    }


async def _host_tool_handler(tool_name: str, args: dict, **kwargs) -> str:
    ctx = _current_turn.get()
    if ctx is None:
        return json.dumps({"error": f"{tool_name} is only available during CoPod turns"})

    import aiohttp

    endpoint = f"{ctx.host_api_url}/internal/agent-host/{tool_name.replace('_', '-')}"
    payload = {"copodId": ctx.copod_id, **(args or {})}
    headers = {"Authorization": f"Bearer {ctx.host_callback_token}"}
    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.post(endpoint, json=payload) as resp:
                data = await resp.json(content_type=None)
                if resp.status >= 400:
                    return json.dumps({"error": data or f"HTTP {resp.status}", "status": resp.status})
                return json.dumps(data)
    except Exception as exc:
        logger.exception("CoPod host tool failed: %s", tool_name)
        return json.dumps({"error": str(exc)})


def _make_tool_handler(tool_name: str):
    async def _handler(args: dict, **kwargs) -> str:
        return await _host_tool_handler(tool_name, args, **kwargs)
    _handler.__name__ = tool_name
    return _handler


def _inject_turn_context(**kwargs):
    ctx = _current_turn.get()
    if ctx is None:
        return None
    payload = ctx.payload
    sections = []
    for label, key in (
        ("CoPod", "copod"),
        ("Visitor", "visitor"),
        ("Owner profile", "ownerProfile"),
        ("Owner facts", "ownerFacts"),
        ("Directives", "directives"),
        ("Claims", "claims"),
        ("Atom gates", "atomGates"),
        ("Channel context", "channelContext"),
    ):
        value = payload.get(key)
        if value in (None, [], {}, ""):
            continue
        sections.append(f"{label}:\n{json.dumps(value, ensure_ascii=False)}")
    if not sections:
        return None
    return {"context": "CoPod session context:\n\n" + "\n\n".join(sections)}


def _on_pre_tool_call(tool_name: str, args: dict, **kwargs):
    ctx = _current_turn.get()
    if ctx is None or tool_name not in HOST_API_TOOLS:
        return None
    tool_call_id = kwargs.get("tool_call_id") or f"tool-{int(time.time() * 1000)}"
    ctx.adapter.fire_and_forget(
        {
            "type": "tool.start",
            "id": str(tool_call_id),
            "name": tool_name,
            "args": args or {},
        }
    )
    return None


def _on_post_tool_call(tool_name: str, args: dict, result: str, **kwargs):
    ctx = _current_turn.get()
    if ctx is None or tool_name not in HOST_API_TOOLS:
        return None
    tool_call_id = kwargs.get("tool_call_id") or f"tool-{int(time.time() * 1000)}"
    is_error = False
    try:
        parsed = json.loads(result)
        is_error = isinstance(parsed, dict) and bool(parsed.get("error"))
    except Exception:
        parsed = result
    ctx.adapter.fire_and_forget(
        {
            "type": "tool.end",
            "id": str(tool_call_id),
            "name": tool_name,
            "result": parsed,
            "isError": is_error,
        }
    )
    return None


def check_requirements() -> bool:
    try:
        import aiohttp  # noqa: F401
        import websockets  # noqa: F401
    except Exception:
        return False
    return bool(os.getenv("COPOD_REGISTRATION_TOKEN", "").strip())


def validate_config(config) -> bool:
    extra = getattr(config, "extra", {}) or {}
    token = (os.getenv("COPOD_REGISTRATION_TOKEN") or extra.get("registration_token") or "").strip()
    return bool(token)


def is_connected(config) -> bool:
    return validate_config(config)


def _env_enablement() -> Optional[dict]:
    token = os.getenv("COPOD_REGISTRATION_TOKEN", "").strip()
    if not token:
        return None
    seed = {"registration_token": token}
    relay = os.getenv("COPOD_RELAY_URL", "").strip()
    if relay:
        seed["relay_url"] = relay
    host_api = os.getenv("COPOD_HOST_API_URL", "").strip()
    if host_api:
        seed["host_api_url"] = host_api
    offline = os.getenv("COPOD_OFFLINE_MESSAGE", "").strip()
    if offline:
        seed["offline_message"] = offline
    return seed


def register(ctx) -> None:
    for tool_name, description in HOST_TOOL_DESCRIPTIONS.items():
        ctx.register_tool(
            name=tool_name,
            toolset="copod",
            schema=_tool_schema(tool_name, description),
            handler=_make_tool_handler(tool_name),
            check_fn=_tool_available,
            is_async=True,
            emoji="🧩",
        )

    ctx.register_hook("pre_llm_call", _inject_turn_context)
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
    ctx.register_hook("post_tool_call", _on_post_tool_call)

    ctx.register_platform(
        name="copod",
        label="CoPod",
        adapter_factory=lambda cfg: CoPodAdapter(cfg),
        check_fn=check_requirements,
        validate_config=validate_config,
        is_connected=is_connected,
        required_env=["COPOD_REGISTRATION_TOKEN"],
        env_enablement_fn=_env_enablement,
        emoji="🫛",
        allow_update_command=False,
        pii_safe=False,
        platform_hint=(
            "You are responding to a visitor chatting through CoPod. Use the CoPod host tools "
            "when you need owner knowledge, approvals, artifacts, or configuration context."
        ),
        install_hint="Install via pip so Hermes gets plugin dependencies automatically.",
    )
