# Support Inbox, Email tab: switch-on runbook

After this, an email to info@ or support@ appears in **Support Inbox → Email** within seconds, and you answer it there.
Gmail keeps getting a copy of every email.

Do the steps in order. Each one has one action and what you should see. If you see something else, stop and look in
section 11.

- **Sections 1-2** put the code on the server. Customers notice nothing.
- **Sections 3-7** test everything on a new address, `inbox-test@aqua-element.uz`, that nobody else knows.
- **Section 8** switches on support@, then info@. The feature is done when section 8 has passed, not before.

**Secrets:** two are made in step 1.3. Never paste one into a chat, a ticket or an email. Copy it from the server's
screen straight into Cloudflare, nowhere else.

## 0. Have ready

| What | Where it comes from |
|---|---|
| The Pi, in **bash**, in the BlueStream folder | as for every deploy |
| Cloudflare login for aqua-element.uz | |
| Brevo login | only to look; the webhook is made from the server |
| Your backup Gmail address (called **the backup Gmail** below) | It must be **Verified** in Cloudflare: Email Routing → Destination addresses |
| **Outside mailbox A**: a Gmail account that is **not** the backup Gmail | Gmail hides a copy of an email you sent yourself, so the backup Gmail cannot test itself |
| **Outside mailbox B**: another provider, such as Mail.ru or Yandex | |

On the Pi, once per session:

```bash
PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
```

## 1. Before the deploy

**1.1 support@ must reach Gmail today.** In Cloudflare: the domain → Email → Email Routing → Routing rules (the menu may
also read Compute → Email Service → Email Routing). If there is no rule for `support@aqua-element.uz`, add one: action
**Send to an email**, destination the backup Gmail.

*You should see:* two active rules, info@ and support@, both to the backup Gmail. **Write them down: this is the rollback.**

**1.2 Check that `.env` ends with a line break.** Otherwise the next step would glue two lines together.

```bash
[ -z "$(tail -c1 .env)" ] && echo "ok" || { echo >> .env; echo "line break added"; }
```

**1.3 Make the two secrets.** This writes them into `.env` and shows nothing. Running it twice changes nothing.

```bash
for name in EMAIL_INBOUND_SECRET BREVO_WEBHOOK_SECRET; do
  grep -q "^$name=." .env || echo "$name=$(openssl rand -hex 32)" >> .env
  grep -q "^$name=." .env && echo "$name is set"
done
```

*You should see:* both names, each with `is set`.

**1.4 Check the Python version the server runs now.** Older versions read a hostile HTML email very slowly.

```bash
$PROD exec -T business_app python --version
```

*You should see:* `Python 3.13.15` (the version we tested) or higher. If it is lower, run `docker pull python:3.13-slim`
now. The deploy then rebuilds everything, which takes long on the Pi.

## 2. Deploy

Nothing receives email yet. The new storage and both secrets must be on the server **before** Cloudflare is switched on,
and this section does that.

**2.1 Bring the code and deploy.** The code must be committed and pushed first. The deploy brings every commit since the
last one, so if another runbook is waiting for a commit in between, follow that one first.

```bash
git pull && scripts/deploy.sh
```

*You should see:* `deploy complete — origin returning HTTP 200`. The deploy creates the tables, the private file storage
and the nginx rule by itself.

**2.2 The tables are there.**

```bash
$PROD exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT count(*) FROM email_messages"'
```

*You should see:* `0`.

**2.3 The private storage is in the two app services, and not in nginx.**

```bash
for service in business_app celery_worker nginx; do
  id=$($PROD ps -q $service)
  [ -n "$id" ] || { echo "$service: ERROR, no running container"; continue; }
  echo "$service: $(docker inspect "$id" --format '{{range .Mounts}}{{.Name}} -> {{.Destination}}{{println}}{{end}}' | grep mail_files || echo none)"
done
```

*You should see:* `bluestream_mail_files -> /app/mail_files` for `business_app` and `celery_worker` (the first word may
differ), and `none` for `nginx`. If nginx shows `mail_files` anywhere: stop, the files would be public. If a line says
`ERROR`, nothing was checked: start that service and run this again.

