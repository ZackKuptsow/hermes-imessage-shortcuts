# Each household command runs at most once: the forward's key, and what Zack is told

- Date: 2026-12-04
- Status: approved, 2026-12-09. Three of its choices are Zack's of 2026-11-18; the key on
  each path, the words after an unknown outcome and the calls this draft made are his of
  2026-12-09, recorded under "Zack's choice". On the tool path he picked a key field over
  this draft's recommendation; "The key on each path" keeps the weighing as it stood.
- Sources: Issue #39 and its comment of 2026-11-18; Issue #32 and its draft build, PR #41;
  PR #38; this repository at f273442; household-assistant at 215cbf6, whose `src/`, ADRs
  0077 and 0088 and `docs/runbooks/imessage-channel-deploy.md` match its origin/main at
  bf23821; smart-home ADR 0037 at its origin/main ba232f5; Hermes Agent's installed source
  at v0.23.1 (commit 3b42157858); CPython's `urllib/request.py` at 3.12.2 and 3.14.8. All
  read 2026-12-04, and every `path:line` below is at those commits. Nothing was posted to
  the function and no text was sent.

## Intent and the why

Zack's decision, in chat on 2026-11-17, in his words: "this is an at-least-once vs
at-most-once problem. In terms of operations we should be aiming for an exactly-once model
since this is my personal system and duplicating operations could cost me. Let's err towards
at-most-once system, implement idempotency keys, and deduplication logic. That may require a
whole ticket/session".

A household command that runs twice costs him something real: a reminder set twice, for one,
which household-assistant ADR 0088 names as the cost of a resend after a failure. The
issue's Assumption sets how "exactly once" is reached here: at-most-once execution plus an
honest answer, never a retry of a command whose outcome is unknown. The function already
runs each key at most once. What is missing is a key, on each of the three paths that post
to it, that a retry repeats and a new command does not, and answers that tell Zack the truth
when a command was a duplicate or when nobody knows whether it ran.

## What the function does today

- The key is the first 32 hex characters of the SHA-256 of `sender`, `sent_at` and `text`,
  one per line (`channels/imessage_mac/message_id.py:16-20`): "a person who sends the same
  text twice in one second is answered once" (its lines 4-5).
- The key is claimed before the command runs. `core/pipeline.py:174-175` calls
  `first_sighting` before translation and execution, and a replay ends as
  `Outcome.DUPLICATE` with no reply. `adapters/aws/seen_messages.py` claims with a DynamoDB
  conditional put (lines 32-49, the condition at 41), so two deliveries at the same moment
  cannot both be first. `core/ports.py:30` keeps an id for
  `DUPLICATE_WINDOW = timedelta(hours=24)`.
- A run that fails after its claim is never retried: the function answers 200 with
  "Something went wrong, so that may not have been done." (ADR 0088;
  `handlers/inbound_message.py:90-94` and `:191-193`), and the key stays claimed.
  At-most-once per key already holds.
- The opt-in and opt-out keywords write their record before the check
  (`pipeline.py:167-173`). Both writes are idempotent.
- The handling reads the request's arrival, never `sent_at`
  (`channels/imessage_mac/inbound.py:59-60`), and `request.py:32-42` checks only that
  `sent_at` is a moment with its time and offset. A `sent_at` in the past is taken.
- A duplicate is answered 204 with an empty body (`inbound.py:39-41`, `:77-78`). The plugin
  reads any 204 as nothing to send and says "The household assistant took the message and
  had nothing to send back." (`imessage-shortcuts/household.py:166-168`), which is false for
  a retry whose first answer was lost.

What `sent_at` is. Both Shortcuts automations write it with Format Date of the Current Date
token as the automation runs (the README's install step 7; household-assistant's runbook,
"The contract"). It is the second the Mac's automation ran, not a stamp Messages keeps on
the message, so two runs of the automation for one text share a key only when both land in
the same second. Household-assistant ADR 0077 calls it "the message's own" (line 78), and
this note keeps the name.

## The three paths today

### The routed fixed phrase

