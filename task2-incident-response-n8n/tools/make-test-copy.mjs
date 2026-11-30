// Makes a TEST COPY of the deliverable workflow for a keyless n8n run:
//   - "Team Directory" Google Sheets tool  -> a Code Tool returning the same CSV rows
//   - "Read Team Directory" Google Sheets   -> a Code node returning the same CSV rows
//   - "Claude Opus 5.5" gets the local-stub Anthropic credential
// Everything else (Set, the four Code nodes, AI Agent, output parser, connections) is unchanged.
import { readFileSync, writeFileSync } from 'node:fs';

const [, , workflowPath, csvPath, outPath, credentialId] = process.argv;
const workflow = JSON.parse(readFileSync(workflowPath, 'utf8'));

const lines = readFileSync(csvPath, 'utf8').trim().split(/\r?\n/);
const parseLine = (line) => {
  const cells = [];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (quoted) {
      if (ch === '"' && line[i + 1] === '"') { cell += '"'; i += 1; } else if (ch === '"') quoted = false; else cell += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === ',') { cells.push(cell); cell = ''; } else cell += ch;
  }
  cells.push(cell);
  return cells;
};
const [header, ...data] = lines.map(parseLine);
const rows = data.map((cells, i) => ({ row_number: i + 2, ...Object.fromEntries(header.map((h, j) => [h, cells[j]])) }));
const rowsLiteral = JSON.stringify(rows);

workflow.id = 'shopnowE2ETest01';
workflow.name = 'ShopNow - Incident Routing Agent (E2E test copy)';
workflow.nodes = workflow.nodes.map((node) => {
  if (node.name === 'Team Directory') {
    return {
      id: node.id,
      name: node.name,
      type: '@n8n/n8n-nodes-langchain.toolCode',
      typeVersion: 1.3,
      position: node.position,
      parameters: {
        name: 'Team_Directory',
        description: node.parameters.toolDescription,
        language: 'javaScript',
        jsCode: `return JSON.stringify(${rowsLiteral});`,
      },
    };
  }
  if (node.name === 'Read Team Directory') {
    return {
      id: node.id,
      name: node.name,
      type: 'n8n-nodes-base.code',
      typeVersion: 2,
      position: node.position,
      executeOnce: true,
      parameters: { mode: 'runOnceForAllItems', language: 'javaScript', jsCode: `return ${rowsLiteral}.map((json) => ({ json }));` },
    };
  }
  if (node.name === 'Claude Opus 5.5') {
    return { ...node, credentials: { anthropicApi: { id: credentialId, name: 'Anthropic (local stub)' } } };
  }
  return node;
});
writeFileSync(outPath, JSON.stringify(workflow, null, 2));
console.log(`wrote ${outPath} with ${rows.length} directory rows`);
