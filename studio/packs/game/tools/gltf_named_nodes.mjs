import { existsSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';

const NOT_ASSESSED_EXIT = 3;
const OPTIONS = ['--required', '--root', '--route'];
const GLB_MAGIC = 0x46546c67;
const GLB_JSON_CHUNK = 0x4e4f534a;
const GLB_HEADER_BYTES = 12;
const GLB_CHUNK_HEADER_BYTES = 8;

class NotAssessed extends Error {}

function readOptions(argv) {
  const options = {};
  for (let index = 0; index < argv.length; index += 2) {
    const name = argv[index];
    const value = argv[index + 1];
    if (!OPTIONS.includes(name)) {
      throw new NotAssessed(`${name} is not an option (${OPTIONS.join(', ')})`);
    }
    if (value === undefined || value === '') {
      throw new NotAssessed(`${name} needs a value`);
    }
    options[name] = value;
  }
  for (const name of OPTIONS) {
    if (options[name] === undefined) {
      throw new NotAssessed(`${name} is missing`);
    }
  }
  return options;
}

function isFile(filePath) {
  return existsSync(filePath) && statSync(filePath).isFile();
}

function isPlainObject(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function readRequiredNames(listPath) {
  if (!isFile(listPath)) {
    throw new NotAssessed(`the required-nodes list is missing: ${listPath}`);
  }
  let list;
  try {
    list = JSON.parse(readFileSync(listPath, 'utf8'));
  } catch (error) {
    throw new NotAssessed(`the required-nodes list is not valid JSON (${error.message}): ${listPath}`);
  }
  if (!isPlainObject(list)) {
    throw new NotAssessed(`the required-nodes list must map model paths to node names: ${listPath}`);
  }
  const models = Object.keys(list);
  if (models.length === 0) {
    throw new NotAssessed(`the required-nodes list is empty: ${listPath}`);
  }
  for (const model of models) {
    const names = list[model];
    const usable = Array.isArray(names)
      && names.length > 0
      && names.every((name) => typeof name === 'string' && name !== '');
    if (!usable) {
      throw new NotAssessed(`the required-nodes list names no nodes for ${model}: ${listPath}`);
    }
  }
  return list;
}

function glbJsonText(bytes, modelPath) {
  const tooShort = bytes.length < GLB_HEADER_BYTES + GLB_CHUNK_HEADER_BYTES;
  if (tooShort || bytes.readUInt32LE(GLB_HEADER_BYTES + 4) !== GLB_JSON_CHUNK) {
    throw new NotAssessed(`the model is not a glTF file, its first binary chunk is not JSON: ${modelPath}`);
  }
  const chunkLength = bytes.readUInt32LE(GLB_HEADER_BYTES);
  const chunkStart = GLB_HEADER_BYTES + GLB_CHUNK_HEADER_BYTES;
  return bytes.subarray(chunkStart, chunkStart + chunkLength).toString('utf8');
}

function readGltf(modelPath) {
  const bytes = readFileSync(modelPath);
  const isBinary = bytes.length >= 4 && bytes.readUInt32LE(0) === GLB_MAGIC;
  const text = isBinary ? glbJsonText(bytes, modelPath) : bytes.toString('utf8');
  let gltf;
  try {
    gltf = JSON.parse(text);
  } catch {
    throw new NotAssessed(`the model is not a glTF file, its JSON does not parse: ${modelPath}`);
  }
  if (!isPlainObject(gltf) || !isPlainObject(gltf.asset)) {
    throw new NotAssessed(`the model is not a glTF file, it has no asset entry: ${modelPath}`);
  }
  return gltf;
}

function targetScene(gltf, modelPath) {
  const scenes = Array.isArray(gltf.scenes) ? gltf.scenes : [];
  if (scenes.length === 0) {
    throw new NotAssessed(`the model has no scene: ${modelPath}`);
  }
  if (gltf.scene === undefined) {
    if (scenes.length > 1) {
      throw new NotAssessed(
        `the model has ${scenes.length} scenes and no scene entry saying which one loads: ${modelPath}`,
      );
    }
    return scenes[0];
  }
  const scene = scenes[gltf.scene];
  if (!isPlainObject(scene)) {
    throw new NotAssessed(`the model's scene entry ${JSON.stringify(gltf.scene)} names no scene: ${modelPath}`);
  }
  return scene;
}

function namesInScene(gltf, modelPath) {
  const scene = targetScene(gltf, modelPath);
  const nodes = Array.isArray(gltf.nodes) ? gltf.nodes : [];
  const names = new Set();
  const visited = new Set();
  const waiting = Array.isArray(scene.nodes) ? [...scene.nodes] : [];
  while (waiting.length > 0) {
    const nodeIndex = waiting.pop();
    if (visited.has(nodeIndex)) {
      continue;
    }
    visited.add(nodeIndex);
    const node = nodes[nodeIndex];
    if (!isPlainObject(node)) {
      throw new NotAssessed(`the model's scene reaches node ${JSON.stringify(nodeIndex)}, which it does not have: ${modelPath}`);
    }
    if (typeof node.name === 'string') {
      names.add(node.name);
    }
    if (Array.isArray(node.children)) {
      waiting.push(...node.children);
    }
  }
  return names;
}

function measureModel(modelPath, requiredNames, route) {
  if (!isFile(modelPath)) {
    throw new NotAssessed(`the model is missing: ${modelPath}`);
  }
  const present = namesInScene(readGltf(modelPath), modelPath);
  const missing = [...new Set(requiredNames)].filter((name) => !present.has(name));
  for (const name of missing) {
    process.stderr.write(`${modelPath}: missing node ${name}\n`);
  }
  return {
    id: `gltf_nodes:${modelPath}`,
    kind: 'gltf_nodes',
    route,
    metrics: { missing_named_nodes: { value: missing.length, max: 0 } },
  };
}

function main() {
  const options = readOptions(process.argv.slice(2));
  const required = readRequiredNames(options['--required']);
  const assets = [];
  for (const model of Object.keys(required)) {
    const modelPath = path.join(options['--root'], model);
    assets.push(measureModel(modelPath, required[model], options['--route']));
  }
  process.stdout.write(`${JSON.stringify({ assets })}\n`);
}

try {
  main();
} catch (error) {
  if (!(error instanceof NotAssessed)) {
    throw error;
  }
  process.stderr.write(`not assessed: ${error.message}\n`);
  process.exitCode = NOT_ASSESSED_EXIT;
}