**2.4 Python after the deploy.** Run the command of 1.4 again. *You should see:* `3.13.15` or higher. If it is still
lower, run `docker pull python:3.13-slim`, then `scripts/deploy.sh`, then the command of 1.4 once more. Still lower: stop
here and tell Claude. Do not go on to section 3.

**2.5 Load the texts** (Uzbek, Russian, English).

```bash
$PROD exec -T business_app python - < scripts/seed_support_inbox_translations.py
$PROD exec -T business_app rm -rf /tmp/scripts
$PROD cp scripts business_app:/tmp/scripts
$PROD exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/seed_ui_settings_translations.py
```

*You should see:* two lines that begin with `Seeded`.

These two set their own texts (the Support Inbox and the Settings page) to the wording in the code. If you changed one of
those by hand in the admin panel, note your wording before this step and enter it again after.

**2.6 One older text comes from another seed.** Check that production has it:

```bash
$PROD exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT language, value FROM translations WHERE key = '"'ui.support.load_earlier'"'"'
```

*You should see:* three rows: `en`, `ru` and `uz`. Then go to 2.7. If one is missing, add it with the command below. Do not
run the big seed (`seed_backend_translations.py`) for this: it would overwrite texts edited in the admin panel.

```bash
$PROD exec -T business_app python - <<'PY'
from business_app import create_app
from business_app.models.translation import Translation
KEY = "ui.support.load_earlier"
TEXTS = {"en": "Load earlier messages", "ru": "Загрузить более ранние сообщения", "uz": "Oldingi xabarlarni yuklash"}
with create_app().app_context():
    found = {row.language for row in Translation.query.filter_by(key=KEY)}
    missing = {language: {KEY: text} for language, text in TEXTS.items() if language not in found}
    Translation.bulk_create_or_update(missing, category="ui")
    print("Added:", ", ".join(missing) or "nothing")
PY
```

*You should see:* a last line that begins with `Added:` and names the missing languages. The first command of this step now
shows three rows.

**2.7 The two doors are open and locked.** From your own computer, not from the Pi:

```bash
for door in inbound brevo-events; do
  curl -sS -o /dev/null -w "$door %{http_code}\n" --max-redirs 0 -X POST "https://aqua-element.uz/api/v1/email/$door"
done
```

*You should see:* `401` twice. That is right: no secret was given.

| Instead you see | Meaning |
|---|---|
| `503` | The secret is not in the running app: check 1.3, then `$PROD up -d --no-deps business_app celery_worker` |
| `403` | Cloudflare's bot protection stops the call, see section 11 |
| `404` | The new code is not running |

**2.8 Look at the page.** Open **Support Inbox** in the admin panel. *You should see:* the tabs **Telegram** and
**Email**. The Email tab is empty.

**2.9 Check the two addresses.** Admin → Settings → Company. *You should see:* `info@aqua-element.uz` as the company email
and `support@aqua-element.uz` as the "Lab reports and documents email". Replies are sent only from these two: with another
address there, a person who wrote to support@ would get the answer from info@. The website shows the same two addresses.
Also look at Settings → Security → "Largest upload". Sections 4.5 and 4.6 assume 10 MB.

## 3. The Cloudflare Worker

The Worker is a small program at Cloudflare. It sends each email to the backup Gmail, then to our server. It does nothing
until a routing rule points to it.

**3.1 Create it.** Cloudflare → Workers & Pages → Create → Worker. Name: `aqua-email-inbox`. Deploy the sample.

**3.2 Paste the code.** Edit code, delete everything, paste the whole of `cloudflare/email-worker/src/index.js`, Deploy.
*You should see:* a saved version with no error.

**3.3 Add three values.** Settings → Variables and Secrets:

| Name | Type | Value |
|---|---|---|
| `INBOUND_URL` | Text | `https://aqua-element.uz/api/v1/email/inbound` |
| `INBOUND_SECRET` | **Secret** | the server's `EMAIL_INBOUND_SECRET`, see below |
| `BACKUP_ADDRESS` | **Secret** | the backup Gmail address |

