import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { runCodeNode } from './harness.mjs';

const run = (fields) => runCodeNode('redact.js', { input: [fields] })[0];
const samples = JSON.parse(readFileSync(new URL('../samples/incidents.json', import.meta.url), 'utf8'));

// Secret-shaped test values are assembled at runtime from harmless pieces, so the repository holds
// no literal key-like strings that a secret scanner could flag. None of them is a real credential.
const fake = (...parts) => parts.join('');
const STRIPE_LIKE = fake('sk_', 'live_', 'FAKEdemo00KEY');

test('masks emails, phones, cards, long numbers and tokens', () => {
  const out = run({
    error_summary:
      'Customer priya.sharma@example.com (+44 7700 900123) was charged twice on card 4111 1111 1111 1111 for order 784512339.',
    specific_error: `Ref: ${STRIPE_LIKE}`,
    users_affected: 'about 120',
    minutes_since_start: 35,
  });
  assert.equal(out.error_summary, 'Customer [EMAIL] ([PHONE]) was charged twice on card [CARD] for order [NUMBER].');
  assert.equal(out.specific_error, 'Ref: [SECRET]');
  assert.deepEqual(out.redaction, { total: 5, email: 1, phone: 1, card: 1, number: 1, secret: 1 });
});

test('recognises common phone formats', () => {
  for (const phone of ['+44 7700 900123', '(415) 555-0134', '415-555-0134', '415.555.0134', '+91 98765 43210', '07700 900123', '+14155550134']) {
    assert.equal(run({ error_summary: `call ${phone} now` }).error_summary, 'call [PHONE] now', phone);
  }
});

test('recognises keys, tokens and other secrets', () => {
  const secrets = [
    fake('AKIA', 'IOSFODNN7', 'EXAMPLE'),
    fake('ASIA', 'QWERTYUIOP', 'AS1234'),
    fake('wJalrXUtnFEMI', '/K7MDENG/', 'bPxRfiCYFAKEKEY0'), // AWS-secret shape, with '/'
    fake('ghp_', 'FAKEtoken0'.repeat(3)),
    fake('xoxb-', 'FAKE0000000', '-notarealtoken'),
    fake('eyJhbGciOiJub25lIn0', '.eyJzdWIiOiJ0ZXN0In0', '.ZmFrZXNpZ25hdHVyZQ'),
    fake('AIza', 'Sy', 'D'.repeat(33)),
    '3f1c2a7e-9b4d-4c1e-8a2f-6d5e4c3b2a10',
    'Abc123Def456Ghi789Jkl0',
    'a3f9c2e8b1d04f6a9e7c',
    'k8s9d7f6g5h4j3k2l1m0n9b8',
    'qwhxkzvbnmlpoiuytrewqasdfghjklzx',
    fake('sk_', 'test_', 'FAKEdemo00KEY'),
  ];
  for (const secret of secrets) {
    const out = run({ specific_error: `key ${secret} end` });
    assert.equal(out.specific_error, 'key [SECRET] end', secret);
    assert.equal(out.redaction.secret, 1, secret);
  }
  assert.equal(run({ specific_error: fake('Authorization: Bearer ', 'abcdefghijklmnop1234') }).specific_error, 'Authorization: Bearer [SECRET]');
  const pem = fake('-----BEGIN RSA ', 'PRIVATE KEY-----\nMIIEfake\n-----END RSA ', 'PRIVATE KEY-----');
  assert.equal(run({ specific_error: `key: ${pem}` }).specific_error, 'key: [SECRET]');
});

test('masks labelled secrets but keeps their label', () => {
  const cases = [
    ['password is hunter2', 'password is [SECRET]'],
    ['PIN: 4821', 'PIN: [SECRET]'],
    [fake('api_key=', 'abcd1234'), 'api_key=[SECRET]'],
    ['OTP 123456', 'OTP [SECRET]'],
    ['password: "letmein"', 'password: "[SECRET]"'],
    [fake('https://shopnow.example/reset?token=', 'Zx81kQ2p'), 'https://shopnow.example/reset?token=[SECRET]'],
  ];
  for (const [input, expected] of cases) assert.equal(run({ error_summary: input }).error_summary, expected, input);
});

