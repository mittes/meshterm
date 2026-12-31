"""Formatting helpers for chat messages."""

from __future__ import annotations

import re

from textual.content import Content
from textual.css.query import NoMatches
from textual.markup import escape
from textual.widgets import Input, Label

# "Name: message" — everything up to the first colon is the sender name.
_NAME_RE = re.compile(r"^([^:\n]+:)")


class MentionLabel(Label):
    """A channel message label whose sender name is clickable.

    Clicking the name inserts ``@[Name]`` into the chat input. Only
    channel chat uses this; contact chat renders plain labels.
    """

    def __init__(self, name: str, body: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self.mention_name = name
        header = Content.from_markup(f"[b][@click=mention]{escape(name)}[/][/b]\n")
        self.update(header.append(Content(body)))

    def action_mention(self) -> None:
        node = self
        while node is not None:
            try:
                chat_input = node.query_one("#input", Input)
            except NoMatches:
                node = node.parent
                continue
            chat_input.insert_text_at_cursor(f"@[{self.mention_name}]")
            chat_input.focus()
            return


def channel_message(text: str, **kwargs) -> Label:
    """Build a label for a channel message ("Name: message").

    Makes the sender name clickable; messages without a ``Name:`` prefix
    fall back to a plain Label.
    """
    match = _NAME_RE.match(text)
    if match is None:
        return Label(text, markup=False, **kwargs)
    return MentionLabel(match.group(1)[:-1], text[match.end() :], **kwargs)


def contact_message(name: str, text: str, **kwargs) -> Label:
    """Build a label for an incoming contact message (bold name + text)."""
    header = Content.from_markup(f"[b]{escape(name)}[/b]\n")
    return Label(header.append(Content(f" {text}")), **kwargs)
