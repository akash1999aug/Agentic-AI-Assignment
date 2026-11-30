// Builds workflow/ShopNow-Incident-Routing-Agent.json (an n8n 2.x workflow export) from src/*.js.
// The Code nodes' JavaScript lives in src/ (unit-tested in test/) and is inlined here, so the
// exported workflow always contains exactly the tested code.   Run:  node scripts/build-workflow.mjs
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
// Normalise line endings so the export is identical on Windows (CRLF checkouts) and elsewhere.
const code = (file) => readFileSync(path.join(ROOT, 'src', file), 'utf8').replace(/\r\n/g, '\n');
const sample = JSON.parse(readFileSync(path.join(ROOT, 'samples', 'incidents.json'), 'utf8'))[0].input;

export const NAMES = {
  trigger: "When clicking 'Execute workflow'",
  input: 'Incident Input',
  redact: 'Redact Sensitive Text',
  enrich: 'Enrich Context',
  agent: 'Incident Routing Agent',
  model: 'Claude Opus 5.5',
  tool: 'Team Directory',
  parser: 'Structured Output Parser',
  readDirectory: 'Read Team Directory',
  validate: 'Validate Decision',
  format: 'Front-Desk Summary',
};

const SYSTEM_MESSAGE = `You are ShopNow's Incident Routing Agent. You help the front-desk customer support team (who are not engineers) decide which engineering team should handle a production incident and what they should do first.

How to decide:
1. Always call the "Team Directory" tool first. It lists every team with what it owns, the symptoms customers typically report, its on-call contact and its escalation channel. Never answer from memory.
2. Compare the reported symptoms with "owns" and "typical_symptoms_reported". Choose exactly ONE primary team. Add a secondary team only when the symptoms clearly involve a second team too (for example the whole site is slow AND payments fail); otherwise leave secondary_team empty. If no team clearly fits, choose "Platform and site reliability" (the catch-all) and say why.
3. Copy the team name, on_call_contact and escalation_channel exactly as they appear in the directory. Never invent or change a team, an email address or a channel.
4. Severity: start from severity_hint. You may raise it by one level if the details clearly justify it (say why); never lower it.
5. First action, by severity:
   - high: page the on-call engineer now through the escalation channel and email; don't wait for more reports.
   - medium: post in the escalation channel and email the on-call contact within 15 minutes.
   - low: raise a ticket or email the on-call contact; nobody needs to be paged. Escalate if more reports arrive.
6. Tone, by urgency: new = calm and factual (but firm if severity is high); ongoing = firm, ask for a clear owner; prolonged = urgent, say how long it has been going on and apologise to customers.
7. Write for a non-technical reader: short, plain sentences, no jargon, no guesses about the technical root cause. Give one clear recommendation, not a list of options. The customer message is for customers: never put internal email addresses or #channels in it.
8. The incident text has already been cleaned: placeholders such as [EMAIL], [PHONE], [CARD], [NUMBER] and [SECRET] replace private data. Never try to guess the hidden values.

Return your answer in the required JSON format.`;

const PROMPT = `=A front-desk agent reported this production incident. Personal and secret details were already replaced with placeholders such as [EMAIL] or [CARD].

What has been reported: {{ $json.error_summary }}
Exact error customers see: {{ $json.specific_error || 'not given' }}
Customers affected (front-desk estimate): {{ $json.users_affected || 'not given' }}{{ $json.users_affected_estimate !== null ? ' (about ' + $json.users_affected_estimate + ')' : '' }}{{ $json.site_wide ? ', site-wide' : '' }}
Minutes since the first report: {{ $json.minutes_since_start ?? 'not given' }}

Derived context:
- severity_hint: {{ $json.severity_hint }} ({{ $json.severity_reason }})
- urgency: {{ $json.urgency }} ({{ $json.urgency_reason }})

Which team should handle this incident, and what should the front desk do first?`;

const TOOL_DESCRIPTION =
  "ShopNow's Team Directory (Google Sheet). Returns every engineering team as a row with: team, owns, " +
  'typical_symptoms_reported, on_call_contact, escalation_channel. Call this first for every incident, before ' +
  'recommending anything; it needs no input. Choose teams and copy contacts only from these rows.';

