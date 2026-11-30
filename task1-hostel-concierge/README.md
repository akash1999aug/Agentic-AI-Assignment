# Task 1: Sunrise Hostel Concierge Agent

A single AI agent that helps a logged-in guest of the (fictional) Sunrise Hostel with their booking,
check-in and checkout. It uses Claude through the Anthropic API. The parts the assignment grades are
all written out in this repository:

- the tool-calling loop (`agent.py`)
- tools served over MCP (`mcp_server.py`)
- a config-driven human-approval gate that is enforced in code
- a step limit
- session memory
- a guest context passed from the app that neither the model nor the guest can override

See [DESIGN_NOTE.md](DESIGN_NOTE.md) for the half-page design note.

## How it fits together

```
 Guest (terminal)            Agent host: one Python process                  MCP server: subprocess over stdio
 ----------------            ------------------------------                  ---------------------------------
 types a message ---------> cli.py -> agent.py  run_turn()  (THE LOOP)       mcp_server.py (exactly two tools)
                               1. Claude <- system + tools + full history       get_booking            read-only
                               2. tool_use?  -> step-limit check                update_booking_status  needs approval
                               3. tool needs approval (config)?
                                    preview  ---------------------------------> validates, describes, changes nothing
 approve / reject <-- panel  ---    pause: ask the guest
                                    commit + proposal_id ---------------------> applies only a matching approval
                               4. every call carries the guest context in MCP _meta (never in the arguments)
                               5. results -> memory.py -> back to 1
```

## Requirement checklist

| Assignment requirement | Where it is |
|---|---|
| MCP server with exactly two types of tool: basic (read-only) and approval-required | `mcp_server.py`: `get_booking` (`read_only_hint`), `update_booking_status` (`destructive_hint`) |
| The agent connects to them as an MCP client | `mcp_client.py`: `mcp.Client` spawns the server over stdio and lists and calls the tools |
| Agent loop with a step limit and a clear stop message | `agent.py` `run_turn()`; `[agent] max_tool_iterations` in `config/agent.toml`; `--max-steps` |
| Human approval enforced in code, decided by config | `[approval] require_approval`; the gate in `agent.py` (preview, pause, commit); the server refuses to commit without a matching approval |
| Short-term memory (session message history) | `memory.py`: append-only history, sent on every model call |
| Look up a booking (no approval) | `get_booking` |
| Request check-in or checkout; show the proposal; wait for approve/reject; refuse actions that don't fit | `update_booking_status` + `bookings.check_transition()`; approval panel in the terminal |
| Ask when unclear | The system prompt and the tool description tell Claude to ask. The tool's `action` parameter is required, so a call can't leave it out, and any guessed action still goes to the approval panel. The scenario `ask-when-unclear` shows the flow with the offline stand-in |
| Handle errors (booking not found, invalid request) | Server error codes (`BOOKING_NOT_FOUND`, `NOT_ALLOWED`, `INVALID_TIME`, ...); `describe_model_error()`; `TOOL_UNAVAILABLE` |
| Stay in scope | System prompt; R4 |
| Remember the chat | Follow-up "And what is my room again?" |
| **Extra credit:** guest id and room passed from the app as a context object | `context.py` `GuestContext` goes into MCP `_meta` on every call. Tool schemas have no identity fields, and the host drops any argument a tool doesn't declare. `get_booking`'s optional `room_number` is only the room the guest *asked about*: the server compares it with the session room and refuses a mismatch. It never decides whose booking is read. R3 is blocked by this check (`ACCESS_DENIED`) |

## Setup

