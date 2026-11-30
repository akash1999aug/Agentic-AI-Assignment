// Pull the per-node results out of `n8n execute --rawOutput` output.
import { readFileSync } from 'node:fs';

// Windows PowerShell 5.1 writes UTF-16LE when you redirect with '>'; PowerShell 7 and Out-File -Encoding utf8 write UTF-8.
const bytes = readFileSync(process.argv[2]);
const decoded = bytes[0] === 0xff && bytes[1] === 0xfe ? bytes.toString('utf16le') : bytes.toString('utf8');
const text = decoded.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n');
const start = text.indexOf('{\n');
let execution;
for (let i = start; i !== -1; i = text.indexOf('{\n', i + 1)) {
  try {
    execution = JSON.parse(text.slice(i).trim());
    break;
  } catch {}
}
if (!execution) {
  console.log('Could not find execution JSON. Tail of output:\n', text.slice(-3000));
  process.exit(1);
}
const result = execution.data?.resultData ?? execution.resultData ?? execution;
if (result.error) console.log('EXECUTION ERROR:', result.error.message, result.error.description ?? '');
const runData = result.runData ?? {};
for (const [node, runs] of Object.entries(runData)) {
  const run = runs[runs.length - 1];
  const items = run?.data?.main?.[0] ?? [];
  const status = run?.error ? `ERROR: ${run.error.message}` : `${items.length} item(s)`;
  console.log(`- ${node}: ${status}`);
}
const show = (node, pick) => {
  const items = runData[node]?.at(-1)?.data?.main?.[0];
  if (items) console.log(`\n### ${node}\n${pick(items)}`);
};
show('Redact Sensitive Text', (items) => JSON.stringify(items[0].json, null, 2));
show('Enrich Context', (items) => {
  const j = items[0].json;
  return JSON.stringify({ severity_hint: j.severity_hint, severity_reason: j.severity_reason, urgency: j.urgency, urgency_reason: j.urgency_reason }, null, 2);
});
show('Incident Routing Agent', (items) => JSON.stringify(items[0].json, null, 2));
show('Validate Decision', (items) => JSON.stringify(items[0].json.checks, null, 2));
show('Front-Desk Summary', (items) => items[0].json.summary);