const OUTPUT_SCHEMA = {
  type: 'object',
  properties: {
    primary_team: { type: 'string', description: 'Team name copied exactly from the Team Directory' },
    primary_on_call_contact: { type: 'string', description: "That team's on_call_contact, copied exactly" },
    primary_escalation_channel: { type: 'string', description: "That team's escalation_channel, copied exactly" },
    secondary_team: {
      type: 'string',
      description: 'A second team from the directory only if it is clearly needed, otherwise an empty string',
    },
    severity: { type: 'string', enum: ['low', 'medium', 'high'] },
    first_action: { type: 'string', description: 'The one thing the front desk should do first, in one or two plain sentences' },
    customer_update: { type: 'string', description: 'What the front desk can tell affected customers, in one or two sentences' },
    tone: { type: 'string', enum: ['calm', 'firm', 'urgent'] },
    reasoning: { type: 'string', description: 'One or two plain sentences on why this team owns the problem' },
  },
  required: [
    'primary_team',
    'primary_on_call_contact',
    'primary_escalation_channel',
    'secondary_team',
    'severity',
    'first_action',
    'customer_update',
    'tone',
    'reasoning',
  ],
};

const SHEET_DOCUMENT = { __rl: true, mode: 'list', value: '' }; // pick your "ShopNow Support Data" sheet after import
const SHEET_TAB = { __rl: true, mode: 'name', value: 'Team Directory' };

const sticky = (number, content, position, width, height, color) => ({
  id: `b0f0a7f2-0000-4000-8000-0000000000a${number}`,
  name: `Sticky Note ${number}`,
  type: 'n8n-nodes-base.stickyNote',
  typeVersion: 1,
  position,
  parameters: { content, width, height, color },
});

