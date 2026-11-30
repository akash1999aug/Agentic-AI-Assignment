# Task 2: ShopNow Smart Incident Response Agent (n8n)

An n8n workflow that tells a ShopNow front-desk agent **which team should handle a production
incident, and what to do first**. The front desk enters what they know in plain language. The
workflow masks personal and secret data, derives severity and urgency, and lets an AI agent (Claude)
pick the team from the **Team Directory** Google Sheet. It then checks that decision with simple
rules and prints a short summary a non-engineer can act on.

**Deliverable:** [workflow/ShopNow-Incident-Routing-Agent.json](workflow/ShopNow-Incident-Routing-Agent.json)
(an n8n 2.49 workflow export). The demo video is recorded by you.

## Flow

```
Manual Trigger
  -> Incident Input           (Set: error_summary, specific_error, users_affected, minutes_since_start)
  -> Redact Sensitive Text    (Code: masks emails, phones, cards, long numbers, keys/tokens)      GUARDRAIL
  -> Enrich Context           (Code: severity_hint low/medium/high, urgency new/ongoing/prolonged)
  -> Incident Routing Agent   (AI Agent + Claude Opus 5.5 + "Team Directory" Google Sheets tool
                               + Structured Output Parser)
  -> Read Team Directory      (Google Sheets: the same tab, read again as ground truth)
  -> Validate Decision        (Code: team/contacts from the sheet, action fits severity, tone fits urgency)
  -> Front-Desk Summary       (Code: the plain-language answer)
```

## Requirement checklist

| Assignment step | Where |
|---|---|
| 1. Manual Trigger + `error_summary`, `specific_error`, `users_affected`, `minutes_since_start` | **When clicking 'Execute workflow'** → **Incident Input** |
| 2. Redact sensitive text (Code node): emails, phone numbers, long numbers and token-like strings | **Redact Sensitive Text** ([src/redact.js](src/redact.js)). It masks:<br>• emails, including non-ASCII and URL-encoded ones<br>• phone numbers in spaced, dashed, dotted and `+country` styles<br>• card numbers and IBANs<br>• other long numbers<br>• API keys, tokens and licence keys<br>• labelled secrets (`password is ...`, `PIN: ...`, `{"token": ...}`, `?code=...`)<br>Real dates and times, error codes, prices, versions, IP addresses, count ranges such as `500-1000` and ordinary URLs stay readable. Only the masked fields leave this node, and no later node reads the input node |
| 3. Context enrichment: `severity_hint`, `urgency` (own thresholds) | **Enrich Context** ([src/enrich.js](src/enrich.js)); thresholds below |
| 4. AI Agent with a Google Sheets tool on the Team Directory tab; clear tool description; system prompt as job description; incident details and derived values passed in | **Incident Routing Agent**, **Team Directory** (tool), **Claude Opus 5.5**, **Structured Output Parser** |
| 4.1 Google Sheet "ShopNow Support Data", tab **Team Directory** | [data/team_directory.csv](data/team_directory.csv): the assignment's 2 rows plus 6 more fictional teams |
| 5. Decision validation: first action vs severity; tone vs urgency | **Validate Decision** ([src/validate.js](src/validate.js)), simple rules (no second LLM) |
| 6. Human-readable final output (severity, team, extra team, on-call contact, escalation channel) | **Front-Desk Summary** ([src/format.js](src/format.js)) |
| Team and contacts come from the sheet, not from the model's imagination | The tool is mandatory in the prompt, **and** Validate re-reads the sheet and overwrites the team and contacts with the sheet's values. That includes any email address or `#channel` written inside the agent's sentences |
| Emails, phone numbers and long token-like strings never reach the agent | Redact runs before the agent; tests prove it for every sample |

## Thresholds (and why)

**severity_hint** starts from how many customers are affected. `users_affected` can be plain words
("a few", "dozens", "a few hundred", "everyone") or numbers ("about 120", "1 000", "2k"). Numbers
that are times ("in the last 30 minutes") are ignored. A number next to "customers" or "users" wins;
otherwise the largest number is used.

