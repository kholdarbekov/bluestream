import assert from "node:assert/strict";
import { test } from "node:test";

import worker from "../src/index.js";

const ENV = {
  INBOUND_URL: "https://inbox.example.com/api/v1/email/inbound",
  INBOUND_SECRET: "test-secret",
  BACKUP_ADDRESS: "backup@example.com",
};
const FROM = "d.sender+tag@example.org";
const TO = "info@example.com";
const HEAD = "From: d.sender+tag@example.org\r\nSubject: Private subject\r\nContent-Type: text/plain\r\n\r\n";

const latin1 = (text) => Uint8Array.from(Buffer.from(text, "latin1"));
// Bytes that are no valid UTF-8, and a second blank line.
const RAW = latin1(`${HEAD}body \x00\xff\xfe\r\n\r\nmore body`);

function fakeMessage({ raw = RAW, from = FROM, to = TO, forwardError, events }) {
  const message = {
    from,
    to,
    // Single use and in two chunks, as a real stream arrives.
    raw: new ReadableStream({
      start(controller) {
        controller.enqueue(raw.slice(0, 7));
        controller.enqueue(raw.slice(7));
        controller.close();
      },
    }),
    rejected: [],
    forward: async (address) => {
      events.push(["forward", address, message.raw.locked]);
      if (forwardError) throw forwardError;
    },
    setReject: (reason) => message.rejected.push(reason),
  };
  return message;
}

// What our server answers for a stored email.
const STORED = JSON.stringify({ message_id: 7, created: true });

/**
 * Runs the Worker once. `replies` are the server's answers in order: a status (a 2xx then carries our server's JSON),
 * a { status, body } pair, or an Error fetch throws.
 */
async function receive(t, { replies = [200], forwardError, raw, from = FROM, to = TO, env = ENV } = {}) {
  const events = [];
  const posts = [];
  const logs = [];
  const signals = [];
  for (const level of ["log", "info", "warn", "error"]) {
    t.mock.method(console, level, (...args) => logs.push(args.join(" ")));
  }
  t.mock.method(AbortSignal, "timeout", (milliseconds) => {
    const signal = new AbortController().signal;
    signals.push({ milliseconds, signal });
    return signal;
  });
  t.mock.method(globalThis, "fetch", async (url, options) => {
    events.push(["post"]);
    const reply = replies[posts.length];
    posts.push({ url, ...options, body: new Uint8Array(options.body) });
    assert.notEqual(reply, undefined, "one post more than expected");
    if (reply instanceof Error) throw reply;
    const { status, body } = typeof reply === "number" ? { status: reply, body: reply < 300 ? STORED : null } : reply;
    return new Response(body, { status, headers: status === 302 ? { Location: "https://evil.example.com/" } : {} });
  });

  const message = fakeMessage({ raw, from, to, forwardError, events });
  let thrown;
  try {
    await worker.email(message, env, {});
  } catch (error) {
    thrown = error;
  }
  t.mock.restoreAll();

  const written = [...logs, String(thrown?.message), String(thrown?.cause), ...message.rejected].join("\n");
  const private_ = [from, to, ENV.BACKUP_ADDRESS, ENV.INBOUND_SECRET, "Private subject", env.INBOUND_URL];
  for (const secret of private_.filter(Boolean)) {
    assert.ok(!written.includes(secret), `"${secret}" was logged, thrown or sent back`);
  }
  return { posts, logs, events, signals, thrown, rejected: message.rejected };
}

const headers = ({ forwarded = "1", truncated } = {}) => ({
  "Content-Type": "message/rfc822",
  "X-Email-Secret": "test-secret",
  "X-Email-From": "d.sender%2Btag%40example.org",
  "X-Email-To": "info%40example.com",
  "X-Email-Forwarded": forwarded,
  ...(truncated && { "X-Email-Truncated": "1" }),
});

const refusedForward = () => new TypeError(`cannot forward to ${ENV.BACKUP_ADDRESS}`);
const accepted = (result) => {
  assert.equal(result.thrown, undefined);
  assert.deepEqual(result.rejected, []);
};
const temporaryFailure = (result) => {
  assert.ok(result.thrown instanceof Error, "expected a throw");
  assert.deepEqual(result.rejected, []);
};

test("accepts: forwards, then posts the raw bytes unchanged", async (t) => {
  const result = await receive(t);

  accepted(result);
  // Read in full (the stream is locked) before it is forwarded.
  assert.deepEqual(result.events, [["forward", "backup@example.com", true], ["post"]]);
  assert.equal(result.posts.length, 1);
  const [post] = result.posts;
  assert.equal(post.url, "https://inbox.example.com/api/v1/email/inbound");
  assert.equal(post.method, "POST");
  assert.equal(post.redirect, "manual");
  assert.deepEqual(post.headers, headers());
  assert.deepEqual(post.body, RAW);
  assert.deepEqual(result.signals.map((s) => s.milliseconds), [60000]);
  assert.equal(post.signal, result.signals[0].signal);
  assert.deepEqual(result.logs, []);
});

