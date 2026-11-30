import assert from 'node:assert/strict';
import test from 'node:test';

import { readTeamDirectory, runCodeNode } from './harness.mjs';

const directory = readTeamDirectory();
const incident = (overrides = {}) => ({
  error_summary: 'Checkout fails at the payment step',
  severity_hint: 'high',
  severity_reason: 'about 120 customers (100+ or site-wide = high)',
  urgency: 'ongoing',
  urgency_reason: '35 min since the first report (15-60 = ongoing)',
  minutes_since_start: 35,
  redaction: { total: 0 },
  ...overrides,
});
const goodDecision = {
  primary_team: 'Payments backend',
  primary_on_call_contact: 'payments-oncall@shopnow.example',
  primary_escalation_channel: '#payments-oncall',
  secondary_team: '',
  severity: 'high',
  first_action: 'Page the Payments backend on-call now in #payments-oncall and email them the details.',
  customer_update: 'We know some card payments are failing and our team is fixing it.',
  tone: 'firm',
  reasoning: 'Customers fail at the card payment step, which Payments backend owns.',
};

const validate = (decision, inc = incident(), rows = directory) =>
  runCodeNode('validate.js', {
    input: rows,
    nodes: { 'Enrich Context': inc, 'Incident Routing Agent': { output: decision } },
  })[0];

test('a good decision passes every check', () => {
  const out = validate(goodDecision);
  assert.equal(out.adjusted, false, JSON.stringify(out.checks));
  assert.equal(out.primary.team, 'Payments backend');
  assert.equal(out.primary.on_call_contact, 'payments-oncall@shopnow.example');
  assert.equal(out.severity, 'high');
});

test('a team that is not in the sheet goes to the catch-all team', () => {
  const out = validate({ ...goodDecision, primary_team: 'Checkout Squad' });
  assert.equal(out.primary.team, 'Platform and site reliability');
  assert.equal(out.checks.find((c) => c.check.startsWith('Team exists')).passed, false);
});

test("contacts always come from the sheet, not from the agent's imagination", () => {
  const out = validate({
    ...goodDecision,
    primary_on_call_contact: 'payments-team@shopnow.com',
    primary_escalation_channel: '#payments',
  });
  assert.equal(out.primary.on_call_contact, 'payments-oncall@shopnow.example');
  assert.equal(out.primary.escalation_channel, '#payments-oncall');
  assert.equal(out.checks.find((c) => c.check.startsWith('Contacts')).passed, false);
});

test('first action must fit the severity', () => {
  const tooSoft = validate({ ...goodDecision, first_action: 'Wait and see if more customers complain.' });
  assert.match(tooSoft.first_action, /^Page the Payments backend on-call now/);

  const lowInc = incident({ severity_hint: 'low', urgency: 'new', minutes_since_start: 5 });
  const tooLoud = validate(
    { ...goodDecision, primary_team: 'Catalog and search', severity: 'low', first_action: 'Page the on-call engineer immediately.', tone: 'calm' },
    lowInc,
  );
  assert.match(tooLoud.first_action, /^Raise a ticket with the Catalog and search team/);
  assert.doesNotMatch(tooLoud.first_action, /\bpage\b/i);
});

test('severity is never below the hint and at most one level above it', () => {
  assert.equal(validate({ ...goodDecision, severity: 'low' }).severity, 'high');
  const lowInc = incident({ severity_hint: 'low', urgency: 'new', minutes_since_start: 5 });
  const capped = validate({ ...goodDecision, severity: 'high', first_action: 'Email the team.', tone: 'calm' }, lowInc);
  assert.equal(capped.severity, 'medium');
});