To copy the secret, run this on the Pi, copy the line, paste it into Cloudflare, then clear the screen with `clear`:

```bash
grep '^EMAIL_INBOUND_SECRET=.' .env | tail -1 | cut -d= -f2-
```

*You should see:* three entries in Cloudflare, two of them with a hidden value.

**3.4 Logs.** Settings → Observability: **Logs on, Invocation logs off**. Cloudflare's own invocation logs would keep the
senders' addresses; our own error lines hold none.

**3.5 No web address.** Settings → Domains & Routes: disable the `workers.dev` address. The Worker needs none.

*Instead of 3.1-3.5, with a terminal on your computer:* in `cloudflare/email-worker`, run `npx wrangler deploy`, then
`npx wrangler secret put INBOUND_SECRET` and `npx wrangler secret put BACKUP_ADDRESS`. That sets the URL, the logs and
3.5 by itself. Still check 3.4 in the dashboard.

**3.6 Point the test address at it.** Email Routing → Routing rules → Create: `inbox-test@aqua-element.uz`, action
**Send to a Worker**, `aqua-email-inbox`. *You should see:* the rule, active. Do not touch info@ and support@ yet.

## 4. Test receiving

**4.1 A normal email.** From outside mailbox A, write to `inbox-test@aqua-element.uz` with a subject, a line of text and
a small PDF.

*You should see, within a minute:*
- the email in the **Email** tab, with a count on the tab;
- the same email in the backup Gmail;
- **no** orange "Sender not verified" on it;
- the PDF downloads and opens.

"Sender not verified" on an email from Gmail means that Cloudflare's check did not reach us in the form we expect. Stop
and tell Claude: names of customers would never be shown.

**4.2 The same from outside mailbox B.** *You should see:* the same.

**4.3 How it was stored.**

```bash
$PROD exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT id, content_state, gmail_copy, dmarc_result FROM email_messages ORDER BY id"'
```

*You should see:* `full`, `t` and a `pass` on both rows.

**4.4 The PDF is not public.** This takes the newest file and asks the website for it:

```bash
FILE=$($PROD exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT storage_path FROM email_attachments WHERE storage_path IS NOT NULL ORDER BY id DESC LIMIT 1"')
echo "path: ${FILE:-NONE}"
curl -sS -o /dev/null -w "%{http_code}\n" --max-redirs 0 "https://aqua-element.uz/uploads/$FILE"
```

*You should see:* a path such as `path: 2026/12/` and a long code, then `404`. With `path: NONE` nothing was checked: look at
4.1 again, the PDF was not stored.

**4.5 An email of about 9 MB** (attach a file of about 6.5 MB; email makes files a third larger). *You should see:* the
email with its file in the tab. Then read how long the Pi took:

```bash
grep 'POST /api/v1/email/inbound' logs/nginx/access.log | tail -3
```

*You should see:* `200`, and at the end of the line `rt=` with the seconds. Under 30 is good. Near 60, stop: the Worker
gives up at 60. Tell Claude the number.

**4.6 An email of about 20 MB** (attach about 14.5 MB). *You should see:*
- in the tab: sender and subject, with "This email can't be shown here. Open it in Gmail.";
- in the backup Gmail: the whole email with its file.

In the log of 4.5 this email has two lines, `413` and then `200`. That is right.

## 5. Test that nothing is lost while our server is down

**5.1 Break the address on purpose.** In the Worker, change `INBOUND_URL` to `https://no-such-server.invalid/` and Deploy.
Only the test address uses the Worker, so no customer is affected.

**5.2 Send one email** from outside mailbox A to `inbox-test@aqua-element.uz`, subject `Outage test`. Note the time.

**5.3 Read our own error line.** Worker → Logs. *You should see:* a line that ends in
`temporary failure, the sender's server should try again`. You should **not** see any email address in the logs. If there
is no line at all, go back to 3.4.