| Customers affected | Severity | Why |
|---|---|---|
| site-wide ("everyone", "site is down") or about **100+** | high | A large share of shoppers can't buy: real revenue and reputation impact |
| about **10-99**, or **unknown** | medium | A real pattern, not a one-off. Unknown means we don't assume it's small |
| **under 10** | low | Possibly a single-customer issue; worth a ticket, not a 3 a.m. page |

The level is then **raised one step** (up to high) when the symptoms hit a business-critical area:
payments or checkout, login or accounts, site availability (down, timeouts, 5xx errors), or customer
data and security. Those hurt every affected customer badly, so even a few reports matter.

**urgency** comes from `minutes_since_start`:

| Minutes since the first report | Urgency | Why |
|---|---|---|
| under 15 | new | The team may not know yet; calm, factual hand-off |
| 15-60 (or not given) | ongoing | It should already have an owner; be firm |
| over 60 | prolonged | Customers have waited too long; urgent, and apologise |

## Validation rules ([src/validate.js](src/validate.js))

1. The main team must exist in the sheet. If it doesn't, the incident goes to the catch-all team
   **Platform and site reliability**, with that team's standard first action. An extra team that
   isn't in the sheet, or is the same as the main team, is dropped.
2. The on-call contact and escalation channel are always taken from the sheet. Any difference from
   the agent's answer is reported. Email addresses or `#channels` that the agent writes inside its
   sentences must also be in the sheet. Otherwise they are replaced with the real contact of the
   team they refer to. When that is unclear and two teams are involved, a pointer to the contacts
   shown is used instead.
3. Severity is never below `severity_hint` and at most one level above it.
4. The first action must fit the severity:
   - **high:** page, call or escalate (or post or alert "now"); never "wait and see" or "don't page"
   - **medium:** post, email, message or notify the team; never "wait and see"
   - **low:** a ticket or email, with no paging

   If it doesn't fit, it is replaced with the standard action for that severity (the medium one says
   "within 15 minutes"). For high and medium it must also say where to escalate (the team's channel
   or on-call contact).
5. The tone must fit the urgency:
   - new → calm or firm (firm only, if severity is high)
   - ongoing → firm or urgent
   - prolonged → urgent, and the customer message apologises for the wait
6. The message for customers must not contain internal contacts. For high severity it must not play
   the problem down (for example "no worries" or "no need to worry"). Otherwise a standard message is
   used.

Anything adjusted is shown to the front desk ("⚠ Adjusted by the checks: ...").

## Example output (sample 1, the default input; Claude's sentences will be worded differently)

```
🔴 HIGH severity · ONGOING (35 min since the first report)

CONTACT:  Payments backend
   On-call:            payments-oncall@shopnow.example
   Escalation channel: #payments-oncall

DO THIS FIRST:  Page the Payments backend on-call now: post in #payments-oncall and email ...
HOW TO SOUND:  Firm: ask the team to confirm who owns it right now.
TELL CUSTOMERS:  "We know some card payments are failing and our team is working on it ..."
WHY:  Customers fail at the card payment step, which the Payments backend team owns.

✔ Team and contacts match the Team Directory · ✔ first action fits the severity · ✔ tone fits the urgency
🔒 1 email address, 1 phone number, 1 card number, 1 long number, 1 key, token or password removed from the report before the AI saw it.
```

The same facts are also returned as separate labelled fields (`Severity`, `Team to contact`,
`Do this first`, ...), so they read well in n8n's Table view too. The wording of "do this first",
"tell customers" and "why" comes from Claude, so it varies between runs.

## Setup

### 1. Run n8n 2.49

n8n 2.49 needs **Node.js 24 or newer** (Node 26 works). If you prefer n8n Cloud, skip to step 2. The
same steps apply there.

