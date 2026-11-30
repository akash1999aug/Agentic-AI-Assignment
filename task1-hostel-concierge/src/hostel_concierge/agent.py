"""The agent loop. It runs here, in the host process: not inside the model, not in the MCP server.

One guest message -> repeat { ask the model -> run the tool it picked -> feed the result back }
until the model answers in plain text, or the step limit is hit. Three guards are enforced in code:

  * step limit:   at most `max_tool_iterations` tool iterations per guest request
  * approval:     tools named in config [approval] pause the loop until the guest approves
  * identity:     the guest context rides in MCP `_meta`; the model's arguments can't set it
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import anthropic
import jsonschema

from .approval import PREVIEW_META, Approver
from .config import ApprovalPolicy
from .context import GuestContext
from .llm import ChatModel
from .mcp_client import HostelToolbox
from .memory import SessionMemory
from .tracing import TraceRecorder

Outcome = Literal["answered", "step_limit", "refused", "truncated", "error"]

STEP_LIMIT_MESSAGE = (
    "I had to stop: finishing this request would need more than {limit} tool step{plural}, which is the "
    "limit for one request. Nothing further was changed. Please try again or ask the front desk for help."
)
REFUSAL_MESSAGE = "I'm sorry, I can't help with that. I can help with your booking, check-in and checkout."
TRUNCATED_MESSAGE = "Sorry, my reply was cut off. Could you ask that again, maybe in a shorter way?"
MISSING_KEY_MESSAGE = (
    "I can't reach the AI service: the Anthropic API key is missing or invalid. "
    "Set ANTHROPIC_API_KEY (see the README), or start the app with --offline to try it without a key."
)


NO_ANSWER_MESSAGE = "Sorry, I don't have an answer for that."


def _fallback_reply(stop_reason: str | None) -> str:
    if stop_reason == "refusal":
        return REFUSAL_MESSAGE
    if stop_reason == "max_tokens":
        return TRUNCATED_MESSAGE
    return NO_ANSWER_MESSAGE


@dataclass(frozen=True)
class TurnResult:
    text: str
    outcome: Outcome
    tool_iterations: int
    model_calls: int


def _btype(block: Any) -> str | None:
    return block.get("type") if isinstance(block, dict) else getattr(block, "type", None)


def _battr(block: Any, name: str) -> Any:
    return block.get(name) if isinstance(block, dict) else getattr(block, name, None)


def tool_result_block(tool_use_id: str, text: str, *, is_error: bool = False) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}
    if is_error:
        block["is_error"] = True
    return block


def sanitize_arguments(arguments: dict[str, Any], schema: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Keep only the parameters the tool declares. Anything else (say a 'guest_id' the model made up) is dropped."""
    allowed = set((schema or {}).get("properties", {}))
    kept = {key: value for key, value in arguments.items() if key in allowed}
    dropped = sorted(key for key in arguments if key not in allowed)
    return kept, dropped


def validate_arguments(arguments: dict[str, Any], schema: dict[str, Any]) -> str | None:
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(arguments))
    if not errors:
        return None
    return "; ".join(error.message for error in errors[:3])


def describe_model_error(exc: Exception, model_name: str) -> str:
    """A clear, guest-safe message for every way a model call can fail (most specific first)."""
    if isinstance(exc, anthropic.AuthenticationError):
        return MISSING_KEY_MESSAGE
    if isinstance(exc, TypeError) and "authentication" in str(exc).lower():
        return MISSING_KEY_MESSAGE  # the SDK raises this before sending when no credential is set at all
    if isinstance(exc, anthropic.PermissionDeniedError):
        return f"The Anthropic API key isn't allowed to use the model '{model_name}'."
    if isinstance(exc, anthropic.NotFoundError):
        return f"The model '{model_name}' wasn't found. Check [agent] model in config/agent.toml."
    if isinstance(exc, anthropic.RateLimitError):
        return "The AI service is busy right now (rate limit). Please try again in a minute."
    if isinstance(exc, anthropic.BadRequestError):
        return f"The AI service rejected the request: {exc.message}"
    if isinstance(exc, anthropic.APIStatusError):
        return f"The AI service had a problem (HTTP {exc.status_code}). Please try again shortly."
    if isinstance(exc, anthropic.APITimeoutError):
        return "The AI service took too long to answer. Please try again."
    if isinstance(exc, anthropic.APIConnectionError):
        return "I couldn't connect to the AI service. Check the internet connection and try again."
    if isinstance(exc, anthropic.AnthropicError):
        return (
            f"The AI service could not be used: {exc}. Set ANTHROPIC_API_KEY (see the README), "
            "or start the app with --offline."
        )
    return f"Something went wrong while talking to the AI service ({type(exc).__name__}). Please try again."


