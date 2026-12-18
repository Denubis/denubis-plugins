import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {test} from "node:test";
import {createContext, runInContext} from "node:vm";

const html = await readFile(new URL("../static/index.html", import.meta.url), "utf8");
const worklets = html.match(/<script id="audio-worklets" type="text\/plain">([\s\S]+?)<\/script>/)[1];
const page = html.match(/<script type="module">([\s\S]+?)<\/script>/)[1];
const statusMatch = html.match(/<div id="status"[^>]+data-state="([^"]+)">([^<]+)</);
const talkMatch = html.match(/<button id="talk"[^>]+>([^<]+)</);

class Events {
  listeners = new Map();

  addEventListener(name, callback) {
    assert.equal(this.listeners.has(name), false);
    this.listeners.set(name, callback);
  }

  emit(name, event) {
    return this.listeners.get(name)?.(event);
  }
}

function mockBrowser({deviceRate = 48000, requestMicrophone} = {}) {
  const nodes = new Map();
  const sockets = [];
  const contexts = [];
  const microphoneRequests = [];
  const tracks = [];
  const timers = new Map();
  const pendingMicFrames = [];
  const errors = [];
  const window = new Events();
  const talk = Object.assign(new Events(), {
    textContent: talkMatch[1], dataset: {}, disabled: false,
  });
  const status = {dataset: {state: statusMatch[1]}, textContent: statusMatch[2]};
  const blobUrls = new Map();
  let nextTimer = 1;

  class MockAudioContext {
    destination = {};
    resumeCalls = 0;
    closed = false;
    processors = new Map();
    audioWorklet = {
      addModule: async (url) => {
        const worklet = createContext({
          ArrayBuffer,
          AudioWorkletProcessor: class { port = {}; },
          DataView,
          registerProcessor: (name, processor) => this.processors.set(name, processor),
          sampleRate: deviceRate,
        });
        runInContext(await blobUrls.get(url).text(), worklet);
      },
    };

    constructor() {
      contexts.push(this);
    }

    async resume() {
      this.resumeCalls += 1;
    }

    async close() {
      this.closed = true;
    }

    createMediaStreamSource(stream) {
      assert.equal(stream.getTracks().length, 1);
      return {connect: (node) => assert.equal(node, nodes.get("capture-pcm"))};
    }
  }

  class MockWorkletNode {
    constructor(context, name, options) {
      this.context = context;
      this.options = options;
      this.processor = new (context.processors.get(name))();
      this.port = {
        closed: false,
        close: () => { this.port.closed = true; },
        postMessage: (data, transfer) => {
          assert.equal(this.port.closed, false);
          this.processor.port.onmessage({data: structuredClone(data, {transfer})});
        },
      };
      this.processor.port.postMessage = (data, transfer) => {
        const event = {data: structuredClone(data, {transfer})};
        pendingMicFrames.push(() => this.port.onmessage(event));
      };
      nodes.set(name, this);
    }

    connect(destination) {
      assert.equal(destination, this.context.destination);
    }
  }

  class MockSocket extends Events {
    static OPEN = 1;

    readyState = 0;
    sent = [];
    closed = false;

    constructor(url) {
      super();
      assert.equal(String(url), "wss://tailnet.example/ws");
      sockets.push(this);
    }

    open() {
      this.readyState = MockSocket.OPEN;
      this.emit("open");
    }

    receive(data) {
      this.emit("message", {data});
    }

    send(data) {
      assert.equal(this.readyState, MockSocket.OPEN);
      this.sent.push(data);
    }

    close(code = 1006) {
      this.closed = true;
      this.readyState = 3;
      this.emit("close", {code});
    }
  }

  function newStream() {
    const track = {stopped: false, stop() { this.stopped = true; }};
    tracks.push(track);
    return {getTracks: () => [track]};
  }

  const sandbox = createContext({
    ArrayBuffer,
    AudioContext: MockAudioContext,
    AudioWorkletNode: MockWorkletNode,
    Blob,
    DataView,
    URL: Object.assign(class extends URL {}, {
      createObjectURL(blob) {
        const url = Symbol("blob URL");
        blobUrls.set(url, blob);
        return url;
      },
      revokeObjectURL(url) { assert.equal(blobUrls.delete(url), true); },
    }),
    WebSocket: MockSocket,
    clearTimeout: (id) => timers.delete(id),
    console: {error: (error) => errors.push(error)},
    document: {
      getElementById: (id) => ({status, talk, "audio-worklets": {textContent: worklets}})[id],
    },
    location: {href: "https://tailnet.example/"},
    navigator: {mediaDevices: {async getUserMedia(options) {
      microphoneRequests.push(structuredClone(options));
      return requestMicrophone ? requestMicrophone(newStream) : newStream();
    }}},
    setTimeout(callback, delay) {
      const id = nextTimer++;
      timers.set(id, {callback, delay});
      return id;
    },
    window,
  });
  runInContext(`"use strict";\n${page}`, sandbox);

  return {
    contexts, errors, microphoneRequests, nodes, pendingMicFrames, sockets, status,
    talk, timers, tracks, window,
    async start() {
      await talk.emit("click");
      assert.deepEqual(errors, []);
      const socket = sockets.at(-1);
      assert.equal(socket.binaryType, "arraybuffer");
      socket.open();
      return socket;
    },
    capture(count, value) {
      const node = nodes.get("capture-pcm");
      assert.equal(node.options.channelCount, 1);
      assert.equal(node.options.channelCountMode, "explicit");
      for (let offset = 0; offset < count; offset += 127) {
        const samples = new Float32Array(Math.min(127, count - offset)).fill(value);
        node.processor.process([[samples]]);
      }
    },
    deliverCapture() {
      for (const deliver of pendingMicFrames.splice(0)) deliver();
    },
    render(count) {
      const output = new Float32Array(count);
      nodes.get("playback-pcm").processor.process([], [[output]]);
      return [...output];
    },
    runRetry(delay) {
      assert.equal(timers.size, 1);
      const [id, timer] = timers.entries().next().value;
      assert.equal(timer.delay, delay);
      timers.delete(id);
      timer.callback();
      return sockets.at(-1);
    },
  };
}

