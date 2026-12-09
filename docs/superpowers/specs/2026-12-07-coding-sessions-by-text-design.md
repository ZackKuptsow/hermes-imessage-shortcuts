# Zack's coding sessions, steered by text

- Date: 2026-12-07
- Status: read by Zack on 2026-12-08: "This looks good." He picked the option and the
  sessions it covers on 2026-12-07, before this note existed, from a short basis in chat;
  both picks and his reading are quoted under "Zack's choice". Of the calls this draft made
  he has ruled on five: the approval text, answering a question the gateway asks as a
  batch, what a text may answer with, words by text given what such a session can reach,
  and what a text may approve. The rest stand as drafted, not ruled on one by one. On
  2026-12-09 he accepted the two records that govern the build, smart-home ADR 0055 and
  household-assistant ADR 0106.
- Sources: Issue #36; smart-home ADRs 0032, 0035 and 0037 and household-assistant ADR 0077,
  read at each repository's `origin/main` on 2026-12-07; this repository's README,
  `docs/security.md`, `docs/http-api.md` and code at `84cc495`; Claude Code's and Hermes
  Agent's documentation, each page read again on 2026-12-07 and cited where it is used;
  Hermes Agent's installed source at v0.23.1 (commit 3b42157858) and upstream's tags through
  v0.23.6, cited as `path:line`; the Mac Studio's process list and one file-open check, run
  on 2026-12-07 with Zack present.

## Intent and the why

The source is a sticky note of Zack's, word for word: "Control coding sessions over text
like how Claude Code can be controlled in app". On 2026-12-07 he put it again: "The end goal
is to control sessions like Claude Code can in the app but over iMessage."

He leaves coding sessions running on the Mac Studio and walks away. A session that stops to
ask a question, or to have a command approved, waits until he is back at the keyboard. He
already texts this Mac: the plugin in this repository carries his texts to a Hermes profile
that runs on a local model and can reach two toolsets and nothing else. The obvious build,
a shell on the other end of a text, reverses that guard, which is why this is a note before
it is code.

Two readings, both confirmed with him on 2026-12-07:

- "over text" is the Messages app, iMessage to the assistant's account. Not the Claude app.
- "in app" is Claude Code's Remote Control, the bar the result is measured against.

## The bar: what Remote Control does

From https://code.claude.com/docs/en/remote-control (read 2026-12-07):

- "Remote Control connects claude.ai/code or the Claude app for iOS and Android to a Claude
  Code session running on your machine."
