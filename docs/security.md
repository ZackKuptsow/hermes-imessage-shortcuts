# Security model

How the plugin decides who gets in and what a text can do. [The README](../README.md) has the summary.

## Why Shortcuts, and why no Full Disk Access

Reading the Messages database directly needs Full Disk Access for whatever process reads it.
For an agent gateway that runs under launchd and can launch a shell, that is a broad grant.
The automation inverts it: Messages hands each text over, one HTTP request at a time, and
nothing Hermes launches is handed the database: the gateway's process is never given Full
Disk Access. The one permission the reply path needs is
Automation of Messages, for `imsg send`, and macOS asks for it the first time a reply goes out.

## What it refuses

A sender who is not you has to pass three gates, and any one stops them:

1. The automation fires only for the handle you filter it to.
2. The adapter drops every sender not on the profile's `data/imessage/zack-handles.txt`
   before the gateway sees the text. It refuses to start when that file and the gateway's
   allow list (`IMESSAGE_SHORTCUTS_ALLOWED_USERS`) disagree, or when the allow-all switch is on.
3. A send to any handle off the file is refused, so not even a pairing code goes elsewhere.
   Pairing is off for the platform.

The listener binds `127.0.0.1` or `::1` and refuses any other address, compares the shared
secret first and in constant time (at least 32 characters), and reads a body only once the
secret matches. Nothing logs a text, a handle or a secret.

Every status code, and what a dropped request says, is in [http-api.md](http-api.md).

One more guard, for anyone who runs more than one Hermes profile: the adapter starts only in
a profile named `imessage`, judged by the home Hermes gives it. The author's default profile
runs a cloud model and his texting profile runs a local one, and this is what keeps
`hermes plugins enable` in the wrong profile from handing his texts to the cloud model. The
profile name is `TEXTING_PROFILE` in `handles.py`.

And guards on what a text can do. A terminal, a browser or a file tool reached by text would
act with whatever access the gateway's process has, so a text reaches two toolsets,
`imessage_shortcuts` and `memory`, and nothing else:

