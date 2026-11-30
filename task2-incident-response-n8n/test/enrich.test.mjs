import assert from 'node:assert/strict';
import test from 'node:test';

import { runCodeNode } from './harness.mjs';

const enrich = (fields) =>
  runCodeNode('enrich.js', { input: [{ error_summary: '', specific_error: '', redaction: { total: 0 }, ...fields }] })[0];

test('severity from the number of customers affected', () => {
  const cases = [
    ['around 120 customers', 'high'],
    ['1,200 people', 'high'],
    ['2k shoppers', 'high'],
    ['hundreds of people', 'high'],
    ['everyone, it seems', 'high'],
    ['about 40 so far', 'medium'],
    ['a few dozen', 'medium'],
    ['lots of them', 'medium'],
    ['not sure', 'medium'],
    ['', 'medium'],
    ['3 customers', 'low'],
    ['a couple', 'low'],
    ['just one customer', 'low'],
  ];
  for (const [users, expected] of cases) {
    const out = enrich({ error_summary: 'Product photos look odd', users_affected: users });
    assert.equal(out.severity_hint, expected, `${users} -> ${out.severity_reason}`);
  }
});

test('plain-language and mixed numbers are read sensibly', () => {
  const cases = [
    ['a few hundred customers', 'high', 300],
    ['a few thousand people', 'high', 3000],
    ['1 000 customers', 'high', 1000],
    ['5 customers in the last 30 minutes', 'low', 5],
    ['between 50 and 80 customers', 'medium', 80],
    ['around 7 since 9 am', 'low', 7],
  ];
  for (const [users, severity, estimate] of cases) {
    const out = enrich({ error_summary: 'Product photos look odd', users_affected: users });
    assert.equal(out.users_affected_estimate, estimate, users);
    assert.equal(out.severity_hint, severity, users);
  }
});

test('only real outage words count as site availability', () => {
  const sev = (summary, specific = '') => enrich({ error_summary: summary, specific_error: specific, users_affected: '5 customers' }).severity_hint;
  assert.equal(sev('Customers have to scroll down to find the button'), 'low');
  assert.equal(sev('Some products show as unavailable'), 'low');
  assert.equal(sev('The app keeps crashing on open'), 'medium');
  assert.equal(sev('Website down for some customers'), 'medium');
  assert.equal(sev('Pages fail', '500 Internal Server Error'), 'medium');
  assert.equal(sev('Pages fail with HTTP 503'), 'medium');
});

test('times, spelled-out numbers and negations are read correctly', () => {
  const cases = [
    ['a few hundred customers since 9 a.m.', 300, 'high'],
    ['lots of customers since 9 a.m.', 40, 'medium'],
    ['hundreds of customers since 10:15', 300, 'high'],
    ['two hundred customers', 200, 'high'],
    ['a couple hundred', 200, 'high'],
    ['twenty customers', 20, 'medium'],
    ['just one customer', 1, 'low'],
    ['only 4 customers, not everyone', 4, 'low'],
    ['not all customers, about 5', 5, 'low'],
  ];
  for (const [users, estimate, severity] of cases) {
    const out = enrich({ error_summary: 'Product photos look odd', users_affected: users });
    assert.equal(out.users_affected_estimate, estimate, users);
    assert.equal(out.severity_hint, severity, users);
  }
  assert.equal(enrich({ error_summary: 'x', users_affected: 'not everyone, maybe 3 customers' }).site_wide, false);
});

test('business-critical symptoms raise severity one level', () => {
  assert.equal(enrich({ error_summary: 'Password reset email never arrives', users_affected: '2 customers' }).severity_hint, 'medium');
  assert.equal(enrich({ error_summary: 'Checkout fails at the payment step', users_affected: 'about 40' }).severity_hint, 'high');
  const capped = enrich({ error_summary: 'Card payments declined', users_affected: 'around 120' });
  assert.equal(capped.severity_hint, 'high');
  assert.match(capped.severity_reason, /payments or checkout/);
  assert.equal(enrich({ error_summary: 'Search shows no results', users_affected: 'about 40' }).severity_hint, 'medium');
});

test('site-wide reports are high even without a number', () => {
  const out = enrich({ error_summary: 'The whole website is down', users_affected: 'not sure' });
  assert.equal(out.site_wide, false); // the users field itself doesn't say site-wide...
  assert.equal(out.severity_hint, 'high'); // ...but 'down' is business-critical, raising medium to high
  const wide = enrich({ error_summary: 'Errors everywhere', users_affected: 'nobody can buy anything' });
  assert.equal(wide.site_wide, true);
  assert.equal(wide.severity_hint, 'high');
});

test('urgency from minutes since the first report', () => {
  const cases = [
    [0, 'new'],
    [14, 'new'],
    [15, 'ongoing'],
    [60, 'ongoing'],
    [61, 'prolonged'],
    ['about an hour', 'ongoing'],
    ['2 hours', 'prolonged'],
    ['45 min', 'ongoing'],
    [null, 'ongoing'],
  ];
  for (const [minutes, expected] of cases) {
    assert.equal(enrich({ users_affected: '5', minutes_since_start: minutes }).urgency, expected, String(minutes));
  }
});

test('passes the redacted text through and adds explanations', () => {
  const out = enrich({
    error_summary: 'Customer [EMAIL] says checkout fails',
    specific_error: 'PAY-502',
    users_affected: 'about 40',
    minutes_since_start: 20,
    redaction: { total: 1, email: 1 },
  });
  assert.equal(out.error_summary, 'Customer [EMAIL] says checkout fails');
  assert.equal(out.users_affected_estimate, 40);
  assert.ok(out.severity_reason.length > 10 && out.urgency_reason.length > 10);
  assert.deepEqual(out.redaction, { total: 1, email: 1 });
});