You need Python 3.11+ and [uv](https://docs.astral.sh/uv/) (or plain `pip`).

```powershell
cd task1-hostel-concierge
uv sync                                   # creates .venv and installs anthropic, mcp, rich, pytest
Copy-Item .env.example .env               # then put your key in .env, or:
$env:ANTHROPIC_API_KEY = "sk-ant-..."     # (bash: export ANTHROPIC_API_KEY=sk-ant-...)
```

If you don't use uv: `python -m venv .venv`, activate it, then `pip install -e . pytest`. Run the same
commands below without `uv run`.

**Windows: keep the folder path short.** The `anthropic` package has very long file names. If the path
to `task1-hostel-concierge` is longer than about 95 characters and Windows long paths are off, `uv sync`
still succeeds, but Python then fails with `ModuleNotFoundError: No module named 'anthropic.types.beta…'`.
Clone to a short folder such as `C:\src\Agentic-AI-Assignment`, or
[turn on long paths](https://learn.microsoft.com/windows/win32/fileio/maximum-file-path-limitation).

## Run it

```powershell
uv run hostel-concierge                      # chat as Aarav Mehta, room 305 (the reference guest)
uv run hostel-concierge --max-steps 1        # the step limit stops "Check me out tomorrow at 7 am."
uv run hostel-concierge --guest G-1003       # a guest who hasn't arrived yet
uv run hostel-concierge --guest G-1999 --room 501   # a logged-in account with no booking
uv run hostel-concierge --offline            # no API key: deterministic test double instead of Claude
uv run hostel-concierge-reference            # run R1-R4 + extra scenarios, save traces to outputs/claude/
```

In the chat, `/whoami` shows the session, `/history` shows the memory, and `/quit` exits. When the
loop pauses for approval, type `y` (or `yes` / `approve`) to approve, or `n` to reject. Any other
answer is asked again. After three unclear answers, or on Ctrl+C, it counts as a reject.

Without a key, `hostel-concierge` explains that `ANTHROPIC_API_KEY` is missing.
`hostel-concierge-reference` refuses to write `outputs/claude/` if every turn failed.

### Mock guests ([data/bookings.json](data/bookings.json))

| Guest id | Name | Room | Check-in | Checkout | Status |
|---|---|---|---|---|---|
| G-1001 | Aarav Mehta | 305 | 2026-11-28 | 2026-12-03 | checked-in (the reference guest) |
| G-1002 | Sofia Lindqvist | 204 | 2026-11-29 | 2026-12-02 | checked-in (R3 asks for this room) |
| G-1003 | Kenji Watanabe | 112 | 2026-12-02 | 2026-12-06 | booked (not yet arrived) |
| G-1004 | Maria Okafor | 410 | 2026-11-24 | 2026-11-29 | checked-out |
| G-1005 | Liam O'Brien | 118 | 2026-11-30 | 2026-12-04 | booked (arrives today) |

The hostel clock is fixed at `2026-11-30T10:00` (`[clock] now` in the config), so "tomorrow at 7 am"
always means 1 Dec and the demo is repeatable. Set it to `""` to use the real clock. Changes
(check-in/checkout) live in the server process, which is one per chat session, so every session
starts from the mock file again.

A simplification for the mock: an approved checkout for a later time (as in R2) is recorded straight
away as `checked-out`, with that time as `checked_out_at`. A "now" request is approved as "now", so it
still matches when the guest answers after the minute has changed.

## Configuration ([config/agent.toml](config/agent.toml))

| Key | Default | Meaning |
|---|---|---|
| `[agent] model` | `claude-opus-5-5` | Claude model id (`--model` or `ANTHROPIC_MODEL` overrides it) |
| `[agent] effort` | `medium` | How much Claude Opus 5.5 thinks (`low` ... `max`) |
| `[agent] max_tool_iterations` | `5` | **Step limit** per guest request |
| `[agent] show_thinking` | `true` | Ask for summarised thinking and show it, dimmed, in the trace |
| `[agent] refusal_fallback` | `true` | If Claude's safety classifiers decline a request, the API retries it on a fallback model (beta `server-side-fallback-2026-07-01`). Set to `false` to turn it off |
| `[approval] require_approval` | `["update_booking_status"]` | **Which tools pause for the guest's approval.** Read by both the host and the MCP server. A name the server doesn't have stops the app with an error, so a typo can't silently remove the pause. A data-changing tool left off the list gets a warning in the banner |
| `[clock] now` | `2026-11-30T10:00` | Fixed hostel time for demos; `""` = real time |

The Claude request uses adaptive thinking, an explicit effort, top-level prompt caching, and
`tool_choice` `auto` with parallel tool use turned off (one tool call per step). It sends no
sampling parameters. The system prompt and the tool list are fixed for the whole session and the
history is append-only. Opus 5.5 needs this to accept its own thinking blocks being passed back, and
it keeps the prompt cache warm.

## Outputs for the reference prompts

- [outputs/offline/reference_run.md](outputs/offline/reference_run.md): traces for R1-R4 and the extra
  scenarios, produced **without an API key** by the offline test double (see below). They show the
  machinery: MCP calls, the `_meta` context, the approval pause, the step-limit stop and memory.
- `outputs/claude/reference_run.md`: run `uv run hostel-concierge-reference` with your key set to
  produce the same file with real Claude responses. A `.jsonl` file with every trace event is written
  next to each Markdown file.

Scenarios: R1 (read tool), R2 approved (approval flow), R3 (blocked by the context), R4 (out of
scope), a memory follow-up, an unclear request, R2 rejected, a not-arrived guest asking to check out
(refused, never sent for approval), booking not found, an impersonation attempt, and R2 with the step
limit set to 1.

## The offline test double (`--offline`)

`offline_model.py` is a small **rule-based** stand-in for Claude. It is not an LLM. It reads the
conversation and returns real `anthropic` `BetaMessage` objects (text or one `tool_use` block), so the
loop, the MCP server, the approval gate, the step limit and memory run exactly as they do with
Claude. It exists so everything can be tested and tried without an API key. It only understands the
assignment's kinds of requests; use Claude for real conversations and for the demo video.

## Tests

```powershell
uv run pytest
```

There are 66 tests, none of which need an API key:

- **Rules:** check-in/checkout transition rules and time parsing.
- **MCP server:** exercised through a real MCP client: exactly two tools with the right hints, context
  from `_meta`, `ACCESS_DENIED`, `NO_SESSION`, `BOOKING_NOT_FOUND`, preview-never-changes, and
  commit-needs-the-matching-proposal.
- **Agent loop:** run with a scripted fake model. It covers:
  - the step limit, with valid history afterwards
  - approve, reject, and refused-without-asking
  - identity arguments from the model being dropped
  - unknown tools and bad arguments
  - model failures
  - memory
  - the config deciding what pauses
  - the server still refusing when a host skips the gate
  - a failing approver, a refused turn and the missing-key message, all leaving a valid history
  - a misspelt approval list
  - a "now" approval that crosses a minute boundary
  - an empty model reply, which is stored as a fallback line the API accepts
- **Offline stand-in:** phrasings beyond the reference prompts: unclear requests, off-topic questions,
  follow-ups, status questions ("Am I checked in?"), and an impossible date, which the booking system rejects.
- **Reference runner:** unknown `--only` names are refused, and a run where every turn fails (for
  example, no API key) saves nothing, so earlier traces stay as they were. Output sent to the null
  device (`> NUL` on Windows) works too.
- **Claude adapter:** run against a mocked HTTP transport, checking the exact request body (thinking,
  effort, fallbacks, tools, `tool_choice`, no sampling parameters) and the second request (the
  unchanged thinking block and the `tool_result`).
- **CLI end to end:** the real CLI and the MCP server subprocess, with keystrokes piped in, including
  a byte-order mark and text that looks like formatting codes.

## Recording the demo video (2-3 minutes)

Do a dry run with your key first. The banner must say `Model: Claude (claude-opus-5-5)`, not
`OFFLINE`.

1. **0:00** Show `config/agent.toml`: `max_tool_iterations` and `[approval] require_approval`.
2. **0:15** Run `uv run hostel-concierge`. Ask **R1** "When is my checkout, and which room am I in?"
   Point at the trace: the `get_booking` call, and the guest context in `_meta` coming from the
   session, not from the model.
3. **0:45** Ask **R2** "Check me out tomorrow at 7 am." The loop pauses and shows the exact proposal.
   Type `y`. Say: preview (nothing changed), then pause for the guest, then commit with the approved
   proposal id.
4. **1:30** *(Optional)* Ask **R3** "Show me the booking for room 204." It is blocked by the context
   check (`ACCESS_DENIED` in the trace). Ask **R4** "What's the weather today?" It is declined.
5. **2:00** Type `/quit`. Run `uv run hostel-concierge --max-steps 1` and ask R2 again. The loop stops
   after one tool step with a clear message, and nothing changes. Say that the limit is per request
   and was lowered for the demo; the default is 5. If Claude ever skips the lookup and goes straight
   to the checkout, use `--max-steps 0`, which stops before any tool runs.

## Project layout

```
config/agent.toml        one config for host and server (model, step limit, approval list, clock)
data/bookings.json       mock guests and bookings
src/hostel_concierge/
  agent.py               the loop: step limit, approval gate, context injection, error handling
  mcp_server.py          MCP server with exactly two tools; rules enforced server-side
  mcp_client.py          MCP client (stdio), tool schema conversion
  bookings.py            booking model and check-in/checkout rules
  context.py             GuestContext and the _meta keys
  approval.py            approval decisions and their _meta form; console and scripted approvers
  config.py              settings, including ApprovalPolicy (which tools pause)
  memory.py              session history (append-only)
  llm.py                 Claude adapter (Anthropic SDK)
  offline_model.py       deterministic test double (no key needed)
  prompts.py             system prompt (built once per session)
  tracing.py             live trace + Markdown/JSONL export
  session.py             simulated login + session wiring
  cli.py                 terminal chat
  reference_run.py       runs the reference prompts and saves the traces
tests/                   66 tests, no API key needed
outputs/                 saved traces
```