- A phone sends messages ("you can send messages from your terminal, browser, and phone
  interchangeably"), shows "the conversation in your terminal as it happens", and answers
  prompts: "Claude Code keeps forwarded permission prompts and `AskUserQuestion` questions
  open until you answer them."
- It lists sessions ("tap Code in the navigation to reach the session list") and, in server
  mode, starts new ones (`--capacity <N>`, "Maximum number of concurrent sessions. Default
  is 32.").
- "Your local Claude Code session makes outbound HTTPS requests only and never opens inbound
  ports on your machine." "While Remote Control is connected, the session transcript,
  including your messages, Claude's responses, and tool activity, is stored on Anthropic
  servers."
- It needs a claude.ai sign-in: "API keys are not supported."

So the bar is six things a phone can do to a session: see it in a list, read what it is
doing, answer its question, approve or deny its command, send it a new instruction, and
start one. Stopping a main turn from the phone is not stated on that page; Zack asked for
it, and Hermes has it.

## What stands in the way

The guard, as built (`docs/security.md`, "What it refuses"): a text reaches the toolsets
`imessage_shortcuts` and `memory` and nothing else; the adapter refuses to start, and answers
each text `503`, while a setting or Hermes's resolver would give it more
(`imessage-shortcuts/allowed_toolsets.py`, `toolsets_for_source` in `adapter.py`); a text's
slash command runs only if it is one of five (`TEXT_COMMANDS`). The README promises "A
terminal, a browser or a file tool is never on the other end of a text".

The records behind it:

- smart-home ADR 0032 (2026-10-27) first gave a text the full toolset, and wrote down what
  that means: "whoever holds his unlocked phone, or a device signed into his Apple Account
  with Messages on, holds this Mac", and "Approvals guard against an injected instruction
  more than against a stolen phone: on the plugin the approval comes back over the same
  thread."
- smart-home ADR 0035 (2026-10-28) took the shell away again once the Full Disk Access list
  was read: Ghostty, Zack's terminal, holds it and keeps it. Its Decision bullets "A text
  reaches two tools" and "A text's slash commands are words, but for five" are the two a
  change here amends. Its rejected alternative, keeping both Ghostty's grant and the full
  toolset, "would have broken household-assistant ADR 0077's promise to the partner".
- household-assistant ADR 0077 (2026-10-27): "The partner's texts never reach Hermes". They
  sit in `~/Library/Messages/chat.db` on this Mac, which Full Disk Access opens, and a
  launched app runs with its own grants.
- This repository's n8n design lists as an anti-goal "A text can reach more inside Hermes
  than it can today" (`docs/superpowers/specs/2026-10-30-n8n-routing-design.md`).

## Who runs a session, and what that process holds

Read on the Mac Studio on 2026-12-07 at 20:56 EST, with Zack present:

| Session | Process that runs it | Grants |
|---|---|---|
| A Hermes session (CLI, TUI, Desktop), any profile | The gateway: launchd label `ai.hermes.gateway`, top process `/usr/bin/osascript`. A CLI session's shell was traced upward to it. | Automation for Messages. No Full Disk Access: from that shell, opening `~/Library/Messages/chat.db` failed with "Operation not permitted". |
| Claude Code started in a terminal | A `claude` process on a terminal's tty under a login shell (one was running; which terminal app owns it was not traced). | Its terminal's. In Ghostty that is Full Disk Access (ADR 0035: "Ghostty's grant reaches whatever runs inside Ghostty: Zack's shells, Neovim, and Claude Code"). |
| Claude Code's browser helper | A second `claude` process with no tty, whose parent is Google Chrome. | Not read. It is not a coding session. |

The Full Disk Access list was not opened tonight. Zack's answer on 2026-12-07 to "Is Ghostty
still the only app with Full Disk Access switched on, as it was on 2026-10-28?" was "Yes,
only Ghostty". By category, from ADR 0035's reading of 2026-10-28 and that answer: terminal
apps, yes, Ghostty; editors, no; `osascript`, Script Editor, Automator and Shortcuts, no;
shell or language binaries, no; Hermes itself, no; Remote Login's entry, no. The Claude
desktop app is not installed (`/Applications/Claude.app` is absent).

One fact decides every option: a Hermes session with a shell holds no Full Disk Access
itself, but can start Ghostty, which does (ADR 0035). That `chat.db` stays unread there "is
a rule ..., not a wall", and that is true today of every session at the keyboard.

## The four options

### (a) Claude Code Remote Control

The Claude app drives a `claude` process on the Mac (quotes above). No text crosses this
plugin, and it is not Messages, which is the one thing Zack asked for. It covers Claude Code
sessions and no Hermes session.

- Reaches: everything that `claude` process reaches. Started in Ghostty, that includes
  `chat.db`, behind Claude Code's permission prompts, which the same phone answers.
- Transcript: "stored on Anthropic servers" while connected; retention is "under the Data
  usage policy", with no duration on the page.
- A borrowed or stolen phone: needs the Claude app signed into his account, not Messages.
  Trusted Devices "is available on Pro, Max, Ultra, Team, and Enterprise plans and is off by
  default"; switched on, it asks for "Face ID, Touch ID, Windows Hello, or a passkey" once
  the sign-in is over 18 hours old.
- Records: amends none of this repository's, since no text is involved. It would want its
  own smart-home record, because it lets a phone drive a process under Ghostty's grant.

Claude Code's own iMessage channel stays ruled out. From
https://code.claude.com/docs/en/channels (read 2026-12-07): "The iMessage channel reads your
Messages database directly", and the access prompt "names whichever app launched Bun, such
as Terminal, iTerm, or your IDE". That is Full Disk Access on a terminal, for the partner's
texts too.

### (b) Hermes's own remote surfaces

From https://hermes-agent.nousresearch.com/docs/user-guide/desktop and
https://hermes-agent.nousresearch.com/docs/user-guide/multi-connection-desktop (both read
2026-12-07): the gateway can serve its workspace "directly to any normal browser: sessions,
agents, Capabilities, Messaging, Artifacts, scheduled jobs, the host file tree, Git review,
previews, and the terminal rail", and a second machine can attach as a "Remote machine" or
over SSH. This is the nearest thing Hermes has to Remote Control, and it is the whole
session: the transcript, the composer, the approval cards.

- Reaches: "A signed-in Webapp user can run arbitrary commands as the OS account running
  Hermes, invoke agent tools, read host files and Git repositories, and access that
  account's environment and credentials."
- What it needs: something listening beyond the loopback address, or a VPN: "Never expose it
  without a sign-in provider, and prefer HTTPS over an SSH tunnel, Tailscale, or another
  trusted VPN." Smart-home ADR 0002 keeps every listener on `127.0.0.1`.
- Transcript: stays on the Mac, and goes to the session's model as it does today.
- A borrowed or stolen phone: needs the sign-in or a saved session token, not Messages.
- Hermes Relay (https://hermes-agent.nousresearch.com/docs/user-guide/messaging/relay, read
  2026-12-07) "is experimental" and fronts "Discord, Telegram, Slack, WhatsApp, …"; Messages
  is not among the platforms it names. A phone app is mentioned on several pages ("the
  mobile apps", https://hermes-agent.nousresearch.com/docs/reference/cli-commands, read
  2026-12-07) and documented on none.
- Records: a smart-home record amending ADR 0002, and it is still not Messages.

### (c) A coding route by text, with the full toolset and approvals

A text, marked for a coding session, becomes that session's next instruction. This is
Remote Control's whole set over Messages, and it is ADR 0032's first decision again.

- Reaches: a shell as Zack's user, and through it Ghostty and `chat.db`.
- Transcript: the instruction goes to the coding session's model (Anthropic, by his
  subscription sign-in); the reply comes back through Apple as an iMessage.
