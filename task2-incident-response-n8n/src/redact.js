// n8n Code node: "Redact Sensitive Text"   (mode: Run Once for All Items)
//
// Guardrail. Front-desk staff paste customer messages straight into the form, so before anything
// reaches the AI agent this node masks:
//   - email addresses                                        -> [EMAIL]
//   - phone numbers                                          -> [PHONE]
//   - card numbers (13-19 digits that pass the Luhn check)    -> [CARD]
//   - other long numbers and bank account numbers (IBAN)     -> [NUMBER]
//   - access keys, tokens, licence keys, passwords, PINs     -> [SECRET]
// Real dates and times (2026-11-30 10:30, 30/11/2026, 10:30 am), error codes (PAY-502,
// payment_gateway_timeout_502), prices, versions, IP addresses, customer-count ranges (500-1000)
// and ordinary URLs stay readable, because the agent needs them.
// Only the redacted fields leave this node (the originals are dropped), and no later node reads
// the input node, so the raw text can't reach the agent by another path. Each text field is capped
// at 4,000 characters, which keeps the agent prompt small and the checks fast.

const TEXT_FIELDS = ['error_summary', 'specific_error', 'users_affected'];
const MAX_FIELD_LENGTH = 4000;
const MAX_MINUTES = 525600; // one year
const STATUS_WORDS = new Set([
  'invalid', 'expired', 'missing', 'wrong', 'incorrect', 'required', 'empty', 'null', 'undefined', 'none',
  'correct', 'valid', 'reset', 'sent', 'working', 'broken', 'rejected', 'accepted', 'changed', 'declined',
  'disabled', 'enabled', 'deactivated', 'unauthorized', 'unauthorised', 'authorized', 'authorised', 'successful',
  'failed', 'failing', 'delivered', 'received', 'regenerated', 'refreshed', 'revoked', 'locked', 'blocked',
  'unlocked', 'not', 'being', 'still', 'now', 'weak', 'strong', 'too', 'ok', 'okay', 'fine', 'late', 'delayed',
  'pending', 'needed', 'requested', 'resent', 'shown', 'hidden', 'unknown', 'same', 'different', 'there',
]);
const PASSWORD_LABELS = 'passwords?|passwd|pwd|pass(?:code|phrase)?|pw';
const KEY_LABELS =
  'secret(?:[ _-]?key)?|api[ _-]?keys?|access[ _-]?(?:tokens?|keys?)|client[ _-]?secret|tokens?|' +
  'auth(?:orization)?(?:[ _-]?(?:code|token))?|session(?:[ _-]?(?:ids?|tokens?|keys?))?|sid|cookie|' +
  'csrf(?:[ _-]?token)?|credentials?';
const CODE_LABELS = 'pins?|otps?|cvv|cvc';
const LABELLED_SECRET = new RegExp(
  `(?<![A-Za-z0-9])(${PASSWORD_LABELS}|${KEY_LABELS}|${CODE_LABELS})` + // the label
    `((?:\\s+(?:for|to|of|on)\\s+(?:the\\s+|my\\s+|their\\s+)?[\\w.-]+){0,2}["']?\\s*(?:[:=]|\\bis\\b|\\bwas\\b)\\s*)` +
    `(["']?)([^\\s"',;&]{3,})\\3`,
  'gi',
);
const PASSWORD_LABEL = new RegExp(`^(?:${PASSWORD_LABELS})$`, 'i');
const CODE_LABEL = new RegExp(`^(?:${CODE_LABELS})$`, 'i');
const PHONE_CONTEXT = /\b(?:call|called|calling|phone|tel|telephone|mobile|cell|whats ?app|contact|text|sms|ring|reach|number|no\.?)\b\W{0,3}(?:\w+\W+){0,2}$/i;
// Parts of a readable identifier: words, CamelCase words, short ALL-CAPS codes, short numbers.
const WORD_PART = /^(?:[A-Z][a-z]{1,15}|[a-z]{2,15}|[A-Z]{2,12}|[A-Z]?[a-z]{1,12}\d{1,3}|[A-Z]\d{1,3}|\d{1,5})$/;
const DIGIT_ZEROS = [
  0x0660, 0x06f0, 0x07c0, 0x0966, 0x09e6, 0x0a66, 0x0ae6, 0x0b66, 0x0be6, 0x0c66, 0x0ce6, 0x0d66, 0x0de6,
  0x0e50, 0x0ed0, 0x0f20, 0x1040, 0x1090, 0x17e0, 0x1810, 0xff10,
];

