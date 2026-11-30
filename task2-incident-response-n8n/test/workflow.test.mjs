// Structural checks on the exported n8n workflow (no n8n needed).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { NAMES, buildWorkflow } from '../scripts/build-workflow.mjs';
import { WORKFLOW_PATH, loadCode } from './harness.mjs';

const exported = JSON.parse(readFileSync(WORKFLOW_PATH, 'utf8'));
const byName = Object.fromEntries(exported.nodes.map((node) => [node.name, node]));

test('the exported JSON is up to date with src/ (run: node scripts/build-workflow.mjs)', () => {
  assert.deepEqual(exported, buildWorkflow());
});

test('every connection points at a node that exists', () => {
  for (const [source, outputs] of Object.entries(exported.connections)) {
    assert.ok(byName[source], `missing source ${source}`);
    for (const branches of Object.values(outputs)) {
      for (const branch of branches) for (const link of branch) assert.ok(byName[link.node], `missing target ${link.node}`);
    }
  }
  assert.equal(new Set(exported.nodes.map((n) => n.name)).size, exported.nodes.length, 'node names must be unique');
});

test('main path follows the assignment order', () => {
  const order = [NAMES.trigger, NAMES.input, NAMES.redact, NAMES.enrich, NAMES.agent, NAMES.readDirectory, NAMES.validate, NAMES.format];
  for (let i = 0; i < order.length - 1; i += 1) {
    assert.equal(exported.connections[order[i]].main[0][0].node, order[i + 1]);
  }
  assert.equal(byName[NAMES.trigger].type, 'n8n-nodes-base.manualTrigger');
});

test('the agent has a Claude model, the Google Sheets tool and an output parser', () => {
  const into = (type) =>
    Object.entries(exported.connections)
      .filter(([, outputs]) => outputs[type]?.[0]?.[0]?.node === NAMES.agent)
      .map(([source]) => byName[source]);
  assert.deepEqual(into('ai_languageModel').map((n) => n.type), ['@n8n/n8n-nodes-langchain.lmChatAnthropic']);
  assert.deepEqual(into('ai_tool').map((n) => n.type), ['n8n-nodes-base.googleSheetsTool']);
  assert.deepEqual(into('ai_outputParser').map((n) => n.type), ['@n8n/n8n-nodes-langchain.outputParserStructured']);

  const agent = byName[NAMES.agent];
  assert.equal(agent.parameters.promptType, 'define');
  assert.equal(agent.parameters.hasOutputParser, true);
  assert.equal(agent.parameters.options.enableStreaming, false);
  assert.match(agent.parameters.options.systemMessage, /Always call the "Team Directory" tool first/);

  const model = byName[NAMES.model];
  assert.equal(model.parameters.model.value, 'claude-opus-5-5');
  assert.equal(model.parameters.options.thinkingMode, 'adaptive'); // Opus 5.5: adaptive thinking, no sampling params
  assert.ok(!('temperature' in model.parameters.options));

  const tool = byName[NAMES.tool];
  assert.equal(tool.parameters.descriptionType, 'manual');
  assert.match(tool.parameters.toolDescription, /Call this first/);
  assert.equal(tool.parameters.sheetName.value, 'Team Directory');
});

test('the Code nodes contain exactly the tested source files', () => {
  const files = {
    [NAMES.redact]: 'redact.js',
    [NAMES.enrich]: 'enrich.js',
    [NAMES.validate]: 'validate.js',
    [NAMES.format]: 'format.js',
  };
  for (const [name, file] of Object.entries(files)) assert.equal(byName[name].parameters.jsCode, loadCode(file), name);
});

test('raw input can only reach the agent through the redaction node', () => {
  // No node after the input reads "Incident Input" directly (that would bypass the guardrail).
  for (const node of exported.nodes) {
    if ([NAMES.input, NAMES.trigger].includes(node.name) || node.type === 'n8n-nodes-base.stickyNote') continue;
    assert.doesNotMatch(JSON.stringify(node.parameters), /Incident Input/, node.name);
  }
  // The agent's prompt only uses fields produced by Enrich Context.
  const fields = [...byName[NAMES.agent].parameters.text.matchAll(/\$json\.(\w+)/g)].map((m) => m[1]);
  const enrichOutputs = ['error_summary', 'specific_error', 'users_affected', 'users_affected_estimate', 'site_wide', 'minutes_since_start', 'severity_hint', 'severity_reason', 'urgency', 'urgency_reason'];
  for (const field of fields) assert.ok(enrichOutputs.includes(field), field);
});