**5.4 Read what the sender was told.** Wait 10 minutes. Look in outside mailbox A, and in Cloudflare: Email Routing →
Activity log.

| You see | Meaning | Do |
|---|---|---|
| Nothing in mailbox A, or "delayed, will try again" | Temporary failure. **This is what we want** | go on |
| "Address not found", "could not be delivered", at once | Permanent failure: customers would be turned away while our server restarts | do 5.5, then **stop** and tell Claude: the Worker needs its other plan (try a few times, then accept when Gmail has the email). Do not do section 8 |

**5.5 Repair it.** Set `INBOUND_URL` back to `https://aqua-element.uz/api/v1/email/inbound` and Deploy.

**5.6 Wait for the email to come by itself.** Do not send it again. *You should see:* `Outage test` in the tab. Gmail
decides when to retry, so it can take from minutes to a few hours. The backup Gmail may have it more than once; that is
the known price.

You can do sections 6 and 7 meanwhile, but **section 8 waits for this email.** Give it 24 hours. If it has not come by then,
or mailbox A gets "could not be delivered": stop, leave info@ and support@ as they are, and tell Claude the time you noted
in 5.2 and what the Activity log says about this email. Customers' emails would be lost the same way.

## 6. Test answering

Each of these sends a **real email from info@**, only to your own mailboxes.

**6.1 Answer mailbox A.** The tab has one conversation per person, and a reply always answers the **newest** email in it. So
first send one more small email from mailbox A to `inbox-test@aqua-element.uz`, subject `Reply test`, one line of text. When
it is in the tab, open the conversation and send this reply as it is:

```
Test reply. {{ contact.EMAIL }} {% if 1 %}yes{% endif %}
```

*You should see in the tab:* the reply, with neither "Not delivered" nor "Not confirmed yet". *In mailbox A, check five
things:*

| Check | Good | If not |
|---|---|---|
| Sender | `info@aqua-element.uz`, with the brand name | stop, tell Claude |
| Conversation | the subject is `Re: Reply test`, and the reply is under your `Reply test` email, in the same thread | go on, 6.3 tells more |
| Thread lines | **always do 6.3**, also when the conversation looks right | see 6.3 |
| Text | `{{ contact.EMAIL }} {% if 1 %}yes{% endif %}`, exactly as typed | **Stop.** Brevo rewrites such text; Claude must fix it before customers write |
| End | company name, website and bot link, no phone number, then your `Reply test` email quoted | tell Claude |

**6.2 Answer mailbox B** the same way: a new `Reply test` email first, then a reply with any text. *You should see:* the same. Do 6.3 for this reply too.

**6.3 Check the thread lines, in both mailboxes, whatever the conversation looks like.** A mailbox may put emails together
only because the subject and the people are the same, so the look proves nothing.
1. Open **your `Reply test` email** (in Sent) → "Show original" (Mail.ru: "Служебные заголовки", Yandex: "Свойства письма"). Copy
   what stands after `Message-ID:`, with the `<` and `>`.
2. Open **the reply you received** the same way. Look for the lines `In-Reply-To:` and `References:`.

*You should see:* both lines, and that same Message-ID in both. If another email from this mailbox, such as `Outage test`,
reached the tab before you pressed Send, the reply answers that one: compare with its Message-ID instead.

Tell Claude the result for both mailboxes, also when it is good: both lines there or not, and the same Message-ID or not. If
they are missing, Brevo removed them. Replies still arrive, but may start a new conversation. You may go on; sending through
Brevo's SMTP instead is a separate decision.

**6.4 Answer with a file.** Reply to mailbox B with a small PDF. *You should see:* the PDF in mailbox B.

If Claude has already done the separate thread test with you, 6.1 repeats it on the finished tab. Do it anyway: the odd
text is new.

## 7. Reports about emails that did not arrive

**7.1 See which webhooks Brevo has now.** On the Pi. This only reads:

