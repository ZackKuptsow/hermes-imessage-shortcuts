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

## Switching a session on

In the session, at the Mac (the CLI, the TUI or Desktop, each a session the gateway hosts),
type `/text on`. The `imessage-questions` plugin must be enabled in the profile that runs the
session, with its question secret ([Questions from your other
sessions](../README.md#questions-from-your-other-sessions-optional)). The plugin posts
`session_on` with the session's id, its profile and its workspace folder's name, and switches
the session on only when the listener answers `202`. `/text off` posts `session_off` and
switches the session off whatever the listener answers, and `/text` alone says which it is.
The plugin keeps the switched-on sessions in memory: a gateway restart switches every one off,
on both sides.

What each reply says (one line, naming the state and the listener's status and nothing else):

| Typed | Reply |
|---|---|
| `/text on`, taken | `Texts are on for this session.` |
| `/text on`, a `404` | `Texts stay off for this session: session control is off in the texting profile (the listener answered 404).` |
| `/text on`, any other status | `Texts stay off for this session: the listener answered 409.` (its status) |
| `/text on`, no answer | `Texts stay off for this session: the listener could not be reached.` |
| `/text on`, the plugin's settings refused | `Texts stay off for this session: this profile's imessage-questions settings were refused, and the log says why.` |
| `/text on` in a chat on a messaging platform, or the classic CLI | `Texts stay off: only a session at the Mac (CLI, TUI or Desktop) can be switched on.` |
| `/text off` | `Texts are off for this session (the listener answered 202).` (its status), or `(the listener could not be reached)`, or `(the listener was not told: this profile's imessage-questions settings were refused)` |
| `/text` | `Texts are on for this session.` or `Texts are off for this session.` |
| anything else | `Type /text on, /text off, or /text alone for this session's state.` |

`/text on` typed again posts again; an answer other than `202` then switches the session off.

While a session is switched on, each question it stops to ask (Hermes's `clarify`) and each
command it waits to have approved is posted as `prompt_opened` at once, with the text Hermes
redacted for its plugins, and `prompt_closed` follows when the wait ends, however it ends. The
posts run on a worker thread of the plugin's, so the session never waits on the listener, and
a prompt's close always follows its open. A password prompt is never posted. Its question is
not also texted after the delay. When the session ends (Hermes's `on_session_finalize`), or
the plugin unloads, the plugin posts `session_off` for it. A failed post is logged by its
status or its error's type, and nothing the plugin logs or replies names the session, its
label, a question, a command or the secret.

A session that is not switched on behaves as it did before session commands: its unanswered
question is texted after the delay through `/imessage/question`, saying to answer at the Mac,
an approval stays on the Mac, and no session event is posted for it.

A session is known by the id Hermes hands both the command and the prompt hooks. When Hermes
compresses a long session's context, that id moves to the new transcript (read in Hermes's
source, never run): the session's later prompts then take the delayed route above, as if it
were off, until `/text on` is typed again, and the old id stays on the listener's board until
the gateway restarts.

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

The question or command in a prompt's text is the one the session's gateway holds, read from
the session when the prompt opens ([Acting on a session](#acting-on-a-session)), never the
words the asking plugin posted.

- A question: `Question 3 from dotfiles:`, the question, then, when the session offered
  choices, `Choices:` and one `- main` line per choice, then `To answer: /s 3 your answer`.
- An approval: `Approval 4 from dotfiles:`, the command exactly as the gateway holds it (no
  Markdown strip: what you approve is what runs), then `To run it once: /s 4 yes` and
  `To deny it: /s 4 no`.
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

A `prompt_opened` event says only that a prompt opened: its `text` must be there, with words,
but is never texted or kept. The listener attaches to the session through the gateway's client
protocol (the same `session.resume` as a reply's, below) and takes the one open prompt of the
event's kind that the board has not already numbered for that session. It texts that
prompt's own words (an approval's command; a question's question and any choices it offers)
and records its `prompt_id` with the number. If the attach fails or shows none, or two, such
prompts, nothing is texted, nothing goes on the board, and the route answers `424`.

Hermes fires the hook the asking plugin posts from before the gateway records the prompt
(`tools/human_input_hooks.py:68`, entered at `tools/approval_gateway_wait.py:260` before the
approval is registered through `notify_cb` at `:265` and `gateway/run_turn_runner.py:729`;
for a question, `tools/clarify_tool.py:144` before the card is registered at
`gateway/run_turn_runner.py:593`, after it is sent; the same order at v0.23.6, where the hook
moved to `approval/human_input_hooks.py`). So a prompt the first attach does not show is
looked for again after each of seven pauses, eight attaches on one connection over 10
seconds, before the route answers `424`. The asking plugin waits 150 seconds for its answer,
and its later events for the profile queue behind this one.

## Acting on a session

A command that acts goes to `gateway_session_client.py`, off the gateway's event loop. It
finds the gateway that serves the session's profile through Hermes's own discovery (which
never starts a gateway), attaches with Hermes's own client
(`hermes_cli.gateway_client.connect_gateway`, a single-use ticket naming that profile, never
a host-wide one), and sends `session.resume`, then exactly one of `clarify.respond`,
`approval.respond` (`once` or `deny`) or `session.interrupt`. That list is closed in the code,
and a test fails if `prompt.submit`, `session.steer`, `session.redirect` or `session.create`
appears anywhere in the plugin. A reply answers only the prompt whose `prompt_id` the board
recorded with its number, and only while the attach still shows that prompt open with the
recorded kind; otherwise nothing is sent and you get `That prompt is not open, so nothing was
sent.` A second prompt of the same kind opened since changes nothing: it has its own number.

So what you read is what you answer. The words texted are the attach's, which Hermes redacts
when it records the prompt (`gateway/session_pending_controls.py:29-30` for a command,
`:45-46` for a question and its choices, through `gateway/run.py:571-581`,
`redact_approval_display(..., force=True)`; the same at v0.23.6), the copy Hermes's own
approval cards show. The asking plugin's posted text plays no part.

## What is not proven

Read in Hermes's source (v0.23.1 here, v0.23.6 upstream) and tested against a stand-in
gateway, never run against a real one:

- that a client attached by the plugin can answer a prompt that another client's session is
  waiting on, and that attaching changes nothing for the client already there;
- that the ticket can be asked for from inside the gateway's own process, by the texting
  profile's plugin, for another profile, without blocking the gateway;
- that the plugin's attach, closed when it is done, never leaves a session without a viewer
  to be closed (Hermes arms its orphan close when the last viewer drops);
- that the gateway has recorded a prompt within 10 seconds of the hook the asking plugin
  posts from (read in source; the wait's length is a choice, not a measurement), and that the
  attach's `prompts` list holds a session's question at all when the viewer at the Mac takes
  the clarify tool's questions as one batch: Hermes then asks it as a request to that viewer
  (`gateway/session_clarify_batch.py`), which the attach lists under `open_requests`, not
  `prompts`, so such a question is not texted (`424`), and could not be answered by
  `clarify.respond` before this change either;
- that a clarify call with several questions, which fires the hook once, has only its first
  question on the gateway when the event arrives: only that one is texted;
- the `imessage-questions` half: that `/text` reaches a session the gateway hosts with the
  session's id (read in Hermes's source, never typed in a real session), that Hermes fires
  the human-input hooks for every prompt such a session opens, with that same id, and that
  `on_session_finalize` reaches the plugin when such a session closes.

Each is settled by one live trial at the Mac, which Issue #36 keeps as its own step.