`adapter.py:400-428` posts a text that is exactly one of the service's fixed phrases
(smart-home ADR 0037). Its key at the function: Zack's first phone number on the allow list,
which the forward fixes as `sender` (`household.py:149-150`); the message's own `sent_at`
(`clock=lambda: posted.sent_at`, `adapter.py:413-414`); and the text as sent. In front of it
the plugin drops a repeat of the same posted body (`adapter.py:385-386`) on
`PostedMessage.key()` (`inbound.py:40-43`), through Hermes's `MessageDeduplicator`: 2,000
ids for 300 s, in memory (`gateway/platforms/helpers.py:25`), emptied by a gateway restart.

How it can post one command twice:

- The same body posted again (an n8n retry, a Shortcut request sent twice): the plugin drops
  it for 300 s; past that, or after a gateway restart, the function's claim drops it for 24
  hours. Nothing retries today: the relay's Forward to plugin node has Retry On Fail off
  (`n8n/workflows/building-the-relay.md:78`) and continues on error after 5 s
  (`n8n/workflows/imessage-relay.json:233-247`), and nothing in `household.py` retries.
- The automation run twice for one text, a second or more apart: two `sent_at`, two keys,
  and the command runs twice. Whether Shortcuts ever does this is not known.
- The model calling twice, and Hermes retrying a turn: neither applies. The text never
  reaches the gateway (`adapter.py:393-394`) unless the forward cannot be attempted at all
  (no URL file, no Keychain item, `adapter.py:415-418`), and then the tool cannot post
  either.
- Zack resending after an ambiguous failure: a new text, a new `sent_at`, and it runs twice.
- A gateway restart while the post is in flight: the task dies with the process, nothing
  reposts it (the Shortcut was answered 202 at once, `adapter.py:398`), and Zack hears
  nothing. A resend is then the case above.

### The model's household_forward

`tools.py:41-48`. Its key: Zack's handle; `now_iso8601()` at the moment the tool runs
(`household.py:119-121`, the default clock at `:139`, and the tool passes none,
`tools.py:45`); and the model's `command` argument, which Issue #32 found is not always his
text. Each call is a new key.

How it can post one command twice:

- The same body posted again: the plugin drops it for 300 s. Past that, Hermes's admission
  returns the existing turn for an exact replay into the same session: the request id is the
  first 16 hex characters of the plugin's key (`adapter.py:387`; Hermes
  `gateway/session_authority.py:589`), and a replay with the same id and payload adds no
  turn (`hermes_state_runtime.py:155-162`). After a `/new` the session differs, and a replay
  would be a new turn.
- The automation run twice a second apart: two turns, two calls, and the command runs twice.
- The model calling twice in one turn: Hermes runs every call it makes. Its loop guardrail
  warns after repeats and stops a turn only where hard stops are on, which by default they
  are not on an interactive platform (`agent/tool_guardrails.py:119-130`). Two calls a
  second apart are two keys, so it runs twice.
- Hermes retrying a turn: Hermes does not run the tool again itself (next section), but the
  model can call it again after an error result, and that call has a new key.
- Zack resending after an ambiguous failure: a new text, a new turn, a new key.

### bin/household-forward

`bin/household-forward:58` calls the same forward with no clock. Its key: Zack's handle, the
moment of the run, and the command as typed.

How it can post one command twice:

- A re-run by hand, from the shell's history or after "Could not reach": a new moment, and
  it runs twice. Since 2026-11-18 a plain re-run is meant to be a new command (choice 1
  under "Zack's choice").
- A Hermes session running the script through its terminal tool: Hermes does not run a tool
  call again itself; the model may, and that is a re-run.
- A re-delivery and the model calling twice do not apply.

### All three at once