test("forward refused, server has it: accepts and says it was not forwarded", async (t) => {
  const result = await receive(t, { forwardError: refusedForward() });

  accepted(result);
  assert.deepEqual(result.posts[0].headers, headers({ forwarded: "0" }));
  assert.deepEqual(result.posts[0].body, RAW);
  assert.match(result.logs.join("\n"), /forward.*TypeError/i);
});

for (const reply of [503, 500, 408, 429, new Error(`connect failed for ${FROM}`)]) {
  const name = reply instanceof Error ? "network error" : reply;
  for (const forwardError of [undefined, refusedForward()]) {
    test(`server ${name}, forward ${forwardError ? "refused" : "ok"}: temporary failure`, async (t) => {
      const result = await receive(t, { replies: [reply], forwardError });

      temporaryFailure(result);
      assert.equal(result.posts.length, 1);
      assert.match(result.logs.join("\n"), reply instanceof Error ? /Error/ : new RegExp(String(reply)));
    });
  }
}

for (const status of [400, 401, 403, 404]) {
  test(`server ${status}, Gmail has it: accepts and logs the status`, async (t) => {
    const result = await receive(t, { replies: [status] });

    accepted(result);
    assert.equal(result.posts.length, 1);
    assert.match(result.logs.join("\n"), new RegExp(String(status)));
  });

  test(`server ${status}, no Gmail copy: temporary failure`, async (t) => {
    const result = await receive(t, { replies: [status], forwardError: refusedForward() });

    temporaryFailure(result);
  });
}

test("too large: posts the headers only, marked truncated", async (t) => {
  const result = await receive(t, { replies: [413, 200] });

  accepted(result);
  assert.equal(result.posts.length, 2);
  const [full, short] = result.posts;
  assert.deepEqual(full.body, RAW);
  assert.equal(short.url, full.url);
  assert.equal(short.redirect, "manual");
  assert.deepEqual(short.headers, headers({ truncated: true }));
  assert.deepEqual(short.body, latin1(HEAD));
  assert.deepEqual(result.signals.map((s) => s.milliseconds), [60000, 20000]);
  assert.equal(short.signal, result.signals[1].signal);
});

for (const [name, raw, head] of [
  ["bare line feeds", "A: 1\nB: 2\n\nbody\r\n\r\ntail", "A: 1\nB: 2\n\n"],
  ["CRLF before a later LFLF", "A: 1\r\n\r\nbody\n\ntail", "A: 1\r\n\r\n"],
  ["no blank line, small", "A: 1\r\nB: 2", "A: 1\r\nB: 2"],
  ["no blank line, large", `A: ${"x".repeat(70000)}`, `A: ${"x".repeat(65533)}`],
]) {
  test(`too large, ${name}: sends only the head`, async (t) => {
    const result = await receive(t, { replies: [413, 200], raw: latin1(raw) });

    accepted(result);
    assert.deepEqual(result.posts[1].body, latin1(head));
  });
}

test("too large for nginx, which answers with a page of its own: posts the headers only", async (t) => {
  const page = "<html><head><title>413 Request Entity Too Large</title></head></html>";
  const result = await receive(t, { replies: [{ status: 413, body: page }, 200] });

  accepted(result);
  assert.deepEqual(result.posts.map((post) => post.headers["X-Email-Truncated"]), [undefined, "1"]);
});

test("too large, no Gmail copy: refuses with a reason, posts nothing more", async (t) => {
  const result = await receive(t, { replies: [413], forwardError: refusedForward() });

  assert.equal(result.thrown, undefined);
  assert.equal(result.rejected.length, 1);
  assert.match(result.rejected[0], /too large, please send a smaller one/i);
  assert.equal(result.posts.length, 1);
  assert.match(result.logs.join("\n"), /413/);
});

for (const reply of [503, 429, new Error("timed out"), 302]) {
  test(`too large, then ${reply instanceof Error ? "network error" : reply}: temporary failure`, async (t) => {
    const result = await receive(t, { replies: [413, reply] });

    temporaryFailure(result);
    assert.equal(result.posts.length, 2);
  });
}

for (const status of [401, 413]) {
  test(`too large, headers answered ${status}: Gmail has it, accepts and logs`, async (t) => {
    const result = await receive(t, { replies: [413, status] });

    accepted(result);
    assert.equal(result.posts.length, 2);
    assert.match(result.logs.at(-1), new RegExp(String(status)));
  });
}

