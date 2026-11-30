# Design note: Sunrise Hostel concierge

**Why an agent, not a chatbot.** A chatbot turns one message into one reply. Here Claude gets a goal
and two tools, and decides step by step: look up the booking, act on it, ask, or answer. It reads
each real result before deciding again. "Check me out tomorrow at 7 am" becomes a small plan it
carries out: read the booking, propose the checkout, wait for the guest, report. Because it changes
real state, its limits live in code, not in the prompt.

**Where the loop runs.** In the host process, in `ConciergeAgent.run_turn()` (`agent.py`). It does
not run in the model or in the MCP server. Each turn sends the fixed system prompt, the tools and
the session history to Claude. When Claude asks for a tool, the loop checks the step limit, calls the
tool through the MCP client, appends the result, and repeats until Claude replies in text. When
`max_tool_iterations` is reached, it stops with a clear message, marks the pending call "not
executed" and changes nothing.

**How approval is enforced in code.** `config/agent.toml [approval]` lists the tools that pause. For
those, the loop:

1. calls the tool in *preview* mode. The server checks the booking rules and returns a proposal
   without changing anything. An impossible action is refused here, and the guest is never asked.
2. pauses and shows the proposal for approve or reject.
3. on approval only, calls the tool again in *commit* mode with the approved `proposal_id`.

The server reads the same config and applies a change only when the approval matches the proposal
it recomputes. Even a host that skipped the gate couldn't change anything.

**Guest context (extra credit).** The app's `GuestContext(guest_id, room)` travels in the MCP
request's `_meta`, never in tool arguments. The schemas have no identity fields, and the host drops
undeclared arguments. `room_number` is only the room the guest asked about; it never selects whose
booking is read. In R3 the server compares 204 with the session room, 305, and returns
`ACCESS_DENIED`.
