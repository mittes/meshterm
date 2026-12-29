from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Collapsible


class SectionCollapsible(Collapsible):
    """Collapsible that renders an extra widget row next to its title.

    Plain Collapsible only allows content below the title; this subclass
    puts `header` widgets on the same line as the title itself.
    """

    def __init__(self, *children, header=None, **kwargs):
        super().__init__(*children, **kwargs)
        if header is None:
            header = []
        elif not isinstance(header, (list, tuple)):
            header = [header]
        self._header = list(header)

    def compose(self) -> ComposeResult:
        with Horizontal(classes="rep_header_row"):
            yield self._title
            yield from self._header
        with self.Contents():
            yield from self._contents_list