test('tone must fit the urgency, and long incidents apologise to customers', () => {
  const prolonged = incident({ urgency: 'prolonged', minutes_since_start: 75 });
  const out = validate({ ...goodDecision, tone: 'calm' }, prolonged);
  assert.equal(out.tone, 'urgent');
  assert.match(out.customer_update, /^We're sorry this is taking a while\./);
  const fine = validate({ ...goodDecision, tone: 'urgent' }, prolonged);
  assert.equal(fine.checks.find((c) => c.check.startsWith('Tone')).passed, true);
});

test('an extra team must exist and differ from the main team', () => {
  assert.equal(validate({ ...goodDecision, secondary_team: 'Platform and site reliability' }).secondary.team, 'Platform and site reliability');
  assert.equal(validate({ ...goodDecision, secondary_team: 'Payments backend' }).secondary, null);
  assert.equal(validate({ ...goodDecision, secondary_team: 'Team Rocket' }).secondary, null);
  assert.equal(validate({ ...goodDecision, secondary_team: 'none' }).secondary, null);
});

test('contacts written inside the text must come from the sheet too', () => {
  const out = validate({
    ...goodDecision,
    first_action: 'Page the Payments backend on-call now: email pay-team@shopnow.com and post in #payments.',
    reasoning: 'Ask ops-lead@shopnow.com, they own payments.',
  });
  assert.match(out.first_action, /email payments-oncall@shopnow\.example and post in #payments-oncall\./);
  assert.doesNotMatch(out.first_action + out.reasoning, /pay-team@|ops-lead@|#payments\b(?!-oncall)/);
  const textCheck = out.checks.find((c) => c.check.startsWith('Contacts in the text'));
  assert.equal(textCheck.passed, false);
  assert.match(textCheck.note, /pay-team@shopnow\.com/);
  // Contacts of another team that IS in the sheet are fine.
  const ok = validate({ ...goodDecision, first_action: 'Page the Payments backend on-call now in #payments-oncall and loop in #site-reliability.' });
  assert.equal(ok.checks.find((c) => c.check.startsWith('Contacts in the text')).passed, true);
});

test('the customer message never names internal contacts or plays down a high-severity problem', () => {
  const internal = validate({ ...goodDecision, customer_update: 'Please email payments-oncall@shopnow.example for updates.' });
  assert.equal(internal.customer_update, "We're aware of the problem and our team is working on it. We'll update you as soon as it's fixed.");
  const playedDown = validate({ ...goodDecision, customer_update: 'No worries, nothing to see here.' });
  assert.doesNotMatch(playedDown.customer_update, /no worries/i);
  assert.equal(playedDown.checks.find((c) => c.check === 'Customer message fits').passed, false);
});

test('high and medium actions must say where to escalate', () => {
  const out = validate({ ...goodDecision, first_action: 'Page the on-call engineer now.' });
  assert.match(out.first_action, /Escalation channel: #payments-oncall; on-call: payments-oncall@shopnow\.example\.$/);
  assert.equal(out.checks.find((c) => c.check === 'First action says where to escalate').passed, false);
});

test('a new high-severity incident needs a firm tone, as the system prompt says', () => {
  const newHigh = incident({ urgency: 'new', minutes_since_start: 5 });
  assert.equal(validate({ ...goodDecision, tone: 'calm' }, newHigh).tone, 'firm');
  const firm = validate({ ...goodDecision, tone: 'firm' }, newHigh);
  assert.equal(firm.checks.find((c) => c.check.startsWith('Tone')).passed, true);
});

test('ticket numbers are not channels, and formatted channels are still checked', () => {
  const out = validate({
    ...goodDecision,
    first_action: 'Page the Payments backend on-call now in #payments-oncall; see ticket #4521 and `#pay-team`.',
  });
  assert.match(out.first_action, /ticket #4521/);
  assert.match(out.first_action, /`#payments-oncall`/);
  assert.match(out.checks.find((c) => c.check.startsWith('Contacts in the text')).note, /#pay-team/);
});

test('an invented contact is replaced with the right team, not always the main one', () => {
  const out = validate({
    ...goodDecision,
    secondary_team: 'Platform and site reliability',
    first_action: 'Page the Payments backend on-call now (#payments-oncall) and loop in SRE at sre-team@shopnow.com or #sre.',
  });
  assert.match(out.first_action, /loop in SRE at sre-oncall@shopnow\.example or #site-reliability\./);
});

test('an unknown main team also replaces the action and reasoning that named it', () => {
  const out = validate({
    ...goodDecision,
    primary_team: 'Checkout Squad',
    first_action: 'Page the Checkout Squad on-call now in #checkout.',
    reasoning: 'The Checkout Squad owns checkout.',
  });
  assert.equal(out.primary.team, 'Platform and site reliability');
  assert.doesNotMatch(out.first_action + out.reasoning, /owns checkout|Page the Checkout Squad/);
  assert.match(out.first_action, /^Page the Platform and site reliability on-call now/);
});

test('high severity does not accept "wait and see" dressed up with urgent words', () => {
  for (const action of ['Do not page anyone yet; wait and see for now.', 'Raise a low-priority ticket now.', 'Email the team now and keep an eye on it.']) {
    const out = validate({ ...goodDecision, first_action: action });
    assert.match(out.first_action, /^Page the Payments backend on-call now/, action);
  }
});

test('more ways of playing a problem down are caught, and the apology is reported', () => {
  const out = validate({ ...goodDecision, customer_update: 'There is no need to worry, everything will be fine.' });
  assert.equal(out.checks.find((c) => c.check === 'Customer message fits').passed, false);
  const prolonged = validate({ ...goodDecision, tone: 'urgent', customer_update: 'We are on it.' }, incident({ urgency: 'prolonged' }));
  assert.equal(prolonged.adjusted, true);
  assert.equal(prolonged.checks.find((c) => c.check.startsWith('Customer message apologises')).passed, false);
});

test('a string output from the agent is parsed too', () => {
  const out = runCodeNode('validate.js', {
    input: directory,
    nodes: { 'Enrich Context': incident(), 'Incident Routing Agent': { output: JSON.stringify(goodDecision) } },
  })[0];
  assert.equal(out.primary.team, 'Payments backend');
});

test('an empty directory is a clear error', () => {
  assert.throws(() => validate(goodDecision, incident(), []), /Team Directory sheet returned no rows/);
});