function normalise(value) {
  let text = String(value)
    .replace(/[\u0001\u0002\uE000-\uF8FF]/g, '') // characters this node uses as placeholders
    .replace(/[\u200B-\u200F\u00AD\u2060\uFEFF]/g, '') // zero-width characters and soft hyphens
    .replace(/[\u00A0\u2002-\u200A\u202F\u205F\u3000]/g, ' ') // unusual spaces
    .replace(/[\u2010-\u2015\u2212\uFE58\uFE63\uFF0D]/g, '-') // unusual dashes
    .replace(/%40/gi, '@')
    .replace(/%2b/gi, '+')
    .replace(/%20/g, ' '); // URL-encoded '@', '+' and ' '
  text = text.replace(/\p{Nd}/gu, (ch) => {
    const cp = ch.codePointAt(0);
    if (cp >= 48 && cp <= 57) return ch;
    const zero = DIGIT_ZEROS.find((z) => cp >= z && cp <= z + 9);
    return zero === undefined ? ch : String(cp - zero); // other scripts' digits -> 0-9
  });
  return text;
}

function luhnValid(digits) {
  let sum = 0;
  let double = false;
  for (let i = digits.length - 1; i >= 0; i -= 1) {
    let d = digits.charCodeAt(i) - 48;
    if (double) {
      d *= 2;
      if (d > 9) d -= 9;
    }
    sum += d;
    double = !double;
  }
  return sum % 10 === 0;
}

// ERR_PAYMENT_TIMEOUT_502, payment-gateway-timeout-504, PaymentGatewayClientV2, UnsupportedOperationException
function isReadableIdentifier(s) {
  const parts = s
    .split(/[_-]+/)
    .flatMap((p) => p.split(/(?<=[a-z0-9])(?=[A-Z])/))
    .filter(Boolean);
  if (parts.length < 2) return false;
  let digitParts = 0;
  for (const part of parts) {
    if (!WORD_PART.test(part)) return false;
    if (/\d/.test(part)) digitParts += 1;
  }
  return digitParts <= 1;
}

function looksLikeToken(s) {
  if (/^\d+$/.test(s) || isReadableIdentifier(s)) return false; // numbers have their own rules
  const upper = /[A-Z]/.test(s);
  const lower = /[a-z]/.test(s);
  const digits = (s.match(/\d/g) || []).length;
  if (/^[a-f0-9]{16,}$/i.test(s) && digits >= 4) return true; // hex keys and hashes
  if (upper && lower && digits >= 3) return true; // mixed case plus digits: API keys, secrets
  if (s.length >= 20 && digits >= 4 && (upper || lower)) return true; // long ids, UUIDs, licence-like runs
  if (s.length >= 20 && upper && lower && digits >= 1) return true;
  return digits === 0 && /^[A-Za-z]{28,}$/.test(s); // very long random letter runs
}

