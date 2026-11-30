// n8n Code node: "Front-Desk Summary"   (mode: Run Once for All Items)
//
// Turns the validated decision into something a non-technical front-desk agent can read and act on
// in under 30 seconds: a short text summary (field "summary") plus the same facts as labelled fields.

const ICON = { high: '🔴', medium: '🟠', low: '🟢' };
const TONE_TEXT = {
  calm: 'Calm and factual: say what customers report and that the team has been told.',
  firm: 'Firm: ask the team to confirm who owns it right now.',
  urgent: 'Urgent: say how long it has been going on and ask for an immediate response.',
};
const PII_LABELS = {
  email: ['email address', 'email addresses'],
  phone: ['phone number', 'phone numbers'],
  card: ['card number', 'card numbers'],
  number: ['long number', 'long numbers'],
  secret: ['key, token or password', 'keys, tokens or passwords'],
};

function minutesText(minutes) {
  if (minutes === null || minutes === undefined) return 'start time unknown';
  if (minutes < 60) return `${minutes} min since the first report`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return `${hours} h ${rest ? `${rest} min ` : ''}since the first report`;
}

const d = $input.first().json;
const severity = String(d.severity).toUpperCase();
const urgency = String(d.urgency).toUpperCase();
const header = `${ICON[d.severity] ?? '⚪'} ${severity} severity · ${urgency} (${minutesText(d.minutes_since_start)})`;

const contactLine = `${d.primary.team}: on-call ${d.primary.on_call_contact}, channel ${d.primary.escalation_channel}`;
const alsoLine = d.secondary
  ? `${d.secondary.team}: on-call ${d.secondary.on_call_contact}, channel ${d.secondary.escalation_channel}`
  : 'No other team needed';

const failed = d.checks.filter((c) => !c.passed);
const checksLine = failed.length
  ? `⚠ Adjusted by the checks: ${failed.map((c) => c.note).join(' ')}`
  : '✔ Team and contacts match the Team Directory · ✔ first action fits the severity · ✔ tone fits the urgency';

const removed = Object.entries(PII_LABELS)
  .filter(([key]) => (d.redaction?.[key] ?? 0) > 0)
  .map(([key, [one, many]]) => `${d.redaction[key]} ${d.redaction[key] === 1 ? one : many}`);
const privacyLine = removed.length
  ? `🔒 ${removed.join(', ')} removed from the report before the AI saw it.`
  : '🔒 No personal or secret details were found in the report.';

const lines = [
  header,
  '',
  `CONTACT:  ${d.primary.team}`,
  `   On-call:            ${d.primary.on_call_contact}`,
  `   Escalation channel: ${d.primary.escalation_channel}`,
];
if (d.secondary) {
  lines.push(
    `ALSO CONTACT:  ${d.secondary.team}`,
    `   On-call:            ${d.secondary.on_call_contact}`,
    `   Escalation channel: ${d.secondary.escalation_channel}`,
  );
}
lines.push(
  '',
  `DO THIS FIRST:  ${d.first_action}`,
  `HOW TO SOUND:  ${TONE_TEXT[d.tone] ?? d.tone}`,
  `TELL CUSTOMERS:  "${d.customer_update}"`,
  `WHY:  ${d.reasoning || d.primary.owns}`,
  '',
  checksLine,
  privacyLine,
);

return [
  {
    json: {
      summary: lines.join('\n'),
      Severity: `${severity} (${d.severity_reason})`,
      Urgency: `${urgency} (${d.urgency_reason})`,
      'Team to contact': contactLine,
      'Also contact': alsoLine,
      'Do this first': d.first_action,
      'How to sound': TONE_TEXT[d.tone] ?? d.tone,
      'Tell customers': d.customer_update,
      Why: d.reasoning || d.primary.owns,
      Checks: failed.length ? failed.map((c) => `${c.check}: ${c.note}`).join(' | ') : 'All checks passed',
      Privacy: privacyLine,
    },
  },
];
