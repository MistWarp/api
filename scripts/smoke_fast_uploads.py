import concurrent.futures
import hashlib
import io
import json
import os
import random
import zipfile
import zlib

from smoke_history_references import References, sound


def leave_out(body, items, worktree=()):
    output = io.BytesIO()
    listed = {}
    for name, content in items:
        oid = hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()
        listed[".git/objects/%s/%s" % (oid[:2], oid[2:])] = {"asset": name, "oid": oid, "size": len(content), "object": True, "paths": []}
    by_content = {content: name for name, content in items}
    with zipfile.ZipFile(io.BytesIO(body)) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for entry in source.namelist():
            content = source.read(entry)
            if entry in worktree and content in by_content:
                next(item for item in listed.values() if item["asset"] == by_content[content])["paths"].append(entry)
            elif entry not in listed:
                target.writestr(entry, content)
        target.writestr(".git/mistwarp-assets.json", json.dumps({"version": 1, "files": list(listed.values())}))
    return output.getvalue()


class FastUploads(References):
    def save_without(self, project_id, files, known, left_out, bring=(), worktree=None):
        history = self.history(project_id, "sam")
        tree = history.tree_of(history.head())
        for name, content in files.items():
            tree = history.tree_with(tree, name, content)
        head = history.commit(tree, [history.head()], "Change " + ", ".join(sorted(files)))
        manifest = dict(history.metadata(head, False), worktree=worktree is not None)
        full = history.archive(head, False, {"worktree": worktree is not None}, worktree)
        body = leave_out(full, left_out, worktree or ())
        status, answer, _ = self.server.form("/v1/projects/%s/upload" % project_id, "sam", {"git": json.dumps(manifest)}, {"project": self.sb3(known, bring), "workspace": body})
        saved = status == 200 and self.intact(project_id, "sam") and self.history(project_id, "sam").head() == head
        if saved:
            self.expected[project_id] = {name: zlib.decompress(content) for name, content in dict(history.objects, **history.added).items()}
            saved = self.intact(project_id, "sam")
        return saved, status, answer, len(full), len(body)

    def staged(self, project_id, kind, data, size, order):
        path = "/v1/projects/%s/upload-parts" % project_id
        chunks = (len(data) + size - 1) // size
        started = self.server.call("POST", path, "sam", {"kind": kind, "name": "", "size": len(data), "chunks": chunks})[1]
        send = lambda index: self.server.form("%s/%s/chunk" % (path, started["token"]), "sam", {"index": str(index)}, {"chunk": data[index * size:(index + 1) * size]})[0]
        indexes = list(range(chunks))
        random.Random(order).shuffle(indexes)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            sent = list(pool.map(send, indexes + indexes[:2]))
        done = self.server.call("POST", "%s/%s/complete" % (path, started["token"]), "sam", {})[0]
        return started, sent, done


def fast_upload_checks(smoke, binary, keep, r2=False):
    run = FastUploads(smoke, binary, keep, r2, None)
    checks = {}
    try:
        old, new, other = sound("old upload"), sound("new upload"), sound("nowhere")
        checks["a new project is told so at once"] = "historyAssets" in run.server.call("POST", "/v1/projects", "sam", {"title": "New"})[1].get("uploadFeatures", [])
        project_id = run.create("sam", "Fast uploads", [old])
        details = run.server.call("GET", "/v1/projects/" + project_id, "sam")[1]
        checks["the editor is told files can be left out"] = "historyAssets" in (details.get("uploadFeatures") or (details.get("project") or {}).get("uploadFeatures") or [])
        saved, _, _, full, sent = run.save_without(project_id, {"old.wav": old[1], "new.wav": new[1]}, [old[0], new[0]], [old, new], [new])
        checks["a history without its stored files is saved whole"] = saved and run.points_at(project_id, old, new)
        checks["and is much smaller to send"] = full - sent > len(old[1]) + len(new[1])
        checks["uncommitted files can be left out"] = run.save_without(project_id, {"notes.txt": b"more"}, [old[0], new[0]], [old, new], worktree={"loose.wav": new[1], "notes.txt": b"more"})[0] and run.history(project_id, "sam").entries.get("loose.wav") == new[1]
        head = run.history(project_id, "sam").head()
        saved, status, answer, _, _ = run.save_without(project_id, {"other.wav": other[1]}, [old[0], new[0]], [other])
        checks["a file the server lacks is asked for"] = not saved and status == 409 and answer.get("code") == "worktree_assets_unavailable" and run.history(project_id, "sam").head() == head
        forged = (old[0], other[1])
        saved, status, _, _, _ = run.save_without(project_id, {"other.wav": other[1]}, [old[0], new[0]], [forged])
        checks["a name with other content is refused"] = not saved and status == 409 and run.history(project_id, "sam").head() == head

        tricks = {
            "nothing": dict(asset=old[0], size=len(old[1]), object=False, paths=[]),
            "wrong size": dict(asset=old[0], size=1, object=True, paths=[]),
        }
        for label, entry in tricks.items():
            entry["oid"] = "ab" * 20
            history = run.history(project_id, "sam")
            manifest = dict(history.metadata(head, False), worktree=False)
            output = io.BytesIO(history.archive(head, False))
            with zipfile.ZipFile(output, "a") as archive:
                archive.writestr(".git/mistwarp-assets.json", json.dumps({"version": 1, "files": [entry]}))
            tricks[label] = run.server.form("/v1/projects/%s/upload" % project_id, "sam", {"git": json.dumps(manifest)}, {"project": run.sb3([old[0], new[0]]), "workspace": output.getvalue()})[0]
        checks["lists that only make work are refused"] = tricks == {"nothing": 400, "wrong size": 409}

        project = run.sb3([old[0], new[0], other[0]], [other])
        started, sent, done = run.staged(project_id, "project", project, 5000, 1)
        checks["chunks can be sent at the same time"] = started.get("parallelChunks") is True and set(sent) == {200} and done == 201
        status, _, _ = run.server.form("/v1/projects/%s/upload" % project_id, "sam", {"projectToken": started["token"]}, {})
        checks["and the project arrives whole"] = status == 200 and run.has(other)
        checks["no pieces stay behind"] = not [name for name in os.listdir(run.path("tmp")) if ".chunk." in name or name.startswith("uploaded-history")]
    finally:
        run.server.stop()
    return checks