function redactText(value, counts) {
  if (value === null || value === undefined) return '';
  let text = normalise(value);
  if (text.length > MAX_FIELD_LENGTH) text = `${text.slice(0, MAX_FIELD_LENGTH)} ...[truncated]`;
  const mask = (type, label) => () => {
    counts[type] += 1;
    return label;
  };

  // 1. International phone numbers (+country code), in any common separator style
  text = text.replace(/(?<![\w+])\+\d{1,3}(?:[\s.-]{0,2}(?:\(\d{1,5}\)|\d{1,5})){2,6}(?!\d)/g, (match) => {
    const digits = match.replace(/\D/g, '');
    if (digits.length < 7 || digits.length > 15) return match;
    counts.phone += 1;
    return '[PHONE]';
  });

  // 2. Protect real dates and times so the number rules below can't touch them
  const kept = [];
  const protect = (re, isValid) => {
    text = text.replace(re, (match) => {
      if (!isValid(match)) return match;
      kept.push(match);
      return `\u0001${String.fromCharCode(0xe000 + kept.length - 1)}\u0002`;
    });
  };
  protect(
    /(?<![\d.+/-])\d{4}[-./]\d{1,2}[-./]\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?(?![./-]?\d)/g,
    (m) => {
      const [y, mo, d] = m.split(/[-./T ]/).map(Number);
      return y >= 1900 && y <= 2100 && mo >= 1 && mo <= 12 && d >= 1 && d <= 31;
    },
  );
  protect(/(?<![\d.+/-])\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?(?![./-]?\d)/g, (m) => {
    const [a, b] = m.split(/[./-]/).map(Number);
    return (a >= 1 && a <= 31 && b >= 1 && b <= 12) || (a >= 1 && a <= 12 && b >= 1 && b <= 31);
  });
  protect(/(?<![\d:.])\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]\.?m\.?)?(?![\d:])/gi, (m) => {
    const [h, mi] = m.split(':').map((x) => parseInt(x, 10));
    return h <= 23 && mi <= 59;
  });

  // 3. Known secret formats
  text = text.replace(
    /-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|$)/g,
    mask('secret', '[SECRET]'),
  );
  text = text.replace(/\b([Bb]earer|Token|Basic)\s+([A-Za-z0-9._~+/-]{6,}=*)/g, (match, scheme, value) => {
    const secretLooking = /\d/.test(value) || (/[a-z]/.test(value) && /[A-Z]/.test(value)) || value.length >= 24;
    if (!secretLooking) return match;
    counts.secret += 1;
    return `${scheme} [SECRET]`;
  });
  text = text.replace(/\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{6,}\b/g, mask('secret', '[SECRET]'));
  text = text.replace(/\b(?:AKIA|ASIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA|ASCA)[0-9A-Z]{16}\b/g, mask('secret', '[SECRET]'));
  text = text.replace(/\bAIza[0-9A-Za-z_-]{35}\b/g, mask('secret', '[SECRET]'));
  text = text.replace(/\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b/g, mask('secret', '[SECRET]'));
  text = text.replace(/\bxox[abprs]-[A-Za-z0-9-]{10,}\b/g, mask('secret', '[SECRET]'));
  text = text.replace(/\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}/g, mask('secret', '[SECRET]'));

  // 4. Labelled secrets: keep the label, mask the value
  text = text.replace(
    /([?&;](?:token|access_token|id_token|refresh_token|api_?key|apikey|key|code|sig|signature|auth|session|sid|password|pwd|secret)=)([^&#\s]+)/gi,
    (match, prefix) => {
      counts.secret += 1;
      return `${prefix}[SECRET]`;
    },
  );
  text = text.replace(LABELLED_SECRET, (match, label, separator, quote, value) => {
    if (/^\[(?:SECRET|EMAIL|PHONE|CARD|NUMBER)\]/.test(value)) return match; // already masked
    const word = value.toLowerCase().replace(/[.!?]+$/, '');
    if (STATUS_WORDS.has(word)) return match; // "password is invalid", "token was revoked"
    const hasDigit = /\d/.test(value);
    if (CODE_LABEL.test(label) && !hasDigit) return match; // "OTP was late"
    if (!(quote || hasDigit || PASSWORD_LABEL.test(label) || value.length >= 8)) return match;
    counts.secret += 1;
    return `${label}${separator}${quote}[SECRET]${quote}`;
  });
  text = text.replace(
    /(?<![A-Za-z0-9])((?:pin|otp|cvv|cvc|verification|security|one[- ]time|sms|recovery|2fa|mfa)(?:\s+(?:code|number|no\.?|password|pin|digits))?)((?:\s+(?:that|they|he|she|customer|entered|typed|got|received|on|the|back|of|card|is|was|:|=)){0,6}\s*[:=]?\s*)(\d{3,8})(?!\d)/gi,
    (match, label, filler) => {
      counts.secret += 1;
      return `${label}${filler}[SECRET]`;
    },
  );
  text = text.replace(/(?<![A-Za-z0-9])(passwords?|passwd|pwd|passcode)\s+(?=\S*\d)([^\s"',;&]{3,})/gi, (match, label) => {
    counts.secret += 1;
    return `${label} [SECRET]`;
  });

  // 5. Email addresses (also non-ASCII, unusual characters, dot-less hosts such as UPI ids, IP hosts)
  text = text.replace(
    /[\p{L}\p{N}._%+'-]+@(?:(?:[\p{L}\p{N}-]+\.)+\p{L}{2,}|\d{1,3}(?:\.\d{1,3}){3}|\[[\d.]+\])/gu,
    mask('email', '[EMAIL]'),
  );
  text = text.replace(/[^\s@<>()"',;[\]]+@[^\s@<>()"',;[\]]+\.\p{L}{2,}/gu, mask('email', '[EMAIL]'));
  text = text.replace(/(?<![\p{L}\p{N}._%+-])[\p{L}\p{N}._%+-]{2,}@[\p{L}\p{N}-]{2,}(?![\p{L}\p{N}.@-])/gu, mask('email', '[EMAIL]'));

  // 6. Bank account numbers (IBAN), any case, with spaces or dashes
  text = text.replace(/\b[A-Za-z]{2}\d{2}(?:[ -]?[A-Za-z0-9]{4}){2,7}(?:[ -]?[A-Za-z0-9]{1,3})?\b/g, (match) => {
    if ((match.match(/\d/g) || []).length < 10) return match;
    counts.number += 1;
    return '[NUMBER]';
  });

  // 7. Licence / activation keys such as ABCDE-12345-FGHIJ-67890
  text = text.replace(/(?<![A-Za-z0-9-])[A-Za-z0-9]{4,5}(?:-[A-Za-z0-9]{4,5}){3,7}(?![A-Za-z0-9-])/g, (match) => {
    if (!/\d/.test(match) || !/[A-Za-z]/.test(match) || isReadableIdentifier(match)) return match;
    counts.secret += 1;
    return '[SECRET]';
  });

  // 8. Other token-like strings. A run with '/' is a secret only when it looks random as a whole
  //    (AWS-secret shape); otherwise each path segment is checked on its own, so URLs stay readable.
  text = text.replace(/(?<![A-Za-z0-9_+/=-])[A-Za-z0-9_+/=-]{16,}(?![A-Za-z0-9_+/=-])/g, (match) => {
    if (match.includes('/')) {
      const segments = match.split('/');
      const wordy = segments.some(
        (seg) => /^[a-z]{2,}$/.test(seg) || /^[A-Z][a-z]+$/.test(seg) || /^[a-z]+(?:[-_][a-z0-9]+)+$/.test(seg),
      );
      const digits = (match.match(/\d/g) || []).length;
      if (match.length >= 30 && /[A-Z]/.test(match) && /[a-z]/.test(match) && digits >= 1 && !wordy) {
        counts.secret += 1;
        return '[SECRET]';
      }
      return segments
        .map((seg) => {
          if (seg.length < 16 || !looksLikeToken(seg)) return seg;
          counts.secret += 1;
          return '[SECRET]';
        })
        .join('/');
    }
    if (!looksLikeToken(match)) return match;
    counts.secret += 1;
    return '[SECRET]';
  });

  // 9. Card numbers: 13-19 digits. With space, dot or dash separators -> [CARD] when Luhn-valid,
  //    otherwise [NUMBER]. With other separators (comma, slash, underscore, newline) only Luhn-valid
  //    runs are masked, so lists of short numbers stay readable.
  text = text.replace(/(?<!\d)\d(?:[ .-]{0,2}\d){12,18}(?!\d)/g, (match) => {
    const digits = match.replace(/\D/g, '');
    if (luhnValid(digits)) {
      counts.card += 1;
      return '[CARD]';
    }
    counts.number += 1;
    return '[NUMBER]';
  });
  text = text.replace(/(?<!\d)\d(?:[^A-Za-z0-9]{0,3}\d){12,18}(?!\d)/g, (match) => {
    if (!luhnValid(match.replace(/\D/g, ''))) return match;
    counts.card += 1;
    return '[CARD]';
  });

  // 10. Other phone numbers: 7-15 digits that are shaped like a phone number. Two-group numbers such
  //     as "500-1000" (a count range) or "ERR-1001-2002" stay, unless they follow a word like "call".
  text = text.replace(/(?<![\w+])(?:\(\d{1,4}\)[\s.-]?)?\d{2,15}(?:[\s.-]\d{2,8}){0,5}(?!\d)/g, (match, offset, whole) => {
    const digits = match.replace(/\D/g, '');
    if (digits.length < 7 || digits.length > 15) return match;
    const groups = match.replace(/[()]/g, ' ').trim().split(/[\s.-]+/).filter(Boolean);
    const leadingZero = /^\(?0/.test(match);
    const dotsOnly = match.includes('.') && !/[\s-]/.test(match);
    if (dotsOnly && groups.length >= 3 && !leadingZero && groups.map((g) => g.length).join(',') !== '3,3,4') {
      return match; // IP addresses and version numbers
    }
    if (dotsOnly && groups.length === 2 && groups[1].length <= 2) return match; // prices such as 12500.50
    const before = whole.slice(Math.max(0, offset - 30), offset);
    const phoneShaped =
      /^\(\d/.test(match) ||
      groups.length >= 3 ||
      (leadingZero && digits.length >= 9) ||
      digits.length >= 10 ||
      PHONE_CONTEXT.test(before);
    if (!phoneShaped) return match;
    counts.phone += 1;
    return '[PHONE]';
  });

  // 11. Any other long run of digits (account numbers, order ids, ...)
  text = text.replace(/(?<!\d)\d{8,}(?!\d)/g, mask('number', '[NUMBER]'));

  // Put the protected dates and times back.
  return text.replace(/\u0001([\uE000-\uF8FF])\u0002/g, (match, code) => kept[code.charCodeAt(0) - 0xe000]);
}

const results = [];
for (const item of $input.all()) {
  const source = item.json;
  const counts = { email: 0, phone: 0, card: 0, number: 0, secret: 0 };
  const out = {};
  for (const field of TEXT_FIELDS) {
    out[field] = redactText(source[field], counts);
  }
  const minutes = source.minutes_since_start;
  if (typeof minutes === 'string') {
    out.minutes_since_start = redactText(minutes, counts);
  } else {
    // A number is passed on only if it is a plausible number of minutes (0 to one year).
    out.minutes_since_start = Number.isFinite(minutes) && minutes >= 0 && minutes <= MAX_MINUTES ? minutes : null;
  }
  const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
  out.redaction = { total, ...counts };
  results.push({ json: out });
}
return results;