| Repeat | Routed phrase | The model's `household_forward` | `bin/household-forward` |
|---|---|---|---|
| The same body posted again | dropped: plugin 300 s, then the function's 24 h | dropped: plugin 300 s, then Hermes's admission (same session) | does not apply |
| The automation run twice, a second apart | runs twice | runs twice | does not apply |
| The model calling twice | does not apply | runs twice | does not apply |
| Hermes retrying a turn | does not apply | runs twice if the model calls again | a re-run, if a session runs it |
| Zack resending after an ambiguous failure | runs twice | runs twice | runs twice |
| A re-run of the script | does not apply | does not apply | runs twice |

## What Hermes does when a turn fails

The issue's Unknown: whether Hermes repeats a tool call when it retries a turn after a model
or provider error. Read in the installed source, not run:

- A provider or model error retries the API request alone. `_run_api_retry_loop` wraps
  building, sending and checking the request (`agent/conversation_loop.py:1577-1606`,
  entered at `:1767-1773`). Tools run afterwards in `run_tool_round` (`:1787-1789`), outside
  that loop, and only for a response that arrived whole. A retried request carries every
  tool result already appended, so the retry does not run a tool again.
- A tool call is written to the session before it runs ("Persist-before-execute",
  `agent/turn_tool_round.py:56-59`).
- A tool that raises returns an error result to the model (`tools/registry.py:1087-1097`,
  `model_tools.py:987-990`). An exception that escapes the handling of a response gives each
  unanswered call "Error executing tool: ..." and lets the loop go round again
  (`agent/turn_loop_errors.py:120-142`, `:171`). Hermes does not run the tool again, but the
  model reads a failure and may call it again, though the post may already have reached the
  function.
- A gateway restart or shutdown mid-turn: the turn's admission is recovered as `unknown` and
  never replayed (`hermes_state_runtime.py:453-464`, "Never replay started work"), and the
  conversation pauses with a notice that "only you know whether to send it again"
  (`gateway/session_ingress.py:251-259`). Hermes's older synthetic resume
  (`gateway/run_startup.py:641-679`), whose note tells the model "Do NOT re-execute old tool
  calls" (`gateway/run.py:1036-1076`), is skipped for a session that holds a canonical
  admission (`run_startup.py:655-659`), which every texted turn makes.
- `/retry` re-sends the last user text (`gateway/session_retry_admission.py:1-10`); a text
  cannot run it (`adapter.py:90`, `:391-392`).

So Hermes never repeats a tool call on its own; the model can, after an error result or for
no reason at all, and that is a repeat source either way. What this could not settle:
whether the 9B model calls `household_forward` twice for one text in practice. That reads
the `imessage` profile's sessions, which this work may not.

A finding outside this note: the pause notice tells the sender to text `/discard`, which is
not one of the plugin's `TEXT_COMMANDS` (`adapter.py:90`), so a texted `/discard` reaches
the model as words. `/reset` and `/new` do run.

## The key on each path

The two options the issue names, and one its wording invites:

- (a) The message's own `sent_at` under the function's existing hash. No contract change:
  the plugin posts the moment it already holds. On the script, where there is no message,
  the moment of the first attempt, which a retry posts again.
- (b) An explicit idempotency key, a fourth field added to household-assistant ADR 0077's
  contract. The function reads it (`request.py`) and hashes it in place of `sent_at`
  (`message_id.py`); its contract text, runbook table and tests change with it. The
  partner's automation would not send it, so the function keeps two recipes for one key.
- (c) A window on the words: the same words from Zack within some minutes are one command.
  Set aside: Zack passed it over for the script, and set the boundary at one second on every
  path (choices 1 and 3).

| | (a) the message's own `sent_at` | (b) a key field |
|---|---|---|
| Contract change | none | a field in ADR 0077's contract |
| Repositories changed | this one | this one and household-assistant |
| What a retry repeats | the message's moment, or the first run's | the key |
| What makes a new command | a new text, or a plain run | a new key |
| The same words in one second | one command (choice 3) | one command only if the key is made from the message |
| The tool path needs Issue #32 | yes | yes |

(b) earns nothing on these paths that (a) does not. The plugin already holds each text's
moment, so a key made from the message is the same identity carried in a new field. A key
made fresh for each request would differ between two runs of the automation in one second,
which choice 3 makes one command. A key not bound to the words needs the function to compare
the words as well, or a retry with corrected words is dropped; bound to them, it is (a) with
the key in `sent_at`'s place.

