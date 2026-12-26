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
            for uid in ("1", "2", "3"):
                (data / uid).mkdir()
                (data / uid / "user.json").write_text("{}")
            root = dict(id="r", content="Hello", author="b", authorId="2", created=42, pinned=True)
            rows = [dict(root, id="reply", parent="r"), dict(root, authorId=""), dict(root, id="old", authorId="4"),
                    dict(root, id="hidden", author="c", authorId="3")]
            (data / "comments/profile-a.jsonl").write_text("\n".join(map(json.dumps, rows)))
            (data / "comments/profile-b.json").write_text(json.dumps(dict(comments=[root])))
            out = data / "out"
            report = export(data, out, data)
            self.assertEqual(report["comments"], 3)
            self.assertEqual(report["mismatched_id"], 1)
            self.assertEqual(report["unavailable_author"], 1)
            (data / "2" / "user.json").unlink()
            missing = export(data, data / "deleted", data)
            self.assertEqual(missing["unknown_author"], 3)
            self.assertIn("profile-b.json", missing["skipped_files"])
            thread = json.loads((out / "31.json").read_text())
            self.assertFalse(thread["enabled"])
            self.assertTrue(thread["comments"]["1:mw-r"]["pinned"])
            self.assertEqual(thread["comments"]["1:mw-reply"]["parent"], "1:mw-r")
            hidden = json.loads((out / "33.json").read_text())
            self.assertFalse(hidden["enabled"])
            self.assertFalse(hidden["comments"])
            with self.assertRaises(FileExistsError):
                export(data, out, data)


if __name__ == "__main__":
    unittest.main()
