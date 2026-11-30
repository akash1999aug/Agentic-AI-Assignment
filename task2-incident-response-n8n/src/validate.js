// n8n Code node: "Validate Decision"   (mode: Run Once for All Items)
//
// Decision validation with simple, explainable rules (no second LLM):
//   1. The main team must exist in the Team Directory sheet; if it doesn't, the incident goes to the
//      catch-all team from the sheet, with that team's standard first action. An extra team that is
//      not in the sheet (or is the same as the main team) is dropped.
//   2. Contacts always come from the sheet. If the agent wrote something else, the sheet wins, also
//      for email addresses and #channels written inside the free text. The message for customers
//      must not contain internal contacts at all.
//   3. Severity: never below the derived severity_hint, and at most one level above it.
//   4. The first action must fit the severity:
//        high   -> escalate now: page / call / escalate (or post/alert "now"), and no "wait and see"
//        medium -> contact the team: post / email / message / notify, and no "wait and see"
//        low    -> a ticket or email, and no paging anyone at 3 a.m.
//      Otherwise it is replaced with the standard action for that severity (the medium one says
//      "within 15 minutes"). For high and medium it must also say where to escalate.
//   5. The tone must fit the urgency: new -> calm or firm (firm if severity is high),
//      ongoing -> firm or urgent, prolonged -> urgent. A high-severity customer message must not play
//      the problem down, and a prolonged incident's customer message apologises for the wait.
// Every adjustment is recorded as a failed check, so the front desk sees what was changed.
//
// Input items: the rows from "Read Team Directory". It also reads "Enrich Context" (the redacted
// incident) and "Incident Routing Agent" (the agent's structured answer).

const CATCH_ALL_TEAM = 'Platform and site reliability';
const LEVELS = ['low', 'medium', 'high'];
const TONES_FOR_URGENCY = { new: ['calm', 'firm'], ongoing: ['firm', 'urgent'], prolonged: ['urgent'] };
const STANDARD_CUSTOMER_UPDATE =
  "We're aware of the problem and our team is working on it. We'll update you as soon as it's fixed.";
