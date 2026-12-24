// Receives the email for our public mailboxes: forwards it to the backup mailbox, then posts it to our server.
// Keep it one file without imports, so it can also be pasted into the Cloudflare dashboard.
// Logs and errors never carry an address, a subject or the secret: Cloudflare keeps them, and the sender may see them.

// The full email gets longer: nginx takes the whole body before our server can answer that it is too large.
const TIMEOUT_MS = 60_000;
const HEADERS_TIMEOUT_MS = 20_000;
// What is sent of a too large message that has no blank line to end its headers.
const HEAD_LIMIT = 64 * 1024;
const TOO_LARGE = "This message is too large, please send a smaller one.";

export default {
  async email(message, env) {
    // Read before forwarding: the stream can be read only once.
    const raw = new Uint8Array(await new Response(message.raw).arrayBuffer());
    const forwarded = await forwardToBackup(message, env.BACKUP_ADDRESS);
    const fault = settingsFault(env);
    if (fault) return configurationFault(fault, forwarded);

    let status = await post(env, message, raw, forwarded);
    if (status === 413) {
      if (!forwarded) {
        console.error("server answered 413 and there is no backup copy: refused, the sender is told");
        message.setReject(TOO_LARGE);
        return;
      }
      status = await post(env, message, headersOf(raw), forwarded, true);
    }
    if (status >= 200 && status < 300) return;
    // 408 and 429 ask for another try. Any other 4xx would answer the same next time.
    if (status >= 400 && status < 500 && status !== 408 && status !== 429) {
      return configurationFault(`server answered ${status}`, forwarded);
    }
    throw temporaryFailure(`server answered ${status}`);
  },
};

async function forwardToBackup(message, address) {
  if (!address) {
    console.error("forward skipped: no backup address is configured");
    return false;
  }
  try {
    await message.forward(address);
    return true;
  } catch (error) {
    console.error(`forward to the backup mailbox failed: ${error?.constructor?.name}`);
    return false;
  }
}

/** Which setting is unusable, if one is. Never its value. */
function settingsFault({ INBOUND_URL, INBOUND_SECRET }) {
  if (!INBOUND_URL) return "INBOUND_URL is not set";
  // Typed by hand in the dashboard, it could make every post fail like a network error and bounce senders.
  if (!URL.canParse(INBOUND_URL) || new URL(INBOUND_URL).protocol !== "https:") return "INBOUND_URL is not an https URL";
  if (!INBOUND_SECRET) return "INBOUND_SECRET is not set";
}

/** The server's status. No answer, or a 2xx that is not our server's, is a temporary failure. */
async function post(env, message, body, forwarded, truncated = false) {
  let response;
  let answer;
  try {
    response = await fetch(env.INBOUND_URL, {
      method: "POST",
      headers: {
        "Content-Type": "message/rfc822",
        "X-Email-Secret": env.INBOUND_SECRET,
        "X-Email-From": encodeURIComponent(message.from),
        "X-Email-To": encodeURIComponent(message.to),
        "X-Email-Forwarded": forwarded ? "1" : "0",
        ...(truncated && { "X-Email-Truncated": "1" }),
      },
      body,
      redirect: "manual",
      signal: AbortSignal.timeout(truncated ? HEADERS_TIMEOUT_MS : TIMEOUT_MS),
    });
    if (response.ok) answer = await response.json().catch(() => null);
  } catch (error) {
    throw temporaryFailure(`post to the server failed: ${error?.constructor?.name}`);
  }
  // A challenge or maintenance page can answer 200 and has stored nothing.
  if (response.ok && answer?.message_id == null) {
    throw temporaryFailure(`server answered ${response.status} without a message_id`);
  }
  return response.status;
}

/** Trying again would not help: keep the email if the backup mailbox has it, so the sender is not bounced. */
function configurationFault(what, forwarded) {
  if (!forwarded) throw temporaryFailure(what);
  console.error(`${what}: accepted, only the backup mailbox has the email`);
}

/** Thrown out of the handler, it makes the sender's mail server send the email again later. */
function temporaryFailure(what) {
  console.error(`${what}: temporary failure, the sender's server should try again`);
  return new Error("Temporary failure, please try again later");
}

/** The bytes up to and including the first blank line (CRLF or LF). */
function headersOf(raw) {
  for (let at = raw.indexOf(10); at !== -1; at = raw.indexOf(10, at + 1)) {
    if (raw[at + 1] === 10) return raw.subarray(0, at + 2);
    if (raw[at + 1] === 13 && raw[at + 2] === 10) return raw.subarray(0, at + 3);
  }
  return raw.subarray(0, HEAD_LIMIT);
}