- A borrowed or stolen phone: holds the Mac, as ADR 0032 wrote. Approvals do not help: "the
  approval comes back over the same thread".
- Records: supersedes both ADR 0035 bullets, and breaks ADR 0077's promise to the partner
  unless Ghostty's Full Disk Access goes first, which ADR 0035 offered and Zack declined.

### (d) A narrow, fixed command set by text

A text never becomes an instruction and never reaches a toolset. A small closed set of
texts, matched by the plugin before any model sees them (the way the household's fixed
phrases already go around the model, smart-home ADR 0037), acts on a session that asked for
it: answer the question it is waiting on, approve or deny the command it is waiting on,
stop it, list what is waiting.

- Reaches: only what the session was already about to do. A text can let a proposed command
  run, pick or word an answer, or stop the session. It cannot propose a command, start a
  session, or speak to a session that is not waiting on him.
- Transcript: the question, and the command awaiting approval, leave the Mac through Apple as
  an iMessage, as a texted question does today. His answer goes to the session's model.
  Nothing reaches the local model or its history.
- A borrowed or stolen phone: on the sessions Zack switched on at the Mac, and only while
  one is waiting, it can approve the pending command, stop the session, and answer the
  pending question. The answer is the wide part: a question's answer is free text, the
  session reads it as his words, and "no, instead run this" is an answer. A command that
  follows would stop at Hermes's approval for anything it flags, which the same phone can
  then approve. So (d) is far narrower than (c), and it is not nothing.
- Records: amends ADR 0035's two bullets, by a new smart-home record. ADR 0077's promise
  holds as it does today: by the toolset for the texting assistant, by rule for a session
  with a shell.

## Recommendation

Option (d), on sessions switched on at the Mac, for Hermes sessions first.