function pcm(samples) {
  const data = new DataView(new ArrayBuffer(samples.length * 2));
  samples.forEach((sample, index) => data.setInt16(index * 2, sample, true));
  return data.buffer;
}

test("the Talk gesture starts mono 16 kHz little-endian framing", async () => {
  const browser = mockBrowser({deviceRate: 44100});
  assert.equal(browser.talk.textContent, "Talk");
  assert.equal(browser.contexts.length, 0);
  assert.equal(browser.microphoneRequests.length, 0);
  assert.equal(browser.sockets.length, 0);
  const socket = await browser.start();
  assert.equal(browser.contexts[0].resumeCalls, 1);
  assert.equal(browser.talk.textContent, "Mute");
  assert.deepEqual(browser.microphoneRequests, [
    {audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}},
  ]);

  // 100 ms at 44.1 kHz becomes five 20 ms frames of 320 mono PCM samples.
  browser.capture(882, 0.5);
  browser.capture(882 * 4, -0.5);
  browser.deliverCapture();
  assert.equal(socket.sent.length, 5);
  for (const [index, frame] of socket.sent.entries()) {
    assert.ok(frame instanceof ArrayBuffer);
    assert.equal(frame.byteLength, 640);
    const expected = index === 0 ? [0x00, 0x40] : [0x00, 0xc0];
    assert.deepEqual([...new Uint8Array(frame)], Array.from({length: 320}, () => expected).flat());
  }
});

test("mute sends zero frames, including queued and silent frames, while playback continues", async () => {
  const browser = mockBrowser();
  const socket = await browser.start();
  browser.capture(960, 0.5);
  browser.deliverCapture();
  assert.equal(socket.sent.length, 1);

  browser.capture(960, 0.75);
  assert.equal(browser.pendingMicFrames.length, 1);
  await browser.talk.emit("click");
  assert.equal(browser.talk.textContent, "Talk");
  browser.capture(960, 0.25);
  browser.capture(960, 0);
  assert.equal(browser.pendingMicFrames.length, 1);
  browser.deliverCapture();
  assert.equal(socket.sent.length, 1);

  socket.receive(pcm([16384, 8192]));
  assert.deepEqual(browser.render(5), [0.5, 0.375, 0.25, 0.25, 0]);
  await browser.talk.emit("click");
  browser.capture(960, -0.5);
  browser.deliverCapture();
  assert.equal(socket.sent.length, 2);
});

test("barge-in flushes buffered 24 kHz playback and keeps subsequent audio", async () => {
  const browser = mockBrowser();
  const socket = await browser.start();
  socket.receive(pcm([0, 8192]));
  socket.receive(pcm([16384, 24576]));
  assert.deepEqual(browser.render(5), [0, 0.125, 0.25, 0.375, 0.5]);
  socket.receive(JSON.stringify({type: "barge_in"}));
  assert.deepEqual(browser.render(4), [0, 0, 0, 0]);
  socket.receive(pcm([-16384, -16384]));
  assert.deepEqual(browser.render(5), [-0.5, -0.5, -0.5, -0.5, 0]);
});

