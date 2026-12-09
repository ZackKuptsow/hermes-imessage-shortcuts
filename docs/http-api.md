# HTTP API

The plugin's listener, on the loopback address. Gate 3 below is the third gate in
[What it refuses](security.md#what-it-refuses).

## Why a request was dropped

Every `204` says why it dropped a request, in an `X-Imessage-Dropped` header holding exactly
one of `sender`, `empty`, `duplicate` or `session`, and no other answer carries it. On
`POST /imessage` the first three are a sender off the allow list, an empty text, and a repeat
of a text already taken; `session` comes only from `POST /imessage/session`
([Session events](#session-events)).
A caller such as an n8n relay can then alarm on a sender drop and let a safe retry pass.

With session control on ([session-commands.md](session-commands.md)), a text whose first
token is `/s` is answered `202` like any text taken, after the same checks, and goes to the
plugin's session handler instead of the gateway; its one line back is texted to the sender after
the action and its confirmation, and says no more than the session confirmed
([session-commands.md](session-commands.md#what-each-reply-confirms)).

## Sending a text without the model

`POST /imessage/send` sends one text without the model, so a loopback caller holding the
secret (n8n's alarms) can reach your phone through the gateway's existing Automation grant.
Its body is a JSON object of two strings, `to` and `text`. It passes the same three checks
first (`403` off the loopback address, `503` while the platform is not serving, `401`
without the secret), then `400` for a malformed body. The text leaves the way a reply does,
through gate 3: a recipient off the allow list is a `204` with `X-Imessage-Dropped: sender`,
and an empty text is a `400`, since the caller composed it and a `204` would read as
success. So is a text holding a NUL or a lone surrogate, which imsg cannot be handed or
Messages cannot show: it is refused whole, before any of a long text goes out, and never
sent altered. imsg never runs for any of these. `202` means imsg reported `sent`. `502` means
it did not, with imsg's word for why in a JSON body,
`{"disposition": "not_started"}`, and never the text. A text over 4,000 characters goes out
as several chunks, and when one after the first fails the body also says how far it got,
`{"delivered_chunks": 1, "disposition": "not_started", "total_chunks": 2}`.
`delivered_chunks` counts the chunks imsg reported `sent` before the one that failed, whose
own disposition still applies to it (with `may_have_completed` it may have arrived too). A
`502` carrying the counts is not safe to retry whole, whatever its disposition: a retry
would resend the chunks already sent. The endpoint opens no session and checks no
toolsets: no text reaches it, and the model has no tool that calls it. So while a widened
profile has every text answered `503`, the alarm about it still goes out, until the
platform next connects. A reconnect or a restart reruns the start checks, which refuse the
widened profile; from then on `/imessage/send` answers `503` too, or nothing listens, and
n8n's run record and its log are what report it.

## A session's question, texted

`POST /imessage/question` texts one question that a session in another profile is waiting
on, for that profile's `imessage-questions` plugin. The route exists only while the texting
profile's `IMESSAGE_SHORTCUTS_QUESTION_SECRET` is set; without it the listener answers `404`.
It takes that secret alone in `X-Hermes-Secret`: the Shortcut's secret gets a `401` here, and
the question secret gets a `401` on the other two routes, so the profile that asks holds no
key that posts a text as you or sends to a handle it names. The listener refuses to start
while the two secrets are the same, or the question secret is under 32 characters.

Its body is a JSON object of two strings, `question` and `session`. `session` is a short
label for the session that asked (the plugin sends its workspace folder's name, or the
surface it runs on) and may be blank. The same checks come first (`403` off the loopback
address, `503` while the platform is not serving, `401` without the question secret), then
`400` for a malformed body, a question with no words, or one holding a NUL or a lone
surrogate. The text is composed here: a line naming the session, the question, and a line
saying to answer at the Mac. It goes to the first handle on the allow list, through gate 3
like every other text. `202` means imsg reported `sent`; `502` means it did not, with the
same JSON body as `/imessage/send` and never the question. Like a send it opens no session
and checks no toolsets, and nothing of the question reaches the texting profile's model.

## Session events

`POST /imessage/session` takes the `imessage-questions` plugin's four events, which keep the
board of switched-on sessions and their open prompts
([session-commands.md](session-commands.md#the-events) has the bodies). The route exists only
while the texting profile's `IMESSAGE_SHORTCUTS_SESSION_CONTROL` is on, which the listener
allows only beside a question secret; otherwise it answers `404`. It takes the question secret
alone, as the question route does.

`session_on` may carry `answers`, the session's answer mode as typed at the Mac: `choices`
(`/text on`: a text may only pick one of a question's choices) or `words` (`/text on words`:
words too). A `session_on` without it is `choices`. A `session_on` for a session already on
takes the new mode, label and profile and keeps its number and its open prompts.

`prompt_closed` may carry `outcome`, the session's own word for how the prompt's wait ended:
Hermes's `on_human_input_resolved` outcome (`once`, `deny`, `submitted`, `timeout`, `timed_out`,
`cancelled` and the rest), which the asking plugin posts as a word of 1 to 40 lowercase letters
and underscores, and as `unknown` when Hermes gave anything else. A `prompt_closed` without it
is taken as before. The listener keeps the word for the prompt, at most 64 at a time with the
oldest dropped first, so a reply that has just answered that prompt can read how its wait ended
([session-commands.md](session-commands.md#what-each-reply-confirms)). The word alone never
makes a reply say an action happened: Hermes's own answer to the reply's action call is needed
beside it.

The same checks come first (`403` off the loopback address, `503` while the platform is not
serving, `401` without the question secret), then `400` for a body that is not one of the four
events: an unknown `event` or `kind`, a field missing or not a string, an empty id or profile,
a prompt whose text holds no words, a `session_on` whose `answers` is there and is not exactly
`choices` or `words`, a `prompt_closed` whose `outcome` is there and is not such a word (the
board is then left as it was, and the word is not kept), or any field holding a NUL or a lone
surrogate. Then:

- `202`: taken. For `prompt_opened` it also means the prompt's text went out, to the first
  handle on the allow list, with imsg reporting `sent`. That text holds the words the
  session's gateway holds for the prompt, read from the session itself, never the posted
  `text`: one prompt, or every question of one batch request, each under its own number, in
  one text.
- `204` with `X-Imessage-Dropped: session`: the event is about a session that is not switched
  on. Nothing changed and nothing was texted.
- `204` with `X-Imessage-Dropped: duplicate`: a `prompt_opened` for a prompt already open
  under the same `request_id`. It is not texted again.
- `409`: the board is full (8 sessions, or 16 open prompts), or a batch's questions would
  pass 16 open prompts. Nothing changed and nothing was texted.
- `424`: a `prompt_opened` whose prompt could not be read from the session: the gateway could
  not be found or reached, refused the attach, or showed, within about 10 seconds, no single
  new thing of the event's kind that the board had not already numbered (an open prompt, or
  for a question one batch request under `open_requests`), or one without usable ids or words,
  or a batch whose words could not be redacted. Nothing was texted and nothing changed. The
  body is empty.
- `502`: the prompt's text could not be sent, with imsg's disposition in the same JSON body
  as `/imessage/send`, never the text. What it opened is taken off the board again, so a retry
  opens it under new numbers.

Nothing of an event is logged but its kind (and for a `424`, one fixed word or an error's
type on why), and no answer carries a question, a command, a label, an id, a handle or an
outcome.