const EMAIL_RE = /[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}/g;
const HAS_EMAIL = /[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}/;
const CHANNEL_RE = /(?<![\w&/#])#([A-Za-z][A-Za-z0-9_-]*)/g; // #payments-oncall, also inside `...`, *...*, [...]
const HAS_CHANNEL = /(?<![\w&/#])#[A-Za-z]/;
const NOT_NOW =
  /\b(wait and see|no action|do nothing|ignore|don'?t (?:page|call|escalate)|do not (?:page|call|escalate)|hold off|not urgent|no need to (?:page|call|escalate))\b/i;
const PLAYED_DOWN =
  /\b(no worries|no need to (?:worry|panic)|nothing to (?:worry about|see)|don'?t worry|everything (?:is|will be) (?:fine|ok|okay|normal)|all (?:calm|fine)|not a big deal|minor glitch|nothing serious|no impact)\b/i;
const GENERIC_TOKENS = new Set(['shopnow', 'example', 'com', 'net', 'org', 'oncall', 'on', 'call', 'team', 'support', 'help', 'mail', 'email', 'and']);

const ACTION_RULES = {
  high: {
    ok: (a) =>
      (/\b(page|paging|call|phone|escalat\w*)\b/i.test(a) ||
        (/\b(post|message|alert|notify)\b/i.test(a) && /\b(now|immediately|right away|urgent\w*)\b/i.test(a))) &&
      !NOT_NOW.test(a),
    standard: (t) =>
      `Page the ${t.team} on-call now: post in ${t.escalation_channel} and email ${t.on_call_contact} with what customers are reporting. Don't wait for more reports.`,
  },
  medium: {
    ok: (a) => /\b(post|message|email|contact|notify|alert|escalat\w*|page|raise|tell)\b/i.test(a) && !NOT_NOW.test(a),
    standard: (t) =>
      `Post in ${t.escalation_channel} and email ${t.on_call_contact} within 15 minutes with what customers are reporting.`,
  },
  low: {
    ok: (a) =>
      /\b(ticket|email|log|raise|message|post|contact|note)\b/i.test(a) &&
      !/\b(page|paging|wake|immediately|urgent\w*|call\b.*\bnow)\b/i.test(a),
    standard: (t) =>
      `Raise a ticket with the ${t.team} team and email ${t.on_call_contact}. It isn't urgent, so nobody needs to be called out. If more customers report it, post in ${t.escalation_channel}.`,
  },
};

function norm(value) {
  return String(value ?? '')
    .toLowerCase()
    .replace(/&/g, ' and ')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

function tokensOf(value) {
  return String(value ?? '')
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((t) => t.length >= 2 && !GENERIC_TOKENS.has(t));
}

function findTeam(rows, name) {
  const wanted = norm(name);
  if (!wanted) return null;
  return (
    rows.find((r) => norm(r.team) === wanted) ||
    rows.find((r) => norm(r.team).includes(wanted) || wanted.includes(norm(r.team))) ||
    null
  );
}

function asTeam(row) {
  return {
    team: String(row.team).trim(),
    owns: String(row.owns ?? '').trim(),
    on_call_contact: String(row.on_call_contact ?? '').trim(),
    escalation_channel: String(row.escalation_channel ?? '').trim(),
  };
}

function readDecision(agentJson) {
  let decision = agentJson?.output ?? agentJson ?? {};
  if (typeof decision === 'string') {
    try {
      decision = JSON.parse(decision);
    } catch (error) {
      decision = { reasoning: decision };
    }
  }
  return decision;
}

const rows = $input
  .all()
  .map((item) => item.json)
  .filter((row) => row?.team);
const incident = $('Enrich Context').first().json;
const decision = readDecision($('Incident Routing Agent').first().json);
const checks = [];
const check = (name, passed, note) => checks.push({ check: name, passed, note });

if (rows.length === 0) {
  throw new Error('The Team Directory sheet returned no rows: check the sheet name and the Google Sheets credential.');
}
const knownEmails = new Set(rows.map((r) => String(r.on_call_contact ?? '').trim().toLowerCase()));
const knownChannels = new Set(rows.map((r) => String(r.escalation_channel ?? '').trim().toLowerCase()));

// 1 + 2. Main team and its contacts come from the sheet.
let primaryRow = findTeam(rows, decision.primary_team);
const teamReplaced = !primaryRow;
if (primaryRow) {
  check('Team exists in the Team Directory', true, `"${primaryRow.team}" found in the sheet.`);
} else {
  primaryRow = findTeam(rows, CATCH_ALL_TEAM) || rows[0];
  check(
    'Team exists in the Team Directory',
    false,
    `The agent suggested "${decision.primary_team || '(nothing)'}", which is not in the sheet; routed to "${primaryRow.team}" instead.`,
  );
}
const primary = asTeam(primaryRow);
const agentContact = String(decision.primary_on_call_contact ?? '').trim();
const agentChannel = String(decision.primary_escalation_channel ?? '').trim();
const contactsMatch =
  agentContact.toLowerCase() === primary.on_call_contact.toLowerCase() &&
  agentChannel.toLowerCase() === primary.escalation_channel.toLowerCase();
check(
  'Contacts come from the Team Directory',
  contactsMatch,
  contactsMatch
    ? 'On-call contact and escalation channel match the sheet.'
    : `Used the sheet's contacts (${primary.on_call_contact}, ${primary.escalation_channel}) instead of the agent's (${agentContact || 'none'}, ${agentChannel || 'none'}).`,
);

let secondary = null;
const secondaryName = String(decision.secondary_team ?? '').trim();
if (secondaryName && !/^(none|n\/a|no|-)$/i.test(secondaryName)) {
  const row = findTeam(rows, secondaryName);
  if (row && norm(row.team) !== norm(primary.team)) {
    secondary = asTeam(row);
    check('Extra team exists in the Team Directory', true, `"${row.team}" found in the sheet.`);
  } else {
    check('Extra team exists in the Team Directory', false, `Dropped "${secondaryName}": not in the sheet, or the same as the main team.`);
  }
}

// 3. Severity: not below the derived hint, at most one level above it.
const hintLevel = Math.max(0, LEVELS.indexOf(incident.severity_hint));
let agentLevel = LEVELS.indexOf(String(decision.severity ?? '').toLowerCase());
if (agentLevel < 0) agentLevel = hintLevel;
const finalLevel = Math.min(Math.max(agentLevel, hintLevel), hintLevel + 1);
const severity = LEVELS[finalLevel];
check(
  'Severity fits the incident',
  finalLevel === agentLevel,
  finalLevel === agentLevel
    ? `${severity} (derived hint was ${incident.severity_hint}).`
    : `The agent said ${LEVELS[agentLevel]}; adjusted to ${severity} (the hint was ${incident.severity_hint}, and the agent may raise it by one level at most).`,
);

// 2 (continued). An email or #channel in the text that is not in the sheet is replaced with the real
// contact of the team it refers to; if that is unclear and two teams are involved, with a pointer.
const invented = [];
const teamFor = (contact) => {
  const wanted = new Set(tokensOf(contact));
  for (const team of secondary ? [primary, secondary] : [primary]) {
    const known = new Set([...tokensOf(team.on_call_contact), ...tokensOf(team.escalation_channel), ...tokensOf(team.team)]);
    if ([...wanted].some((t) => known.has(t))) return team;
  }
  return secondary ? null : primary;
};
const keepKnownContacts = (text) =>
  String(text ?? '')
    .replace(EMAIL_RE, (email) => {
      if (knownEmails.has(email.toLowerCase())) return email;
      invented.push(email);
      const team = teamFor(email);
      return team ? team.on_call_contact : 'the on-call contact shown above';
    })
    .replace(CHANNEL_RE, (match) => {
      if (knownChannels.has(match.toLowerCase())) return match;
      invented.push(match);
      const team = teamFor(match);
      return team ? team.escalation_channel : 'the escalation channel shown above';
    });

// 4. First action vs severity (and it must say where to escalate).
const rule = ACTION_RULES[severity];
let firstAction = keepKnownContacts(decision.first_action).trim();
let reasoning = keepKnownContacts(decision.reasoning).trim();
if (teamReplaced) {
  firstAction = rule.standard(primary);
  reasoning = `No team in the directory clearly matches the agent's suggestion ("${decision.primary_team || 'none'}"), so this goes to ${primary.team}, the catch-all team.`;
  check('First action fits the severity', false, `Replaced the agent's first action because it named a team that is not in the sheet.`);
} else if (firstAction && rule.ok(firstAction)) {
  check('First action fits the severity', true, `Appropriate for ${severity.toUpperCase()} severity.`);
} else {
  const original = firstAction || '(none given)';
  firstAction = rule.standard(primary);
  check(
    'First action fits the severity',
    false,
    `"${original}" did not fit ${severity.toUpperCase()} severity; replaced with the standard ${severity}-severity action.`,
  );
}
if (severity !== 'low' && !firstAction.includes(primary.escalation_channel) && !firstAction.includes(primary.on_call_contact)) {
  firstAction = `${firstAction} Escalation channel: ${primary.escalation_channel}; on-call: ${primary.on_call_contact}.`;
  check('First action says where to escalate', false, "Added the team's escalation channel and on-call contact.");
}
check(
  'Contacts in the text come from the Team Directory',
  invented.length === 0,
  invented.length === 0
    ? 'Every email address and channel mentioned is in the sheet.'
    : `Replaced contact details that are not in the sheet: ${[...new Set(invented)].join(', ')}.`,
);

// 5. Tone vs urgency, and a customer message that fits.
const urgency = incident.urgency in TONES_FOR_URGENCY ? incident.urgency : 'ongoing';
const article = /^[aeiou]/.test(urgency) ? 'an' : 'a';
let tone = String(decision.tone ?? '').toLowerCase();
let allowed = TONES_FOR_URGENCY[urgency];
if (severity === 'high') allowed = allowed.filter((t) => t !== 'calm');
if (allowed.includes(tone)) {
  check('Tone fits the urgency', true, `"${tone}" suits ${article} ${urgency} incident.`);
} else {
  const original = tone || '(none given)';
  tone = allowed[0];
  check('Tone fits the urgency', false, `"${original}" didn't suit ${article} ${urgency}, ${severity}-severity incident; set to "${tone}".`);
}

let customerUpdate = String(decision.customer_update ?? '').trim();
const customerProblems = [];
if (!customerUpdate) customerProblems.push('it was empty');
if (HAS_EMAIL.test(customerUpdate) || HAS_CHANNEL.test(customerUpdate)) customerProblems.push('it named internal contacts');
if (severity === 'high' && PLAYED_DOWN.test(customerUpdate)) customerProblems.push('it played down a high-severity problem');
if (customerProblems.length) {
  customerUpdate = STANDARD_CUSTOMER_UPDATE;
  check('Customer message fits', false, `Replaced the customer message because ${customerProblems.join(' and ')}.`);
}
if (urgency === 'prolonged' && !/\b(sorry|apolog\w*)\b/i.test(customerUpdate)) {
  customerUpdate = `We're sorry this is taking a while. ${customerUpdate}`;
  check('Customer message apologises for the wait', false, 'Added an apology because the incident has been going on for over an hour.');
}

return [
  {
    json: {
      severity,
      severity_reason: incident.severity_reason,
      urgency,
      urgency_reason: incident.urgency_reason,
      minutes_since_start: incident.minutes_since_start,
      primary,
      secondary,
      first_action: firstAction,
      customer_update: customerUpdate,
      tone,
      reasoning,
      checks,
      adjusted: checks.some((c) => !c.passed),
      redaction: incident.redaction ?? { total: 0 },
    },
  },
];