```bash
$PROD exec -T business_app python - <<'PY'
import requests
from shared.secrets_manager import get_secret
answer = requests.get("https://api.brevo.com/v3/webhooks", params={"type": "transactional"},
                      headers={"api-key": get_secret("brevo_api_key", "BREVO_API_KEY")}, timeout=30)
print(answer.status_code)
for hook in answer.json().get("webhooks", []):
    print(hook.get("id"), hook.get("url"), hook.get("events"), "batched:", hook.get("batched"))
PY
```

*You should see:* `200`, and no line that ends in `/api/v1/email/brevo-events`. (No webhook at all may answer `404`; that
is fine.) If ours is already there, skip 7.2.

**7.2 Create ours.** The secret goes from the server to Brevo and never appears on the screen:

```bash
$PROD exec -T business_app python - <<'PY'
import requests
from shared.secrets_manager import get_secret
answer = requests.post("https://api.brevo.com/v3/webhooks", timeout=30,
    headers={"api-key": get_secret("brevo_api_key", "BREVO_API_KEY")},
    json={"type": "transactional", "batched": False, "description": "Support Inbox: delivery of replies",
          "url": "https://aqua-element.uz/api/v1/email/brevo-events",
          "events": ["delivered", "hardBounce", "softBounce", "blocked", "invalid"],
          "auth": {"type": "bearer", "token": get_secret("brevo_webhook_secret", "BREVO_WEBHOOK_SECRET")}})
print(answer.status_code, answer.json().get("id") or answer.json().get("code"))
PY
```

*You should see:* `201` and a number. **Write the number down: the rollback needs it.** Run 7.1 again: our line is there,
with five events and `batched: False` (or `None`).

**7.3 A report arrives.** Send one more reply to mailbox B from the tab, wait two minutes, then:

```bash
grep 'POST /api/v1/email/brevo-events' logs/nginx/access.log | tail -3
$PROD logs --since 10m business_app | grep "by Brevo's report"
```

*You should see:* `200` in the first, and `reply <number> is sent, by Brevo's report` in the second.

**7.4 Answer an address that does not exist.** This proves that Brevo's reports find our reply.
1. In mailbox A (Gmail): Settings → See all settings → **Accounts and Import** (a work account may call it "Accounts") →
   Send mail as → edit info → "Specify a different reply-to address":
   `no-such-person-20261223@gmail.com`.
2. Send an email from mailbox A to `inbox-test@aqua-element.uz`.
3. In the tab, open it. *You should see:* "Reply goes to no-such-person-20261223@gmail.com". Send any reply.
   *You should see* on the reply: "To: no-such-person-20261223@gmail.com".
4. Wait up to 10 minutes. *You should see:* the reply turns to **Not delivered**, with the reason.
5. Remove the reply-to address in Gmail again.

If it stays without "Not delivered" while 7.3 worked, tell Claude: the numbers Brevo gives do not match.

## 8. Switch on

Do this on a quiet hour, and only if sections 4-7 passed and "Outage test" (5.6) has arrived.

**These are the live mailboxes. If 8.2 or 8.4 shows anything else than described, first put that rule back:** Routing rules →
the address → **Send to an email**, the backup Gmail (section 10). Only then look for the cause in section 11.

**8.1 support@.** Email Routing → Routing rules → `support@aqua-element.uz` → Edit: action **Send to a Worker**,
`aqua-email-inbox`. Save.

**8.2 Test it.** Write from mailbox B to `support@aqua-element.uz`. *You should see:* it in the tab as `→ support@…`, and in
the backup Gmail. Answer it. *You should see:* the answer in mailbox B comes from **support@aqua-element.uz**. If not: put the
rule of support@ back to the backup Gmail now, and do not do 8.3.

**8.3 info@.** The same edit for `info@aqua-element.uz`.

**8.4 Test it** the same way. *You should see:* the answer comes from **info@aqua-element.uz**. If not: put the rule of info@
back to the backup Gmail now.

**8.5 Remove the test address.** Delete the rule for `inbox-test@aqua-element.uz`.

**8.6 Tidy the tab.** The test conversations stay; "Mark as spam" would hide your own mailbox and its later emails, so
leave them, or ask Claude to delete them.

