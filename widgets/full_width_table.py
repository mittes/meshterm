from __future__ import annotations

from rich.text import TextType
from textual.events import Resize
from textual.geometry import Size
from textual.widgets import DataTable
from textual.widgets.data_table import ColumnKey


class FullWidthDataTable(DataTable):
    """A DataTable that keeps explicit integer-width columns fixed
    and stretches flexible (width=None) columns to fill 100% width."""

    DEFAULT_CSS = """
    FullWidthDataTable {
        width: 100%;
    }
    """

    def __init__(self, *args, flex_weights: list[float] | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._fixed_widths: dict[ColumnKey, int] = {}
        self.flex_weights = flex_weights

    def add_column(
        self,
        label: TextType,
        *,
        width: int | None = None,
        key: str | None = None,
        default: str | None = None,
    ) -> ColumnKey:
        col_key = super().add_column(label, width=width, key=key, default=default)
        if width is not None:
            self._fixed_widths[col_key] = width
        # Columns added after the last resize (e.g. when the table is
        # re-rendered with new data) would otherwise stay content-sized
        # until the widget is resized again; stretch them immediately.
        self.recalculate_widths()
        return col_key

    def clear(self, columns: bool = False) -> FullWidthDataTable:
        if columns:
            self._fixed_widths.clear()
        return super().clear(columns=columns)

    def on_resize(self, event: Resize) -> None:
        self.recalculate_widths()

    def watch_show_vertical_scrollbar(self, show: bool) -> None:
        # The scrollbar eats 2 cells of the inner width without emitting a
        # Resize event, so recalculate column widths when it appears or
        # disappears — otherwise the columns overflow and a (stuck)
        # horizontal scrollbar shows up.
        self.recalculate_widths()

    def recalculate_widths(self) -> None:
        columns = list(self.columns.values())
        if not columns or self.size.width <= 0:
            return

        # 1. Subtract padding and optional vertical scrollbar overhead
        padding_overhead = len(columns) * (self.cell_padding * 2)
        scrollbar_overhead = 2 if self.show_vertical_scrollbar else 0
        usable_width = max(0, self.size.width - padding_overhead - scrollbar_overhead)

        # 2. Subtract fixed column widths
        fixed_total = sum(self._fixed_widths.values())
        remaining_width = max(0, usable_width - fixed_total)

        flex_cols = [c for c in columns if c.key not in self._fixed_widths]
        if not flex_cols:
            return

        # 3. Use custom weights if provided, otherwise split equally
        if self.flex_weights and len(self.flex_weights) == len(flex_cols):
            total_w = sum(self.flex_weights)
            weights = [w / total_w for w in self.flex_weights]
        else:
            weights = [1 / len(flex_cols)] * len(flex_cols)

        for col, weight in zip(flex_cols, weights, strict=True):
            col.auto_width = False
            col.width = max(1, int(remaining_width * weight))

        # 4. Assign leftover rounding pixels to the last flexible column
        allocated = sum(col.width for col in flex_cols)
        flex_cols[-1].width += max(0, remaining_width - allocated)

        # 5. Propagate the new column widths to the scrollable virtual size.
        #    DataTable only recomputes virtual_size when rows/columns are
        #    added or removed, so without this the horizontal scrollbar
        #    stays stuck at the width computed during the last data load.
        new_width = sum(
            col.get_render_width(self) for col in columns
        ) + self._row_label_column_width
        if new_width != self.virtual_size.width:
            self.virtual_size = Size(new_width, self.virtual_size.height)

        self.refresh()
