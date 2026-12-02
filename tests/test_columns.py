import unittest

from ubuntunes_player.columns import ColumnLayout, DEFAULT_LAYOUT, normalize_layout


class Column:
    def __init__(self, width=80):
        self.width, self.handlers = width, []
    def connect(self, signal, callback):
        self.handlers.append(callback)
    def set_fixed_width(self, width):
        self.width = width
        for handler in self.handlers:
            handler(self)
    def get_fixed_width(self):
        return self.width


class Tree:
    def __init__(self, columns):
        self.columns, self.handlers = list(columns), []
    def get_columns(self):
        return list(self.columns)
    def connect(self, signal, callback):
        self.handlers.append(callback)
    def move_column_after(self, column, previous):
        self.columns.remove(column)
        self.columns.insert(self.columns.index(previous)+1 if previous else 0, column)
        for handler in self.handlers:
            handler(self)


class ColumnLayoutTests(unittest.TestCase):
    def test_resize_and_reorder_survive_restoring_on_another_tree(self):
        columns = {key: Column(width) for key, width in DEFAULT_LAYOUT["widths"].items()}
        spacer = Column()
        tree, saved = Tree([*columns.values(), spacer]), []
        layout = ColumnLayout(tree, columns, spacer, saved.append)
        layout.apply(DEFAULT_LAYOUT)
        self.assertEqual(saved, [], "Restoring a layout must not overwrite saved user choices")
        columns["artist"].set_fixed_width(530)
        tree.move_column_after(columns["album"], None)
        expected = saved[-1]
        self.assertEqual(expected["widths"]["artist"], 530)
        self.assertEqual(expected["order"][0], "album")
        self.assertIs(tree.get_columns()[-1], spacer)
        restored = {key: Column() for key in columns}
        other_spacer = Column()
        other = Tree([*restored.values(), other_spacer])
        manager = ColumnLayout(other, restored, other_spacer, lambda _: self.fail("Restore triggered a save"))
        manager.apply(expected)
        self.assertEqual(manager.snapshot(), expected)

    def test_missing_columns_get_defaults_and_malformed_widths_are_rejected(self):
        restored = normalize_layout({"order": ["album"], "widths": {"album": 650}})
        self.assertEqual(restored["order"][0], "album")
        self.assertEqual(set(restored["order"]), set(DEFAULT_LAYOUT["order"]))
        self.assertEqual(restored["widths"]["title"], DEFAULT_LAYOUT["widths"]["title"])
        for value in ({"order": ["title", "title"]}, {"widths": {"title": True}}, {"widths": {"album": 0}},
                      {"widths": {"artist": 5000}}, {"order": "album"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_layout(value)
