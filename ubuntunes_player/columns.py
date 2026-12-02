"""Stable song-column identities, widths and order, independent of row contents."""
from copy import deepcopy


DEFAULT_LAYOUT = {
    "order": ["marks", "title", "artist", "album", "duration"],
    "widths": {"marks": 52, "title": 260, "artist": 180, "album": 240, "duration": 76},
}
MIN_WIDTHS = {"marks": 42, "title": 80, "artist": 80, "album": 80, "duration": 42}


def normalize_layout(value):
    if not isinstance(value, dict):
        raise ValueError("column_layout must contain an object with order and widths.")
    order = value.get("order", DEFAULT_LAYOUT["order"])
    widths = value.get("widths", {})
    if (not isinstance(order, list) or any(not isinstance(key, str) for key in order)
            or len(order) != len(set(order)) or not isinstance(widths, dict)):
        raise ValueError("Column order must list unique column names; widths must be an object.")
    result = deepcopy(DEFAULT_LAYOUT)
    result["order"] = [key for key in order if key in MIN_WIDTHS]
    result["order"] += [key for key in MIN_WIDTHS if key not in result["order"]]
    for key, width in widths.items():
        if key not in MIN_WIDTHS:
            continue
        if type(width) is not int or not MIN_WIDTHS[key] <= width <= 4096:
            raise ValueError(f"Column {key} width must be between {MIN_WIDTHS[key]} and 4096 pixels.")
        result["widths"][key] = width
    return result


class ColumnLayout:
    def __init__(self, tree, columns, spacer, changed):
        self.tree, self.columns, self.spacer, self.changed = tree, columns, spacer, changed
        self.restoring = False
        for column in columns.values():
            column.connect("notify::fixed-width", self.capture)
        tree.connect("columns-changed", self.capture)

    def snapshot(self):
        identities = {column: key for key, column in self.columns.items()}
        return {"order": [identities[column] for column in self.tree.get_columns() if column in identities],
                "widths": {key: min(4096, max(MIN_WIDTHS[key], column.get_fixed_width()))
                           for key, column in self.columns.items()}}

    def apply(self, layout):
        layout = normalize_layout(layout)
        self.restoring = True
        try:
            previous = None
            for key in layout["order"]:
                column = self.columns[key]
                column.set_fixed_width(layout["widths"][key])
                self.tree.move_column_after(column, previous)
                previous = column
            self.tree.move_column_after(self.spacer, previous)
        finally:
            self.restoring = False

    def capture(self, *_):
        if self.restoring:
            return
        # A flexible, unlabelled spacer receives spare window space. User-sized
        # columns keep their requested widths even when the window grows.
        self.restoring = True
        try:
            ordered = [c for c in self.tree.get_columns() if c is not self.spacer]
            if ordered:
                self.tree.move_column_after(self.spacer, ordered[-1])
        finally:
            self.restoring = False
        self.changed(normalize_layout(self.snapshot()))
