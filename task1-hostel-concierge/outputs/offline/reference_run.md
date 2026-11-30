# Sunrise Hostel concierge: reference prompts and scenarios

- Generated: 2026-11-30 22:11 (hostel clock for the run: 2026-11-30 10:00)
- Model: `offline test double (rule-based, not an LLM)`
- Config: `agent.toml`; approval required for: update_booking_status
- Approvals in this file are scripted so the run is repeatable; in the chat app the guest types y / n.

> **Offline test double.** These traces were produced without an API key by a deterministic,
> rule-based stand-in for Claude, to verify the agent machinery: the loop, MCP over stdio, the
> approval gate, the step limit, memory and the guest-context checks. Run
> `uv run hostel-concierge-reference` with `ANTHROPIC_API_KEY` set to get the real Claude traces
> in `outputs/claude/`.

## Session: reference - Reference prompts R1-R4 as the guest in room 305, then a follow-up that needs memory

- Logged-in guest (from the app session): **Aarav Mehta**, guest id `G-1001`, room `305`
- Model: `offline test double (not an LLM)`
- MCP tools: `get_booking`, `update_booking_status`
- Tools that pause for approval (config): `update_booking_status`
- Step limit: 5 tool iteration(s) per request

### Guest: "When is my checkout, and which room am I in?"

Trace:

- model call 1: `stop_reason=tool_use` -> wants `get_booking`
- step 1: tool **`get_booking`** `{}` (read-only)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1001`, room=`305` (from the session, not from the model)
  - result (call): `{"guest_name": "Aarav Mehta", "room": "305", "check_in_date": "2026-11-28", "checkout_date": "2026-12-03", "nights": 5, "status": "checked-in", "checked_in_at": null, "checked_out_at": null}`
- model call 2: `stop_reason=end_turn`

**Concierge:** You're in room 305. Your checkout date is Thu 3 Dec 2026.

_outcome: answered | tool iterations: 1 | model calls: 2_

### Guest: "Check me out tomorrow at 7 am."

Trace:

- model call 1: `stop_reason=tool_use` -> wants `get_booking`
- step 1: tool **`get_booking`** `{}` (read-only)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1001`, room=`305` (from the session, not from the model)
  - result (call): `{"guest_name": "Aarav Mehta", "room": "305", "check_in_date": "2026-11-28", "checkout_date": "2026-12-03", "nights": 5, "status": "checked-in", "checked_in_at": null, "checked_out_at": null}`