- The adapter reads the profile's `config.yaml` the way the gateway does (managed overlay and
  `${VAR}` expansion applied) and refuses unless the platform's saved toolsets list
  (`platform_toolsets.imessage_shortcuts`) is exactly those two, no MCP server is configured
  (Hermes merges those into every platform's toolsets), and `memory.provider` is the built-in
  store (an external provider brings its own tools in with `memory`). With no saved list
  Hermes would hand the platform every core toolset. `allowed_toolsets.py` holds this part.
- It then asks Hermes's own resolver which toolsets it turns on for the platform, and refuses
  any beyond the two: a toolset shipped in a Hermes upgrade, or another enabled plugin's, is
  turned on without appearing in any setting.
- Both run at start, which refuses to listen, and again for every text, which is answered
  `503` and never reaches the gateway: the gateway rereads `config.yaml` each turn, so a list
  widened while it runs would otherwise reach the next text.
- Every text's toolsets are pinned to the two (`toolsets_for_source`), whatever the saved
  list says by then.
- A text's slash command runs only if it is `/new`, `/reset`, `/stop`, or `/approve` or
  `/cancel` in answer to `/new`'s confirmation. Any other, `/model`, `/kanban` or a skill's
  command among them, reaches the model as words. With session control on (off by default),
  a text whose first token is `/s` is the one exception: it reaches neither the gateway nor
  either model, and goes to the plugin's own session handler, below.

Save the list with
`hermes -p imessage config set platform_toolsets.imessage_shortcuts '["imessage_shortcuts","memory"]'`.

## What a session's question can do

`imessage-questions` runs in another profile, the author's on a cloud model with a shell, so
what it is handed is kept small:

- It holds the question secret and nothing else of the texting profile's: not the Shortcut's
  secret, not a handle. `POST /imessage/question` takes that secret alone, names no recipient,
  and texts the first handle on the allow list. The other two routes refuse it. With session
  control on, the same secret also posts `POST /imessage/session`, the one way a session or a
  prompt reaches the board.
- It posts only to `127.0.0.1` or `::1`, refusing any other host before the secret is sent,
  through no proxy and following no redirect.
- With session control off (the default), only a question is texted (Hermes's `clarify`). An
  approval's command and a password prompt stay on the Mac, and nothing can be approved or
  answered by text. With it on, see below: a session switched on at the Mac, by `/text on`
  typed in it, also has its approval's command texted, and a `/s` reply can pick one of its
  question's choices, approve once (never a command Hermes's guard refused), deny or stop it;
  only `/text on words`, typed in the session, also lets a reply answer in words. A password
  prompt stays on the Mac either way.
  Only a session the gateway hosts (the CLI, the TUI, Desktop) can be switched on: the command
  refuses a chat on a messaging platform.
- A question answered at the Mac inside the delay (two minutes unless you change it) is never
  texted. A switched-on session's question and approval are posted the moment they are asked,
  with no delay, so they are texted even when you answer at the Mac a second later. One that
  is texted goes through Apple like any iMessage, so its words leave the Mac; the logs of both
  plugins hold neither the question, nor the command, nor the session's label or id.

These are limits on the plugin, not on that profile: an agent there with a shell can read
either `.env` as you can. The guard that holds against it is the one above, on what a text
can do.

## What a session command can do

Only with `IMESSAGE_SHORTCUTS_SESSION_CONTROL` on in the texting profile, which is off by
default ([session-commands.md](session-commands.md)):

- A text whose first token is `/s` is matched after the sender, secret, empty-text and
  duplicate checks, and never reaches the gateway as a turn or either model.
- It acts only on a session switched on at the Mac, and only as the board recorded it: it picks
  one of the choices a session's open question offered, approves its open command once or
  denies it, or interrupts its turn; in a session switched on with `/text on words` it can also
  answer a question with your words. It cannot send an instruction, start a session, approve
  for the session or always, reach a session that is not switched on, or change what a session
  takes. No text puts anything on the board.
- A text cannot approve a command Hermes's guard refused. Under `smart` approvals a refused
  command is put to a person as a one-time override, once or deny, and the gateway then lists
  only those two choices for it, as it does for every prompt it allows only as a single run (an
  edit, a write to a protected file). The attach names no refusal beyond that, so a text may
  approve only an approval whose choices also list `session`, checked when its text goes out
  and again on the attach that would answer it. Any other is texted as approvable only at the
  Mac: a `/s 4 yes` to it sends nothing, not even an attach, and a `/s 4 no` still denies it.
- A pick carries only the choice's number. The code that speaks to the gateway reads the
  question again from the session, in the same attach that checks it is still open, and sends
  the choice's own words as the gateway holds them, what Hermes's own clients send for a pick;
  when the session now offers another number of choices, or none with that number, nothing is
  sent. In a session switched on with `/text on` (choices only), anything else a text says to a
  question is refused before the gateway is reached, and a question that offered no choices
  waits at the Mac, so no string a text carried reaches the session.
- It reaches the session through the gateway's own client protocol, the way the CLI and the
  TUI do: a ticket from the gateway's control socket naming the session's own profile, never a
  host-wide one. The code that speaks to the gateway holds a closed list of five methods
  (attach, answer a question, lock one question of a batch, answer an approval, interrupt),
  and never answers a server request with a frame of its own. The words texted for a prompt
  are the gateway's own, read from the session when it opens, and an answer goes only to the
  prompt whose id was recorded with its number (for a batch question, its request's id and
  its question id), while the attach still shows it open. A password or secret request the
  session sends its viewers is never read or texted.
- A batch question's words reach the attach as the clarify tool's display copy, which Hermes
  redacts only while the profile's `security.redact_secrets` is on, so the listener passes
  each question and choice through Hermes's own redaction forced on, as Hermes's human-input
  hooks do for a plugin, and texts nothing when that fails.
- A text's hidden characters (control and format characters, the variation-selector
  supplement) are stripped before the command is read, so none reaches a session in an answer
  or decides how a text is parsed, and a words answer over 1,000 characters is refused whole.
- The reply says only what was confirmed: a done line needs Hermes's own answer that it took
  the action and a look at the session afterwards that agrees, and every other ending has a
  line saying what was sent, retried or unsure, never one implying it ran
  ([session-commands.md](session-commands.md#what-each-reply-confirms)). The session's report
  of how a wait ended comes from the asking profile as a bounded word, so a forged report alone
  cannot make a done line. A retry sends an answer again only to the same prompt id, which
  Hermes lets settle once, and a stop only to the same turn.
- The phone is the guard, as it is for every text. Under Hermes's `smart` approval mode a
  guardian model runs a flagged command it judges safe without asking anyone, so what a text
  answers can lead to commands no person is asked about; a person is asked only when it is
  unsure, or when it refuses one, for an override. That is why words are off unless typed for
  one session at the Mac: someone holding your unlocked phone can pick among the choices a
  switched-on session offered, and only in a session switched on with `/text on words` send it
  words, then approve the command it leads to, unless the guard refused that command. An agent
  in the asking profile with a shell could switch its own session on, with words, or post that
  a prompt opened, as it can already post a question: the answer mode, like the label, is the
  poster's word. The words it posts are never texted: the listener texts the question or
  command the session's gateway holds, as Hermes redacted it, and records that prompt's own id
  and whether it may be approved by text, so a `/s 4 yes` approves the command you read and no
  other. When the gateway shows nothing new of that kind, or more than one new thing, nothing
  is texted.