> **Keep your old n8n data separate.** n8n migrates its database when it starts, after which n8n 1.x
> can't open it. Point n8n 2.49 at its own data folder with `N8N_USER_FOLDER`, as below, so an existing
> `~/.n8n` (for example from n8n 1.102) is left untouched.

On Windows with Node 26, the install compiles one native module, a Kafka client that has no prebuilt
binary for Node 26 yet. That needs **Visual Studio Build Tools** (C++ workload) and a **short install
path**, because of Windows' 260-character path limit. This was tested on this machine: the install
takes about 20 minutes in a short folder, and fails with `MSB3491 ... exceeds the OS max path limit`
in a deeply nested one.

```powershell
mkdir C:\n8n249 ; cd C:\n8n249
npm install n8n@2.49.9                     # one-off; compiles the Kafka module on Node 26
$env:N8N_USER_FOLDER = "C:\n8n249\data"    # separate data folder (see the note above)
npx n8n start                              # open http://localhost:5678 and create the owner account
```

`npx n8n@2.49.9` without a local install also works when the npm cache path is short enough. If it
stops with the path-length error, use the steps above.

### 2. Create the Google Sheet

1. In Google Sheets, create a spreadsheet called **ShopNow Support Data**.
2. Rename the first tab to **Team Directory**.
3. Use **File → Import → Upload** and pick [data/team_directory.csv](data/team_directory.csv), with
   *Import location: Replace current sheet*. Row 1 must be the headers:
   `team, owns, typical_symptoms_reported, on_call_contact, escalation_channel`.

### 3. Credentials in n8n

- **Anthropic:** *Credentials → Add credential → Anthropic* → paste your API key.
- **Google Sheets:** *Credentials → Add credential → Google Sheets OAuth2 API*. Follow n8n's guide
  (create an OAuth client in Google Cloud, enable the Google Sheets and Google Drive APIs, and paste the
  redirect URL that n8n shows), then click *Sign in with Google*.

### 4. Import and connect

1. *Workflows → Add workflow → ⋯ → Import from File* → pick
   `workflow/ShopNow-Incident-Routing-Agent.json`.
2. Open **Claude Opus 5.5** → select your Anthropic credential.
3. Open **Team Directory** (the tool under the agent) and **Read Team Directory** → select the Google
   credential and choose the **ShopNow Support Data** document. The tab is already set to `Team Directory`.
4. Save, then click **Execute workflow**. Open **Front-Desk Summary** to read the answer.
5. To try other incidents, edit **Incident Input** with the values in
   [samples/incidents.md](samples/incidents.md).

### Model settings

The chat model node uses **`claude-opus-5-5`** with *Thinking Mode = Adaptive*, *Effort = Medium*,
*Maximum Number of Tokens = 16000* and 5-minute prompt caching. In n8n 2.49 the Anthropic node then
sends adaptive thinking and no sampling parameters (temperature / top_p / top_k), which Claude Opus
5.5 requires. Leave *Force Tool Call on First Iteration* off on the agent: Opus 5.5 rejects forced
tool choice. The system prompt already tells the agent to always call the directory tool.

## What was verified

- **Import:** the exported JSON imports cleanly into n8n 2.49.9 (`n8n import:workflow`), using a
  throwaway data folder.
- **End-to-end run in n8n 2.49.9 without keys:** every node succeeded. For this run, the two Google
  Sheets nodes were replaced by Code nodes serving the same CSV rows, and the Anthropic credential
  pointed at a local stub of the Messages API. n8n ran:
  - the redaction (5 items masked, `PAY-502` kept)
  - the enrichment (HIGH / ONGOING)
  - the agent, which called the Team Directory tool and then returned structured output through the
    parser
  - the validation (all checks passed)
  - the summary

  The requests n8n sent to the stub show `claude-opus-5-5` with `thinking: adaptive` and
  `output_config.effort`, and no sampling parameters. The prompt contained only redacted text.
- **Still to do with your accounts:** a run with the real Claude and your Google Sheet (step 3 and 4
  above).

