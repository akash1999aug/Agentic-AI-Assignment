# NAGP Agentic-AI Assignment: Band 2 & 3.1

The brief is the NAGP document *Assignment Band 2 & 3.1* (not included in this repository). Both tasks
use **Claude** (Anthropic) as the model.

| Folder | What it is |
|---|---|
| [task1-hostel-concierge/](task1-hostel-concierge/) | **Task 1: Sunrise Hostel Concierge.** A Python agent with a hand-written tool-calling loop, tools served by an MCP server, a config-driven human approval enforced in code, a step limit, session memory, and app-supplied guest context (extra credit) |
| [task2-incident-response-n8n/](task2-incident-response-n8n/) | **Task 2: ShopNow Incident Routing.** An n8n workflow: Manual Trigger → PII redaction → severity/urgency enrichment → AI Agent with a Google Sheets Team Directory tool → rule-based validation → front-desk summary |

## Deliverables

### Task 1

| Deliverable | Where |
|---|---|
| Working code and README | [task1-hostel-concierge/README.md](task1-hostel-concierge/README.md) |
| Mock data file | [task1-hostel-concierge/data/bookings.json](task1-hostel-concierge/data/bookings.json) |
| Output for the reference prompts | `task1-hostel-concierge/outputs/claude/reference_run.md`: run `uv run hostel-concierge-reference` with your API key. A keyless run of the same scenarios (offline test double) is in [outputs/offline/reference_run.md](task1-hostel-concierge/outputs/offline/reference_run.md) |
| Design note (half a page) | [task1-hostel-concierge/DESIGN_NOTE.md](task1-hostel-concierge/DESIGN_NOTE.md) |
| Demo video (2-3 min): R1, R2 with approval, step limit | To record. The script is in the Task 1 README |

### Task 2

| Deliverable | Where |
|---|---|
| JSON export of the workflow | [task2-incident-response-n8n/workflow/ShopNow-Incident-Routing-Agent.json](task2-incident-response-n8n/workflow/ShopNow-Incident-Routing-Agent.json) |
| Team Directory sheet data | [task2-incident-response-n8n/data/team_directory.csv](task2-incident-response-n8n/data/team_directory.csv) |
| Short demo video | To record. The script is in the Task 2 README |

## Quick start

```powershell
# Task 1 (Python 3.11+, uv)
cd task1-hostel-concierge
uv sync
$env:ANTHROPIC_API_KEY = "sk-ant-..."
uv run hostel-concierge                  # chat as the guest in room 305
uv run hostel-concierge --max-steps 1    # step-limit demo
uv run pytest                            # 66 tests, no key needed

# Task 2 (n8n 2.49 + Node.js 24+)
cd task2-incident-response-n8n
node --test test/                        # 50 tests, no n8n or key needed
# then import workflow/ShopNow-Incident-Routing-Agent.json into n8n (see the Task 2 README)
```

## What still needs your accounts

- An **Anthropic API key**: for Task 1's real Claude runs and the demo, and for the n8n Anthropic credential.
- A **Google Sheets OAuth2 credential** in n8n, plus the "ShopNow Support Data" sheet created from the CSV.
- Recording the two **demo videos**.