class ConciergeAgent:
    def __init__(
        self,
        *,
        model: ChatModel,
        toolbox: HostelToolbox,
        guest: GuestContext,
        policy: ApprovalPolicy,
        approver: Approver,
        system_prompt: str,
        max_tool_iterations: int,
        tracer: TraceRecorder | None = None,
        memory: SessionMemory | None = None,
    ) -> None:
        self.model = model
        self.toolbox = toolbox
        self.guest = guest
        self.policy = policy
        self.approver = approver
        self.system_prompt = system_prompt  # frozen for the session
        self.tools = toolbox.claude_tools()  # frozen for the session
        self.max_tool_iterations = max_tool_iterations
        self.trace = tracer or TraceRecorder()
        self.memory = memory or SessionMemory()
        # Belt and braces: even odd stop reasons can't make the loop spin forever.
        self._max_model_calls = max_tool_iterations + 3

        # Fail closed on a misspelt approval list: a tool name the server doesn't have would
        # otherwise silently leave the real tool unguarded.
        unknown = sorted(policy.require_approval - set(toolbox.tool_names))
        if unknown:
            raise ValueError(
                f"config [approval] require_approval names tool(s) the MCP server does not have: {', '.join(unknown)}. "
                f"Available tools: {', '.join(toolbox.tool_names)}."
            )
        # Tools that can change data but are not set to pause (shown as a warning by the CLI).
        self.unguarded_tools = [
            name for name in toolbox.tool_names if not toolbox.is_read_only(name) and not policy.requires_approval(name)
        ]

    async def run_turn(self, user_text: str) -> TurnResult:
        self.memory.add_user_text(user_text)
        self.trace.user(user_text)
        tool_iterations = 0
        model_calls = 0

        while True:
            if model_calls >= self._max_model_calls:
                return self._stop_with_limit([], tool_iterations, model_calls)
            try:
                response = await self.model.create(
                    system=self.system_prompt, tools=self.tools, messages=self.memory.messages
                )
            except Exception as exc:  # noqa: BLE001 - every failure becomes a clear reply
                message = describe_model_error(exc, self.model.name)
                self.trace.error(where="model", message=message, detail=repr(exc))
                self.memory.add_assistant([{"type": "text", "text": message}])
                return self._finish(message, "error", tool_iterations, model_calls)

            model_calls += 1
            stop_reason = response.stop_reason
            # Keep every block exactly as returned (thinking blocks included), except empty text blocks,
            # which the API would reject when this history is sent back. A reply with nothing to show
            # is stored as the text the guest will see.
            content = [b for b in response.content if not (_btype(b) == "text" and not str(_battr(b, "text") or "").strip())]
            if not any(_btype(b) in ("text", "tool_use") for b in content):
                content.append({"type": "text", "text": _fallback_reply(stop_reason)})
            self.memory.add_assistant(content)
            self.trace.model_response(call_no=model_calls, response=response)
            tool_uses = [block for block in content if _btype(block) == "tool_use"]

            if stop_reason == "refusal":
                self._close_unanswered(tool_uses, "NOT_EXECUTED: the model's turn ended in a refusal.", REFUSAL_MESSAGE)
                return self._finish(REFUSAL_MESSAGE, "refused", tool_iterations, model_calls)
            if stop_reason == "max_tokens":
                self._close_unanswered(tool_uses, "NOT_EXECUTED: the model's reply was cut off (max_tokens).", TRUNCATED_MESSAGE)
                return self._finish(TRUNCATED_MESSAGE, "truncated", tool_iterations, model_calls)
            if stop_reason == "pause_turn":
                continue
            if stop_reason != "tool_use" or not tool_uses:
                text = "\n".join(_battr(b, "text") for b in content if _btype(b) == "text").strip()
                text = text or NO_ANSWER_MESSAGE
                self._close_unanswered(tool_uses, "NOT_EXECUTED: the model ended its turn.", text)
                return self._finish(text, "answered", tool_iterations, model_calls)

            # The model wants to use a tool. Enforce the step limit before running anything.
            if tool_iterations >= self.max_tool_iterations:
                return self._stop_with_limit(tool_uses, tool_iterations, model_calls)

            tool_iterations += 1
            results = [await self._run_tool(block, tool_iterations) for block in tool_uses]
            self.memory.add_tool_results(results)

    # -- tools ------------------------------------------------------------------------------------

    async def _run_tool(self, block: Any, iteration: int) -> dict[str, Any]:
        """Run one tool call. Never raises: every tool_use must get a tool_result, or the history breaks."""
        try:
            return await self._run_tool_unchecked(block, iteration)
        except Exception as exc:  # noqa: BLE001
            reason = (
                f"TOOL_ERROR: Something went wrong while running this step ({type(exc).__name__}). "
                "Please try again, or contact the front desk."
            )
            self.trace.error(where="tool", message=reason, detail=repr(exc))
            return tool_result_block(str(_battr(block, "id")), reason, is_error=True)

    async def _run_tool_unchecked(self, block: Any, iteration: int) -> dict[str, Any]:
        name = str(_battr(block, "name"))
        tool_use_id = str(_battr(block, "id"))
        raw_arguments = dict(_battr(block, "input") or {})
        needs_approval = self.policy.requires_approval(name)
        self.trace.tool_call(
            iteration=iteration,
            name=name,
            arguments=raw_arguments,
            read_only=self.toolbox.is_read_only(name),
            needs_approval=needs_approval,
        )

        schema = self.toolbox.schema_for(name)
        if schema is None:
            reason = f"UNKNOWN_TOOL: '{name}' is not one of the available tools ({', '.join(self.toolbox.tool_names)})."
            self.trace.guard(name=name, reason=reason)
            return tool_result_block(tool_use_id, reason, is_error=True)

        arguments, dropped = sanitize_arguments(raw_arguments, schema)
        if dropped:
            self.trace.args_dropped(name=name, dropped=dropped)
        problem = validate_arguments(arguments, schema)
        if problem:
            reason = f"INVALID_ARGUMENTS: {problem}"
            self.trace.guard(name=name, reason=reason)
            return tool_result_block(tool_use_id, reason, is_error=True)

        meta = self.guest.to_meta()  # identity travels out of band, never in the arguments
        self.trace.context_attached(guest=self.guest)

        if not needs_approval:
            outcome = await self.toolbox.call(name, arguments, meta)
            self.trace.tool_result(name=name, phase="call", outcome=outcome)
            return tool_result_block(tool_use_id, outcome.text, is_error=outcome.is_error)

        # Approval gate (config-driven). 1) preview: the server validates and describes, changes nothing.
        preview = await self.toolbox.call(name, arguments, {**meta, **PREVIEW_META})
        self.trace.tool_result(name=name, phase="preview", outcome=preview)
        if preview.is_error:
            # The action doesn't fit the booking (or the request is invalid): refuse without asking the guest.
            return tool_result_block(tool_use_id, preview.text, is_error=True)
        proposal = (preview.structured or {}).get("proposal")
        if not isinstance(proposal, dict) or not proposal.get("proposal_id"):
            reason = "APPROVAL_FLOW_ERROR: The booking system returned no proposal to approve. Nothing was changed."
            self.trace.guard(name=name, reason=reason)
            return tool_result_block(tool_use_id, reason, is_error=True)

        # 2) pause and ask the guest.
        self.trace.approval_requested(name=name, proposal=proposal)
        try:
            decision = await self.approver.ask(proposal, self.guest)
        except Exception as exc:  # noqa: BLE001 - no decision means no change
            reason = "APPROVAL_UNAVAILABLE: The guest's decision could not be collected, so nothing was changed."
            self.trace.error(where="approval", message=reason, detail=repr(exc))
            return tool_result_block(tool_use_id, reason, is_error=True)
        self.trace.approval_decision(decision=decision)
        if not decision.approved:
            return tool_result_block(
                tool_use_id,
                f"REJECTED_BY_GUEST: The guest rejected the proposed action ({proposal.get('summary', '')}). "
                "Nothing was changed.",
            )

        # 3) commit, with the approval bound to this exact proposal.
        outcome = await self.toolbox.call(name, arguments, {**meta, **decision.commit_meta(proposal["proposal_id"])})
        self.trace.tool_result(name=name, phase="commit", outcome=outcome)
        return tool_result_block(tool_use_id, outcome.text, is_error=outcome.is_error)

    # -- endings ----------------------------------------------------------------------------------

    def _close_unanswered(self, tool_uses: list[Any], reason: str, reply: str | None = None) -> None:
        """Every tool_use needs a tool_result, or the next request is invalid. Append, never edit.

        When something was closed, the reply the guest saw is appended too, so user and assistant
        turns keep alternating.
        """
        if tool_uses:
            self.memory.add_tool_results([tool_result_block(str(_battr(b, "id")), reason, is_error=True) for b in tool_uses])
            if reply:
                self.memory.add_assistant([{"type": "text", "text": reply}])

    def _stop_with_limit(self, tool_uses: list[Any], tool_iterations: int, model_calls: int) -> TurnResult:
        limit = self.max_tool_iterations
        self._close_unanswered(
            tool_uses, f"NOT_EXECUTED: step limit of {limit} tool iteration(s) reached for this request."
        )
        self.trace.step_limit(limit=limit, pending=[str(_battr(b, "name")) for b in tool_uses])
        message = STEP_LIMIT_MESSAGE.format(limit=limit, plural="" if limit == 1 else "s")
        self.memory.add_assistant([{"type": "text", "text": message}])
        return self._finish(message, "step_limit", tool_iterations, model_calls)

    def _finish(self, text: str, outcome: Outcome, tool_iterations: int, model_calls: int) -> TurnResult:
        self.trace.assistant_reply(text=text, outcome=outcome, tool_iterations=tool_iterations, model_calls=model_calls)
        return TurnResult(text=text, outcome=outcome, tool_iterations=tool_iterations, model_calls=model_calls)