It is the only option that is Messages, keeps every listener on the loopback address, and
leaves the two-toolset guard on the texting assistant untouched. What it adds is small
enough to enumerate and to test: a handful of text shapes and five gateway calls (four as
first drafted; the fifth is his ruling of 2026-12-08, under "Zack's choice").

Against the runner-up, (c): it is what the sticky note says and what Remote Control does,
but it makes the phone a keyboard on this Mac while Ghostty holds Full Disk Access, which is
the combination ADR 0035 was written to end and the one that breaks what the partner was
told. (c) is a later phase, and its precondition is a record that either removes Ghostty's
grant or accepts that consequence in Zack's words.

(a) and (b) are not Messages. (a) remains the right tool for a Claude Code session when the
Claude app is acceptable, and deserves its own record before he uses it from Ghostty.

## Zack's choice

2026-12-07, clarify forms in a Hermes session, his picks quoted whole.

Which sessions: "Hermes sessions first, Claude Code sessions as a later phase the note still
designs".

What a text may do: "Fixed commands only, on sessions you switch on: list them, get their
questions and approval requests by text, answer, approve or deny, stop. New instructions and
starting sessions are designed as a later phase."

The second was picked before this note was written. What he was shown: ADR 0032's sentence
about the unlocked phone, ADR 0035's that keeping both would break the promise to the
partner, and "Even a narrow set carries your words into a session that has a shell, because
an answer to a session's question is free text." He was not shown the stolen-phone reading
of (d) above in full (answer, then approve), nor the alternative of answers limited to a
question's offered choices. Both are in "Calls this draft made" for him to rule on.

How far the work goes before he has read this, the same evening: "Note plus build, committed
on the branch, pushed, and opened as a draft PR on the public repo; never merged." Issue #36
as filed keeps the build for after his approval of the note; this is his departure from it,
and it is why the build sits behind this note on one branch, off by default and unmerged.

After reading the note, 2026-12-08, in the same session: "This looks good. I just want to
make sure a malicious actor doesn't see this public repo's decision records and try to take
advantage. Is this locked down and allowlisted so that only I can run these commands?" He was
told what holds (the loopback listener, the Shortcut's secret, the allow list of his handles,
the switch at the Mac), what "only you" does not cover (whoever can send iMessage as him),
and that the command in an approval text was the asking plugin's word. Asked "Do you want
the approval-text gap closed before the test?", he answered "yes".

