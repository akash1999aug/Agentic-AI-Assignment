// The four Code nodes chained together, with the agent's answer simulated (the real agent needs an
// API key). Checks the end-to-end data flow and the final front-desk output.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { readTeamDirectory, runCodeNode } from './harness.mjs';

const samples = JSON.parse(readFileSync(new URL('../samples/incidents.json', import.meta.url), 'utf8'));
const directory = readTeamDirectory();

function pipeline(sample, decision) {
  const redacted = runCodeNode('redact.js', { input: [sample.input] });
  const enriched = runCodeNode('enrich.js', { input: redacted })[0];
  const validated = runCodeNode('validate.js', {
    input: directory,
    nodes: { 'Enrich Context': enriched, 'Incident Routing Agent': { output: decision(enriched) } },
  });
  const final = runCodeNode('format.js', { input: validated })[0];
  return { enriched, validated: validated[0], final };
}

const agentLike = (sample) => (enriched) => {
  const row = directory.find((r) => r.team === sample.expected.team);
  return {
    primary_team: row.team,
    primary_on_call_contact: row.on_call_contact,
    primary_escalation_channel: row.escalation_channel,
    secondary_team: '',
    severity: enriched.severity_hint,
    first_action: {
      high: `Page the ${row.team} on-call now in ${row.escalation_channel}.`,
      medium: `Post in ${row.escalation_channel} and email ${row.on_call_contact} within 15 minutes.`,
      low: `Raise a ticket and email ${row.on_call_contact}.`,
    }[enriched.severity_hint],
    customer_update: "We're sorry for the trouble. Our team is on it and we'll update you soon.",
    tone: { new: 'calm', ongoing: 'firm', prolonged: 'urgent' }[enriched.urgency],
    reasoning: `The symptoms match what ${row.team} owns.`,
  };
};

test('every sample gets the expected severity, urgency and team', () => {
  for (const sample of samples) {
    const { enriched, validated } = pipeline(sample, agentLike(sample));
    assert.equal(enriched.severity_hint, sample.expected.severity_hint, `${sample.name}: ${enriched.severity_reason}`);
    assert.equal(enriched.urgency, sample.expected.urgency, sample.name);
    assert.equal(validated.primary.team, sample.expected.team, sample.name);
    assert.equal(validated.adjusted, false, `${sample.name}: ${JSON.stringify(validated.checks)}`);
  }
});

test('the agent never receives personal data (everything it sees comes from Enrich Context)', () => {
  const { enriched } = pipeline(samples[0], agentLike(samples[0]));
  const seen = JSON.stringify(enriched);
  for (const secret of ['priya.sharma', '7700 900123', '4111', '784512339', 'sk_live']) {
    assert.ok(!seen.includes(secret), secret);
  }
  assert.equal(enriched.redaction.total, 5);
});

test('the final output is short, plain and actionable', () => {
  const { final } = pipeline(samples[0], agentLike(samples[0]));
  const lines = final.summary.split('\n');
  assert.ok(lines.length <= 14, `${lines.length} lines`);
  assert.match(lines[0], /HIGH severity · ONGOING \(35 min since the first report\)/);
  assert.match(final.summary, /CONTACT: {2}Payments backend/);
  assert.match(final.summary, /On-call: +payments-oncall@shopnow\.example/);
  assert.match(final.summary, /Escalation channel: #payments-oncall/);
  assert.match(final.summary, /DO THIS FIRST: {2}Page the Payments backend on-call now/);
  assert.match(final.summary, /1 email address, 1 phone number, 1 card number, 1 long number, 1 key, token or password removed/);
  assert.doesNotMatch(final.summary, /[{}]/); // not raw JSON
  assert.equal(final['Team to contact'], 'Payments backend: on-call payments-oncall@shopnow.example, channel #payments-oncall');
});

test('plural counts read naturally', () => {
  const sample = {
    input: {
      error_summary: 'Two emails a@example.com and b@example.com, keys sk_test_FAKEone12345 and sk_test_FAKEtwo12345.',
      specific_error: '',
      users_affected: '5 customers',
      minutes_since_start: 5,
    },
    expected: { team: 'Payments backend' },
  };
  const { final } = pipeline(sample, agentLike(sample));
  assert.match(final.Privacy, /2 email addresses, 2 keys, tokens or passwords removed/);
});

test('an agent mistake is corrected and shown to the front desk', () => {
  const sample = samples[0];
  const wrong = (enriched) => ({
    ...agentLike(sample)(enriched),
    primary_on_call_contact: 'pay-team@shopnow.com',
    first_action: 'Let us wait and see.',
  });
  const { final, validated } = pipeline(sample, wrong);
  assert.equal(validated.primary.on_call_contact, 'payments-oncall@shopnow.example');
  assert.match(final.summary, /⚠ Adjusted by the checks/);
  assert.match(final['Do this first'], /^Page the Payments backend on-call now/);
});
