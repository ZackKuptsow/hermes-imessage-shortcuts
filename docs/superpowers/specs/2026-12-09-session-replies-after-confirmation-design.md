# A session command's reply states only what was confirmed

- Status: draft, written from Zack's two rulings of 2026-12-09 during the live trial of
  session commands by text. He has not read this note. The calls it makes beyond his words
  are listed under "Calls this draft made".
- Date: 2026-12-09
- Builds on: `2026-12-07-coding-sessions-by-text-design.md` and `docs/session-commands.md`.
  Governed by smart-home ADR 0055: nothing here widens what a text may do.

## Zack's rulings

During the trial, after a deny by text was followed by a card that stayed on the Mac's
screen: "The responses should only come after the action has taken place. The order here is
important for all texts. I will assume I am getting correct state texts so if we don't get
confirmation from the session we should never send a text. It should be inbound text ->
security gates -> sanitize message -> actions -> confirmation of at-least once occurred ->
generate response -> respond"

Asked whether a failure with no confirmation should be silent: "When I said \"no text when
there is no confirmation\" I meant no text that implies it ran. We should have retry
mechanisms, idempotency and deduplication built in with fallbacks that text me status if
something broke, we retried or status is unsure."

## What the trial and the code showed

The deny itself was in order: Hermes logged the approval wait ending with `deny` and the
plugin composed its line 7 milliseconds later. The classic CLI kept the card up until the
approvals timeout, which is Hermes's display and out of this plugin's reach.

Read against the rulings, the build at `9b7c074` breaks them in two places and says less
than it reads in two more:

1. Stop: `_interrupt` sends `session.interrupt` and returns done without reading the
   answer, which can be `not_interrupted`, and without checking that the turn ended.
2. A failure once an action call has gone out (a timeout, a dropped connection) is texted
   as "could not be reached or refused, so nothing was done". The action may have landed.
3. One question of several asked together: `clarify.lock` answers `ok` when the answer is
   saved, and the session gets the answers only when every question is locked. "Done:
   answered." then means saved.
4. "Done: approved once." confirms Hermes took the approval. It says nothing of whether the
   command ran, which is right, and the docs must say so.

No stage cleans a text's words before they are acted on.

## The order, and what each stage is

Every `/s` text passes these stages in this order, and a test fails when one moves.

1. Inbound and the gates, unchanged: loopback, serving, the Shortcut's secret, the body's
   shape, the allow list, an empty text, a duplicate delivery.
2. Sanitize. Before the grammar reads it, the text loses every control character but a
   newline, every format character (zero-width characters, bidirectional controls, tag
   characters, the byte-order mark) and the variation-selector supplement. A words answer
   longer than 1,000 characters after that is refused with a fixed line and nothing is sent:
   cutting it would send something he did not type.
3. Act: at most one action, through the closed list of five gateway methods, unchanged.
4. Confirm, below.
5. Compose the reply from the confirmation, never from the intent.
6. Send it, once.

## Confirmation

A line that says an action happened needs both of these:

- Hermes's own answer to the call that it took it (`resolved` for an approval or a pending
  question, `ok` for a batch question's lock, `interrupted` for a stop); and
- a look at the session afterwards that agrees.

The look, for an approval or a question that is now fully answered, is the session's own
report of how the wait ended. Hermes's `on_human_input_resolved` hook carries an `outcome`;
the asking plugin adds it to the `prompt_closed` event it already posts, as a bounded word,
and the listener keeps it for the prompt. The listener waits a bounded while for it. When it
has not come, a fresh attach that no longer lists the prompt agrees too. A forged event alone
cannot produce a "done" line, because Hermes's answer to the call is needed as well.

For one question of several, the look is a fresh attach that shows the answer saved, and the
line says saved and names the questions the session still waits on. The "done" line is for
the answer that completes the batch.

For a stop, the look is a fresh attach that shows the session no longer running that turn,
polled for a bounded while. A session with no running turn is not sent an interrupt at all.

## Retries, idempotency and duplicates

- A failure before any action call went out (no endpoint, no connection, a failed attach)
  is retried, the whole attempt, a bounded number of times with a short growing pause.
- A failure after an action call went out leaves the state unknown. The plugin looks again
  with a fresh attach. A prompt still open under the same id is sent the same answer once
  more: Hermes binds the answer to the prompt's id and answers `already_resolved` if the
  first one landed, so it cannot land twice. A prompt no longer open is settled by the
  session's report, if it came.
- A stop is retried only for the same turn (the same execution generation). A session that
  has moved to another turn is never interrupted by a retry.
- Two texts for the same prompt at once: the second waits for the first's result and is
  told the prompt is no longer open, or is refused while the first is in flight.
- A duplicate delivery of one text is dropped at the gate, as today. Each action sends one
  reply; a reply that fails to send is retried a bounded number of times and logged by its
  outcome's word.

## The lines

Fixed wording, pinned by tests, with no Markdown. Each case has its own line:

- done, confirmed (answered, approved for one run, denied, stopped);
- done after a retry, saying it was retried;
- saved, for one question of several, naming what the session still waits on;
- nothing was sent, for a failure before any call went out, saying how often it tried;
- not confirmed, for a call that went out with no agreement afterwards: it says what was
  sent, that the session did not confirm it, and to check the session at the Mac;
- ended another way, when the session reports an outcome that is not the one sent (answered
  at the Mac, timed out, the turn stopped), in fixed words chosen from the outcome;
- nothing to stop, for a session with no running turn.

No line says or implies an action happened unless the confirmation above was met. The
approval line says the approval was taken, never that the command ran.

## What does not change

The closed list of five gateway methods. Picks by default and words by the second switch.
What a text may approve. The event route's secret and its other events. What is logged: an
outcome's word, never a question, command, answer, label, session id or handle.

## Out of scope

The household forward, which has its own design note
(`2026-12-04-household-forward-at-most-once-design.md`); it is read against these rulings
next and any conflict reported before it changes. The card the classic CLI leaves on screen
after an answer by text. Telling the phone when a prompt it was texted closes at the Mac.

## Calls this draft made

1. Hidden characters are stripped rather than the text refused; an over-long answer is
   refused rather than cut. The cap is 1,000 characters.
2. A fresh attach that no longer lists the prompt counts as the session agreeing when its
   report has not come.
3. The bounded waits and retry counts: three attempts before any call goes out, after
   pauses of half a second and one second; one more send after a call whose answer was lost;
   5 seconds for the session's report; about 10 seconds of looks for a stop to end; a reply
   sent at most three times, and only while imsg says it never started.
4. A second text for a prompt already being answered, or a second stop, is refused with its
   own line rather than made to wait.
5. The household forward is not changed here.
6. A report that matches what was sent, after a call whose answer was lost, is still texted
   as not confirmed: it cannot say whose answer landed.
7. A session whose attach does not say whether a turn is running is sent no interrupt.
8. "Done: approved once." keeps its wording; the docs say it means the approval was taken.
9. The listener's log names the report's word beside `prompt_closed`, so a live trial can
   show which words Hermes really sends.
