# Session commands by text

A Hermes session on the Mac that stops to ask a question, or to have a command approved, can
be answered from your phone: its prompt is texted to you with a number, and a reply that
begins `/s` answers it, by default only by picking one of the choices the question offered.
The texting assistant's model never sees either. The decision behind
it is the design note,
[2026-12-07-coding-sessions-by-text-design.md](superpowers/specs/2026-12-07-coding-sessions-by-text-design.md),
option (d). The records that allow it on Zack's Mac are smart-home ADR 0055 and
household-assistant ADR 0106, both accepted on 2026-12-09.

It has not run end to end: see [What is not proven](#what-is-not-proven), and
[What was seen live](#what-was-seen-live) for the three looks at a real gateway, two of which
answered a throwaway session's question.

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
type `/text on` or `/text on words`. The `imessage-questions` plugin must be enabled in the
profile that runs the session, with its question secret ([Questions from your other
sessions](../README.md#questions-from-your-other-sessions-optional)). The plugin posts
`session_on` with the session's id, its profile, its workspace folder's name and its answer
mode, and switches the session on only when the listener answers `202`. `/text off` posts
`session_off` and switches the session off whatever the listener answers, and `/text` alone
says which it is. The plugin keeps the switched-on sessions in memory: a gateway restart
switches every one off, on both sides.

The two switches say what a text may answer the session's questions with:

- `/text on`: choices only. A text may pick one of the choices a question offered (`/s 5 1`)
  and nothing else; a question that offered no choices waits at the Mac. This is the default: a
  `session_on` that names no mode is choices only.
- `/text on words`: choices or words. A text may pick a choice, or answer in words, sent to the
  session as typed.

Either typed again replaces the other and keeps the session's number and its open prompts:
`/text on` after `/text on words` narrows it back, and takes effect on a question already
texted. Only these commands, typed in the session at the Mac, set the mode; no text can.

What each reply says (one line, naming the state and the listener's status and nothing else):

| Typed | Reply |
|---|---|
| `/text on`, taken | `Texts are on for this session: a text can pick one of a question's choices, never send words.` |
| `/text on words`, taken | `Texts are on for this session: a text can pick one of a question's choices or answer in words.` |
| `/text on` or `/text on words`, a `404` | `Texts stay off for this session: session control is off in the texting profile (the listener answered 404).` |
| `/text on` or `/text on words`, any other status | `Texts stay off for this session: the listener answered 409.` (its status) |
| `/text on` or `/text on words`, no answer | `Texts stay off for this session: the listener could not be reached.` |
| `/text on` or `/text on words`, the plugin's settings refused | `Texts stay off for this session: this profile's imessage-questions settings were refused, and the log says why.` |
| `/text on` or `/text on words` in a chat on a messaging platform, or the classic CLI | `Texts stay off: only a session at the Mac (CLI, TUI or Desktop) can be switched on.` |
| `/text off` | `Texts are off for this session (the listener answered 202).` (its status), or `(the listener could not be reached)`, or `(the listener was not told: this profile's imessage-questions settings were refused)` |
| `/text` | the line for its mode, as for `/text on` or `/text on words` taken, or `Texts are off for this session.` |
| anything else | `Type /text on (a text picks a choice), /text on words (or answers in words), /text off, or /text alone for this session's state.` |

`/text on` or `/text on words` typed again posts again; an answer other than `202`, or none,
then switches the session off at the Mac and also posts `session_off` for it, as `/text off`
does and to the listener the session was switched on with (also when this profile's settings
are refused by then), so a listener that kept the mode it last took (words, after a narrowing
it did not take) drops the session instead. The reply is still the one for the switch that
failed. A first `/text on` that fails posts nothing more. A listener that could not be reached
misses that post too, and holds the session and its mode until it hears `session_off` or
restarts: type `/text off` once it is back.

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

The first token must be `/s` exactly (`/sx`, `/status` and `/steer` are not session commands).
Case does not matter, and a phone's `.`, `!` or `?` after `yes`, `no`, a choice's number or
`stop 2` is fine.

| Text | What it does |
|---|---|
| `/s` | lists the switched-on sessions, each with its number, label, answer mode and the prompts it waits on |
| `/s 4 yes` | approves prompt 4 once, when prompt 4 is an approval Hermes would also let you approve for the session; one its guard refused, or any other it allows only as a single run, is approved only at the Mac ([An approval only the Mac can approve](#an-approval-only-the-mac-can-approve)) |
| `/s 4 no` | denies prompt 4, when prompt 4 is an approval, of either kind |
| `/s 3 2` | picks choice 2 of prompt 3, when prompt 3 is a question whose text listed a choice 2, in either mode |
| `/s 3 your words` | answers prompt 3 with your words, only in a session switched on with `/text on words` (`yes` and `no` are words there; a bare number is a pick) |
| `/s stop 2` | stops session 2 of the list (interrupts its current turn, when the session shows one running) |

A pick is a bare whole number from 1 to the number of choices the question's text listed. For a
question of a batch, a second pick or answer while the batch is open replaces the first.
Anything else beginning `/s` gets one line of help. A prompt number that is not open, a reply
that does not fit the prompt (words to an approval), a yes to an approval only the Mac can
approve, a number past a question's choices, words to a question in a choices-only session, any
reply to a question with no choices in a choices-only session, a words answer longer than 1,000
characters, a reply to a prompt whose earlier reply is still being carried out, or a session
number that is not on the list gets one fixed line, and nothing is sent to the session: not
even an attach.

Before any of that is read, the text loses its hidden characters: every control character but a
newline, every format character (zero-width characters, bidirectional controls, tag characters,
the byte-order mark) and the variation-selector supplement (`session_sanitize.py`). They are
stripped, not refused, so `/s 3 1` with a zero-width space after the `1` still picks choice 1,
and an answer in words reaches the session without them. A words answer longer than 1,000
characters after that is refused whole rather than cut: a cut answer would send words you did
not type. Which texts are session commands is still decided on the text as it arrived, so a
hidden character before `/s` leaves the text to take the path any other text takes.

What a text cannot do: approve a command Hermes's guard refused, approve a command "for the
session" or "always", send a session a new instruction, start a session, switch one on, change
what a session takes (choices only or words), list or reach a session that is not switched on,
or read what a session is doing. The texting assistant keeps its two toolsets and its five
slash commands; `/s` is handled by the plugin and runs no gateway command of its own.

Why choices by default. Zack's approval mode is `smart`: a guardian model runs a flagged
command it judges safe without asking anyone, and asks a person only when it is unsure or, for
a one-time override, when it refuses the command. So whatever a text answers can lead to
commands nobody approves. Words sent as an answer could redirect a session. A pick can only
choose among what the session itself offered, and the words sent for it are the session's own,
read from the session when the pick is sent ([Picking a choice](#picking-a-choice)). Asked on
2026-12-08 what a text may answer a session's question with, Zack chose: "Both, by a second
switch: choices only by default, and free words only for a session where you type a separate
command at the Mac (for example /text on words)." In a session switched on with words, a phone
in someone else's hands could still answer a question with words and then approve the command
it leads to, unless the guard refused it; that is the wide part of this design, which is why
words take their own command at the Mac, one session at a time.

## The texts

Each goes to the first handle on the allow list (a prompt) or to the handle the command came
from (every reply), through the same send as every other text, so the third gate holds.

The question or command in a prompt's text is the one the session's gateway holds, read from
the session when the prompt opens ([Acting on a session](#acting-on-a-session)), never the
words the asking plugin posted. A question's choices are the gateway's words too, through the
same forced redaction, numbered from 1; the first may carry Hermes's own `(Recommended)`.

- A question: `Question 3 from dotfiles:`, the question, one `1. main` line per choice, a blank
  line, then the line for what the session takes:
  - choices only, with choices: `To pick a choice: /s 3 1`;
  - words, with choices: `To pick a choice: /s 3 1, or to answer in words: /s 3 your answer`;
  - words, no choices: `To answer: /s 3 your answer`;
  - choices only, no choices: `It offers no choices to pick, so it waits at the Mac. Typed in
    the session, /text on words would let a text answer it in words.`
  - a multi-select question reads `To pick one choice (more can be picked at the Mac): /s 3 1`
    in place of `To pick a choice: /s 3 1`.
- A batch of one question reads the same. A batch of several questions, in one text:
  `3 questions from dotfiles:`, then for each, after a blank line, `Question 5:`, the question,
  its numbered choices and its line as above, and last `Each question needs its own reply.`
- An approval: `Approval 4 from dotfiles:`, the command exactly as the gateway holds it (no
  Markdown strip: what you approve is what runs), then `To run it once: /s 4 yes` and
  `To deny it: /s 4 no`, in either mode. An approval only the Mac can approve
  ([below](#an-approval-only-the-mac-can-approve)) reads `Hermes allows this one only as a
  single run, as it does for a command its guard refused. To run it, approve it at the Mac.` in
  place of `To run it once: /s 4 yes`, then the same `To deny it: /s 4 no`.
- `/s`: one line per session, `Session 1, dotfiles (choices only): question 3, approval 4` or
  `Session 2, notes (choices or words): nothing waiting`; with none,
  `No session is switched on for texts.` An approval only the Mac can approve is listed as
  `approval 4 (at the Mac)`.
- The fixed lines, in `session_text.py`, each one line: help (`Session commands: /s lists them.
  /s 4 yes or /s 4 no answers approval 4. /s 3 1 picks choice 1 of question 3, and in a session
  that takes words, /s 3 and your words answers it. /s stop 2 stops session 2.`); `That prompt
  is not open, so nothing was sent.`; `An approval takes yes or no, so nothing was sent.`;
  `That command can be approved only at the Mac, so nothing was sent.`;
  `That session takes only a choice's number, like /s 3 1, so nothing was sent.`; `That
  question has no choice with that number, so nothing was sent.`; `That question offers no
  choices and its session takes no words, so it waits at the Mac and nothing was sent.`; `That
  session is not on the list, so nothing was stopped.`; `That answer is longer than 1,000
  characters, so nothing was sent.`; `That prompt is already being answered, so nothing was
  sent.`; `That session is already being stopped, so nothing was sent.`
- The replies to an action, each saying only what was confirmed, are listed with what each
  confirms under [What each reply confirms](#what-each-reply-confirms).

## The board

The listener keeps, in memory, the switched-on sessions and each open prompt under a number.
Only `POST /imessage/session` changes it; a text only reads it. It holds at most 8 sessions
and 16 open prompts, and refuses a new one past either (`409`) rather than drop an old one;
a batch of questions that would pass 16 is refused whole, and nothing of it is texted. Each
question of a batch is a prompt with a number of its own, and the batch's one `prompt_closed`
takes them all. A session switched off takes its prompts with it. Session numbers and prompt
numbers are separate, and neither is reused while the gateway runs, so a reply meant for a
prompt that has closed cannot land on a later one. A gateway restart empties the board.

## The events

`POST /imessage/session`, on the loopback address, with the question secret in
`X-Hermes-Secret` (the Shortcut's secret is a `401` here). The body is one JSON object:

```json
{"event": "session_on", "session_id": "<id>", "profile": "<profile name>", "label": "<short label>", "answers": "choices"}
{"event": "session_off", "session_id": "<id>"}
{"event": "prompt_opened", "session_id": "<id>", "request_id": "<id>", "kind": "question", "text": "<redacted question>"}
{"event": "prompt_opened", "session_id": "<id>", "request_id": "<id>", "kind": "approval", "text": "<redacted command>"}
{"event": "prompt_closed", "session_id": "<id>", "request_id": "<id>", "outcome": "submitted"}
```

`profile` is the Hermes profile that runs the session (`default` for the root profile), and
`request_id` is the poster's own id for the prompt. `outcome` is Hermes's word for how the
prompt's wait ended, which the reply that answered it reads
([What each reply confirms](#what-each-reply-confirms)): the asking plugin posts it as a word of
1 to 40 lowercase letters and underscores, or `unknown`; a `prompt_closed` without it is taken,
and any other value is a `400` that changes nothing. `answers` is the session's answer mode,
`choices` (`/text on`) or `words` (`/text on words`); a `session_on` without it is `choices`,
any other value is a `400` that changes nothing, and a `session_on` for a session already on
takes the new mode and keeps its number and its open prompts. A blank `label` is taken (the
texts then say "a session"); extra fields are ignored. Every status is in
[http-api.md](http-api.md#session-events). Nothing of an event is logged but its kind. A
session's label, profile, id and answer mode are the poster's word, as the asking plugin posts
them.

A `prompt_opened` event says only that a prompt opened: its `text` must be there, with words,
but is never texted or kept. The listener attaches to the session through the gateway's client
protocol (the same `session.resume` as a reply's, below) and looks for what the session has
newly opened of the event's kind, in the two places the attach offers it:

- its `prompts`: a question (`clarify`) or an approval the gateway holds as a pending control.
  The listener texts that prompt's own words (an approval's command; a question's question and
  any choices it offers) and records its `prompt_id` with the number.
- for a question, its `open_requests` of method `clarify`: the clarify tool's questions, sent
  as one request to a viewer that takes them as a batch (the TUI, Desktop and the classic CLI
  do; `gateway/session_clarify_batch.py`). Each question of the request gets a number of its
  own, bound to the request's `id` and the question's `qid`, and the one text lists them all.
  No other request there (`sudo`, `secret`, a Desktop window request) is read or texted.

What the board has already numbered for the session is passed over. If the attach fails or
shows nothing new, or more than one new thing (two prompts, two requests, or one of each, so
the event cannot be told which is its own), or one without a usable id, question id or words,
nothing is texted, nothing goes on the board, and the route answers `424`.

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
a host-wide one), and sends `session.resume`, then at most one of `clarify.respond`,
`clarify.lock`, `approval.respond` (`once` or `deny`) or `session.interrupt`; what follows to
confirm it sends `session.resume` alone, and a retry sends the same action once more
([What each reply confirms](#what-each-reply-confirms)). That list of five is closed in the
code, and a test fails if `prompt.submit`, `session.steer`,
`session.redirect` or `session.create` appears anywhere in the plugin. A reply answers only
the prompt whose `prompt_id` the board recorded with its number, and only while the attach
still shows that prompt open with the recorded kind; otherwise nothing is sent and you get
`That prompt is not open, so nothing was sent.` A second prompt of the same kind opened since
changes nothing: it has its own number.

An approval is approved once only when the read that texted it found it approvable by text
(below), and the same attach that finds it still open lists `session` among its `choices`
again. A `/s 4 yes` to one recorded as approvable only at the Mac reaches nothing, not even an
attach; one that no longer lists `session` when the reply comes gets the same line,
`That command can be approved only at the Mac, so nothing was sent.`, with nothing sent past
the attach. A `/s 4 no` is sent to either kind while it is open.

A question of a batch is answered with `clarify.lock`, carrying the recorded request id, the
question's recorded `qid` and the answer, and only while the attach still lists that request
under `open_requests` with that `qid` (`gateway/session_clarify_lock.py`; Hermes lets only a
viewer attached to the session lock, which the plugin's attach is). Hermes answers `ok` with the
questions still unanswered, and the reply says the answer was saved or done as [What each reply
confirms](#what-each-reply-confirms) sets out; `expired` (the wait ended first), or a request no
longer listed, gets the not-open line with nothing more sent. Hermes keeps each answer editable
until the last question of the batch is locked, so a second `/s 5 ...` while the batch is open
replaces the first; the lock that leaves no question unanswered settles the whole batch as
submitted, and Hermes withdraws the card from every other viewer (read in source,
`gateway/session_server_requests.py:202-208`). No response frame is ever sent to a server
request.

So what you read is what you answer. The words texted are the attach's. Hermes redacts a
pending control's when it records it (`gateway/session_pending_controls.py:29-30` for a
command, `:45-46` for a question and its choices, through `gateway/run.py:571-581`,
`redact_approval_display(..., force=True)`; the same at v0.23.6), the copy Hermes's own
approval cards show. A batch request carries the clarify tool's display copy instead, which is
redacted only while the profile's `security.redact_secrets` is on: `tools/clarify_tool.py:130`
redacts each question and choice with `redact_approval_display(t, prose=True)` and no force,
`:146` hands that copy to the callback, `gateway/run_turn_runner.py:608-612` passes it to
`gateway/session_clarify_batch.py:26-31`, which sends it as the request's params, and
`gateway/session_server_requests.py:132-133` lists them as sent; `agent/redact.py:1538` skips
the redaction unless forced or on (v0.23.6: the same, but `run_turn_runner.py:687-691`,
`session_server_requests.py:144-145`, `redact.py:1506`). So the listener passes each of a
batch's questions and choices through the redaction Hermes's human-input hooks force on
every prompt they hand a plugin,
`redact_approval_display(text, force=True)` (`tools/human_input_hooks.py:29-32`;
`approval/human_input_hooks.py:29-32` at v0.23.6), and a read whose redaction fails texts
nothing. The asking plugin's posted text plays no part.

### An approval only the Mac can approve

Under `smart` approvals a guardian model answers APPROVE, DENY or ESCALATE for a flagged
command (`tools/approval_smart.py:25-33`; `approval/smart.py:26-34` at v0.23.6). On ESCALATE a
person is asked as under manual approvals. On DENY, with a person present, the person is asked
for a one-time override (`tools/approval.py:882-903`, `_smart_gate`; `approval/gate.py:988-1009`
at v0.23.6), and the data handed to the gateway carries `smart_denied` with `allow_session` and
`allow_permanent` false (`tools/approval.py:979-986`; `approval/gate.py:1119-1126`, where they
follow `one_shot`, `:1061`). The gateway records the pending approval with `choices` of `once`
and `deny`, adding `session` and `always` only when they are allowed and the guard did not
refuse it, and cuts an `edit` prompt to `once` and `deny`
(`gateway/session_pending_controls.py:22-34`, `register`; `:23-35` at v0.23.6). The attach
lists deep copies of those records as its `prompts` (`:64`, `snapshot`, `:74` at v0.23.6;
`gateway/session_authority.py:390`, `:413`; `gateway/session_controls.py:737`, `:788`).

So nothing in the attach names the refusal: a refused command's prompt has the same keys as any
other approval's, and only its `choices` differ (a test runs Hermes's own `register` on each
case). Other prompts are offered once or deny alone too, and read the same: a write to a
protected instruction file (`tools/file_tools_write_guards.py:302-308`, `:309` at v0.23.6), an
MCP elicitation that is not scoped (`tools/approval_prompt.py:338-342`; `approval/prompt.py:342`
at v0.23.6), an editor's proposed change, the one prompt that carries an `edit` key
(`gateway/session_local_editor.py:47-49`, `:48` at v0.23.6), and at v0.23.6 an osascript that
could discard unsaved work or a command the scanners could not read to the end
(`approval/gate.py:1051`, `:1061`).

Zack's ruling of 2026-12-08: "A text may approve only a command the guardian was unsure about.
A command the guardian refused is texted as refused; it can be denied by text and approved only
at the Mac." The one sign the attach gives is `session` among `choices`, which Hermes never
lists for a refused command, so a text may approve only an approval whose `choices` list `once`
and `session` and nothing Hermes does not record, and that carries no `edit`. Every other one,
including a missing or malformed `choices`, is approvable only at the Mac, and its text says
Hermes allows it only as a single run, as for a refused command, without claiming the guard
refused this one. Under manual approvals the same rule holds: an approval Hermes would let a
person approve for the session can be approved once by text, and no other.

### Picking a choice

A pick (`/s 3 2`) is sent as the action `PickChoice` (a pending question: `clarify.respond`) or
`LockChoice` (a question of a batch: `clarify.lock`), which carries the recorded ids, the
choice's number and the number of choices the question's text listed, and no string at all. The
client attaches, finds the recorded question still open as above, and from that same attach
takes the question's `choices` list as the gateway holds it. When the list is not exactly as
long as the one texted, holds anything but words, or has no choice with that number, nothing is
sent and you get the not-open line. Otherwise the answer sent is the choice's own string,
exactly as listed: never a word of the text, never the redacted copy that was texted, never
anything kept on the board. For a multi-select question it is a JSON array of that one string.

That is what Hermes's own clients send when a person picks a choice, read at v0.23.1 and
checked by name at v0.23.6:

- The clarify tool marks the first of two or more choices with `(Recommended)` in `choices` and
  keeps the bare ones in `choices_offered` (`tools/clarify_tool.py:14`, `:19-25`, `:81-83`);
  every surface is handed the display copy, its `choices` decorated the same way (`:138-146`).
  Same lines at v0.23.6.
- A batch request carries each question's `choices`, not `choices_offered`
  (`gateway/session_clarify_batch.py:13`, `:26`; `:13`, `:26` at v0.23.6). A pending question's
  `choices` are the same decorated list, force-redacted when recorded
  (`gateway/run_turn_runner.py:623`, `gateway/session_pending_controls.py:46-47`; `:702` and
  `:47-48` at v0.23.6).
- The TUI locks a picked choice as `activeChoices[n - 1]`, the question's `choices` entry, and
  a multi-select pick as `JSON.stringify` of the picked entries
  (`ui-tui/src/components/prompts.tsx:290`, `:344`, `:346`, `:364`, the same at v0.23.6),
  through `clarify.lock` for a batch or `clarify.respond` for a single pending card
  (`ui-tui/src/app/useMainApp.ts:905`, `:927-928`; `:909`, `:931-932` at v0.23.6).
- The classic CLI's batch panel locks `choices[selected]`, and for a multi-select question
  `json.dumps(selected_choices, ensure_ascii=False)` (`hermes_cli/cli_modal_mixin.py:987`,
  `:983`; `:1046`, `:1042` at v0.23.6). Hermes's own reading of a typed number on a messaging
  platform sends the same: `entry.choices[idx]`, or a JSON array of labels
  (`tools/clarify_gateway.py:203`, `:223`, `:230`; `approval/clarify_gateway.py:202`, `:222`,
  `:229` at v0.23.6).
- Hermes strips the `(Recommended)` label from a locked answer, reads a multi-select answer as
  a JSON array (or one string as a list of one), and maps a picked display copy back to its own
  raw choice by position (`tools/clarify_tool.py:36-47`, `:95-112`; the same lines at v0.23.6).
  A test runs Hermes's own `_normalize_questions` and `_result` on the plugin's pick and reads
  back the raw choice.

So a multi-select question can be answered by text with one choice, and its text says so;
picking several takes the Mac. One gap is Hermes's, not the plugin's: a pending question's
`choices` are force-redacted when recorded, so for a choice holding a secret while the
profile's redaction is off, the pick sends the redacted label, as an attached TUI would, and
the session reads that label rather than its raw choice.

## What each reply confirms

Zack's rulings of 2026-12-09, during the live trial: a reply comes only after the action has
taken place, and never says or implies it ran unless the session confirmed it; when something
broke, was retried or is unsure, the reply says that instead. The design note is
[2026-12-09-session-replies-after-confirmation-design.md](superpowers/specs/2026-12-09-session-replies-after-confirmation-design.md).

Every `/s` text passes these stages in this order, and a test per command fails when one moves
(`tests/test_session_reply_order.py`): the listener's checks (loopback, serving, the Shortcut's
secret, the body, the allow list, an empty text, a duplicate delivery); the sanitize stage
([What a text can do](#what-a-text-can-do)); at most one action, through the closed list of
five methods; its confirmation; the reply, composed from that confirmation and never from the
intent; and one send.

A line that says an action happened needs both Hermes's own answer to the call that it took it
and a look at the session afterwards that agrees:

- An answer or an approval: Hermes answers `resolved` (`gateway/session_pending_controls.py`,
  `respond`). The look is the session's own report of how the wait ended, the `outcome` the
  asking plugin adds to `prompt_closed`, waited for up to 5 seconds; it must be `once` for an
  approval, `deny` for a deny, `submitted` for an answer or a pick. When it has not come, a
  fresh attach that no longer lists the prompt agrees too. A forged `prompt_closed` alone
  cannot make a done line: Hermes's answer to the call is needed as well.
- One question of several asked together: Hermes answers `ok` with the questions still
  unanswered (`gateway/session_clarify_lock.py`), and a fresh attach right after the lock must
  show the answer saved under the batch's `answers`. The line then says saved and names, by
  their numbers, the questions the session still waits on. Hermes hands the session the
  answers only when every question is locked, so the done line is for the answer that completes
  the batch, confirmed as an answer is.
- A stop: no interrupt is sent to a session whose attach shows no running turn (`running`
  false), or does not say. Hermes's gateway answers an interrupt with the session's handle for
  the same generation, and refuses a stale one (`gateway/session_controls.py`, `interrupt`;
  `gateway/session_authority.py`, `interrupt`; Hermes's TUI server answers `interrupted` or
  `not_interrupted`, and both are read). The look is a later attach, after each of seven pauses
  over 10 seconds, showing the session no longer running that turn (`running` false, or another
  admission started under `pending`).

`Done: approved once.` says Hermes took the approval, never that the command ran: the session
runs it, or its guard or another check stops it, after the reply.

| Reply | What it confirms |
|---|---|
| `Done: answered.`, `Done: approved once.`, `Done: denied.`, `Done: stopped.` | Hermes took the action and the look agreed |
| `Done after a retry: answered.` (and `approved once.`, `denied.`, `stopped.`) | the same, after a retry |
| `Saved: your answer to question 3. The session still waits on questions 4 and 5.` (`Saved after a retry:` after one) | Hermes took the lock and a fresh attach showed the answer saved |
| `The gateway at the Mac could not be reached after 3 tries, so nothing was sent.` | no action call went out, after three attempts |
| `Your answer to question 3 was sent, but the session did not confirm it. Check the session at the Mac.` (`Your pick for question 3`, `Approve once for approval 4`, `Deny for approval 4`, `A stop for session 2`; `was sent twice` after a retry) | the call went out and nothing afterwards agreed: an answer Hermes did not answer, a look that still lists the prompt, a turn still running after the wait, or a look that failed |
| `That prompt was answered another way, so your reply did not settle it.` | the session reported an answer other than the one sent (`once`, `session`, `always`, `deny` or `submitted`) |
| `That prompt timed out before your reply settled it.` | the session reported `timeout` or `timed_out` |
| `That prompt ended when its turn stopped, before your reply settled it.` | the session reported `cancelled` |
| `That prompt ended without an answer, before your reply settled it.` | the session reported any other word (`notify_failed`, `undelivered`, `error`, `unknown`, a `transport_` failure) |
| `That session has no running turn, so nothing was stopped.` | the attach showed no running turn; no interrupt was sent |
| `That session did not show whether a turn is running, so nothing was stopped.` | the gateway answered the attach, which did not say whether a turn runs or under which generation, on each of three tries; no interrupt was sent |
| `That session did not take the stop, so nothing was stopped.` | Hermes answered the interrupt that it did not take it |
| `That prompt is not open, so nothing was sent.` | the attach no longer listed the prompt, or Hermes answered `already_resolved` or `expired`: the answer did not land |
| `Something went wrong handling that, so it may or may not have reached the session. Check the session at the Mac.` | nothing: an unexpected failure, which may have come after the call went out |

The outcome words, read in Hermes's source at v0.23.1 and at v0.23.6: the hook fires once with
`outcome`, `error` when none was set (`tools/human_input_hooks.py:72`;
`approval/human_input_hooks.py:72` at v0.23.6). An approval in a session the gateway hosts ends
with its choice (`once`, `session`, `always`, `deny`), `cancelled` or `timeout`
(`tools/approval_gateway_wait.py:123-127`, `_hook_choice`, set at `:295`; `notify_failed` at
`:277`; `approval/gateway_wait.py:130-134`, `:306`, `:288` at v0.23.6); outside the gateway, the
choice or `transport_<failure>` (`tools/approval_prompt.py:52`, `:251`; `approval/prompt.py`,
the same lines, at v0.23.6). A question ends `submitted`, `cancelled`, `timed_out` or
`undelivered` (`tools/clarify_tool.py:147`, `:150` for `error`;
`gateway/run_turn_runner.py:614`, `:625`, `:632`, at v0.23.6 `:693`, `:704`, `:711`;
`gateway/session_clarify_batch.py:25-41` and `gateway/session_finite.py:24`, the same at
v0.23.6).

Retries, each bounded:

- A failure before any action call went out (no gateway found, no connection, a failed attach)
  is retried, the whole attempt, three times in all, after pauses of half a second and one
  second.
- A failure after the call went out (a timeout, a dropped connection, an error) leaves the state
  unknown. A fresh attach comes first. An answer or approval still open under the same id is
  sent the same answer once more: Hermes binds it to the prompt's id and answers
  `already_resolved` if the first one landed, so it cannot land twice. A prompt no longer open
  is settled by the session's report, if it came: another ending gets its line, and anything
  else, a report matching what was sent included (it cannot say whose answer landed), is not
  confirmed.
- A stop is sent once more only when the fresh attach shows the same generation and the same
  running turn (its admission id under `pending`), and the client checks that again on its own
  attach before sending; a session that has moved to another turn is never interrupted by a
  retry.
- A second text for a prompt, or a second stop for a session, while the first is still being
  carried out is refused with its own line, and nothing is sent.
- The reply is sent once. It is sent again, up to three sends a second apart, only when imsg
  reports it never started; a send that may have gone out is not repeated. A reply that could
  not be sent is logged by its outcome's word.

The listener keeps each session's report for its prompt, at most 64 at a time, oldest dropped
first, in memory, and logs the report's word beside the event's kind (`took a session event:
prompt_closed (submitted)`). What is logged is an outcome's word, never a question, a command, an answer, a
label, a session id or a handle.

## What is not proven

Read in Hermes's source (v0.23.1 here, v0.23.6 upstream) and tested against a stand-in
gateway, never run against a real one:

- an approval approved by text (a deny was: see below), and a command the guard refused
  reaching the attach with `choices` of `once` and `deny` alone, with one the guard was unsure
  about carrying `session` among them;
- the confirm stage ([What each reply confirms](#what-each-reply-confirms)), none of which has
  run against a real gateway: that the session's report carries the words read in source
  (`once`, `deny`, `submitted`), that the attach's `running` and `pending` say what a turn is
  doing, that a batch's `answers` shows a saved answer, and every retry;
- that the plugin's attach, closed when it is done, never leaves a session without a viewer
  to be closed (Hermes arms its orphan close when the last viewer drops);
- that the gateway has recorded a prompt, or listed a batch request, within 10 seconds of
  the hook the asking plugin posts from (it had each time in the trial below; the wait's
  length is a choice, not a measurement);
- that a batch of several questions settles on its last lock (one question at a time was
  tried);
- that a clarify call with several questions on a surface that asks them one at a time
  (pending controls, not a batch) has only its first question on the gateway when the event
  arrives: only that one is texted;
- that a pick from a pending card reaches a real session with `clarify.respond`, or a
  multi-select pick;
- that `/text on` or `/text on words` typed again while a question is open changes the mode
  at the listener, and that a re-switch the listener does not take drops the session there;
- that `on_session_finalize` reaches the plugin when a switched-on session closes.

Each is settled by a live trial at the Mac, which Issue #36 keeps as its own step.

## What was seen live

On 2026-12-08, with Hermes v0.23.1, a read-only probe attached as a second client to a CLI
session waiting on one clarify question with two choices, and printed only shapes. It got a
ticket, attached, and read the open question: `session.resume` with `omit_messages` returned
`prompts: []` and one entry under `open_requests`, `{id, method: 'clarify', params:
{questions: [{qid, question, choices, multi_select}], session_id}}`, with a 16-character id.
Nothing was answered. That shape is why a batch request is read here.

Later the same day, a second script loaded this plugin's `gateway_session_client` from the
branch and ran it, as a process of its own, against another throwaway CLI session waiting
on one question with two choices. The plugin's read found the question under
`open_requests` and its forced redaction ran; its act path sent `clarify.lock` with one
word and Hermes answered `ok`. Zack, at the Mac: the card closed on its own, the session
said he had picked that word, and he noticed no flicker when the script attached. The
script printed counts and an outcome word, never the question.

That evening, with the pick built, the same script picked choice 2 of a third throwaway
session's two-choice question through the plugin's own pick (`LockChoice`). Hermes answered
`ok`, the card closed on its own, and the session named one of its two choices as his
answer. Which of the two was listed second on the card he could not say, and the script
prints no choice.

On 2026-12-09 the build at `9b7c074` went live on Zack's Mac (Hermes v0.23.1) with session
control on, and he ran it from his phone against a throwaway CLI session, the plugin acting
from inside the gateway's own process:

- `/text` alone answered with the session's state, and `/text on`, `/text on words` and
  `/text off` were each taken by the listener.
- A question with two choices was texted when it opened, numbered, its choices numbered. `/s`
  listed the session and the question. `/s 1 1` got `Done: answered.`, the card closed on its
  own, and the session named the choice the text had listed first. The session's tab kept its
  attention mark until he opened it.
- In the choices-only session, words got the choices-only line and nothing was sent. In the
  session switched on for words, an answer in words reached the session as typed.
- `/s stop 1` ended a running `sleep 300` after 3.8 seconds, with exit status 130.
- With his approval mode set to manual for the trial, a recursive delete raised a card and
  its text. `/s N no` got `Done: denied.`; Hermes's log showed the wait ending with `deny` 26
  seconds after the card opened, and the command was blocked. The classic CLI kept the card
  on screen until the approvals timeout, 300 seconds, and showed the session's reply only
  then. That is Hermes's display, and this plugin cannot take the card down. No approval was
  approved by text.

The replies in that trial came from the build before
[What each reply confirms](#what-each-reply-confirms): the stop's line was sent without
reading Hermes's answer. Zack's rulings on the order of a reply, made during the trial, are
what that section builds.
