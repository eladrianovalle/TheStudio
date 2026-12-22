import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';

const NOT_ASSESSED_EXIT = 3;
const GLB_MAGIC = 'glTF';
const GLB_HEADER_BYTES = 12;
const GLB_CHUNK_HEADER_BYTES = 8;
const GLB_JSON_CHUNK_TYPE = 0x4e4f534a;
const OPTIONS = ['--required', '--root', '--route'];

class NotAssessed extends Error {}

function parseArguments(argv) {
  const values = {};
  for (let index = 0; index < argv.length; index += 2) {
    const option = argv[index];
    const value = argv[index + 1];
    if (!OPTIONS.includes(option) || value === undefined) {
      throw new NotAssessed(`unexpected argument: ${option}`);
    }
    values[option] = value;
  }
  for (const option of OPTIONS) {
    if (!values[option]) {
      throw new NotAssessed(`no value given for the option: ${option}`);
    }
  }
  return values;
}

function isNonEmptyString(value) {
  return typeof value === 'string' && value !== '';
}

function readRequiredList(listPath) {
  if (!existsSync(listPath)) {
    throw new NotAssessed(`the required-nodes list does not exist: ${listPath}`);
  }
  let list;
  try {
    list = JSON.parse(readFileSync(listPath, 'utf8'));
  } catch (error) {
    throw new NotAssessed(`the required-nodes list is not valid JSON (${error.message}): ${listPath}`);
  }
  if (list === null || typeof list !== 'object' || Array.isArray(list)) {
    throw new NotAssessed(`the required-nodes list is not an object of model paths: ${listPath}`);
  }
  const entries = Object.entries(list);
  if (entries.length === 0) {
    throw new NotAssessed(`the required-nodes list is empty: ${listPath}`);
  }
  for (const [model, names] of entries) {
    if (!Array.isArray(names) || names.length === 0 || !names.every(isNonEmptyString)) {
      throw new NotAssessed(`the required-nodes list names no nodes for ${model}: ${listPath}`);
    }
  }
  return entries;
}

function glbJsonText(bytes, modelPath) {
  if (bytes.length < GLB_HEADER_BYTES + GLB_CHUNK_HEADER_BYTES) {
    throw new NotAssessed(`not a glTF file, its binary header is cut short: ${modelPath}`);
  }
  const chunkLength = bytes.readUInt32LE(GLB_HEADER_BYTES);
  const chunkType = bytes.readUInt32LE(GLB_HEADER_BYTES + 4);
  const chunkStart = GLB_HEADER_BYTES + GLB_CHUNK_HEADER_BYTES;
  if (chunkType !== GLB_JSON_CHUNK_TYPE || chunkStart + chunkLength > bytes.length) {
    throw new NotAssessed(`not a glTF file, its first binary chunk is not readable JSON: ${modelPath}`);
  }
  return bytes.toString('utf8', chunkStart, chunkStart + chunkLength);
}

function readGltf(modelPath) {
  const bytes = readFileSync(modelPath);
  const isBinary = bytes.toString('latin1', 0, GLB_MAGIC.length) === GLB_MAGIC;
  const text = isBinary ? glbJsonText(bytes, modelPath) : bytes.toString('utf8');
  let gltf;
  try {
    gltf = JSON.parse(text);
  } catch {
    throw new NotAssessed(`not a glTF file: ${modelPath}`);
  }
  const hasVersion = gltf !== null && typeof gltf === 'object' && isNonEmptyString(gltf.asset?.version);
  if (!hasVersion) {
    throw new NotAssessed(`not a glTF file, it has no asset version: ${modelPath}`);
  }
  return gltf;
}

function targetScene(gltf, modelPath) {
  const scenes = Array.isArray(gltf.scenes) ? gltf.scenes : [];
  if (scenes.length === 0) {
    throw new NotAssessed(`the model has no scene to walk: ${modelPath}`);
  }
  if (gltf.scene === undefined) {
    if (scenes.length > 1) {
      throw new NotAssessed(`the model has several scenes and no "scene" to pick one: ${modelPath}`);
    }
    return scenes[0];
  }
  const scene = scenes[gltf.scene];
  if (scene === undefined) {
    throw new NotAssessed(`the model's "scene" names a scene it does not have: ${modelPath}`);
  }
  return scene;
}

function namesInScene(gltf, modelPath) {
  const nodes = Array.isArray(gltf.nodes) ? gltf.nodes : [];
  const scene = targetScene(gltf, modelPath);
  const names = new Set();
  const visited = new Set();
  const waiting = [...(scene.nodes ?? [])];
  while (waiting.length > 0) {
    const nodeIndex = waiting.pop();
    if (visited.has(nodeIndex)) {
      continue;
    }
    visited.add(nodeIndex);
    const node = nodes[nodeIndex];
    if (node === undefined) {
      throw new NotAssessed(`the scene refers to node ${nodeIndex}, which the model does not have: ${modelPath}`);
    }
    if (typeof node.name === 'string') {
      names.add(node.name);
    }
    waiting.push(...(node.children ?? []));
  }
  return names;
}

function measure(options) {
  const assets = [];
  const missingLines = [];
  for (const [model, requiredNames] of readRequiredList(options['--required'])) {
    const modelPath = path.join(options['--root'], model).split(path.sep).join('/');
    if (!existsSync(modelPath)) {
      throw new NotAssessed(`the model does not exist under --root: ${modelPath}`);
    }
    const present = namesInScene(readGltf(modelPath), modelPath);
    const missing = [...new Set(requiredNames)].filter((name) => !present.has(name));
    for (const name of missing) {
      missingLines.push(`${modelPath}: missing node ${name}`);
    }
    assets.push({
      id: `gltf_nodes:${modelPath}`,
      kind: 'gltf_nodes',
      route: options['--route'],
      metrics: { missing_named_nodes: { value: missing.length, max: 0 } },
    });
  }
  return { assets, missingLines };
}

try {
  const { assets, missingLines } = measure(parseArguments(process.argv.slice(2)));
  for (const line of missingLines) {
    process.stderr.write(`${line}\n`);
  }
  process.stdout.write(`${JSON.stringify({ assets })}\n`);
} catch (error) {
  if (!(error instanceof NotAssessed)) {
    throw error;
  }
  process.stderr.write(`not assessed: ${error.message}\n`);
  process.exitCode = NOT_ASSESSED_EXIT;
}
