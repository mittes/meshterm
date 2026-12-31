"""Formatting helpers for chat messages."""

from __future__ import annotations

import re

from textual.content import Content
from textual.css.query import NoMatches
from textual.markup import escape
from textual.widgets import Input, Label

# "Name: message" — everything up to the first colon is the sender name.
_NAME_RE = re.compile(r"^([^:\n]+:)")

# Style for our own display name when it appears in a message body.
MENTION_STYLE = "bold #39FF14"


def _highlight(content: Content, name: str) -> Content:
    """Style every case-insensitive occurrence of ``name`` in ``content``."""
    if name and name.lower() in content.plain.lower():
        pattern = re.compile(re.escape(name), re.IGNORECASE)
        return content.highlight_regex(pattern, style=MENTION_STYLE)
    return content


class SenderLabel(Label):
    """Incoming chat message: bold sender name above the body.

    ``hide_sender()`` drops the name header, used when the message
    directly follows another one from the same sender.
    """

    def __init__(self, name: str, body: Content, **kwargs) -> None:
        super().__init__(**kwargs)
        self.sender = name
        self._name = name
        self._body = body
        self.update(self._content(with_name=True))

    def _content(self, with_name: bool) -> Content:
        if not with_name:
            return self._body
        return Content.from_markup(f"[b]{escape(self._name)}[/b]\n").append(self._body)

    def hide_sender(self) -> None:
        self.update(self._content(with_name=False))


class MentionLabel(SenderLabel):
    """A channel message label whose sender name is clickable.

    Clicking the name inserts ``@[Name]`` into the chat input. Only
    channel chat uses this; contact chat renders plain labels.
    """

    def __init__(
        self,
        name: str,
        body: str = "",
        highlight: str = "",
        hops: int | None = None,
        scope: str | None = None,
        **kwargs,
    ) -> None:
        # set before super(): SenderLabel renders the header immediately
        self._hops = hops
        self._scope = scope
        super().__init__(name, _highlight(Content(body), highlight), **kwargs)
        self.mention_name = name

    def _content(self, with_name: bool) -> Content:
        if not with_name:
            return self._body
        meta = f" ({self._hops})" if self._hops is not None else ""
        if self._scope and self._scope != "*":
            meta += f" ({self._scope})"
        header = Content.from_markup(f"[b][@click=mention]{escape(self._name)}[/]{meta}[/b]\n")
        return header.append(self._body)

    def action_mention(self) -> None:
        node = self
        while node is not None:
            try:
                chat_input = node.query_one("#input", Input)
            except NoMatches:
                node = node.parent
                continue
            mention = f"@[{self.mention_name}]"
            pos = chat_input.cursor_position
            chat_input.insert_text_at_cursor(mention)
            chat_input.focus()

            # focus() is deferred and selects the whole value on focus
            # (select_on_focus); collapse the selection to just after the
            # mention once that has been processed, so typing appends
            # instead of replacing it.
            def place_cursor(
                chat_input=chat_input,
                pos=pos,
                mention=mention,  # noqa: B008
            ) -> None:
                chat_input.cursor_position = pos + len(mention)

            chat_input.call_after_refresh(place_cursor)
            return


def channel_message(
    text: str, highlight: str = "", hops: int | None = None, scope: str | None = None, **kwargs
) -> Label:
    """Build a label for a channel message ("Name: message").

    Makes the sender name clickable; messages without a ``Name:`` prefix
    fall back to a plain Label. ``highlight`` (our own display name) is
    styled wherever it occurs in the message body. ``hops`` (path length
    the message traveled) and ``scope`` are shown after the name in
    parentheses; a ``*`` scope means "no specific scope" and is hidden.
    """
    match = _NAME_RE.match(text)
    if match is None:
        return Label(_highlight(Content(text), highlight), markup=False, classes="chat_msg", **kwargs)
    name = match.group(1)[:-1]
    return MentionLabel(
        name, text[match.end() :], highlight=highlight, hops=hops, scope=scope, classes="chat_msg", **kwargs
    )


def contact_message(name: str, text: str, highlight: str = "", **kwargs) -> Label:
    """Build a label for an incoming contact message (bold name + text)."""
    body = _highlight(Content(f" {text}"), highlight)
    return SenderLabel(name, body, classes="chat_msg", **kwargs)
