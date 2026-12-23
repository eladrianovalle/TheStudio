import { createRequire } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const NOT_ASSESSED_EXIT = 3;
const WAIT_DEADLINE_MILLISECONDS = 30000;
const REQUIRED_OPTIONS = ['--url', '--route'];
const OPTIONS = [...REQUIRED_OPTIONS, '--canvas'];
const SOFTWARE_RENDERER = /swiftshader|llvmpipe|microsoft basic render driver/i;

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
  for (const option of REQUIRED_OPTIONS) {
    if (!values[option]) {
      throw new NotAssessed(`no value given for the option: ${option}`);
    }
  }
  return values;
}

function firstLine(error) {
  return String(error?.message ?? error).split('\n')[0];
}

async function loadChromium() {
  const workingDirectory = process.cwd();
  let playwright;
  try {
    const requireFromWorkingDirectory = createRequire(path.join(workingDirectory, 'package.json'));
    const resolved = requireFromWorkingDirectory.resolve('playwright');
    playwright = await import(pathToFileURL(resolved).href);
  } catch (error) {
    throw new NotAssessed(
      `Playwright could not be loaded from the working directory (${firstLine(error)}): ${workingDirectory}`,
    );
  }
  const chromium = playwright.chromium ?? playwright.default?.chromium;
  if (!chromium) {
    throw new NotAssessed(`the Playwright in the working directory has no chromium: ${workingDirectory}`);
  }
  return chromium;
}

async function launchBrowser(chromium) {
  try {
    return await chromium.launch({ headless: true });
  } catch (error) {
    throw new NotAssessed(`Chromium could not be started (${firstLine(error)}): ${process.cwd()}`);
  }
}

function instrumentPage() {
  const drawMethodNames = [
    'drawArrays',
    'drawElements',
    'drawArraysInstanced',
    'drawElementsInstanced',
    'drawRangeElements',
  ];
  const webglContextTypes = ['webgl', 'webgl2', 'experimental-webgl'];
  const originalGetContext = HTMLCanvasElement.prototype.getContext;
  const records = [];
  window.__studioWebglSmoke = { records, originalGetContext, target: null };
  HTMLCanvasElement.prototype.getContext = function getContext(contextType, ...rest) {
    const context = originalGetContext.call(this, contextType, ...rest);
    const alreadyRecorded = records.some((record) => record.canvas === this);
    if (context === null || !webglContextTypes.includes(contextType) || alreadyRecorded) {
      return context;
    }
    const record = {
      canvas: this,
      context,
      loseContextExtension: null,
      lossRequested: false,
      drawsBeforeLoss: 0,
      lostEvents: 0,
      lostDispatchComplete: false,
      restoredEvents: 0,
      drawsAfterRestore: 0,
    };
    records.push(record);
    for (const methodName of drawMethodNames) {
      const originalDraw = context[methodName];
      if (typeof originalDraw !== 'function') {
        continue;
      }
      context[methodName] = function countedDraw(...drawArguments) {
        if (record.restoredEvents > 0) {
          record.drawsAfterRestore += 1;
        } else if (!record.lossRequested) {
          record.drawsBeforeLoss += 1;
        }
        return originalDraw.apply(this, drawArguments);
      };
    }
    this.addEventListener('webglcontextlost', () => {
      record.lostEvents += 1;
      setTimeout(() => {
        record.lostDispatchComplete = true;
      }, 0);
    });
    this.addEventListener('webglcontextrestored', () => {
      record.restoredEvents += 1;
    });
    return context;
  };
}

function selectorCanBeRead(selector) {
  try {
    document.querySelectorAll(selector);
    return true;
  } catch {
    return false;
  }
}

function candidateHasDrawn(selector) {
  const records = window.__studioWebglSmoke.records;
  if (selector === null) {
    return records.some((record) => record.canvas.isConnected && record.drawsBeforeLoss > 0);
  }
  const matches = Array.from(document.querySelectorAll(selector));
  if (matches.length !== 1) {
    return false;
  }
  return records.some((record) => record.canvas === matches[0] && record.drawsBeforeLoss > 0);
}

function selectTarget(selector) {
  const state = window.__studioWebglSmoke;
  if (selector === null) {
    const eligible = state.records.filter((record) => record.canvas.isConnected);
    if (eligible.length > 1) {
      return { problem: 'several', count: eligible.length };
    }
    state.target = eligible.length === 1 ? eligible[0] : null;
  } else {
    const matches = Array.from(document.querySelectorAll(selector));
    if (matches.length !== 1) {
      return { problem: 'selector', count: matches.length };
    }
    state.target = state.records.find((record) => record.canvas === matches[0]) ?? null;
  }
  const target = state.target;
  if (target !== null) {
    target.loseContextExtension = target.context.getExtension('WEBGL_lose_context');
  }
  return {
    problem: null,
    drawsBeforeLoss: target?.drawsBeforeLoss ?? 0,
    missingLoseContextExtension: target !== null && target.loseContextExtension === null,
  };
}

