"""Message labels with a clickable sender name.

Clicking the bold sender name of a message inserts ``@Name: `` into the
chat input of the screen the message belongs to (channel or DM chat).
"""

import re

from textual.css.query import NoMatches
from textual.markup import escape
from textual.widgets import Input, Label

# "Name: message" — everything up to the first colon is the sender name.
# Same pattern the channel chat used for bolding the name.
_NAME_RE = re.compile(r"^([^:\n]+:)")


class MentionLabel(Label):
    """A message label whose sender name is a clickable mention.

    The name is rendered with a fixed ``[@click=mention]`` tag that
    carries no name, so sender names containing brackets or quotes can
    not break the markup. The name itself lives in `mention_name` and is
    inserted into the chat input when the name is clicked. The span
    closes right after the colon, so only the name region is clickable.
    """

    def __init__(self, name: str, body: str = "", **kwargs) -> None:
        """name: sender name without the colon.

        body: the text following "Name:" (include a leading space if one
        should be shown between the name and the message).
        """
        super().__init__(**kwargs)
        self.mention_name = name
        self.update(f"[b][@click=mention]{escape(name)}[/][/b]\n{body}")

    def action_mention(self) -> None:
        """Insert ``@Name: `` into the chat input this message belongs to.

        The message lives inside a chat widget (Channel_chat /
        Contact_chat) which is not a Screen, so the action walks up the
        ancestor chain until it finds the widget owning ``#input``.
        """
        node = self
        while node is not None:
            try:
                chat_input = node.query_one("#input", Input)
            except NoMatches:
                node = node.parent
                continue
            chat_input.insert_text_at_cursor(f"@[{self.mention_name}]: ")
            chat_input.focus()
            return


def channel_message(text: str, **kwargs) -> Label:
    """Label for a channel message ("Name: message").

    Bolds the sender name and makes it clickable; messages without a
    "Name:" prefix fall back to a plain Label.
    """
    match = _NAME_RE.match(text)
    if match is None:
        return Label(text, **kwargs)
    return MentionLabel(match.group(1)[:-1], text[match.end() :], **kwargs)