Later that day, after a read-only look at a throwaway session of his (under "What is proven,
and what is not"): the look found his waiting question outside the prompts the build read,
and a command he asked that session to run went through with no approval asked of him,
because his approval mode is `smart` (a guardian model settles a flagged command and asks a
person only when it is unsure). He was told that approving by text would therefore seldom
fire for him, that answering a question is the common case and the build could not do it,
and that doing it takes a fifth gateway call. Asked "Build question answering on the request
path next?", he answered "sure".

That evening, once an answer sent by a script had reached a throwaway session: he was told
that with `smart` approvals a free-word answer lets whoever can text as him redirect a
switched-on session that waits on a question, with the commands that follow put to no
person, which is the shell behind a text that ADR 0035 closed. A picker asked "What may a
text answer a session's question with?", offering choices only, free words as built, or
both by a second switch. His answer, the third row as written: "Both, by a second switch:
choices only by default, and free words only for a session where you type a separate
command at the Mac (for example /text on words). More build work than the first option."

Later that evening a cold read of the smart-home record's draft found two things he had
not been told. First, a session switched on for words has a shell, a shell can start
Ghostty, and Ghostty's Full Disk Access opens the partner's texts, the path ADR 0035 closed
and household-assistant ADR 0077 promised her. Second, what he had been told about `smart`
approvals was wrong: he is asked not only when the guardian model is unsure but also when
it refuses a command, as a one-time override, and `/s N yes` would have approved that from
his phone. Both were put to him in one picker.

On words, "what should this first version allow?", offering picks only until words by text
has its own record, words as built with both records saying what it reaches, or no switch
for words. He first typed: "My partner will not be using this functionality. The session
control should be limited to texts from me. We can and should strictly enforce that at the
gateway. This helps with security layers as well for malicious actors". He was told that the
listener already drops every sender off his allow list before it reads a text, with a test
for a `/s` text from another number, and that the question was another risk: free text from
his own number driving a session that could read her messages. Asked again, he picked the
second row as written: "Words as built, for sessions where I type /text on words. Record
0055 says such a session can reach her texts through a shell (unread by rule, not by a
wall), and household-assistant ADR 0077 gets an amending record."

On approvals, "when Hermes's guardian model has refused a command as dangerous and asks you
for a one-time override, what may a text do?", offering approve only what the guard was
unsure about, approve either with a warning, or deny only. He picked the first row as
written: "A text may approve only a command the guardian was unsure about. A command the
guardian refused is texted as refused; it can be denied by text and approved only at the
Mac. One small build pass."

On 2026-12-09, after the smart-home record and an amending record for household-assistant
ADR 0077 had been put up as draft pull requests with what to read for: "Read and accept
them. We can have more strict security in place later. We should add a general security
overhaul ticket to both repos that touch the inbound messages and Ghostty access". The
calls those records list as the session's were accepted with them, not one by one, and
whether the partner is told stays his to decide.

## The design of (d)

### What Hermes offers, and what it does not

Read in the installed source at v0.23.1, and in Hermes's developer documentation
(https://hermes-agent.nousresearch.com/docs/developer-guide/gateway-local-sessions and
https://hermes-agent.nousresearch.com/docs/developer-guide/gateway-internals, read
2026-12-07):

- The gateway hosts every local session and serves them to its own clients (the CLI, the
  TUI, Desktop) over a WebSocket on the loopback address. A client proves itself with a
  ticket from the gateway's control socket, a Unix socket only Zack's user can open: "The
  ticket is the WebSocket's only credential." "It is single-use, bound to the caller's agent
  and that owner's `instance_id`, and expires after 30 seconds."
- A second client may attach to a session and answer for it: "Attach another authenticated
  viewer with `session.resume({session_id})`", and "A new viewer can resume the same
  identity and answer through `approval.respond({session_id, execution_generation,
  prompt_id, choice})`." `clarify.respond` answers a question the same way, and
  `session.interrupt` stops a turn (`gateway/session_controls.py:946-978`).
- No plugin interface does any of this. `on_human_input_request` "carries no answerable id"
  (https://hermes-agent.nousresearch.com/docs/user-guide/features/hooks, read 2026-12-07);
  an injected message "cannot invoke slash commands, approve tools, or resolve pending
  confirmation and clarification prompts", and "A plugin can never target another agent"
  (https://hermes-agent.nousresearch.com/docs/user-guide/features/plugins, read 2026-12-07);
  an approval transport answers approvals only, and while selected it replaces the prompt at
  the Mac. The API server refuses a session "that another surface owns"
  (https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server, read
  2026-12-07) and points at the WebSocket instead.
- The same WebSocket also carries `prompt.submit`, `session.steer` and `session.create`: the
  instruction and the new session of the later phase. The ticket that allows answering
  allows those too. Nothing in Hermes narrows a client to the first set.

So the mechanism is the gateway's own client protocol, and the narrowing is this plugin's to
enforce in code, as the two-toolset guard is. No control needs a newer Hermes than v0.23.1.
Upstream's v0.23.4 adds `on_session_prompt`, which hands a plugin the answering id directly;
it would simplify the lookup below and is not required.

### The parts

1. **Switching a session on, at the Mac.** `imessage-questions`, the plugin in the profile
   whose sessions ask, gains a slash command, `/text on` and `/text off`, typed in the
   session itself. `/text on` switches it on for picks: a text may choose one of the choices
   a question offered and carries no words into the session. `/text on words` switches it
   on for words too (his ruling of 2026-12-08, under "Zack's choice"). A text cannot switch
   a session on, or change which way it is on. A switched-on session's question or
   approval request is texted at once, with no two-minute wait. A session that was never
   switched on behaves as today: its unanswered question is texted after the delay, with
   "answer at the Mac", and nothing comes back.
2. **Telling the listener.** That plugin posts three kinds of event to the listener, under
   the question secret it already holds, on the loopback address: a session switched on or
   off, a prompt opened (its kind, its redacted text, the session's label and id), a prompt
   closed. The listener keeps them on a board in memory: the switched-on sessions, and each
   open prompt under a short number. A posted prompt is a signal and no more: its words are
   never texted (his ruling of 2026-12-08, under "Zack's choice").
3. **The text out.** When a prompt opens, the listener attaches to the session itself and
   reads the one open prompt of that kind it has not yet numbered: the gateway's own copy of
   the question or the command, redacted by Hermes as it records it, and that prompt's id.
   It composes the text from those: the number, the session's label, the question or the
   command, and the reply that answers it. It goes to the first handle on the allow list, as
   a texted question does. When the gateway shows no such prompt within ten seconds, or
   more than one, nothing is texted. A question the gateway asks the session's own client
   as a batch is read from that request instead: each question gets a number of its own, the
   one text lists them, and their words pass through Hermes's redaction, forced on, before
   they are texted.
4. **The text in.** A text that begins `/s` is a session command. It is matched before the
   gateway sees it and never reaches either model as a turn:

   - `/s` lists the switched-on sessions and what each is waiting on.
   - `/s 7 yes` and `/s 7 no` approve once, or deny, the command that prompt 7 is waiting on.
     Never "for the session" and never "always", and never a `yes` to a command Hermes's
     guardian model refused: that one is approved at the Mac (his ruling of 2026-12-08).
   - `/s 7 2` picks the second choice the question prompt 7 asked offered. The listener
     sends the choice as the gateway lists it, never a string from the text.
   - `/s 7 <words>` answers that question with those words, only in a session switched on
     for words. Elsewhere it is refused, and a question with no choices waits at the Mac.
   - `/s stop 2` stops session 2 of the list.

   Anything else beginning `/s` gets one fixed line of help. A number that is closed, or
   whose kind does not fit the reply, gets a fixed line saying so and does nothing.
5. **Acting on it.** The listener opens the gateway's WebSocket as a client of the profile
   that owns the session (a ticket naming that profile, never `scope: host`), attaches to
   the session, and sends exactly one of `approval.respond`, `clarify.respond`,
   `clarify.lock` (one question of a batch) or `session.interrupt`. It answers the prompt
   whose id the board recorded when the text went out, and only while the attach still
   shows that prompt open. The module that speaks to the gateway holds a closed list of the
   method names it may send, and a test fails when `prompt.submit`, `session.steer` or
   `session.create` appears in it.

The prefix is the privacy guard as much as the grammar: a household text never begins `/s`,
so none can be taken for an answer and carried to a coding session's model.

Session control is off unless the texting profile turns it on, by a setting of its own and
not by the question secret alone, so a Mac that only texts questions out gains nothing it
did not ask for.

### What a text can do afterwards, in one place

To a switched-on session that is waiting: pick one of its question's choices, approve once,
deny; and answer in words, where he switched that on at the Mac too. To a switched-on
session: stop it. To any other session, or to the Mac: nothing new. The texting assistant
keeps its two toolsets and its five slash commands, with `/s` beside them as a sixth that
runs no gateway command of its own.

## Later phases, designed and not built

- **A new instruction, and a new session.** `prompt.submit` and `session.create` on the same
  WebSocket. This is option (c) and waits on its own record (see Recommendation).
- **Reading what a session is doing.** `session.active_list` gives each session's state
  (working, waiting, idle) and `session.transcript` its text. A summary by text sends a
  coding session's output through Apple; a state-only line does not. Not in the first build.
- **Claude Code sessions.** Its custom channels carry both halves. From
  https://code.claude.com/docs/en/channels-reference (read 2026-12-07): "A channel is an MCP
  server that runs on the same machine as Claude Code. Claude Code spawns it as a subprocess
  and communicates over stdio"; a channel that declares `claude/channel/permission` receives
  each approval request, and its verdict "never reaches Claude". A small channel server here
  would post a session's permission request to the listener's board and return the `/s`
  verdict. Three things stand in the way: channels are "a research preview feature"; a
  channel of one's own "still needs `--dangerously-load-development-channels` to run", which
  is ignored "in non-interactive mode with `-p` or through the Agent SDK"; and a `claude`
  started in Ghostty holds Ghostty's grant, so this phase wants the same record as (a).

## The record a guard change amends

Smart-home ADR 0055, accepted on 2026-12-09: a text may pick an answer for, approve, deny
or stop a Hermes coding session Zack switched on at the Mac, and its own words reach a
session only where he switched that on too. It amends ADR 0035 for the `/s` commands and
the sessions he switches on, naming each clause that stops holding, and ADR 0032's third
bullet with it; the texting assistant's toolsets stay two. As first drafted this section
said household-assistant ADR 0077 was not amended. It is, by household-assistant ADR 0106,
accepted the same day: a session switched on for words has a shell, so the partner's texts
stay unread there by rule and not by the toolset.

## Calls this draft made that Zack has not ruled on

- **Free words as an answer.** Ruled on 2026-12-08 and built: a number that picks one of
  the question's offered choices by default, with free words refused and an open-ended
  question left for the Mac; free words only in a session he switched on for them with
  `/text on words`. The first build sent any words to any switched-on session. Not ruled
  on: the command's name is the example in the row he picked; a bare number in a words
  session is a pick, and one past the choices is refused in both; a question that takes
  several choices at the Mac takes one by text.
- **Approve once only.** A text never approves "for the session" or "always".
- **Switched on at the Mac, by `/text on`, per session.** Not by text, and not for every
  session of the profile. Whether it should switch itself off (after some hours, or when he
  next types in the session) is not designed. "At the Mac" means from the profile that asks,
  which holds the question secret: an agent there with a shell could switch its own session
  on, as it can already post a question. A text cannot.
- **The executor lives in the texting plugin.** It runs in the gateway's process either way;
  the alternative, a helper of its own with its own listener, adds a port and removes
  nothing a same-user process cannot already do.
- **The prefix `/s`.** Short for a thumb, and nothing a household text begins with.
- **Prompt numbers and session numbers are separate**, so a reply meant for an approval that
  has since timed out cannot land on a later question from the same session.
- **The command awaiting approval is texted**, redacted by Hermes as its hook hands it over.
  Step 1 texted questions only, because "An approval's command and a password prompt stay on
  the Mac". Approving by text needs the command in the text.
- **The words he reads are the gateway's.** Ruled on 2026-12-08 ("yes" to closing the gap
  before the test) and built: the first build texted what the asking plugin posted, so an
  agent in that profile with a shell could post one command and have another approved. Now
  the listener reads the prompt from the session when it opens, texts that, and binds the
  number to that prompt's own id, so a reply settles only the prompt that was shown. The
  session's label, profile and id are still the poster's word.
- **A question asked as a batch is answered by a fifth call.** Ruled on 2026-12-08 ("sure")
  and built. A turn's sender can declare that its client answers a whole set of questions
  at once, and the gateway then hands them to that client as one request, outside the
  prompts an attach lists (`gateway/session_clarify_batch.py`); the TUI, Desktop and the
  classic CLI all do (`ui-tui/src/app/submissionCore.ts`, `apps/desktop/src/api/client.ts`,
  `gateway/session_cli_turn.py`). Seen live for a CLI session: the question sat under the
  attach's `open_requests`, and its `prompts` were empty. The listener now reads such a
  request, numbers each question, and answers one with `clarify.lock`, the call a client's
  own panel uses; it reads no other request (a password, a secret) and sends no response
  frame. That request's words are redacted by Hermes only while the profile's setting is
  on, so the listener forces Hermes's own redaction on them and texts nothing when that
  fails. Not ruled on: a second answer to the same number replaces the first while the
  batch is open. Whether such a session's approvals take a side path of their own was not
  traced.
- **A text approves only what the guard was unsure about.** Ruled on 2026-12-08 and built.
  His approval mode is `smart`: the guardian model settles most flagged commands and he is
  asked when it is unsure, and also when it refuses one, as a one-time override
  (`tools/approval.py`, `_smart_gate`; an earlier version of this note said only the
  first). A refused command is texted as one to approve at the Mac, and a text can deny it
  and not approve it. It is told apart by the choices the gateway lists for the prompt: only
  one that lists `session` may be approved by text, which is not ruled on. An approval by
  text is the uncommon case for him; a question is what his sessions usually wait on.
- **A session switched on for words is a shell at one remove.** Ruled on 2026-12-08: kept,
  with the smart-home record and an amending record for household-assistant ADR 0077 saying
  that the partner's texts stay unread there by rule and not by a wall. The switch bounds
  which session a text may enter by, not what a redirected session's shell can then reach.
- **A session's id can change under the switch.** As built, `/text on` records the id
  Hermes gives the command. Read in source: after Hermes compresses a session's context its
  hooks carry a new id, the switch no longer matches, and the session falls back to the
  delayed question until `/text on` is typed again.
- **The board's limits.** Eight sessions and sixteen open prompts; past either the event is
  refused, and nothing is dropped to make room.

The build that follows this note on the same branch is described, as built, in
`docs/session-commands.md`.

## What is proven, and what is not

Proven: what is quoted from the records and the pages; the process tree and the failed open
of `chat.db`, run once on 2026-12-07.

Seen once, on 2026-12-08 with Hermes v0.23.1 and Zack at the Mac, by a read-only script that
printed shapes and no words: a second client of his own user took a ticket, listed the
gateway's sessions, attached to a CLI session another client had started, and read that it
was waiting on one question with two choices, listed under `open_requests`. Nothing was
answered. The session was waiting before and after; whether his screen changed when the
script attached, he did not notice.

Seen once more that day, after the fifth call was built: a script that loaded this branch's
gateway client ran it, as a process of its own, against another throwaway CLI session
waiting on one question with two choices. The client's read found the question, its
`clarify.lock` with one word was taken, and by Zack's account at the Mac the card closed on
its own, the session said he had picked that word, and nothing flickered that he noticed.

And once with the pick built, that evening: the same script picked choice 2 of a third
throwaway session's two-choice question. The pick was taken, the card closed, and the
session named one of its two choices as his answer; which was listed second on the card he
could not say.

Read in source or documentation, and never run: that a second client can answer such a
session's approval; that the client does the same from inside the gateway's process, where
the plugin runs it; that a ticket naming the default profile can
be asked for from inside the gateway's own process, by a plugin of another profile, without
blocking the gateway; that attaching changes nothing for the client already there, and that
the plugin's attach, closed when it is done, never leaves a session to be closed for want of
a viewer (Hermes arms a close when a session's last viewer drops,
`gateway/session_authority.py:413-440`); that
Hermes v0.23.1 fires `on_human_input_request` for a session the gateway hosts (also unproven
for step 1, which has never run live); that a plugin's slash command reaches a CLI session.
Each is settled by one live trial with Zack at the Mac, which Issue #36 keeps as its own
step.

Seen once, by accident, on 2026-12-07 (from the record the builder kept of the run; its raw
output was not saved): a test's client, a process of Zack's user outside the gateway, was
given a ticket and a WebSocket by the running gateway, and its `session.resume` for a
made-up id was refused `not_found`. Nothing else was sent, and the suite now supplies its
own profile homes and fails if Hermes's profile lookup is called. It shows the ticket path
works for a same-user process, and nothing about answering a prompt.

## What follows

1. Zack reads this note and either confirms his pick or changes it, and rules on the calls
   above.
2. The smart-home ADR is accepted before any of the build is merged or goes live. Done on
   2026-12-09, with household-assistant ADR 0106.
3. The build. It starts on this branch ahead of his reading, by his word above, and nothing
   of it is merged or switched on until steps 1 and 2 are done.
4. At the Mac: the live trial of the unproven lines, then questions by text's own first run,
   which has not happened yet.