**8.7 Tell the team:** answer only from the tab. An answer sent from Gmail does not show in the tab.

## 9. The first days

- Once a day, compare the backup Gmail with the tab. An email in Gmail that is missing in the tab: tell Claude the time it
  arrived, and look in the Worker's logs for a line at that time.
- On a Monday, the weekly backup of uploaded files now also holds the emailed files. It grows with them.

## 10. Rollback

**Emails (one minute).** In Routing rules, set info@ and support@ back to **Send to an email**, the backup Gmail, as
written down in 1.1. *You should see:* the next email only in Gmail. The tab keeps what it has, and answering from it still
works.

**Brevo's reports.** Only if they cause trouble. Put the number of 7.2 in place of `NUMBER`:

```bash
$PROD exec -T business_app python - NUMBER <<'PY'
import sys, requests
from shared.secrets_manager import get_secret
print(requests.delete(f"https://api.brevo.com/v3/webhooks/{sys.argv[1]}", timeout=30,
                      headers={"api-key": get_secret("brevo_api_key", "BREVO_API_KEY")}).status_code)
PY
```

*You should see:* `204`.

**The code** can stay: without the two rules it does nothing. Do not go back to an older version by hand, because the
database has moved on (`4a9c1e7b2d53`), and the older version would not start. Ask Claude first.

**A secret was seen by somebody:** delete its line from `.env`, do 1.3 again, then
`$PROD up -d --no-deps business_app celery_worker`. For `EMAIL_INBOUND_SECRET`, put the new value into the Worker at once
(3.3): until then senders' servers wait and retry, or the email is only in Gmail. For `BREVO_WEBHOOK_SECRET`, delete the
webhook and do 7.2 again.

## 11. If something is not as described

| You see | Likely cause | Do |
|---|---|---|
| Email in Gmail, not in the tab. Worker log: `server answered 401` | The secret in the Worker is not the server's | 3.3 again |
| Worker log: `INBOUND_URL is not …` or `INBOUND_SECRET is not set` | A value is missing or mistyped | 3.3 again |
| Worker log: `server answered 403`, or `… without a message_id` | Cloudflare's bot protection answered instead of our server | Security → Events shows which rule. "Bot Fight Mode" cannot make an exception: it must be off, or replaced by Super Bot Fight Mode with a skip rule for `/api/v1/email/`. Ask Claude first |
| Worker log: `server answered 503` | The server has no `EMAIL_INBOUND_SECRET`, or is restarting, or over 300 emails came in a minute | 2.7 |
| Worker log: `server answered 429`, or `429` in the log for `brevo-events` | Too many calls in a short time: over 20 a second for a while (nginx), or over 300 of Brevo's reports in a minute (the app) | Nothing: senders' servers and Brevo try again by themselves. If it lasts over an hour, tell Claude |
| Email in the tab, not in Gmail. Worker log: `forward … failed` | The backup address is not verified in Cloudflare, or the sender's email has neither SPF nor DKIM | Email Routing → Destination addresses. For a single sender: nothing, the tab has it |
| Neither | The routing rule is off, or two rules exist for the same address (only the first works) | 3.6, 8.1, 8.3 |
| "Email sending is not set up" under a reply | The server has no Brevo key | tell Claude |
| "Brevo refused the email (HTTP 4…)" | Brevo does not accept the sender or the key | Brevo → Senders & domains: aqua-element.uz must be authenticated |
| "Brevo could not be reached" | The server had no connection to Brevo. The email was not sent | Send again |
| "Not confirmed yet" and "may or may not have been sent" | Brevo gave no clear answer | Brevo → Transactional → Logs shows whether it left. Only if it did not: press **Send as a new email** in the reply box, or, if the page was reloaded, write the reply anew. The plain **Send** button repeats the same reply and never emails the person twice |
| `401` in the log for `brevo-events` | The webhook has an old token | delete it (section 10), then 7.2 |
| Texts of the tab in English only | The seeds did not run | 2.5 |