Each path, with this draft's recommendation and Zack's pick of 2026-12-09:

- **The routed fixed phrase: (a), as built.** Nothing changes for its key.
- **The model's `household_forward`: (a), from the message Issue #32 holds for the turn.**
  The tool posts that message's text, as #32 builds it, with that message's `sent_at` as the
  clock, so every call made for one text carries one key. A second call is then a duplicate
  however it came about: the model calling twice, a call after an error result, a resumed
  turn. With no message held for the turn, #32's guard posts nothing, so the key holds by
  construction. Today's key, the model's words and the clock at the call, is what fails. #32
  is built in draft PR #41: its `held_texts.py` holds each sender's latest text under the
  message id the gateway binds for the turn, but not the text's `sent_at`. The
  recommendation is a small change on top of it: hold the posted message's `sent_at` beside
  the text and pass it to the forward as its clock, either as a commit on PR #41 before it
  merges or as a follow-up that waits on it. PR #41's latest-only rule keeps this sound: a
  call in a turn another text followed posts nothing, so it can never carry the other text's
  key.

  Zack's pick, 2026-12-09: (b), a key field in household-assistant ADR 0077's contract,
  holding a key derived from the message: the hash of `sender` (the sender the forward
  posts, pick 11), `sent_at` and the words of the text PR #41 holds for the turn, so the
  same text yields the same key on every call and after a restart. The routed phrase and the
  script keep (a), so the function keeps two recipes for one key: the field when a post
  carries it, its own hash otherwise. The key brute-forces to the sender's phone number like
  the function's own id, so it goes only where that id already goes: the request and the
  seen-message item, never a log, commit or ticket. Beside it the post carries the held
  message's own `sent_at` (his pick 9), not the clock at the call. -
  **`bin/household-forward`: (a), the first run's moment.** A plain run stamps its own
  moment and is a new command (choice 1). A retry option, `--retry-at <moment>` (name
  proposed), posts the first run's moment again with the same words. The script prints that
  line, ready to paste, after every outcome but a delivered answer, a duplicate and a
  refusal, which covers Zack's list (a timeout, a reply cut short or unreadable, a 5xx) and
  a function never reached, where a retry is as safe. The line holds for 24 hours
  (`DUPLICATE_WINDOW`); past that the function runs it as new, and the line says so. Two
  runs of the same words within one second are one command, since the clock is to the second
  (`household.py:119-121`), as choice 3 has it.

## What a duplicate answers

Zack's choice 2 settles it: the function answers a duplicate with a distinct "already done,
not run again" answer, the plugin words it, and nothing new is stored. He passed over
replaying the first answer, which stores each answer, possibly holding the partner's data,
for the 24-hour window, and today's 204, which the plugin cannot tell from a real empty
answer.

The shape is this draft's call. The function answers a duplicate 204, with an empty body and
a header naming it, `X-Household-Assistant-Outcome: duplicate` (name proposed). The empty
body keeps the partner's automation silent on a re-delivery, since it sends any body that is
not empty and nothing otherwise (the runbook, "The contract", under its table). A 204
without the header keeps today's meaning: an unknown sender, or a message past the cost
ceiling. The plugin's own 204 already says why in `X-Imessage-Dropped` (`adapter.py:37-38`,
`:109-111`), and the function's handler already sets a header through the same response
field (`handlers/inbound_message.py:196-205`). Nothing new is stored: the seen-message item
stays an id and its expiry (`seen_messages.py:35-44`), and `Outcome.DUPLICATE` keeps its log
word.

The plugin's `post_command` returns the header beside the status, and a 204 carrying it
becomes an outcome of its own. The words, Zack's pick 10: "The household assistant already
had that message, so it did not run it again." The header means the function had the
message's id already, not that the command ran: the id is marked seen before the cost
ceiling is checked and the command is run (`core/pipeline.py:174`), so a first try past the
ceiling, or one that failed after that line, is answered the same way, and nothing is stored
to tell them apart. On the routed path the words are texted to Zack, since a text is all
that path has. On the tool path they are the summary returned to the model. The script
prints them and exits 0: the function will not run it again, and a loop that retries on a
non-zero exit stops.

