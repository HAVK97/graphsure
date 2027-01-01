#!/usr/bin/env node
import { readdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { createHash } from "node:crypto";

const [folderArg, outputArg] = process.argv.slice(2);
if (!folderArg || !outputArg) {
  console.error("Usage: node build.mjs DOCS_FOLDER graph.json");
  process.exit(1);
}
if (!process.env.OPENAI_API_KEY) {
  console.error("Set OPENAI_API_KEY before running this script.");
  process.exit(1);
}

const hash = (s) => createHash("sha256").update(s).digest("hex");
const norm = (s) => String(s ?? "").trim().toLocaleLowerCase().replace(/\s+/g, " ");
const asText = (v) => typeof v === "string" ? v.trim() : "";
const outputPath = path.resolve(outputArg);
const folder = path.resolve(folderArg);

let graph = { nodes: [], edges: [], processedFiles: {} };
try {
  graph = JSON.parse(await readFile(outputPath, "utf8"));
} catch (err) {
  if (err.code !== "ENOENT") throw new Error(`Cannot read ${outputPath}: ${err.message}`);
}
if (!Array.isArray(graph.nodes)) graph.nodes = [];
if (!Array.isArray(graph.edges)) graph.edges = [];
if (!graph.processedFiles || typeof graph.processedFiles !== "object") graph.processedFiles = {};

const files = (await readdir(folder, { withFileTypes: true }))
  .filter((entry) => entry.isFile() && entry.name.toLowerCase().endsWith(".txt"))
  .map((entry) => entry.name)
  .sort();

const jobs = [];
for (const name of files) {
  const fullPath = path.join(folder, name);
  const content = await readFile(fullPath, "utf8");
  const digest = hash(content);
  if (graph.processedFiles[name] === digest) continue;
  jobs.push({ name, content, digest });
}

async function extract({ name, content }) {
  const response = await fetch("https://api.openai.com/v1/chat/completions", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${process.env.OPENAI_API_KEY}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      model: "gpt-6-luna",
      response_format: { type: "json_object" },
      messages: [
        {
          role: "system",
          content: `Extract a knowledge graph from the document. Return only JSON shaped like:
{"entities":[{"name":"...","type":"person|organization|place|concept|...","description":"..."}],
"events":[{"name":"...","type":"...","description":"..."}],
"relationships":[{"source":"exact entity or event name","target":"exact entity or event name","type":"...","description":"..."}]}.
Use concise names, include only supported facts, and make relationship endpoints match names in entities or events.`,
        },
        { role: "user", content: `File: ${name}\n\n${content}` },
      ],
    }),
    signal: AbortSignal.timeout(120_000),
  });
  if (!response.ok) {
    throw new Error(`OpenAI API error for ${name}: ${response.status} ${await response.text()}`);
  }
  const data = await response.json();
  const text = data.choices?.[0]?.message?.content;
  if (!text) throw new Error(`No JSON response for ${name}`);
  try {
    return JSON.parse(text);
  } catch {
    throw new Error(`Invalid JSON response for ${name}: ${text.slice(0, 300)}`);
  }
}

const results = new Array(jobs.length);
let nextJob = 0;
async function worker() {
  while (nextJob < jobs.length) {
    const index = nextJob++;
    results[index] = await extract(jobs[index]);
  }
}
await Promise.all(Array.from({ length: Math.min(3, jobs.length) }, worker));

const nodeByKey = new Map();
const nodesByName = new Map();
for (const node of graph.nodes) {
  const kind = node.kind === "event" ? "event" : "entity";
  const key = `${kind}:${norm(node.name)}`;
  if (node.name && !nodeByKey.has(key)) nodeByKey.set(key, node);
  const nameKey = norm(node.name);
  if (nameKey) {
    if (!nodesByName.has(nameKey)) nodesByName.set(nameKey, []);
    nodesByName.get(nameKey).push(node);
  }
}
function addNode(item, kind, file) {
  const name = asText(item?.name);
  if (!name) return null;
  const key = `${kind}:${norm(name)}`;
  let node = nodeByKey.get(key);
  if (!node) {
    node = {
      id: hash(key).slice(0, 24),
      name,
      kind,
      type: asText(item.type) || kind,
      description: asText(item.description),
      sourceFiles: [],
    };
    graph.nodes.push(node);
    nodeByKey.set(key, node);
    if (!nodesByName.has(norm(name))) nodesByName.set(norm(name), []);
    nodesByName.get(norm(name)).push(node);
  } else {
    if (!node.description && asText(item.description)) node.description = asText(item.description);
    if (!node.type && asText(item.type)) node.type = asText(item.type);
  }
  node.sourceFiles ??= [];
  if (!node.sourceFiles.includes(file)) node.sourceFiles.push(file);
  return node;
}
const edgeByKey = new Map();
for (const edge of graph.edges) {
  edgeByKey.set(`${edge.source}|${norm(edge.type)}|${edge.target}`, edge);
}
function resolveEndpoint(value, file) {
  const name = typeof value === "string" ? value.trim() : asText(value?.name);
  if (!name) return null;
  const matches = nodesByName.get(norm(name));
  if (matches?.length) return matches[0];
  return addNode({ name, type: "entity" }, "entity", file);
}

for (let i = 0; i < jobs.length; i++) {
  const { name, digest } = jobs[i];
  const result = results[i] ?? {};
  for (const item of Array.isArray(result.entities) ? result.entities : []) addNode(item, "entity", name);
  for (const item of Array.isArray(result.events) ? result.events : []) addNode(item, "event", name);

  for (const relation of Array.isArray(result.relationships) ? result.relationships : []) {
    const source = resolveEndpoint(relation.source, name);
    const target = resolveEndpoint(relation.target, name);
    const type = asText(relation.type) || "related_to";
    if (!source || !target) continue;
    const key = `${source.id}|${norm(type)}|${target.id}`;
    let edge = edgeByKey.get(key);
    if (!edge) {
      edge = {
        id: hash(key).slice(0, 24),
        source: source.id,
        target: target.id,
        type,
        description: asText(relation.description),
        sourceFiles: [],
      };
      graph.edges.push(edge);
      edgeByKey.set(key, edge);
    } else if (!edge.description && asText(relation.description)) {
      edge.description = asText(relation.description);
    }
    edge.sourceFiles ??= [];
    if (!edge.sourceFiles.includes(name)) edge.sourceFiles.push(name);
  }
  graph.processedFiles[name] = digest;
}

await writeFile(outputPath, `${JSON.stringify(graph, null, 2)}\n`, "utf8");
console.log(`Graph saved to ${outputPath} (${graph.nodes.length} nodes, ${graph.edges.length} edges).`);