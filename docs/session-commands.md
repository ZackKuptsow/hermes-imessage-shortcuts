# Session commands by text

A Hermes session on the Mac that stops to ask a question, or to have a command approved, can
be answered from your phone: its prompt is texted to you with a number, and a reply that
begins `/s` answers it. The texting assistant's model never sees either. The decision behind
it is the design note,
[2026-12-07-coding-sessions-by-text-design.md](superpowers/specs/2026-12-07-coding-sessions-by-text-design.md),
option (d).

Nothing here has run against a real gateway yet: see [What is not proven](#what-is-not-proven).

## Off by default

Session control is off unless the texting profile turns it on, and the question secret alone
does not turn it on. While it is off the listener behaves as it did before it existed: a text
beginning `/s` takes the path any other slash command takes (it reaches the model as words),
and `POST /imessage/session` answers `404`.

To switch it on, add one line to the texting profile's `.env`, beside the question secret
([Questions from your other sessions](../README.md#questions-from-your-other-sessions-optional)):

```sh
printf '\nIMESSAGE_SHORTCUTS_SESSION_CONTROL=on\n' >> ~/.hermes/profiles/imessage/.env
```

`on`, `1`, `true` and `yes` turn it on; any other value, or none, leaves it off. The adapter
reads it at start (`read_startup_settings` in `adapter.py`), so it takes effect at the next
gateway start, and refuses to start while it is on without
`IMESSAGE_SHORTCUTS_QUESTION_SECRET`. The log then says
`session control is on: taking session events on /imessage/session`.

That turns on the texting half. A session is switched on at the Mac, in the session itself,
by the `imessage-questions` plugin of the profile that runs it, which posts the events below.
A text can never switch a session on.

## What a text can do

The first token must be `/s` exactly (`/sx`, `/status` and `/steer` are not session
commands). Case does not matter, and a phone's `.`, `!` or `?` after `yes`, `no` or
`stop 2` is fine.

| Text | What it does |
|---|---|
| `/s` | lists the switched-on sessions, each with its number, label and the prompts it waits on |
| `/s 4 yes` | approves prompt 4 once, when prompt 4 is an approval |
| `/s 4 no` | denies prompt 4, when prompt 4 is an approval |
| `/s 3 your words` | answers prompt 3 with your words, when prompt 3 is a question (`yes` and `no` are words there) |
| `/s stop 2` | stops session 2 of the list (interrupts its current turn) |

Anything else beginning `/s` gets one line of help. A prompt number that is not open, a reply
that does not fit the prompt (words to an approval), or a session number that is not on the
list gets one fixed line, and nothing is sent to the session.

What a text cannot do: approve a command "for the session" or "always", send a session a new
instruction, start a session, switch one on, list or reach a session that is not switched on,
or read what a session is doing. The texting assistant keeps its two toolsets and its five
slash commands; `/s` is handled by the plugin and runs no gateway command of its own.

The answer to a question is free text, and the session reads it as your words. So a phone in
someone else's hands could answer a switched-on session's question, and then approve the
command that answer leads to. That is the wide part of this design, and why it is off unless
you turn it on and acts only on sessions you switched on at the Mac.

## The texts

Each goes to the first handle on the allow list (a prompt) or to the handle the command came
from (every reply), through the same send as every other text, so the third gate holds.

- A question: `Question 3 from dotfiles:`, the question, then `To answer: /s 3 your answer`.
- An approval: `Approval 4 from dotfiles:`, the command exactly as posted (no Markdown strip:
  what you approve is what runs), then `To run it once: /s 4 yes` and `To deny it: /s 4 no`.
- `/s`: one line per session, `Session 1, dotfiles: question 3, approval 4` or
  `Session 2, notes: nothing waiting`; with none, `No session is switched on for texts.`
- The fixed lines, in `session_text.py`: help; `That prompt is not open, so nothing was sent.`;
  `An approval takes yes or no, so nothing was sent.`;
  `That session is not on the list, so nothing was stopped.`;
  `The gateway at the Mac could not be reached or refused, so nothing was done.`; and
  `Done: answered.`, `Done: approved once.`, `Done: denied.`, `Done: stopped.`

## The board

The listener keeps, in memory, the switched-on sessions and each open prompt under a number.
Only `POST /imessage/session` changes it; a text only reads it. It holds at most 8 sessions
and 16 open prompts, and refuses a new one past either (`409`) rather than drop an old one. A
session switched off takes its prompts with it. Session numbers and prompt numbers are
separate, and neither is reused while the gateway runs, so a reply meant for a prompt that
has closed cannot land on a later one. A gateway restart empties the board.

## The events

`POST /imessage/session`, on the loopback address, with the question secret in
`X-Hermes-Secret` (the Shortcut's secret is a `401` here). The body is one JSON object:

```json
{"event": "session_on", "session_id": "<id>", "profile": "<profile name>", "label": "<short label>"}
{"event": "session_off", "session_id": "<id>"}
{"event": "prompt_opened", "session_id": "<id>", "request_id": "<id>", "kind": "question", "text": "<redacted question>"}
{"event": "prompt_opened", "session_id": "<id>", "request_id": "<id>", "kind": "approval", "text": "<redacted command>"}
{"event": "prompt_closed", "session_id": "<id>", "request_id": "<id>"}
```

`profile` is the Hermes profile that runs the session (`default` for the root profile), and
`request_id` is the poster's own id for the prompt. A blank `label` is taken (the texts then
say "a session"); extra fields are ignored. Every status is in
[http-api.md](http-api.md#session-events). Nothing of an event is logged but its kind.

## Acting on a session

A command that acts goes to `gateway_session_client.py`, off the gateway's event loop. It
finds the gateway that serves the session's profile through Hermes's own discovery (which
never starts a gateway), attaches with Hermes's own client
(`hermes_cli.gateway_client.connect_gateway`, a single-use ticket naming that profile, never
a host-wide one), and sends `session.resume`, then exactly one of `clarify.respond`,
`approval.respond` (`once` or `deny`) or `session.interrupt`. That list is closed in the code,
and a test fails if `prompt.submit`, `session.steer`, `session.redirect` or `session.create`
appears anywhere in the plugin. An answer goes only when the attach shows exactly one open
prompt of the kind the board recorded; otherwise nothing is sent. The attach's own question
or command is not compared with the text that was posted and texted to you, so what you read
is what the asking profile's plugin sent.

## What is not proven

Read in Hermes's source (v0.23.1 here, v0.23.6 upstream) and tested against a stand-in
gateway, never run against a real one:

- that a client attached by the plugin can answer a prompt that another client's session is
  waiting on, and that attaching changes nothing for the client already there;
- that the ticket can be asked for from inside the gateway's own process, by the texting
  profile's plugin, for another profile, without blocking the gateway;
- that the plugin's attach, closed when it is done, never leaves a session without a viewer
  to be closed (Hermes arms its orphan close when the last viewer drops);
- the `imessage-questions` half: switching a session on, and whether Hermes tells that plugin
  about every prompt a gateway-hosted session opens.

Each is settled by one live trial at the Mac, which Issue #36 keeps as its own step.