function readRendererName() {
  const state = window.__studioWebglSmoke;
  let context = state.target === null ? null : state.target.context;
  if (context === null) {
    context = state.originalGetContext.call(document.createElement('canvas'), 'webgl');
  }
  if (context === null) {
    return '';
  }
  const rendererInfo = context.getExtension('WEBGL_debug_renderer_info');
  if (rendererInfo === null) {
    return '';
  }
  return String(context.getParameter(rendererInfo.UNMASKED_RENDERER_WEBGL) ?? '');
}

function forceContextLoss() {
  const target = window.__studioWebglSmoke.target;
  target.lossRequested = true;
  target.loseContextExtension.loseContext();
}

function lostDispatchIsComplete() {
  return window.__studioWebglSmoke.target.lostDispatchComplete;
}

function requestRestore() {
  window.__studioWebglSmoke.target.loseContextExtension.restoreContext();
}

function hasDrawnAfterRestore() {
  const target = window.__studioWebglSmoke.target;
  return target.restoredEvents > 0 && target.drawsAfterRestore > 0;
}

function readCounts() {
  const target = window.__studioWebglSmoke.target;
  return {
    drawsBeforeLoss: target.drawsBeforeLoss,
    lostEvents: target.lostEvents,
    restoredEvents: target.restoredEvents,
    drawsAfterRestore: target.drawsAfterRestore,
  };
}

async function reachedByDeadline(page, pageFunction, argument) {
  try {
    await page.waitForFunction(pageFunction, argument, { timeout: WAIT_DEADLINE_MILLISECONDS });
    return true;
  } catch (error) {
    if (error?.name === 'TimeoutError') {
      return false;
    }
    throw error;
  }
}

async function measurePage(page, options) {
  const url = options['--url'];
  const selector = options['--canvas'] ?? null;
  const deadlineSeconds = WAIT_DEADLINE_MILLISECONDS / 1000;
  let pageErrors = 0;
  page.on('pageerror', () => {
    pageErrors += 1;
  });
  await page.addInitScript(instrumentPage);
  try {
    await page.goto(url, { timeout: WAIT_DEADLINE_MILLISECONDS, waitUntil: 'load' });
  } catch (error) {
    throw new NotAssessed(
      `the URL was not loaded by the deadline of ${deadlineSeconds} seconds (${firstLine(error)}): ${url}`,
    );
  }

  if (selector !== null && !(await page.evaluate(selectorCanBeRead, selector))) {
    throw new NotAssessed(`--canvas is not a CSS selector the browser can read: ${selector}`);
  }
  await reachedByDeadline(page, candidateHasDrawn, selector);
  const selection = await page.evaluate(selectTarget, selector);
  if (selection.problem === 'several') {
    throw new NotAssessed(
      `${selection.count} canvases on the page have a WebGL context, pick one with --canvas: ${url}`,
    );
  }
  if (selection.problem === 'selector') {
    throw new NotAssessed(`--canvas must match one element and matched ${selection.count}: ${selector}`);
  }

  let counts = { drawsBeforeLoss: 0, lostEvents: 0, restoredEvents: 0, drawsAfterRestore: 0 };
  if (selection.drawsBeforeLoss === 0) {
    const rendererName = await page.evaluate(readRendererName);
    if (SOFTWARE_RENDERER.test(rendererName)) {
      throw new NotAssessed(
        `the software renderer drew nothing by the deadline of ${deadlineSeconds} seconds: ${rendererName}`,
      );
    }
  }
  if (selection.missingLoseContextExtension) {
    throw new NotAssessed(`the browser has no WEBGL_lose_context to force a context loss with: ${url}`);
  }
  if (selection.drawsBeforeLoss > 0) {
    await page.evaluate(forceContextLoss);
    if (await reachedByDeadline(page, lostDispatchIsComplete)) {
      await page.evaluate(requestRestore);
      await reachedByDeadline(page, hasDrawnAfterRestore);
    }
    counts = await page.evaluate(readCounts);
  }

  return {
    id: 'webgl_page',
    kind: 'webgl_page',
    route: options['--route'],
    metrics: {
      page_errors: { value: pageErrors, max: 0 },
      draw_calls_before_loss: { value: counts.drawsBeforeLoss, min: 1 },
      context_lost_events: { value: counts.lostEvents, min: 1 },
      context_restored_events: { value: counts.restoredEvents, min: 1 },
      draw_calls_after_restore: { value: counts.drawsAfterRestore, min: 1 },
    },
  };
}

async function measure(options) {
  const chromium = await loadChromium();
  const browser = await launchBrowser(chromium);
  try {
    return await measurePage(await browser.newPage(), options);
  } finally {
    await browser.close();
  }
}

try {
  const asset = await measure(parseArguments(process.argv.slice(2)));
  process.stdout.write(`${JSON.stringify({ assets: [asset] })}\n`);
} catch (error) {
  if (!(error instanceof NotAssessed)) {
    throw error;
  }
  process.stderr.write(`not assessed: ${error.message}\n`);
  process.exitCode = NOT_ASSESSED_EXIT;
}