test('masks account and card numbers in unusual formats', () => {
  for (const iban of ['GB82WEST12345698765432', 'GB82 WEST 1234 5698 7654 32', 'DE89 3704 0044 0532 0130 00']) {
    assert.equal(run({ error_summary: `refund to ${iban} please` }).error_summary, 'refund to [NUMBER] please', iban);
  }
  for (const card of ['4111.1111.1111.1111', '4111\u00A01111\u00A01111\u00A01111', '4111  1111  1111  1111', '4111111111111111']) {
    assert.equal(run({ error_summary: `card ${card} declined` }).error_summary, 'card [CARD] declined', card);
  }
});

test('masks phone numbers written with hyphens, dots or a glued extension', () => {
  const phones = [
    '+44-20-7946-0958',
    '+91-22-2345-6789',
    '+49-30-1234-5678',
    '+81-3-1234-5678',
    '+39-06-1234-5678',
    '+44.20.7946.0958',
    '+33-1-23-45-67-89',
    '01.23.45.67.89',
    '01-23-45-67-89',
    '06.12.34.56.78',
    '+33.6.12.34.56.78',
  ];
  for (const phone of phones) assert.equal(run({ error_summary: `phone ${phone} thanks` }).error_summary, 'phone [PHONE] thanks', phone);
  assert.equal(run({ error_summary: 'call 415-555-0134x22 now' }).error_summary, 'call [PHONE]x22 now');
  assert.equal(run({ error_summary: 'please call 555-0134 today' }).error_summary, 'please call [PHONE] today');
});

test('masks secrets in JSON, env-var, URL and spoken forms', () => {
  const cases = [
    ['link https://shopnow.com/reset?email=john%40example.com&x=1', 'link https://shopnow.com/reset?email=[EMAIL]&x=1'],
    ['{"password":"hunter2"}', '{"password":"[SECRET]"}'],
    [fake("{'api_key': ", "'abcd1234'}"), "{'api_key': '[SECRET]'}"],
    ['DB_PASSWORD=hunter2', 'DB_PASSWORD=[SECRET]'],
    [fake('AUTH_TOKEN=', 'abcd1234'), 'AUTH_TOKEN=[SECRET]'],
    ['my password for the site is hunter2', 'my password for the site is [SECRET]'],
    ['the customer gave password Summer2026! to the agent', 'the customer gave password [SECRET] to the agent'],
    ['my password is letmein', 'my password is [SECRET]'],
    ['pin number 4821', 'pin number [SECRET]'],
    ['verification code 123456', 'verification code [SECRET]'],
    ['OTP code: 123456', 'OTP code: [SECRET]'],
    ['security code on the back is 123', 'security code on the back is [SECRET]'],
    ['the PIN they entered was 4821', 'the PIN they entered was [SECRET]'],
    [fake('https://shopnow.com/cb?code=', '482913&state=xyz'), 'https://shopnow.com/cb?code=[SECRET]&state=xyz'],
    [fake('Authorization: Token ', 'abc123def456ghi789jkl'), 'Authorization: Token [SECRET]'],
    [fake('license key ', 'ABCDE-12345-FGHIJ-67890-KLMNO'), 'license key [SECRET]'],
    [fake('activation key: ', '4F9A-77BC-1D2E-90AB'), 'activation key: [SECRET]'],
    [fake('key ', 'ABCDEFGHIJ', '1234567890'), 'key [SECRET]'],
  ];
  for (const [input, expected] of cases) assert.equal(run({ error_summary: input }).error_summary, expected, input);
});