When each path meets it: the routed path rarely, only for a re-delivery past the plugin's
300 s; the tool path whenever the model calls twice for one text, once its key is the
message; the script after a retry line whose first run had in fact run. The plugin's reading
of the header lands before or with the tool path's key, or the model's second call is
reported as "had nothing to send back".

## What Zack is told after an unknown outcome

| What happened | Raised as | Could the command have run? | The words today |
|---|---|---|---|
| Not reached: refused, no address, TLS, or a timeout while sending | `URLError` | no: the request was not sent whole | "Could not reach the household assistant (URLError)." |
| A timeout waiting for the answer | `TimeoutError` | yes | "Could not reach the household assistant (TimeoutError)." |
| A reply cut short, closed, or not HTTP | `IncompleteRead`, `RemoteDisconnected`, `BadStatusLine` | yes | "Could not reach the household assistant (IncompleteRead)." |
| A 200 whose answer is not UTF-8 | `UnicodeDecodeError` | yes: the function finished | "The household assistant answered, but its answer could not be read, so nothing was sent." |
| A 5xx | `HTTPError` | yes if Lambda stopped the function at its 10 s limit after the work; no if it could not start | "The household assistant refused the message with HTTP 502." |
| A 4xx | `HTTPError` | no | "The household assistant refused the message with HTTP 403.", right as it is |

The split between the first row and the next two is CPython's: `urllib` wraps an error
raised while sending the request in `URLError`, and raises an error while waiting for or
reading the answer as it is (`urllib/request.py:1342-1348` at 3.12.2, `:1331-1337` at
3.14.8). The 10 s limit is `infrastructure/service/inbound_message.tf:8` in
household-assistant; what the function's URL answers when Lambda stops it is not read (ADR
0088). A message that fails inside the function after the secret passed is answered 200 with
ADR 0088's line, which the forward delivers like any answer, so it is none of these rows.

Where each path shows them: the routed path texts the summary to Zack
(`adapter.py:427-428`), or `ROUTED_FAILURE_TEXT`, "Something went wrong reaching the
household assistant, so that may not have been done.", for anything raised (`adapter.py:86`,
`:419-423`); the tool path returns the summary to the model (`tools.py:48`), which words its
own reply; the script prints it and exits 1 (`bin/household-forward:62-63`).

The two options:

- **PR #38's summaries as they are.** Merged and tested, and they name the cause. But "Could
  not reach" reads as "it did not run" after a reply cut short or a timeout waiting for the
  answer, as PR #38's own major assumption said, and "refused" is wrong for a 5xx. Reading
  either, Zack sends the command again as a new text, which no key can catch.
- **A line saying the command may have run, and to check before sending it again,** for
  every row that answers yes. Proposed: "The household assistant may have done that, but no
  answer came back (TimeoutError). Check before sending it again." The bracket keeps PR
  #38's cause: the exception's name, "its answer could not be read", or "HTTP 502". The rows
  that answer no keep their words: `URLError` keeps "Could not reach", and a 4xx keeps
  "refused". On the routed path the same line replaces `ROUTED_FAILURE_TEXT`, whose "may not
  have been done" invites the resend. On the tool path it is the summary the model relays.
  The script prints it above the retry line.

The recommendation, which Zack picked on 2026-12-09: the second. Zack's own resend is the
one repeat no key can catch, since a new text is a new command by his choice 3, so the words
he reads are its only guard. ADR 0088 chose "may" over "not done" for the function's own
line for the same reason: "A person would set it again, and it would be sent twice" (its
Alternatives considered). The cost is a check before a resend, and the `URLError` row keeps
"Could not reach" so that a function never reached reads as not run. The limit: on the tool
path the 9B model words its own reply from the summary and can drop the "check"; with the
tool path keyed on the message, a second call it makes is at least a duplicate.

