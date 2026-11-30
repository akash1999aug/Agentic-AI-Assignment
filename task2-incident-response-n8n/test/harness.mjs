// Runs an n8n Code-node script the way n8n does: the file body becomes a function body, with
// $input (the node's input items) and $('Node name') (other nodes' output) provided.
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const SRC_DIR = path.join(ROOT, 'src');
export const WORKFLOW_PATH = path.join(ROOT, 'workflow', 'ShopNow-Incident-Routing-Agent.json');
export const CSV_PATH = path.join(ROOT, 'data', 'team_directory.csv');

export function loadCode(file) {
  return readFileSync(path.join(SRC_DIR, file), 'utf8').replace(/\r\n/g, '\n');
}

function itemsAccessor(list) {
  const items = list.map((json) => ({ json }));
  return {
    all: () => items,
    first: () => items[0],
    last: () => items[items.length - 1],
  };
}

export function runCodeNode(file, { input = [], nodes = {} } = {}) {
  const $input = itemsAccessor(input);
  const $ = (name) => {
    if (!(name in nodes)) throw new Error(`Code node read an unexpected node: ${name}`);
    const value = nodes[name];
    return itemsAccessor(Array.isArray(value) ? value : [value]);
  };
  const body = loadCode(file);
  // eslint-disable-next-line no-new-func
  const fn = new Function('$input', '$', `"use strict";\n${body}`);
  return fn($input, $).map((item) => item.json);
}

// Minimal CSV parser (quoted fields, doubled quotes) for the Team Directory file.
export function readTeamDirectory() {
  const text = readFileSync(CSV_PATH, 'utf8').trim();
  const rows = [];
  for (const line of text.split(/\r?\n/)) {
    const cells = [];
    let cell = '';
    let quoted = false;
    for (let i = 0; i < line.length; i += 1) {
      const ch = line[i];
      if (quoted) {
        if (ch === '"' && line[i + 1] === '"') {
          cell += '"';
          i += 1;
        } else if (ch === '"') quoted = false;
        else cell += ch;
      } else if (ch === '"') quoted = true;
      else if (ch === ',') {
        cells.push(cell);
        cell = '';
      } else cell += ch;
    }
    cells.push(cell);
    rows.push(cells);
  }
  const [header, ...data] = rows;
  return data.map((cells, index) => ({
    row_number: index + 2,
    ...Object.fromEntries(header.map((key, i) => [key, cells[i]])),
  }));
}
