import json
import tempfile
import unittest
from pathlib import Path

from export_profile_comments import export


class ExportTests(unittest.TestCase):
    def snapshot(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        (data / "users").mkdir()
        (data / "comments").mkdir()
        profiles = {
            "legacy": {"userId": ""}, "adult": {"minor": False, "userId": None}, "teen": {"minor": True},
            "optin": {"minor": True, "commentsOff": False}, "optout": {"commentsOff": True},
            "hidden": {"commentsOff": False}, "changed": {"commentsOff": False},
            "wrong": {"userId": "someone-else"}, "student~class": {}, "duplicate": {"userId": ""},
        }
        for name, fields in profiles.items():
            (data / "users" / (name + ".json")).write_text(json.dumps(dict(username=name, **fields)))
            (data / name).mkdir()
            (data / name / "user.json").write_text("{}")
        identities = {name: name for name in profiles}
        identities["another-id"] = "Duplicate"
        (data / "userids.json").write_text(json.dumps({"users": identities}))
        (data / "bans.json").write_text('{"bans":{"hidden":{}}}')
        row = dict(id="old", content="Original", author="adult", created=42)
        (data / "comments/profile-legacy.jsonl").write_text(json.dumps(row))
        return data

    def thread(self, directory, owner):
        return directory / (owner.encode().hex() + ".json")

    def test_export_carries_effective_settings_even_without_comments(self):
        data = self.snapshot()
        out = data / "out"
        export(data, out, data)
        for name in ("legacy", "adult", "optin"):
            self.assertIs(json.loads(self.thread(out, name).read_text())["enabled"], True)
        for name in ("teen", "hidden", "optout"):
            self.assertIs(json.loads(self.thread(out, name).read_text())["enabled"], False)
        for name in ("wrong", "student~class", "duplicate"):
            self.assertFalse(self.thread(out, name).exists())

    def test_repair_only_fills_missing_enabled_settings(self):
        data = self.snapshot()
        current = data / "current"
        current.mkdir()
        rows = {"new": {"text": "Keep the edited comment"}}
        for owner, fields in (("legacy", {}), ("changed", {"enabled": False}),
                              ("teen", {"enabled": True}), ("other", {})):
            self.thread(current, owner).write_text(json.dumps(dict(owner=owner, comments=rows, **fields)))
        before = {p.name: p.read_bytes() for p in current.iterdir()}
        out = data / "out"
        report = export(data, out, data, repair_from=current)
        self.assertEqual(report["restored"], 3)
        self.assertEqual(before, {p.name: p.read_bytes() for p in current.iterdir()})
        for name in ("legacy", "adult", "optin"):
            thread = json.loads(self.thread(out, name).read_text())
            self.assertIs(thread["enabled"], True)
            self.assertEqual(thread["comments"], rows if name == "legacy" else {})
        for name in ("changed", "teen", "other"):
            self.assertEqual(self.thread(out, name).read_bytes(), self.thread(current, name).read_bytes())
        for name in ("optout", "hidden", "wrong", "student~class", "duplicate"):
            self.assertFalse(self.thread(out, name).exists())
        self.assertEqual(export(data, data / "again", data, repair_from=out)["restored"], 0)
        with self.assertRaises(FileExistsError):
            export(data, current, data, repair_from=current)
        self.thread(current, "legacy").write_text('{"owner":"wrong","comments":{}}')
        with self.assertRaises(ValueError):
            export(data, data / "bad", data, repair_from=current)
        self.assertFalse((data / "bad").exists())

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
