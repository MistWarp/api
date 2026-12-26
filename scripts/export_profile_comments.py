import argparse
import json
import os
import tempfile
from collections import Counter
from pathlib import Path


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


def export(data, output, userdata):
    current = {entry.name for entry in userdata.iterdir() if (entry / "user.json").is_file()}
    if not current:
        raise ValueError("No Rotur user files found")
    identities = read(data / "userids.json")["users"]
    names = Counter(name.lower() for name in identities.values())
    banned = read(data / "bans.json").get("bans", {})
    shadows = read(data / "shadowbans.json").get("users", {})
    hidden = set(banned) | set(shadows)
    hidden_ids = {str(entry.get("userId")) for entry in shadows.values() if isinstance(entry, dict)}
    profiles = {}
    blocks = {}
    for path in (data / "users").glob("*.json"):
        profile = read(path)
        name = path.stem.lower()
        if name != profile.get("username", "").lower() or "~" in name:
            continue
        profiles[name] = profile
        blocks[name] = {s.lower() for s in read(data / "safety" / path.name).get("blocked", [])}
    accounts = {name.lower(): uid for uid, name in identities.items()
                if uid in current and ":" not in uid and names[name.lower()] == 1
                and name.lower() in profiles and profiles[name.lower()].get("userId", uid) == uid}
    if output.exists():
        raise FileExistsError(output)
    counts = Counter()
    skipped = []
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "profile_comments"
        stage.mkdir(mode=0o700)
        for name, owner in accounts.items():
            base = data / "comments" / ("profile-" + name)
            lines = Path(str(base) + ".jsonl")
            rows = ([json.loads(line) for line in lines.read_text().splitlines() if line.strip()]
                    if lines.exists() else read(Path(str(base) + ".json")).get("comments", []))
            off = profiles[name].get("commentsOff")
            if name in hidden or owner in hidden_ids:
                counts["unavailable_owner"] += len(rows)
                skipped.append(dict(file=lines.name if lines.exists() else base.name + ".json", reason="unavailable_owner", rows=len(rows)))
                rows = []
                off = True
            if not rows and off is None:
                continue
            comments = {}
            prefix = owner + ":mw-"
            for row in sorted(rows, key=lambda r: bool(r.get("parent"))):
                author_name = row["author"].lower()
                author = accounts.get(author_name)
                parent = prefix + str(row["parent"]) if row.get("parent") else ""
                text = row["content"].strip()
                reason = None
                if not author:
                    reason = "unknown_author"
                elif row.get("authorId") and author != row["authorId"]:
                    reason = "mismatched_id"
                elif author_name in hidden or author in hidden_ids:
                    reason = "unavailable_author"
                elif name in blocks[author_name] or author_name in blocks[name]:
                    reason = "blocked"
                elif not text or len(text) > 1000:
                    reason = "invalid_length"
                elif parent and (parent not in comments or comments[parent]["parent"]):
                    reason = "missing_parent"
                if reason:
                    counts[reason] += 1
                    skipped.append(dict(file=lines.name if lines.exists() else base.name + ".json", id=row["id"], reason=reason))
                    continue
                key = prefix + str(row["id"])
                if key in comments:
                    raise ValueError("Duplicate comment ID")
                comments[key] = dict(id=key, owner=owner, author=author, text=text,
                                     created=int(row["created"]), edited=int(row.get("edited") or 0),
                                     pinned=bool(row.get("pinned")) and not parent, parent=parent)
            thread = dict(owner=owner, comments=comments)
            if isinstance(off, bool):
                thread["enabled"] = not off
            elif profiles[name].get("minor"):
                thread["enabled"] = False
            path = stage / (owner.encode().hex() + ".json")
            with path.open("x") as f:
                os.fchmod(f.fileno(), 0o600)
                json.dump(thread, f)
            counts["threads"] += 1
            counts["comments"] += len(comments)
        files = [path.name for path in (data / "comments").glob("profile-*.json*") if path.stem[8:] not in accounts]
        if not accounts:
            raise ValueError("No matching Rotur accounts found")
        stage.rename(output)
    return dict(counts, skipped_files=files, skipped_rows=skipped)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Convert a stopped MistWarp data snapshot to a new Rotur profile_comments directory before first startup.")
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("userdata", type=Path, help="Current Rotur USERDATA_PATH on the stopped target")
    args = parser.parse_args()
    print(json.dumps(export(args.data, args.output, args.userdata)))
