from textual.widgets import OptionList


class SafeOptionList(OptionList):
    """OptionList that survives being laid out with zero available width.

    Textual computes wrapped content heights via rich's ``divide_line``,
    which raises ``ValueError: range() arg 3 must not be zero`` when the
    available width is zero (e.g. while a collapsed parent container is
    measured). Treat that case as zero-height instead of crashing.
    """

    def get_content_height(self, container, viewport, width) -> int:
        padding = self.get_component_styles("option-list--option").padding.width
        if width <= padding:
            return 0
        return super().get_content_height(container, viewport, width)