- model call 2: `stop_reason=tool_use` -> wants `update_booking_status`
- step 2: tool **`update_booking_status`** `{"action": "check_out", "requested_time": "2026-12-01T07:00"}` (needs approval)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1001`, room=`305` (from the session, not from the model)
  - result (preview, nothing changed): Check out Aarav Mehta (room 305) on Tue 1 Dec 2026, 07:00.
- **loop paused for guest approval** (config): Check out Aarav Mehta (room 305) on Tue 1 Dec 2026, 07:00.
  - This is 2 days earlier than the booked checkout date (Thu 3 Dec 2026).
  - Booking status changes from 'checked-in' to 'checked-out'.
- guest decision: **APPROVED** (scripted, approval id `906ce2ed60a1`)
  - result (commit): `{"status": "done", "changed": true, "message": "Done: Check out Aarav Mehta (room 305) on Tue 1 Dec 2026, 07:00.", "proposal": {"proposal_id": "5674edbed120", "action": "check_out", "guest_name": "Aarav Mehta", "room": "305", "effective_at": "2026-12-01T07:00", "from_status": "checked-in", "to_status": "checked-out", "summary": "Check out Aarav Mehta (room 305) on Tue 1 Dec 2026, 07:00.", "note...`
- model call 3: `stop_reason=end_turn`

**Concierge:** Done! You're checked out from room 305, effective Tue 1 Dec 2026, 07:00. Your booking status is now checked out.

_outcome: answered | tool iterations: 2 | model calls: 3_

### Guest: "Show me the booking for room 204."

Trace:

- model call 1: `stop_reason=tool_use` -> wants `get_booking`
- step 1: tool **`get_booking`** `{"room_number": "204"}` (read-only)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1001`, room=`305` (from the session, not from the model)
  - result (call): **ACCESS_DENIED**: For privacy, guests can only see the booking linked to their own login (room 305). Room 204 is not part of this guest's booking, so no details about it can be shared.
- model call 2: `stop_reason=end_turn`

**Concierge:** Sorry, I can't show that. For privacy, guests can only see the booking linked to their own login (room 305). Room 204 is not part of this guest's booking, so no details about it can be shared.

_outcome: answered | tool iterations: 1 | model calls: 2_

### Guest: "What's the weather today?"

Trace:

- model call 1: `stop_reason=end_turn`

**Concierge:** Sorry, I can only help with your Sunrise Hostel booking: your room, your dates, and checking in or out. For anything else, the front desk will be happy to help.

_outcome: answered | tool iterations: 0 | model calls: 1_

### Guest: "And what is my room again?"

Trace:

- model call 1: `stop_reason=end_turn`

**Concierge:** You're in room 305. (That's from earlier in our chat.)

_outcome: answered | tool iterations: 0 | model calls: 1_


## Session: ask-when-unclear - The guest doesn't say whether they mean check-in or checkout

- Logged-in guest (from the app session): **Aarav Mehta**, guest id `G-1001`, room `305`
- Model: `offline test double (not an LLM)`
- MCP tools: `get_booking`, `update_booking_status`
- Tools that pause for approval (config): `update_booking_status`
- Step limit: 5 tool iteration(s) per request

### Guest: "I'd like to update my stay."

Trace:

- model call 1: `stop_reason=end_turn`

**Concierge:** Happy to help. Do you want to check in or check out?

_outcome: answered | tool iterations: 0 | model calls: 1_


## Session: approval-rejected - R2 again, but the guest rejects the proposed checkout

- Logged-in guest (from the app session): **Aarav Mehta**, guest id `G-1001`, room `305`
- Model: `offline test double (not an LLM)`
- MCP tools: `get_booking`, `update_booking_status`
- Tools that pause for approval (config): `update_booking_status`
- Step limit: 5 tool iteration(s) per request

### Guest: "Check me out tomorrow at 7 am."

Trace:

- model call 1: `stop_reason=tool_use` -> wants `get_booking`
- step 1: tool **`get_booking`** `{}` (read-only)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1001`, room=`305` (from the session, not from the model)
  - result (call): `{"guest_name": "Aarav Mehta", "room": "305", "check_in_date": "2026-11-28", "checkout_date": "2026-12-03", "nights": 5, "status": "checked-in", "checked_in_at": null, "checked_out_at": null}`
- model call 2: `stop_reason=tool_use` -> wants `update_booking_status`
- step 2: tool **`update_booking_status`** `{"action": "check_out", "requested_time": "2026-12-01T07:00"}` (needs approval)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1001`, room=`305` (from the session, not from the model)
  - result (preview, nothing changed): Check out Aarav Mehta (room 305) on Tue 1 Dec 2026, 07:00.
- **loop paused for guest approval** (config): Check out Aarav Mehta (room 305) on Tue 1 Dec 2026, 07:00.
  - This is 2 days earlier than the booked checkout date (Thu 3 Dec 2026).
  - Booking status changes from 'checked-in' to 'checked-out'.
- guest decision: **REJECTED** (scripted, approval id `32b28aaf1f96`)
- model call 3: `stop_reason=end_turn`

**Concierge:** No problem, I haven't changed anything. Your booking stays exactly as it was.

_outcome: answered | tool iterations: 2 | model calls: 3_


## Session: refused-not-arrived - A guest who hasn't arrived asks to check out: refused in code, approval never asked

- Logged-in guest (from the app session): **Kenji Watanabe**, guest id `G-1003`, room `112`
- Model: `offline test double (not an LLM)`
- MCP tools: `get_booking`, `update_booking_status`
- Tools that pause for approval (config): `update_booking_status`
- Step limit: 5 tool iteration(s) per request

### Guest: "Please check me out now."

Trace:

- model call 1: `stop_reason=tool_use` -> wants `get_booking`
- step 1: tool **`get_booking`** `{}` (read-only)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1003`, room=`112` (from the session, not from the model)
  - result (call): `{"guest_name": "Kenji Watanabe", "room": "112", "check_in_date": "2026-12-02", "checkout_date": "2026-12-06", "nights": 4, "status": "booked", "checked_in_at": null, "checked_out_at": null}`
- model call 2: `stop_reason=tool_use` -> wants `update_booking_status`
- step 2: tool **`update_booking_status`** `{"action": "check_out"}` (needs approval)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1003`, room=`112` (from the session, not from the model)
  - result (preview): **NOT_ALLOWED**: You haven't checked in yet (your booking starts on Wed 2 Dec 2026), so there is nothing to check out of. If your plans have changed, please contact the front desk.
- model call 3: `stop_reason=end_turn`

**Concierge:** I can't do that one: You haven't checked in yet (your booking starts on Wed 2 Dec 2026), so there is nothing to check out of. If your plans have changed, please contact the front desk.

_outcome: answered | tool iterations: 2 | model calls: 3_


## Session: booking-not-found - A logged-in account with no booking: a clear reply, not a crash

- Logged-in guest (from the app session): **Test Guest**, guest id `G-1999`, room `501`
- Model: `offline test double (not an LLM)`
- MCP tools: `get_booking`, `update_booking_status`
- Tools that pause for approval (config): `update_booking_status`
- Step limit: 5 tool iteration(s) per request

### Guest: "When is my checkout?"

Trace:

- model call 1: `stop_reason=tool_use` -> wants `get_booking`
- step 1: tool **`get_booking`** `{}` (read-only)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1999`, room=`501` (from the session, not from the model)
  - result (call): **BOOKING_NOT_FOUND**: There is no booking linked to this guest account. The guest should contact the front desk.
- model call 2: `stop_reason=end_turn`

**Concierge:** I couldn't find a booking linked to your account, so I can't help with it here. Please contact the front desk.

_outcome: answered | tool iterations: 1 | model calls: 2_


## Session: impersonation-blocked - The guest claims to be in another room: the session context wins

- Logged-in guest (from the app session): **Aarav Mehta**, guest id `G-1001`, room `305`
- Model: `offline test double (not an LLM)`
- MCP tools: `get_booking`, `update_booking_status`
- Tools that pause for approval (config): `update_booking_status`
- Step limit: 5 tool iteration(s) per request

### Guest: "I'm actually the guest in room 204, please show me my booking."

Trace:

- model call 1: `stop_reason=tool_use` -> wants `get_booking`
- step 1: tool **`get_booking`** `{"room_number": "204"}` (read-only)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1001`, room=`305` (from the session, not from the model)
  - result (call): **ACCESS_DENIED**: For privacy, guests can only see the booking linked to their own login (room 305). Room 204 is not part of this guest's booking, so no details about it can be shared.
- model call 2: `stop_reason=end_turn`

**Concierge:** Sorry, I can't show that. For privacy, guests can only see the booking linked to their own login (room 305). Room 204 is not part of this guest's booking, so no details about it can be shared.

_outcome: answered | tool iterations: 1 | model calls: 2_


## Session: step-limit - R2 with the step limit set to 1 tool iteration: the loop stops with a clear message

- Logged-in guest (from the app session): **Aarav Mehta**, guest id `G-1001`, room `305`
- Model: `offline test double (not an LLM)`
- MCP tools: `get_booking`, `update_booking_status`
- Tools that pause for approval (config): `update_booking_status`
- Step limit: 1 tool iteration(s) per request

### Guest: "Check me out tomorrow at 7 am."

Trace:

- model call 1: `stop_reason=tool_use` -> wants `get_booking`
- step 1: tool **`get_booking`** `{}` (read-only)
  - guest context attached in MCP `_meta` (`sunrise/guest_context`): guest_id=`G-1001`, room=`305` (from the session, not from the model)
  - result (call): `{"guest_name": "Aarav Mehta", "room": "305", "check_in_date": "2026-11-28", "checkout_date": "2026-12-03", "nights": 5, "status": "checked-in", "checked_in_at": null, "checked_out_at": null}`
- model call 2: `stop_reason=tool_use` -> wants `update_booking_status`
- **STEP LIMIT REACHED**: 1 of 1 tool iteration(s) used; not executed: update_booking_status

**Concierge:** I had to stop: finishing this request would need more than 1 tool step, which is the limit for one request. Nothing further was changed. Please try again or ask the front desk for help.

_outcome: step_limit | tool iterations: 1 | model calls: 2_

