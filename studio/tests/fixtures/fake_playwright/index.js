const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const scenario = JSON.parse(fs.readFileSync(path.join(__dirname, 'scenario.json'), 'utf8'));
const UNMASKED_RENDERER_WEBGL = 0x9246;
const FRAME_MILLISECONDS = 3;
const POLL_MILLISECONDS = 2;

function log(entry) {
  fs.appendFileSync(scenario.log, `${JSON.stringify(entry)}\n`);
}

class TimeoutError extends Error {
  constructor(message) {
    super(message);
    this.name = 'TimeoutError';
  }
}

function sleep(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

const pageListeners = new Set();

function pageListener(listener) {
  pageListeners.add(listener);
  return listener;
}

class HTMLCanvasElement {
  constructor(description) {
    this.description = description;
    this.name = description.name;
    this.isConnected = description.connected;
    this.listeners = [];
    this.context = null;
    this.lost = false;
    this.restorable = false;
    this.dispatchingLost = false;
    this.lostDispatchFinished = false;
    this.drawCalls = 0;
  }

  addEventListener(type, listener) {
    this.listeners.push({ type, listener });
  }

  dispatch(type) {
    const canvas = this;
    const event = {
      type,
      defaultPrevented: false,
      owner: null,
      preventDefault() {
        log({ event: 'prevent_default', by: event.owner, canvas: canvas.name });
        event.defaultPrevented = true;
      },
    };
    log({ event: `dispatch_${type}`, canvas: this.name });
    for (const registration of this.listeners.filter((candidate) => candidate.type === type)) {
      event.owner = pageListeners.has(registration.listener) ? 'page' : 'probe';
      registration.listener(event);
    }
    return event;
  }

  getContext(contextType) {
    if (!this.description.webgl || !['webgl', 'webgl2'].includes(contextType)) {
      return null;
    }
    if (this.context === null) {
      this.context = createContext(this);
    }
    return this.context;
  }
}

function createContext(canvas) {
  const loseContextExtension = {
    loseContext() {
      log({ event: 'lose_context', canvas: canvas.name, draw_calls_so_far: canvas.drawCalls });
      canvas.lost = true;
      setTimeout(() => {
        canvas.dispatchingLost = true;
        const event = canvas.dispatch('webglcontextlost');
        canvas.dispatchingLost = false;
        canvas.lostDispatchFinished = true;
        canvas.restorable = event.defaultPrevented;
      }, 0);
    },
    restoreContext() {
      log({
        event: 'restore_requested',
        canvas: canvas.name,
        during_lost_dispatch: canvas.dispatchingLost,
        lost_dispatch_finished: canvas.lostDispatchFinished,
      });
      if (!canvas.lost || !canvas.restorable || canvas.dispatchingLost) {
        return;
      }
      setTimeout(() => {
        canvas.lost = false;
        canvas.dispatch('webglcontextrestored');
      }, 0);
    },
  };
  return {
    drawElements() {
      canvas.drawCalls += 1;
    },
    getParameter(parameter) {
      return parameter === UNMASKED_RENDERER_WEBGL ? scenario.renderer : null;
    },
    getExtension(name) {
      if (name === 'WEBGL_lose_context') {
        return scenario.lose_context_extension ? loseContextExtension : null;
      }
      if (name === 'WEBGL_debug_renderer_info') {
        return scenario.renderer === null ? null : { UNMASKED_RENDERER_WEBGL };
      }
      return null;
    },
  };
}

class FakePage {
  constructor() {
    this.pageErrorListeners = [];
    this.initScripts = [];
    this.canvases = [];
    this.frameTimer = null;
    const page = this;
    const sandbox = {
      HTMLCanvasElement,
      setTimeout,
      document: {
        querySelectorAll(selector) {
          if (selector.split('[').length !== selector.split(']').length) {
            throw new DOMException(`'${selector}' is not a valid selector.`, 'SyntaxError');
          }
          return page.canvases.filter((canvas) => canvas.description.selectors.includes(selector));
        },
        createElement() {
          log({ event: 'scratch_canvas' });
          return new HTMLCanvasElement({ name: 'scratch', webgl: true, connected: false, selectors: [] });
        },
      },
    };
    sandbox.window = sandbox;
    this.sandbox = vm.createContext(sandbox);
  }

  runInPage(pageFunction, argument) {
    const serializedArgument = argument === undefined ? '' : JSON.stringify(argument);
    const result = vm.runInContext(`(${pageFunction.toString()})(${serializedArgument})`, this.sandbox);
    return result === undefined ? undefined : JSON.parse(JSON.stringify(result));
  }

  on(eventName, listener) {
    log({ event: `${eventName}_listener` });
    if (eventName === 'pageerror') {
      this.pageErrorListeners.push(listener);
    }
  }

  async addInitScript(script) {
    log({ event: 'init_script' });
    this.initScripts.push(script);
  }

  async goto(url, options = {}) {
    log({ event: 'goto', url, timeout: options.timeout });
    if (scenario.load === 'timeout') {
      throw new TimeoutError(`page.goto: Timeout ${options.timeout}ms exceeded.\nCall log:\n  - navigating to "${url}"`);
    }
    for (const script of this.initScripts) {
      this.runInPage(script);
    }
    if (scenario.startup_throws) {
      for (const listener of this.pageErrorListeners) {
        listener(new Error('startup failed'));
      }
    }
    for (const description of scenario.canvases) {
      this.startCanvas(description);
    }
    this.frameTimer = setInterval(() => {
      for (const canvas of this.canvases) {
        canvas.frame();
      }
    }, FRAME_MILLISECONDS);
  }

  startCanvas(description) {
    const canvas = new HTMLCanvasElement(description);
    canvas.frame = () => {};
    this.canvases.push(canvas);
    const context = canvas.getContext('webgl2');
    if (context === null) {
      return;
    }
    let restored = false;
    canvas.addEventListener(
      'webglcontextlost',
      pageListener((event) => {
        if (description.cancels_lost) {
          event.preventDefault();
        }
      }),
    );
    canvas.addEventListener(
      'webglcontextrestored',
      pageListener(() => {
        restored = true;
      }),
    );
    canvas.frame = () => {
      const stoppedAfterRestore = restored && !description.redraws_after_restore;
      const stoppedWhileLost = canvas.lost && !description.draws_while_lost;
      if (!description.draws || stoppedWhileLost || stoppedAfterRestore) {
        return;
      }
      context.drawElements();
    };
  }

  async evaluate(pageFunction, argument) {
    return this.runInPage(pageFunction, argument);
  }

  async waitForFunction(pageFunction, argument, options = {}) {
    log({ event: 'wait', timeout: options.timeout });
    const patienceEnds = Date.now() + scenario.patience_milliseconds;
    while (Date.now() < patienceEnds) {
      if (this.runInPage(pageFunction, argument)) {
        return;
      }
      await sleep(POLL_MILLISECONDS);
    }
    throw new TimeoutError(`page.waitForFunction: Timeout ${options.timeout}ms exceeded.`);
  }

  stop() {
    clearInterval(this.frameTimer);
  }
}

exports.chromium = {
  async launch(options = {}) {
    log({ event: 'launch', headless: options.headless });
    if (scenario.launch_fails) {
      throw new Error(
        "browserType.launch: Executable doesn't exist at /fake/ms-playwright/chromium/chrome\n" +
          'Looks like Playwright was just installed or updated.',
      );
    }
    const pages = [];
    return {
      async newPage() {
        const page = new FakePage();
        pages.push(page);
        return page;
      },
      async close() {
        for (const page of pages) {
          page.stop();
        }
        log({ event: 'close' });
      },
    };
  },
};
