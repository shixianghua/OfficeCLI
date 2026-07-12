'use strict';

const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const net = require('node:net');
const test = require('node:test');
const oc = require('./index.js');

class FakeSocket extends EventEmitter {
  constructor(mode) {
    super();
    this.mode = mode;
    this.writes = 0;
    process.nextTick(() => this.emit('connect'));
  }

  write() {
    this.writes += 1;
    if (this.mode === 'sync-write-error') throw new Error('synchronous write failure');
    process.nextTick(() => {
      if (this.mode === 'success') {
        this.emit('data', Buffer.from(
          '{"ExitCode":0,"Stdout":"{\\"success\\":true}","Stderr":""}\n'
        ));
      } else if (this.mode === 'empty') {
        this.emit('end');
      } else if (this.mode === 'malformed') {
        this.emit('data', Buffer.from('not-json\n'));
      } else if (this.mode === 'error-after-write') {
        this.emit('error', new Error('connection reset'));
      }
      // timeout mode deliberately emits no response.
    });
    return true;
  }

  end() {}
  destroy() { this.destroyed = true; }
}

async function withFakeSocket(mode, run) {
  const original = net.createConnection;
  const socket = new FakeSocket(mode);
  net.createConnection = () => socket;
  try {
    await run(socket);
  } finally {
    net.createConnection = original;
  }
}

function documentWithTimeout(responseTimeoutMs = 200) {
  const doc = new oc.Document('/tmp/officecli-sdk-test.xlsx', 'officecli', 200,
    responseTimeoutMs);
  // A post-send failure must not reach restart/liveness recovery. Make any
  // accidental recovery attempt fail loudly and deterministically.
  doc.alive = async () => { throw new Error('unsafe post-send recovery attempted'); };
  return doc;
}

test('successful response is parsed normally', { concurrency: false }, async () => {
  await withFakeSocket('success', async (socket) => {
    const result = await documentWithTimeout().send({ command: 'get', path: '/' });
    assert.deepEqual(result, { success: true });
    assert.equal(socket.writes, 1);
  });
});

test('empty post-send response is uncertain and never auto-retried',
  { concurrency: false }, async () => {
    await withFakeSocket('empty', async (socket) => {
      await assert.rejects(
        documentWithTimeout().send({ command: 'add', path: '/', type: 'slide' }),
        (error) => error instanceof oc.OfficeCliError && error.requestSent === true
      );
      assert.equal(socket.writes, 1);
    });
  });

test('socket error after write is uncertain and never auto-retried',
  { concurrency: false }, async () => {
    await withFakeSocket('error-after-write', async (socket) => {
      await assert.rejects(
        documentWithTimeout().send({ command: 'move', path: '/slide[1]' }),
        (error) => error instanceof oc.OfficeCliError && error.requestSent === true
      );
      assert.equal(socket.writes, 1);
    });
  });

test('synchronous write failure is uncertain and never auto-retried',
  { concurrency: false }, async () => {
    await withFakeSocket('sync-write-error', async (socket) => {
      await assert.rejects(
        documentWithTimeout().send({ command: 'add', path: '/body', type: 'paragraph' }),
        (error) => error instanceof oc.OfficeCliError && error.requestSent === true
      );
      assert.equal(socket.writes, 1);
    });
  });

test('response timeout is bounded and marked as potentially applied',
  { concurrency: false }, async () => {
    await withFakeSocket('timeout', async (socket) => {
      const started = Date.now();
      await assert.rejects(
        documentWithTimeout(40).send({ command: 'set', path: '/Sheet1/A1' }),
        (error) => error instanceof oc.OfficeCliError
          && error.requestSent === true
          && /response timed out/.test(error.message)
      );
      assert.ok(Date.now() - started < 1000, 'response timeout should not hang');
      assert.equal(socket.writes, 1);
    });
  });

test('malformed post-send response is marked as potentially applied',
  { concurrency: false }, async () => {
    await withFakeSocket('malformed', async () => {
      await assert.rejects(
        documentWithTimeout().send({ command: 'remove', path: '/slide[1]' }),
        (error) => error instanceof oc.OfficeCliError
          && error.requestSent === true
          && /malformed JSON/.test(error.message)
      );
    });
  });

test('invalid response timeout fails before connecting', { concurrency: false }, async () => {
  let connected = false;
  const original = net.createConnection;
  net.createConnection = () => {
    connected = true;
    return new FakeSocket('timeout');
  };
  try {
    await assert.rejects(
      documentWithTimeout(0).send({ command: 'get', path: '/' }),
      (error) => error instanceof oc.OfficeCliError && error.requestSent === false
    );
    assert.equal(connected, false);
  } finally {
    net.createConnection = original;
  }
});
