"""Menu and actions for madeporn."""

from bot.source_menus.common import build_standard_home, resolve_standard_action

SITE = "madeporn"


def build_home(context):
    return build_standard_home(context)


def resolve_action(action, context):
    return resolve_standard_action(action, context)