### Reproduce the keyless run

The scripts in [tools/](tools/) let you repeat that check without keys:

- `stub-anthropic.mjs` is a local stand-in for the Messages API. It calls the Team Directory tool,
  then answers through `format_final_json_response`.
- `make-test-copy.mjs` builds a test copy of the workflow. It replaces the two Google Sheets nodes
  with Code nodes that serve the CSV rows, and attaches the stub credential.
- `read-execution.mjs` prints each node's result.

Run them from a scratch folder outside the repo:

```powershell
$repo = "<path to>\task2-incident-response-n8n"; $n8n = "<n8n install>\node_modules\n8n\bin\n8n"
$env:N8N_USER_FOLDER = "$PWD\n8n-test"            # throwaway n8n data
Start-Process node "$repo\tools\stub-anthropic.mjs"   # listens on 127.0.0.1:8787
'[{"id":"stubAnthropic001","name":"Anthropic (local stub)","type":"anthropicApi","data":{"apiKey":"stub","url":"http://127.0.0.1:8787"}}]' | Out-File creds.json -Encoding ascii
node "$repo\tools\make-test-copy.mjs" "$repo\workflow\ShopNow-Incident-Routing-Agent.json" "$repo\data\team_directory.csv" test-copy.json stubAnthropic001
node $n8n import:credentials --input=creds.json
node $n8n import:workflow --input=test-copy.json
node $n8n execute --id=shopnowE2ETest01 --rawOutput | Out-File execute-output.txt -Encoding utf8
node "$repo\tools\read-execution.mjs" execute-output.txt
```

## Tests (no n8n or API key needed)

```powershell
node --test test/          # 50 tests
node scripts/build-workflow.mjs   # rebuild the workflow JSON after editing src/*.js
```

- `redact` checks every PII type, plus error codes and dates staying readable.
- `enrich` checks every threshold boundary.
- `validate` checks each rule.
- `pipeline` chains the four Code nodes for all five samples, with the agent's answer simulated.
- `workflow` checks:
  - the JSON matches the sources
  - the connections are valid
  - the agent has its model, tool and parser
  - nothing reads the raw input after the guardrail

The Code nodes in the JSON are built from `src/`, so the tests cover exactly the code n8n runs.

## Recording the demo video (about 2-3 minutes)

Do one real run first, so the Anthropic and Google credentials are known to work.

1. **0:00** Show the canvas left to right (the sticky notes label the six steps) and the
   *Team Directory* tab of the Google Sheet.
2. **0:20** Open **Incident Input**: it contains an email, a phone number, a card number and a
   (fake) API key.
3. **0:35** *Execute workflow*. Open **Redact Sensitive Text**: everything sensitive is masked, but
   `PAY-502` is still readable.
4. **0:55** Open **Enrich Context**: `severity_hint: high` (about 120 customers, and payments is
   business-critical) and `urgency: ongoing` (35 minutes). Say the thresholds in one line.
5. **1:15** Open **Incident Routing Agent** → *Logs*: the agent called the **Team Directory** tool, and
   its structured answer.
6. **1:40** Open **Validate Decision** (the checks), then **Front-Desk Summary**. Point out that the
   contacts match the sheet row.
7. **2:10** *(Optional)* Paste sample 5 (whole site down, 75 min) and run it again: HIGH · PROLONGED,
   urgent tone, apology to customers.

## Files

```
workflow/ShopNow-Incident-Routing-Agent.json   the n8n export (deliverable)
data/team_directory.csv                        Team Directory tab contents
samples/incidents.md, incidents.json           5 sample incidents with expected results
src/*.js                                       the four Code nodes (source of truth)
scripts/build-workflow.mjs                     builds the workflow JSON from src/
test/*.test.mjs                                node --test suite
tools/*.mjs                                    keyless n8n run: stub Messages API, test copy, result reader
```

All names, email addresses, phone numbers, card numbers and keys in the samples are fictional test
values.