Not weighed further: the plugin retrying by itself with the same key after an unknown
outcome. The key would make it safe from a second run, but the issue's Assumption rules out
retrying a command whose outcome is unknown, and the first answer would be lost anyway,
since nothing is stored. The script's retry is Zack's own hand (choice 1).

## Zack's choice

Settled by Zack in chat on 2026-11-18. The issue's comment of that date records each
decision in these words, replacing the open question it names:

1. A re-run of `bin/household-forward` with the same words:

> Decision (2026-11-18, Zack): a new command by default. An explicit retry option reuses the
> first run's key, and an ambiguous failure (a timeout, a reply cut short or unreadable, a
> 5xx) prints that retry line.
>
> Passed over: same words within a short window counting as a retry and being dropped; and
> always a new command, as today, where a re-run after "Could not reach" can run a command
> the first run already did.

2. Whether a duplicate replays the function's first answer:

> Decision (2026-11-18, Zack): the function answers a duplicate with a distinct "already
> done, not run again" answer, which the plugin words for Zack. Nothing new is stored.
>
> Passed over: replaying the first answer, which stores each answer, possibly holding the
> partner's data, for the 24-hour window; and today's 204, which the plugin cannot tell from
> a real empty answer and reports as "had nothing to send back".

3. Two identical commands within one second, keyed on the message:

> Decision (2026-11-18, Zack): yes. The same words in the same second are one command, on
> every path.

Decided by Zack on 2026-12-09, in answer to this draft's questions (his picks among the
options offered):

4. The routed fixed phrase's key: (a), the message's own `sent_at` under the function's
   existing hash, as it works today, with no contract change.
5. The model's `household_forward` key: (b), a new key field in household-assistant ADR
   0077's contract, over this draft's (a). Asked what the field holds, he picked "derived
   from the message (a hash of sender, sent_at and words), so the same text always yields
   the same key, even across a restart", over a random key minted once per text.
6. `bin/household-forward`'s key: (a), a `--retry-at <moment>` option that posts the first
   run's moment again, the script printing that line, ready to paste, after an unknown
   outcome.
7. The words after an unknown outcome, on all three paths: "The household assistant may have
   done that, but no answer came back (<cause>). Check before sending it again." A request
   that never left keeps "Could not reach", and a 4xx keeps "refused".
8. The calls listed next, as drafted: he kept all of them.
9. The `sent_at` the tool path posts beside the key field: the held message's own, so the
   post is keyed on the message even before the function reads the new field, and ADR 0077's
   "`sent_at` is the message's own" holds on that path too; over the moment of the call.

After the build tickets were read cold the same day, he picked three more:

10. The duplicate's words: "The household assistant already had that message, so it did not
    run it again." over the drafted "had already done that", since the duplicate header
    also answers a first try that was past the cost ceiling or failed after the claim.
11. The sender in the tool path's key: the sender the forward posts, his phone number, which
    the function hashes too, so the same words in the same second from his phone and his
    email are one command (choice 3); over the handle the text came from.
12. The retry line for a command read from standard input prints the words themselves as one
    quoted argument, so a retry posts the same bytes; over "pipe the same text again".

## Calls this draft made, kept by Zack on 2026-12-09

- **The duplicate rides on a 204 with a header**,
  `X-Household-Assistant-Outcome: duplicate`, rather than a new status or a body. Whether
  Shortcuts stops on a 4xx is not read (the runbook says so), and a header leaves every
  reader's handling as it is.
- **The duplicate's words**: drafted as "The household assistant had already done that, so
  it did not run it again."; replaced by pick 10. Texted on the routed path; the script
  exits 0 on it.
- **A function never reached counts as not run**: `URLError` keeps "Could not reach" and no
  "may have done that".
