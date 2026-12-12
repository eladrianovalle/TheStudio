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
  const models = Object.entries(list);
  if (models.length === 0) {
    throw new NotAssessed(`the required-nodes list is empty: ${listPath}`);
  }
  for (const [model, names] of models) {
    const usable = Array.isArray(names)
      && names.length > 0
      && names.every((name) => typeof name === 'string' && name !== '');
    if (!usable) {
      throw new NotAssessed(`the required-nodes list names no nodes for ${model}: ${listPath}`);
    }
  }
  return models;
}

function glbJsonText(bytes, modelPath) {
  const chunkStart = GLB_HEADER_BYTES + GLB_CHUNK_HEADER_BYTES;
  if (bytes.length < chunkStart || bytes.readUInt32LE(8) !== bytes.length) {
    throw new NotAssessed(`the model is not a glTF file, its binary length is invalid: ${modelPath}`);
  }
  if (bytes.readUInt32LE(4) !== 2) {
    throw new NotAssessed(`the model is not a glTF file, its binary version is unsupported: ${modelPath}`);
  }
  if (bytes.readUInt32LE(GLB_HEADER_BYTES + 4) !== GLB_JSON_CHUNK) {
    throw new NotAssessed(`the model is not a glTF file, its first binary chunk is not JSON: ${modelPath}`);
  }
  const chunkEnd = chunkStart + bytes.readUInt32LE(GLB_HEADER_BYTES);
  if (chunkEnd > bytes.length) {
    throw new NotAssessed(`the model is not a glTF file, its JSON chunk is truncated: ${modelPath}`);
  }
  return bytes.subarray(chunkStart, chunkEnd).toString('utf8');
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
  const version = gltf?.asset?.version;
  if (typeof version !== 'string' || !/^2\.\d+$/.test(version)) {
    throw new NotAssessed(`the model is not a glTF file with a supported asset.version: ${modelPath}`);
  }
  return gltf;
}

function targetScene(gltf, modelPath) {
  const scenes = Array.isArray(gltf.scenes) ? gltf.scenes : [];
  if (scenes.length === 0) {
    throw new NotAssessed(`the model has no scene: ${modelPath}`);
  }
  if (gltf.scene === undefined && scenes.length > 1) {
    throw new NotAssessed(
      `the model has ${scenes.length} scenes and no scene entry saying which one loads: ${modelPath}`,
    );
  }
  const sceneIndex = gltf.scene === undefined ? 0 : gltf.scene;
  const scene = scenes[sceneIndex];
  if (!isPlainObject(scene)) {
    throw new NotAssessed(`the model's scene entry ${JSON.stringify(sceneIndex)} names no scene: ${modelPath}`);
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
  const root = options['--root'];
  const assets = [];
  for (const [model, names] of required) {
    const modelPath = path.join(root, model);
    const relativeModelPath = path.relative(root, modelPath);
    if (path.isAbsolute(model) || relativeModelPath === '..' || relativeModelPath.startsWith(`..${path.sep}`)) {
      throw new NotAssessed(`the model path is outside --root: ${modelPath}`);
    }
    assets.push(measureModel(modelPath, names, options['--route']));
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