for (const forwardError of [undefined, refusedForward()]) {
  test(`redirect, forward ${forwardError ? "refused" : "ok"}: temporary failure, not followed`, async (t) => {
    const result = await receive(t, { replies: [302], forwardError });

    temporaryFailure(result);
    assert.equal(result.posts.length, 1);
    assert.equal(result.posts[0].redirect, "manual");
  });
}

for (const missing of ["INBOUND_URL", "INBOUND_SECRET"]) {
  test(`no ${missing}: posts nothing; accepts when Gmail has it`, async (t) => {
    const result = await receive(t, { replies: [], env: { ...ENV, [missing]: undefined } });

    accepted(result);
    assert.equal(result.posts.length, 0);
    assert.deepEqual(result.events, [["forward", "backup@example.com", true]]);
    assert.match(result.logs.join("\n"), new RegExp(`${missing} is not set`));
  });

  test(`no ${missing}, no Gmail copy: temporary failure`, async (t) => {
    const env = { ...ENV, [missing]: "" };
    const result = await receive(t, { replies: [], env, forwardError: refusedForward() });

    temporaryFailure(result);
    assert.equal(result.posts.length, 0);
  });
}

test("no BACKUP_ADDRESS: never calls forward, posts as not forwarded", async (t) => {
  const result = await receive(t, { env: { ...ENV, BACKUP_ADDRESS: undefined } });

  accepted(result);
  assert.deepEqual(result.events, [["post"]]);
  assert.deepEqual(result.posts[0].headers, headers({ forwarded: "0" }));
  assert.match(result.logs.join("\n"), /forward/i);
});

test("no BACKUP_ADDRESS and the server refuses: temporary failure", async (t) => {
  const result = await receive(t, { replies: [401], env: { ...ENV, BACKUP_ADDRESS: "" } });

  temporaryFailure(result);
});

for (const [name, url] of [
  ["without https://", "inbox.example.com/api/v1/email/inbound"],
  ["over plain http", "http://inbox.example.com/api/v1/email/inbound"],
  ["host and port only", "localhost:8000/api/v1/email/inbound"],
  ["not a URL", "https://"],
]) {
  test(`INBOUND_URL ${name}: posts nothing; accepts when Gmail has it`, async (t) => {
    const result = await receive(t, { replies: [], env: { ...ENV, INBOUND_URL: url } });

    accepted(result);
    assert.equal(result.posts.length, 0);
    assert.match(result.logs.join("\n"), /INBOUND_URL is not an https URL/);
  });

  test(`INBOUND_URL ${name}, no Gmail copy: temporary failure`, async (t) => {
    const env = { ...ENV, INBOUND_URL: url };
    const result = await receive(t, { replies: [], env, forwardError: refusedForward() });

    temporaryFailure(result);
    assert.equal(result.posts.length, 0);
  });
}

for (const [name, from, encoded] of [
  ["an empty envelope sender", "", ""],
  [
    "a Cyrillic address",
    "\u0434\u0438\u043b\u044f@\u043f\u0440\u0438\u043c\u0435\u0440.example",
    "%D0%B4%D0%B8%D0%BB%D1%8F%40%D0%BF%D1%80%D0%B8%D0%BC%D0%B5%D1%80.example",
  ],
]) {
  test(`posts ${name}`, async (t) => {
    const result = await receive(t, { from });

    accepted(result);
    assert.deepEqual(result.posts[0].headers, { ...headers(), "X-Email-From": encoded });
    assert.deepEqual(result.posts[0].body, RAW);
  });
}

for (const [name, raw] of [
  ["an email with an empty body", HEAD],
  ["no bytes at all", ""],
]) {
  test(`posts ${name} unchanged`, async (t) => {
    const result = await receive(t, { raw: latin1(raw) });

    accepted(result);
    assert.deepEqual(result.posts[0].body, latin1(raw));
  });
}

const NOT_OURS = [
  ["HTML", "<!doctype html><title>Just a moment</title>"],
  ["other JSON", JSON.stringify({ status: "ok" })],
  ["JSON null", "null"],
  ["an empty body", ""],
];

for (const [name, body] of NOT_OURS) {
  for (const forwardError of [undefined, refusedForward()]) {
    const forward = forwardError ? "refused" : "ok";

    test(`200 with ${name}, forward ${forward}: temporary failure`, async (t) => {
      const result = await receive(t, { replies: [{ status: 200, body }], forwardError });

      temporaryFailure(result);
      assert.equal(result.posts.length, 1);
      assert.match(result.logs.join("\n"), /200 without a message_id/);
    });
  }

  test(`too large, headers answered 200 with ${name}: temporary failure`, async (t) => {
    const result = await receive(t, { replies: [413, { status: 200, body }] });

    temporaryFailure(result);
    assert.equal(result.posts.length, 2);
  });
}
