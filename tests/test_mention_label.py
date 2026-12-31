"""Test: clicking a sender name in chat messages inserts "@[Name]" into
the chat input (MentionLabel / channel_message)."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from textual.app import App, ComposeResult
from textual.containers import VerticalScroll
from textual.widget import Widget
from textual.widgets import Input, Label

from screens.chat.formatting import MentionLabel, channel_message


def test_channel_message():
    """channel_message splits "Name: text" into a MentionLabel; no
    colon-prefix falls back to a plain Label."""
    m = channel_message("Bob: hey there")
    assert isinstance(m, MentionLabel)
    assert m.mention_name == "Bob"
    assert str(m.render()) == "Bob\n hey there"

    # Newlines are not part of the name (multi-line messages keep their
    # first line as the name only up to the first colon on that line).
    m = channel_message("Multi\nline: text")
    assert isinstance(m, Label)
    assert not isinstance(m, MentionLabel)

    # Empty text after the colon.
    m = channel_message("Ann:")
    assert isinstance(m, MentionLabel)
    assert m.mention_name == "Ann"
    assert str(m.render()) == "Ann\n"

    # Names with brackets/quotes must not break the markup.
    m = MentionLabel("Odd [name]", " hi")
    assert m.mention_name == "Odd [name]"
    assert str(m.render()) == "Odd [name]\n hi"

    # Uppercase @[Name] mentions must keep the name visible (Textual's
    # markup.escape only escapes lowercase tag starts).
    m = channel_message("HAL: @[DK-2880-Holle] Modtaget")
    assert str(m.render()) == "HAL\n @[DK-2880-Holle] Modtaget"

    # Hop count (path_len) shows after the name in parentheses, and is
    # hidden together with the name header on grouped follow-ups.
    m = channel_message("Bob: hey", hops=3)
    assert str(m.render()) == "Bob (3)\n hey"
    m.hide_sender()
    assert str(m.render()) == " hey"

    # Scope shows after the hop count unless it is "*" (no specific scope).
    m = channel_message("Bob: hey", hops=3, scope="#EU")
    assert str(m.render()) == "Bob (3) (#EU)\n hey"
    assert str(channel_message("Bob: hey", scope="#EU").render()) == "Bob (#EU)\n hey"
    assert str(channel_message("Bob: hey", scope="*").render()) == "Bob\n hey"
    assert str(channel_message("Bob: hey", hops=2, scope="*").render()) == "Bob (2)\n hey"

    print("OK  channel_message / MentionLabel rendering")


class ChatApp(App):
    """Minimal app mirroring the chat layout: a chat widget with an
    #input and message labels mounted inside a #messages scroll."""

    def __init__(self):
        super().__init__()
        self.inserted = []

    def compose(self) -> ComposeResult:
        class ChatWidget(Widget):
            def compose(self) -> ComposeResult:
                with VerticalScroll(id="messages"):
                    yield MentionLabel("Bob", " hello")
                yield Input(placeholder="Message", id="input")

        yield ChatWidget()


async def test_action_mention():
    """action_mention inserts "@[Name]" at the cursor of the nearest
    #input and focuses it."""
    app = ChatApp()
    async with app.run_test() as pilot:
        await pilot.pause()

        label = app.query_one(MentionLabel)
        label.action_mention()
        await pilot.pause()

        await pilot.pause()

        chat_input = app.query_one("#input", Input)
        assert chat_input.value == "@[Bob]", chat_input.value
        assert app.focused is chat_input
        # The inserted mention must not be selected: typing would then
        # replace it. focus() selects the whole value, so action_mention
        # has to collapse the selection again.
        assert chat_input.selection.start == chat_input.selection.end, chat_input.selection
        await pilot.press("x")
        assert chat_input.value == "@[Bob]x", chat_input.value

    print("OK  action_mention inserts @[Name] and focuses input")


async def test_click_on_name():
    """Clicking the bold name region triggers the mention action."""
    app = ChatApp()
    async with app.run_test() as pilot:
        await pilot.pause()

        label = app.query_one(MentionLabel)
        # Click the first character of the rendered label (the name).
        await pilot.click(label, offset=(0, 0))
        await pilot.pause()

        chat_input = app.query_one("#input", Input)
        assert chat_input.value == "@[Bob]", chat_input.value

    print("OK  click on name inserts @[Name]")


async def main():
    test_channel_message()
    await test_action_mention()
    await test_click_on_name()
    print("ALL OK — name-click mentions")
    sys.exit(0)


asyncio.run(main())