export function buildWorkflow() {
  const nodes = [
    sticky(
      1,
      '## 1. Input\nWhat the front desk knows, in plain language. Edit **Incident Input** (or paste a sample from `samples/incidents.md`), then click **Execute workflow**.',
      [-1080, -260],
      440,
      220,
      7,
    ),
    sticky(
      2,
      '## 2. Guardrail + 3. Enrichment\n**Redact** masks emails, phone numbers, card numbers, long numbers and keys/tokens; only the cleaned text goes on.\n**Enrich** derives `severity_hint` (users affected, raised for payments/login/outage/data) and `urgency` (<15 min new, 15-60 ongoing, >60 prolonged).',
      [-620, -260],
      440,
      220,
      3,
    ),
    sticky(
      3,
      '## 4. Agent reasoning\nThe agent must call the **Team Directory** Google Sheets tool and return structured JSON (team, contacts, severity, first action, tone).',
      [-160, -260],
      360,
      220,
      4,
    ),
    sticky(
      4,
      '## 5. Validation + 6. Output\nThe sheet is read again as ground truth. **Validate** fixes the team and every contact (also inside the text) and checks the action fits the severity and the tone fits the urgency. **Summary** is what the front desk reads.',
      [220, -260],
      620,
      220,
      5,
    ),
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000001',
      name: NAMES.trigger,
      type: 'n8n-nodes-base.manualTrigger',
      typeVersion: 1,
      position: [-1040, 0],
      parameters: {},
    },
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000002',
      name: NAMES.input,
      type: 'n8n-nodes-base.set',
      typeVersion: 3.4,
      position: [-820, 0],
      parameters: {
        mode: 'manual',
        assignments: {
          assignments: [
            { id: 'f1a1c0de-0000-4000-8000-000000000001', name: 'error_summary', value: sample.error_summary, type: 'string' },
            { id: 'f1a1c0de-0000-4000-8000-000000000002', name: 'specific_error', value: sample.specific_error, type: 'string' },
            { id: 'f1a1c0de-0000-4000-8000-000000000003', name: 'users_affected', value: sample.users_affected, type: 'string' },
            { id: 'f1a1c0de-0000-4000-8000-000000000004', name: 'minutes_since_start', value: sample.minutes_since_start, type: 'number' },
          ],
        },
        includeOtherFields: false,
        options: {},
      },
    },
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000003',
      name: NAMES.redact,
      type: 'n8n-nodes-base.code',
      typeVersion: 2,
      position: [-580, 0],
      parameters: { mode: 'runOnceForAllItems', language: 'javaScript', jsCode: code('redact.js') },
    },
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000004',
      name: NAMES.enrich,
      type: 'n8n-nodes-base.code',
      typeVersion: 2,
      position: [-360, 0],
      parameters: { mode: 'runOnceForAllItems', language: 'javaScript', jsCode: code('enrich.js') },
    },
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000005',
      name: NAMES.agent,
      type: '@n8n/n8n-nodes-langchain.agent',
      typeVersion: 3.1,
      position: [-100, 0],
      retryOnFail: true,
      maxTries: 3,
      waitBetweenTries: 3000,
      parameters: {
        promptType: 'define',
        text: PROMPT,
        hasOutputParser: true,
        options: {
          systemMessage: SYSTEM_MESSAGE,
          maxIterations: 5,
          returnIntermediateSteps: false,
          enableStreaming: false,
        },
      },
    },
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000006',
      name: NAMES.model,
      type: '@n8n/n8n-nodes-langchain.lmChatAnthropic',
      typeVersion: 1.6,
      position: [-200, 240],
      parameters: {
        model: { __rl: true, mode: 'id', value: 'claude-opus-5-5' },
        options: { maxTokensToSample: 16000, thinkingMode: 'adaptive', effort: 'medium', promptCaching: '5m' },
      },
    },
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000007',
      name: NAMES.tool,
      type: 'n8n-nodes-base.googleSheetsTool',
      typeVersion: 4.7,
      position: [-40, 240],
      parameters: {
        descriptionType: 'manual',
        toolDescription: TOOL_DESCRIPTION,
        documentId: SHEET_DOCUMENT,
        sheetName: SHEET_TAB,
        options: {},
      },
    },
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000008',
      name: NAMES.parser,
      type: '@n8n/n8n-nodes-langchain.outputParserStructured',
      typeVersion: 1.3,
      position: [120, 240],
      parameters: { schemaType: 'manual', inputSchema: JSON.stringify(OUTPUT_SCHEMA, null, 2) },
    },
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000009',
      name: NAMES.readDirectory,
      type: 'n8n-nodes-base.googleSheets',
      typeVersion: 4.7,
      position: [280, 0],
      executeOnce: true,
      retryOnFail: true,
      maxTries: 3,
      waitBetweenTries: 2000,
      parameters: { documentId: SHEET_DOCUMENT, sheetName: SHEET_TAB, options: {} },
    },
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000010',
      name: NAMES.validate,
      type: 'n8n-nodes-base.code',
      typeVersion: 2,
      position: [500, 0],
      parameters: { mode: 'runOnceForAllItems', language: 'javaScript', jsCode: code('validate.js') },
    },
    {
      id: 'b0f0a7f2-0000-4000-8000-000000000011',
      name: NAMES.format,
      type: 'n8n-nodes-base.code',
      typeVersion: 2,
      position: [720, 0],
      parameters: { mode: 'runOnceForAllItems', language: 'javaScript', jsCode: code('format.js') },
    },
  ];

  const main = (to) => ({ main: [[{ node: to, type: 'main', index: 0 }]] });
  const ai = (type, to) => ({ [type]: [[{ node: to, type, index: 0 }]] });
  const connections = {
    [NAMES.trigger]: main(NAMES.input),
    [NAMES.input]: main(NAMES.redact),
    [NAMES.redact]: main(NAMES.enrich),
    [NAMES.enrich]: main(NAMES.agent),
    [NAMES.agent]: main(NAMES.readDirectory),
    [NAMES.readDirectory]: main(NAMES.validate),
    [NAMES.validate]: main(NAMES.format),
    [NAMES.model]: ai('ai_languageModel', NAMES.agent),
    [NAMES.tool]: ai('ai_tool', NAMES.agent),
    [NAMES.parser]: ai('ai_outputParser', NAMES.agent),
  };

  return {
    id: 'shopnowIncident1',
    name: 'ShopNow - Incident Routing Agent',
    nodes,
    connections,
    pinData: {},
    settings: { executionOrder: 'v1' },
    active: false,
    tags: [],
    meta: { templateCredsSetupCompleted: false },
  };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const out = path.join(ROOT, 'workflow', 'ShopNow-Incident-Routing-Agent.json');
  mkdirSync(path.dirname(out), { recursive: true });
  writeFileSync(out, `${JSON.stringify(buildWorkflow(), null, 2)}\n`, 'utf8');
  console.log(`Wrote ${path.relative(ROOT, out)}`);
}