- **The routed path's `ROUTED_FAILURE_TEXT` gives way to the same line.**
- **The retry option's name**, `--retry-at`, and its line repeating the command as typed,
  shell-quoted (for a command read from standard input, pick 12 replaced "pipe the same text
  again" with the words themselves). The command is Zack's own words, already in his shell's
  history; the answer is still never printed.

## Records the picks amend

The drafts sit in the main checkout's
`.claude/pm/2026-12-04-household-forward-at-most-once/` on the Mac, which git ignores, so
nothing there is committed.

- **smart-home ADR 0037**: its third Decision bullet, "The routed post carries the message's
  own `sent_at` ... The model's `household_forward` keeps its own clock." (lines 59-61),
  whose second half the tool path's key field replaces; and its fourth, "Zack is texted the
  outcome's fixed summary" (lines 62-65), which the duplicate's line and the unknown-outcome
  line change. The draft, `proposed`: `smart-home-0054-adr-0037-amendment.md`. Its number is
  provisional and is checked again before it is filed: smart-home has merged ADR 0055 since
  2026-12-04.
- **household-assistant ADR 0077**: the forward's contract (lines 74-80) gains the answer to
  a duplicate, which changes what `Outcome.DUPLICATE` returns (choice 2), and an optional
  key field that the plugin's tool path fills with the message's hash (choice 5). Its
  "`sent_at` is the message's own" (line 78) holds for the routed phrase and, by pick 9, the
  tool path, and for the script, which has no message, reads as the moment of the first
  attempt. The draft, `proposed`: `household-assistant-0107-adr-0077-amendment.md`,
  renumbered from 0105 on 2026-12-09 because household-assistant merged its 0105 and 0106
  since; its number is checked again before it is filed.
- **Not amended**: household-assistant ADR 0088, the function's own failure line, whose
  "may" already avoids a false "not done" and which the partner reads too; smart-home ADRs
  0035 and 0036, since the two toolsets and the secret's readers do not change.
- **Holders the builds update, which are not records**: this repository's
  `docs/household-forward.md`, `household.py`'s contract docstring and the README's row for
  the script; household-assistant's `channels/imessage_mac/__init__.py` contract text (lines
  4-9) and its runbook's table (the 204 row and the replay check).

## What follows a yes

1. The two drafts go to their repositories as `proposed`, each in its own pull request,
   numbers checked again first; household-assistant's first, since the plugin's reading of
   the header follows it.
2. The build tickets, drafted after the approval (Issue #39, Done when): a project-manager
   breakdown under `.claude/pm/`, with household-assistant's side as a planning ticket by
   its `docs/planning/TEMPLATE.md`, none filed. The order: the function's duplicate answer
   and the optional key field (household-assistant), then the plugin's reading of the
   duplicate with the new words on all three paths, then the tool path's key field on top of
   PR #41's held text, then the script's `--retry-at`. Either side can land first without
   breaking the other, since a 204 without the header reads as today and a post without the
   field is keyed as today. Issues #25 and #34, which touched `household.py`, have merged.
3. Live on the Mac after Zack's pull, `setup.sh` and restart, and the function's deploy for
   its side, whose replay check in the runbook ("first: 200, second: 204") then reads the
   header too.

## Not settled

- Whether Shortcuts ever runs a Message automation twice for one text. Nothing on record
  measures it.
- Whether the 9B model calls `household_forward` twice for one text in practice: the
  profile's sessions are out of reach for this work.
- What the function's URL answers when Lambda stops the function at its 10 s limit (ADR 0088
  says it is not read), which decides whether a 5xx can follow work done.
- Whether Shortcuts stops on a 4xx or hands back the empty body (the runbook says it is not
  read), the reason the duplicate rides on a 204.
- Everything above about Hermes is read in its source, not run.

## Revisit when

- A command is seen run twice, on any path.
- Shortcuts is seen running a Message automation twice for one text: the moment the
  automation writes is then not enough of a key on the routed and tool paths.
- The relay's Forward to plugin node gets Retry On Fail.
- A third caller posts to the function, the partner's own Hermes profile included: it reads
  the header and makes its key too.
- Zack wants a retry to bring back the first answer: storing answers is a new record that
  weighs the partner's data.