test("a playback burst preserves queued speech across ring wrap and growth", async () => {
  const browser = mockBrowser({deviceRate: 24000});
  const socket = await browser.start();
  socket.receive(pcm(new Int16Array(18000).fill(8192)));
  assert.equal(browser.render(16000).at(-1), 0.25);
  socket.receive(pcm(new Int16Array(16000).fill(16384)));
  socket.receive(pcm(new Int16Array(7000).fill(24576)));
  const output = browser.render(25001);
  assert.ok(output.slice(0, 2000).every((sample) => sample === 0.25));
  assert.ok(output.slice(2000, 18000).every((sample) => sample === 0.5));
  assert.ok(output.slice(18000, 25000).every((sample) => sample === 0.75));
  assert.equal(output.at(-1), 0);
});

test("the page follows relay status and retries dropped sockets at 1–10 seconds", async () => {
  const browser = mockBrowser();
  const first = await browser.start();
  assert.equal(browser.status.textContent, "reconnecting");
  first.receive(JSON.stringify({type: "status", state: "connected"}));
  assert.equal(browser.status.textContent, "connected");
  first.receive(JSON.stringify({type: "status", state: "hub_offline"}));
  assert.equal(browser.status.textContent, "hub offline");
  first.receive(JSON.stringify({type: "status", state: "reconnecting"}));
  assert.equal(browser.status.textContent, "reconnecting");
  first.close();

  for (const delay of [1000, 2000, 4000, 8000, 10000, 10000]) {
    browser.runRetry(delay).close();
  }
  const recovered = browser.runRetry(10000);
  recovered.open();
  recovered.receive(JSON.stringify({type: "status", state: "connected"}));
  first.receive(JSON.stringify({type: "status", state: "hub_offline"}));
  first.close();
  assert.equal(browser.status.textContent, "connected");
  assert.equal(browser.timers.size, 0);
  assert.equal(browser.contexts.length, 1);
  assert.equal(browser.tracks.length, 1);
  recovered.close();
  const next = browser.runRetry(1000);
  browser.window.emit("pagehide");
  assert.equal(next.closed, true);
  assert.equal(browser.timers.size, 0);
  assert.equal(browser.tracks[0].stopped, true);
  assert.equal(browser.contexts[0].closed, true);
  assert.equal(browser.talk.textContent, "Talk");
});

test("a superseded browser releases audio and waits for another Talk gesture", async () => {
  const browser = mockBrowser();
  const socket = await browser.start();
  socket.close(4001);
  assert.equal(browser.timers.size, 0);
  assert.equal(browser.tracks[0].stopped, true);
  assert.equal(browser.nodes.get("capture-pcm").port.closed, true);
  assert.equal(browser.nodes.get("playback-pcm").port.closed, true);
  assert.equal(browser.talk.textContent, "Talk");
  await browser.start();
  assert.equal(browser.sockets.length, 2);
  assert.equal(browser.tracks[1].stopped, false);
});

test("a terminal relay close stops audio and leaves the page in relay stopped state", async () => {
  const browser = mockBrowser();
  const socket = await browser.start();
  socket.receive(JSON.stringify({type: "status", state: "connected"}));
  socket.receive(pcm([16384, 16384]));
  assert.deepEqual(browser.render(1), [0.5]);

  socket.close(4002);

  assert.equal(browser.status.textContent, "relay stopped");
  assert.equal(browser.timers.size, 0);
  assert.equal(browser.tracks[0].stopped, true);
  assert.deepEqual(browser.render(4), [0, 0, 0, 0]);
  assert.equal(browser.nodes.get("capture-pcm").port.closed, true);
  assert.equal(browser.nodes.get("playback-pcm").port.closed, true);
  assert.equal(browser.contexts[0].closed, true);
  assert.equal(browser.talk.textContent, "Talk");
});

test("a microphone permission result after pagehide stops its old track", async () => {
  let resolveMic;
  const browser = mockBrowser({requestMicrophone: (newStream) => new Promise((resolve) => {
    resolveMic = () => resolve(newStream());
  })});
  const starting = browser.talk.emit("click");
  browser.window.emit("pagehide");
  resolveMic();
  await starting;
  assert.equal(browser.tracks[0].stopped, true);
  assert.equal(browser.contexts[0].closed, true);
  assert.equal(browser.sockets.length, 0);
  assert.equal(browser.talk.textContent, "Talk");
});
