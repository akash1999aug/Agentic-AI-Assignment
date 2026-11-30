// Local stand-in for the Anthropic Messages API, for an n8n end-to-end test without an API key.
// Turn 1: call the Team Directory tool. Turn 2: answer through format_final_json_response,
// choosing the team from the rows the tool returned. Every request body is logged for inspection.
import http from 'node:http';
import { appendFileSync, writeFileSync } from 'node:fs';

const PORT = Number(process.env.STUB_PORT || 8787);
const LOG = process.env.STUB_LOG || 'stub-requests.jsonl';
writeFileSync(LOG, '');

const textOf = (content) =>
  typeof content === 'string' ? content : (content || []).map((b) => (b.type === 'text' ? b.text : '')).join('\n');

function decide(prompt, rows) {
  const p = prompt.toLowerCase();
  const severity = (p.match(/severity_hint:\s*(low|medium|high)/) || [])[1] || 'medium';
  const urgency = (p.match(/urgency:\s*(new|ongoing|prolonged)/) || [])[1] || 'ongoing';
  let team = 'Platform and site reliability';
  if (/checkout|card|payment|charged/.test(p)) team = 'Payments backend';
  else if (/search|product photo|listing/.test(p)) team = 'Catalog and search';
  else if (/log in|password|sign in/.test(p)) team = 'Accounts and login';
  const row = rows.find((r) => r.team === team) || {};
  const action = {
    high: `Page the ${team} on-call now through ${row.escalation_channel} and email ${row.on_call_contact}.`,
    medium: `Post in ${row.escalation_channel} and email ${row.on_call_contact} within 15 minutes.`,
    low: `Raise a ticket and email ${row.on_call_contact}.`,
  }[severity];
  return {
    primary_team: team,
    primary_on_call_contact: row.on_call_contact,
    primary_escalation_channel: row.escalation_channel,
    secondary_team: '',
    severity,
    first_action: action,
    customer_update: 'We know about the problem and our team is working on it. We will update you soon.',
    tone: { new: 'calm', ongoing: 'firm', prolonged: 'urgent' }[urgency],
    reasoning: `The reported symptoms match what ${team} owns. (stub model)`,
  };
}

http
  .createServer((req, res) => {
    let raw = '';
    req.on('data', (chunk) => (raw += chunk));
    req.on('end', () => {
      let body = {};
      try {
        body = JSON.parse(raw);
      } catch {}
      appendFileSync(LOG, `${JSON.stringify({ url: req.url, headers: req.headers, body })}\n`);
      if (!req.url.startsWith('/v1/messages')) {
        res.writeHead(404, { 'content-type': 'application/json' });
        res.end(JSON.stringify({ type: 'error', error: { type: 'not_found_error', message: req.url } }));
        return;
      }
      const messages = body.messages || [];
      const blocks = messages.flatMap((m) => (Array.isArray(m.content) ? m.content : []));
      const toolResults = blocks.filter((b) => b.type === 'tool_result');
      const calledFormat = blocks.some((b) => b.type === 'tool_use' && b.name === 'format_final_json_response');
      const toolNames = (body.tools || []).map((t) => t.name);
      const directoryTool = toolNames.find((n) => /team/i.test(n)) || toolNames[0];
      let content;
      let stop;
      if (calledFormat) {
        content = [{ type: 'text', text: 'Done.' }];
        stop = 'end_turn';
      } else if (toolResults.length === 0) {
        content = [{ type: 'tool_use', id: 'toolu_stub_dir', name: directoryTool, input: {} }];
        stop = 'tool_use';
      } else {
        // n8n wraps tool output as [{"response": "<json string>"}]; unwrap until we reach the rows.
        const unwrap = (value) => {
          if (typeof value === 'string') {
            try {
              return unwrap(JSON.parse(value));
            } catch {
              return value;
            }
          }
          if (Array.isArray(value) && value.length && value.every((v) => v && typeof v === 'object' && 'response' in v)) {
            return value.flatMap((v) => [].concat(unwrap(v.response)));
          }
          if (value && typeof value === 'object' && !Array.isArray(value) && 'response' in value) return unwrap(value.response);
          return value;
        };
        const unwrapped = unwrap(textOf(toolResults[toolResults.length - 1].content));
        const rows = Array.isArray(unwrapped) ? unwrapped.filter((r) => r && r.team) : [];
        const prompt = textOf(messages.find((m) => m.role === 'user')?.content);
        content = [{ type: 'tool_use', id: 'toolu_stub_fmt', name: 'format_final_json_response', input: { output: decide(prompt, rows) } }];
        stop = 'tool_use';
      }
      res.writeHead(200, { 'content-type': 'application/json', 'request-id': 'req_stub' });
      res.end(
        JSON.stringify({
          id: `msg_stub_${Date.now()}`,
          type: 'message',
          role: 'assistant',
          model: body.model,
          content,
          stop_reason: stop,
          stop_sequence: null,
          usage: { input_tokens: 100, output_tokens: 40 },
        }),
      );
    });
  })
  .listen(PORT, '127.0.0.1', () => console.log(`stub anthropic listening on ${PORT}`));
