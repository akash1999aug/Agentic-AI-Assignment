// n8n Code node: "Enrich Context"   (mode: Run Once for All Items)
//
// Turns the front desk's plain-language report (already redacted) into two derived values that the
// agent and the validation step use. Thresholds:
//
//   severity_hint  - from how many customers are affected
//       site-wide, or about 100+ customers ............ high
//       about 10-99 customers, or number unknown ...... medium   (unknown = assume medium, not low)
//       under 10 customers ............................ low
//     then raised one level (max high) when the symptoms touch a business-critical area:
//       payments / checkout, login / accounts, site availability, customer data / security
//
//   urgency        - from minutes since the first report
//       under 15 minutes .............................. new
//       15 to 60 minutes .............................. ongoing
//       over 60 minutes ............................... prolonged
//       not given ..................................... ongoing (assume it has been going on a while)

const LEVELS = ['low', 'medium', 'high'];

const CRITICAL_AREAS = [
  {
    area: 'payments or checkout',
    re: /\b(payments?|pay|paying|paid|checkout|check-out|card|cards|charged|charge|charges|refunds?|billing|invoices?)\b/i,
  },
  {
    area: 'login or accounts',
    re: /\b(log ?in|logging in|sign ?in|signing in|locked out|passwords?|otp|2fa|one-time code|verification code|account access)\b/i,
  },
  {
    area: 'site availability',
    re: /\b(outage|(?:site|website|app|shop|page|pages|checkout|everything)\s+(?:is\s+|are\s+|was\s+|went\s+)?(?:completely\s+|totally\s+)?down|(?:is|are|was|went|completely|totally)\s+down|not loading|won'?t load|doesn'?t load|(?:service|site|website|app|page)\s+(?:is\s+)?unavailable|timing out|time ?outs?|crash(?:es|ed|ing)?|bad gateway|internal server error|gateway time-?out|(?:http|error|status)\s*:?\s*5\d\d|5\d\d\s+(?:errors?|bad gateway|internal server error|service unavailable|gateway time-?out))\b/i,
  },
  {
    area: 'customer data or security',
    re: /\b(someone else'?s|another (?:customer|person)'?s|other (?:customers|people)'?s?|data (?:leak|exposure|breach)|leak(?:ed|ing)?|breach|hacked|phishing|fraud|suspicious|security)\b/i,
  },
];

const PEOPLE = /\b(customers?|users?|people|persons?|shoppers?|buyers?|clients?|members?|accounts?|orders?|callers?)\b/;
const TIME_UNIT = /^\s*(?:min(?:ute)?s?|hours?|hrs?|h|secs?|seconds?|days?|weeks?)\b/;
const NUMBER_WORDS = {
  one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, eleven: 11, twelve: 12,
  thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16, seventeen: 17, eighteen: 18, nineteen: 19, twenty: 20,
  thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90,
};
const NUMBER_WORD_RE = new RegExp(`\\b(${Object.keys(NUMBER_WORDS).join('|')})\\b`, 'g');
const SITE_WIDE =
  /\b(everyone|everybody|all (?:customers|users|shoppers)|nobody can|no one can|whole (?:site|website|app|shop)|entire (?:site|website|app|shop)|site[- ]wide|total outage)\b|\b(?:site|website|app|shop) (?:is )?(?:completely |totally )?down\b/;
const NEGATED_SCOPE = /\b(?:not|n't|only)\s+(?:quite\s+)?(?:every(?:one|body)|all)\b|\bnot\s+the\s+(?:whole|entire)\b/;

// "twenty five" -> 25, "two hundred" -> "2 hundred", "a couple (of) hundred" -> "2 hundred", "a dozen" -> 12
function wordsToDigits(text) {
  return text
    .replace(
      /\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[\s-](one|two|three|four|five|six|seven|eight|nine)\b/g,
      (match, tens, unit) => String(NUMBER_WORDS[tens] + NUMBER_WORDS[unit]),
    )
    .replace(NUMBER_WORD_RE, (word) => String(NUMBER_WORDS[word]))
    .replace(/\ba couple(?: of)?(?=\s+(?:hundred|thousand)\b)/g, '2')
    .replace(/\ba dozen\b/g, '12');
}

// Quantity words, used when no number sits next to a word like "customers".
function wordEstimate(text) {
  if (/\b(?:a few|few|several|some|many)\s+thousand\b|\bthousands\b/.test(text)) return { n: 3000, basis: '"thousands" of customers' };
  if (/\ba thousand\b/.test(text)) return { n: 1000, basis: 'about a thousand customers' };
  if (/\b(?:a few|few|several|some|many)\s+hundred\b|\bhundreds\b/.test(text)) return { n: 300, basis: '"hundreds" of customers' };
  if (/\ba hundred\b/.test(text)) return { n: 100, basis: 'about a hundred customers' };
  if (/\b(?:few )?dozens?\b/.test(text)) return { n: 30, basis: '"dozens" of customers' };
  if (/\b(many|lots|loads|a lot|plenty)\b/.test(text)) return { n: 40, basis: '"many" customers' };
  if (/\b(several|some|a number of)\b/.test(text)) return { n: 8, basis: '"several" customers' };
  if (/\b(couple|few|handful|single|just me|a customer)\b/.test(text)) return { n: 3, basis: 'a few customers' };
  return null;
}

function estimateUsers(value) {
  const raw = String(value ?? '').toLowerCase();
  if (!raw.trim()) return { estimate: null, siteWide: false, basis: 'not given' };
  const siteWide = SITE_WIDE.test(raw) && !NEGATED_SCOPE.test(raw); // "not everyone" is not site-wide

  const text = wordsToDigits(raw)
    .replace(/(\d)[ ,](?=\d{3}\b)/g, '$1') // "1 200" or "1,200" -> "1200"
    .replace(/\b\d{1,2}[:.]\d{2}\s*(?:a\.?m\.?|p\.?m\.?)?(?![a-z\d])/g, ' ') // clock times: 10:15, 9.30 am
    .replace(/\b\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?)(?![a-z])/g, ' '); // 9 am, 9 a.m.

  // Every remaining number, except durations like "30 minutes".
  const candidates = [];
  for (const m of text.matchAll(/(\d+(?:\.\d+)?)\s*(k|thousand|hundred)?\b/g)) {
    const after = text.slice(m.index + m[0].length);
    if (!m[2] && TIME_UNIT.test(after)) continue;
    let n = parseFloat(m[1]);
    if (m[2] === 'k' || m[2] === 'thousand') n *= 1000;
    else if (m[2] === 'hundred') n *= 100;
    candidates.push({ n: Math.round(n), nearPeople: PEOPLE.test(after.slice(0, 30)) });
  }

  // A number next to "customers" wins; then a quantity word ("hundreds"); then the largest number
  // (it is safer to over- than under-react).
  let estimate = null;
  let basis = '';
  const preferred = candidates.filter((c) => c.nearPeople);
  const words = wordEstimate(text);
  if (preferred.length) {
    estimate = preferred.reduce((max, c) => Math.max(max, c.n), 0);
    basis = `about ${estimate} customers`;
  } else if (words) {
    estimate = words.n;
    basis = words.basis;
  } else if (candidates.length) {
    estimate = candidates.reduce((max, c) => Math.max(max, c.n), 0);
    basis = `about ${estimate} customers`;
  }
  if (siteWide) {
    estimate = Math.max(estimate ?? 0, 1000);
    basis = 'described as site-wide (everyone affected)';
  }
  return { estimate, siteWide, basis: basis || 'number of customers unclear' };
}

function parseMinutes(value) {
  if (typeof value === 'number' && Number.isFinite(value)) return Math.max(0, value);
  const text = String(value ?? '').toLowerCase().trim();
  if (!text) return null;
  if (/^\d+(?:\.\d+)?$/.test(text)) return parseFloat(text);
  let m = text.match(/(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\b/);
  if (m) return Math.round(parseFloat(m[1]) * 60);
  m = text.match(/(\d+)\s*(?:m|min|mins|minute|minutes)\b/);
  if (m) return parseInt(m[1], 10);
  if (/half an hour/.test(text)) return 30;
  if (/\b(an|one) hour\b/.test(text)) return 60;
  m = text.match(/(\d+)/);
  return m ? parseInt(m[1], 10) : null;
}

function deriveSeverity(users, symptomsText) {
  let level;
  let reason;
  if (users.siteWide || (users.estimate ?? 0) >= 100) {
    level = 2;
    reason = `${users.basis} (100+ or site-wide = high)`;
  } else if (users.estimate === null) {
    level = 1;
    reason = 'number of affected customers unknown, so assume medium';
  } else if (users.estimate >= 10) {
    level = 1;
    reason = `${users.basis} (10-99 = medium)`;
  } else {
    level = 0;
    reason = `${users.basis} (under 10 = low)`;
  }
  const areas = CRITICAL_AREAS.filter((c) => c.re.test(symptomsText)).map((c) => c.area);
  if (areas.length && level < 2) {
    level += 1;
    reason += `; raised one level because it affects ${areas.join(' and ')}`;
  } else if (areas.length) {
    reason += `; business-critical area: ${areas.join(' and ')}`;
  }
  return { severity: LEVELS[level], reason, areas };
}

function deriveUrgency(minutes) {
  if (minutes === null) return { urgency: 'ongoing', reason: 'start time not given, so treat it as ongoing' };
  if (minutes < 15) return { urgency: 'new', reason: `${minutes} min since the first report (under 15 = new)` };
  if (minutes <= 60) return { urgency: 'ongoing', reason: `${minutes} min since the first report (15-60 = ongoing)` };
  return { urgency: 'prolonged', reason: `${minutes} min since the first report (over 60 = prolonged)` };
}

const results = [];
for (const item of $input.all()) {
  const incident = item.json;
  const users = estimateUsers(incident.users_affected);
  const minutes = parseMinutes(incident.minutes_since_start);
  const symptoms = `${incident.error_summary ?? ''} ${incident.specific_error ?? ''}`;
  const severity = deriveSeverity(users, symptoms);
  const urgency = deriveUrgency(minutes);
  results.push({
    json: {
      error_summary: incident.error_summary ?? '',
      specific_error: incident.specific_error ?? '',
      users_affected: incident.users_affected ?? '',
      users_affected_estimate: users.estimate,
      site_wide: users.siteWide,
      minutes_since_start: minutes,
      severity_hint: severity.severity,
      severity_reason: severity.reason,
      critical_areas: severity.areas,
      urgency: urgency.urgency,
      urgency_reason: urgency.reason,
      redaction: incident.redaction ?? { total: 0 },
    },
  });
}
return results;
