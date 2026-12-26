import json
import tempfile
import unittest
from pathlib import Path

from export_profile_comments import export


class ExportTests(unittest.TestCase):
    def test_threads(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            for name in ("users", "comments"):
                (data / name).mkdir()
            for name in ("a", "b", "c"):
                (data / "users" / (name + ".json")).write_text(json.dumps(dict(username=name, commentsOff=name == "a")))
            (data / "userids.json").write_text('{"users":{"1":"a","2":"b","3":"c"}}')
            (data / "shadowbans.json").write_text('{"users":{"c":{}}}')
            root = dict(id="r", content="Hello", author="b", authorId="2", created=42, pinned=True)
            rows = [dict(root, id="reply", parent="r"), root, dict(root, id="old", authorId="4"),
                    dict(root, id="hidden", author="c", authorId="3")]
            (data / "comments/profile-a.jsonl").write_text("\n".join(map(json.dumps, rows)))
            (data / "comments/profile-b.json").write_text(json.dumps(dict(comments=[root])))
            out = data / "out"
            self.assertEqual(export(data, out)["comments"], 3)
            thread = json.loads((out / "31.json").read_text())
            self.assertFalse(thread["enabled"])
            self.assertTrue(thread["comments"]["1:mw-r"]["pinned"])
            self.assertEqual(thread["comments"]["1:mw-reply"]["parent"], "1:mw-r")
            hidden = json.loads((out / "33.json").read_text())
            self.assertFalse(hidden["enabled"])
            self.assertFalse(hidden["comments"])
            with self.assertRaises(FileExistsError):
                export(data, out)


if __name__ == "__main__":
    unittest.main()
