"""Registers the hooks and `/text` with Hermes, through the plugin context alone."""

from __future__ import annotations

from pathlib import Path

from gateway.platforms._shared import get_scoped_secret

from . import settings
from .asking import QuestionHooks
from .event_worker import SerialWorker
from .session_hooks import SessionHooks
from .switched_on import SwitchedOnSessions
from .text_command import TextCommand
from .waiting import WaitingQuestions

COMMAND_ARGUMENTS_HINT = "[on|on words|off]"
COMMAND_DESCRIPTION = ("Text this session's questions and approvals to your phone: /text on (a text picks a choice), "
                       "/text on words (or answers in words), /text off, or /text")
COMMAND_NAME = "text"
HOOK_REQUEST = "on_human_input_request"
HOOK_RESOLVED = "on_human_input_resolved"
HOOK_SESSION_END = "on_session_finalize"


def register_hooks(ctx) -> None:
    """Register the three hooks and `/text`, reading the secret and the settings from the plugin's profile.

    A session is labelled by its workspace folder's name, which says which of several
    sessions is asking without putting a path in a text. Its profile is the one Hermes scopes
    the command to (`ctx.profile_name`), `default` for the root profile.
    """

    def read_settings() -> settings.AskingSettings:
        return settings.read_settings(ctx.get_config, get_scoped_secret(settings.ENV_SECRET, ""))

    def session_label() -> str:
        return Path(ctx.session_cwd()).name

    switched_on = SwitchedOnSessions()
    waiting = WaitingQuestions()
    hooks = SessionHooks(
        questions=QuestionHooks(read_settings=read_settings, session_label=session_label, waiting=waiting),
        switched_on=switched_on,
        worker=SerialWorker())
    command = TextCommand(profile_name=lambda: ctx.profile_name, read_settings=read_settings,
                          session_label=session_label, switched_on=switched_on)
    ctx.register_hook(HOOK_REQUEST, hooks.on_human_input_request)
    ctx.register_hook(HOOK_RESOLVED, hooks.on_human_input_resolved)
    ctx.register_hook(HOOK_SESSION_END, hooks.on_session_finalize)
    ctx.register_command(COMMAND_NAME, command.handle, description=COMMAND_DESCRIPTION,
                         args_hint=COMMAND_ARGUMENTS_HINT)
    ctx.on_unload(hooks.unload)
    ctx.on_unload(waiting.forget_all)