test('masks lookalike characters, other scripts and unusual addresses', () => {
  const cases = [
    ['call 98765\u200B43210 now', 'call [PHONE] now'],
    ['call ९८७६५४३२१० now', 'call [PHONE] now'],
    ['IBAN gb82 west 1234 5698 7654 32', 'IBAN [NUMBER]'],
    ['IBAN DE89-3704-0044-0532-0130-00', 'IBAN [NUMBER]'],
    ['mail josé@example.com now', 'mail [EMAIL] now'],
    ["mail o'brien@example.com now", 'mail [EMAIL] now'],
    ['UPI id john@okhdfcbank', 'UPI id [EMAIL]'],
    ['mail john@192.168.1.10', 'mail [EMAIL]'],
    ['card 4111 - 1111 - 1111 - 1111', 'card [CARD]'],
    ['card 4111, 1111, 1111, 1111', 'card [CARD]'],
    ['card 4111/1111/1111/1111', 'card [CARD]'],
    ['pay?cc=4111%201111%201111%201111', 'pay?cc=[CARD]'],
  ];
  for (const [input, expected] of cases) assert.equal(run({ error_summary: input }).error_summary, expected, input);
  for (const glued of ['card_4111111111111111', 'cc4111111111111111']) {
    assert.doesNotMatch(run({ error_summary: glued }).error_summary, /4111/, glued);
  }
});

test('minutes_since_start must be a plausible number of minutes', () => {
  assert.equal(run({ minutes_since_start: 35 }).minutes_since_start, 35);
  assert.equal(run({ minutes_since_start: 4155550134 }).minutes_since_start, null);
  assert.equal(run({ minutes_since_start: '45 min' }).minutes_since_start, '45 min');
  assert.equal(run({ error_summary: 'a \u0001\u0002 b on 2026-11-30' }).error_summary, 'a  b on 2026-11-30');
});

test('keeps useful details readable', () => {
  const unchanged = [
    'Since 10:30 on 2026-11-30, about 120 customers see error PAY-502 / ERR_PAYMENT_GATEWAY_TIMEOUT on the checkout page (HTTP 502) after 3 tries.',
    'First report at 2026-11-30 12:30, again at 2026-11-30T12:45:00Z and on 30/11/2026 at 10:30 am.',
    'App v2.14.0 shows ERR_PAYMENT_GATEWAY_TIMEOUT_502 for ZIP 10001.',
    'Orders 12, 15 and 18 are stuck; the token is invalid; the password reset email never arrives.',
    'See https://shopnow.example/checkout/v2/payment-step and the checkout-page-redirect-loop note.',
    'Customers affected: 500-1000, maybe between 1000-2000 users.',
    'Refund of 12500.50 INR is pending; total 99999.99 USD.',
    'Browser Chrome/118.0.5993.118 on Windows 10.0.19045.3693, server IP 192.168.100.200.',
    'Errors ERR-1001-2002 and payment_gateway_timeout_502, then java.lang.UnsupportedOperationException.',
    'The page https://www.shopnow.com/product/12345/reviews is blank; POST /api/v2/payments/12345/capture returns 502.',
    'Payment authorization was declined; the token is unauthorized; OTP was delivered late; Bearer authentication fails.',
  ];
  for (const text of unchanged) {
    const out = run({ error_summary: text });
    assert.equal(out.error_summary, text);
    assert.equal(out.redaction.total, 0, text);
  }
});

test('only redacted fields leave the node, capped in length', () => {
  const out = run({
    error_summary: 'x'.repeat(10000),
    specific_error: 'y',
    users_affected: 'z',
    minutes_since_start: 5,
    customer_email: 'a@b.co',
    pasted_message: 'call me on +44 7700 900123',
  });
  assert.deepEqual(Object.keys(out).sort(), ['error_summary', 'minutes_since_start', 'redaction', 'specific_error', 'users_affected']);
  assert.ok(out.error_summary.length < 4100 && out.error_summary.endsWith('...[truncated]'));
});

test('stays fast on very long input', () => {
  const started = Date.now();
  run({ error_summary: '1-'.repeat(25000), specific_error: 'a1'.repeat(25000) });
  assert.ok(Date.now() - started < 2000, `took ${Date.now() - started} ms`);
});

test('no sample incident leaks personal or secret data', () => {
  for (const sample of samples) {
    const text = JSON.stringify(run(sample.input));
    assert.doesNotMatch(text, /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/, `${sample.name}: email`);
    assert.doesNotMatch(text, /\d{7,}|\d{3}[\s-]\d{4}|4111/, `${sample.name}: phone/card/number`);
    assert.doesNotMatch(text, /sk_live|sk_test/, `${sample.name}: key`);
  }
});
