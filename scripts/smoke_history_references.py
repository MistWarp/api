import glob
import hashlib
import io
import json
import os
import random
import shutil
import subprocess
import time
import zipfile
import zlib


def sound(label):
    content = b"RIFF" + random.Random(label).randbytes(40000)
    return hashlib.md5(content).hexdigest() + ".wav", content


class References:
    def __init__(self, smoke, binary, keep, r2, older):
        self.smoke = smoke
        self.server = smoke.Server(binary, keep, r2=r2, settings={"HISTORY_ASSET_REFERENCES": "true"})
        self.older = older
        self.r2 = r2
        self.expected = {}
        for who in ("sam", "alice", "bob"):
            self.server.call("POST", "/v1/agreement/accept", who, {})

    def path(self, *parts):
        return os.path.join(self.server.dir, "data", *parts)

    def sb3(self, sounds, bring=()):
        content = self.smoke.project_with_costumes([])
        content["targets"][0]["sounds"] = [{"name": name, "assetId": name[:32], "md5ext": name, "dataFormat": "wav", "rate": 48000, "sampleCount": 10000} for name in sounds]
        return self.smoke.sb3_archive(content, dict(bring))

    def create(self, who, title, sounds):
        project_id = self.server.call("POST", "/v1/projects", who, {"title": title})[1]["id"]
        self.server.upload(project_id, who, self.sb3([name for name, _ in sounds], sounds))
        return project_id

    def history(self, project_id, who):
        return self.smoke.History(self.smoke.raw_get(self.server, "/v1/projects/%s/workspace.mwp" % project_id, who))

    def save(self, project_id, who, files, sounds, bring=(), delta=False, worktree=None, branch=None):
        history = self.history(project_id, who)
        head = history.head()
        history.branch = branch or history.branch
        if worktree is None:
            tree = history.tree_of(head)
            for name, content in files.items():
                tree = history.tree_with(tree, name, content)
            head = history.commit(tree, [head], "Change " + ", ".join(sorted(files)))
        manifest = dict(history.metadata(head, delta), worktree=worktree is not None)
        body = history.archive(head, delta, {"worktree": worktree is not None}, worktree)
        status, _, _ = self.server.form("/v1/projects/%s/upload" % project_id, who, {"git": json.dumps(manifest)}, {"project": self.sb3(sounds, bring), "workspace": body})
        self.expected.setdefault(project_id, {}).update({name: zlib.decompress(content) for name, content in dict(history.objects, **history.added).items()})
        return status == 200 and self.intact(project_id, who) and self.history(project_id, who).head() == head

    def intact(self, project_id, who):
        history = self.history(project_id, who)
        contents = {name: zlib.decompress(content) for name, content in history.objects.items()}
        wanted = self.expected.get(project_id, {})
        waiting, seen = list(history.refs.values()), set()
        while waiting:
            oid = waiting.pop()
            if oid in seen:
                continue
            seen.add(oid)
            if oid not in contents:
                return False
            kind, body = history.read(oid)
            if kind == "commit":
                waiting += [line.split(b" ")[1].decode() for line in body.split(b"\n\n", 1)[0].split(b"\n") if line.split(b" ")[0] in (b"tree", b"parent")]
            elif kind == "tree":
                waiting += [raw.hex() for _, _, raw in history.entries_of(oid)]
        return (all(hashlib.sha1(content).hexdigest() == oid for oid, content in contents.items())
                and all(contents.get(oid) == content for oid, content in wanted.items())
                and ".git/mistwarp-assets.json" not in history.entries)

    def record(self, project_id):
        return self.server.read_project(project_id)

    def stored(self, project_id):
        with open(self.path("blobs", self.record(project_id)["workspaceKey"]), "rb") as handle:
            return handle.read()

    def points_at(self, project_id, *sounds):
        with zipfile.ZipFile(io.BytesIO(self.stored(project_id))) as archive:
            listed = json.loads(archive.read(".git/mistwarp-assets.json"))
            entries = set(archive.namelist())
        objects = {item["asset"]: item["oid"] for item in listed["files"]}
        return all(name in objects and ".git/objects/%s/%s" % (objects[name][:2], objects[name][2:]) not in entries for name, _ in sounds)

    def has(self, item):
        status, body, _ = self.server.call("GET", "/blobs/assets/" + item[0])
        return status == 200 and body.get("sha256") == hashlib.sha256(item[1]).hexdigest()

    def gone(self, item):
        for _ in range(50):
            if not self.has(item):
                with open(self.path("assets-index.json")) as handle:
                    return item[0] not in json.load(handle)["assets"]
            time.sleep(0.1)
        return False

    def purge(self, project_id, who):
        self.server.call("POST", "/v1/projects/%s/unpublish" % project_id, who, {})
        self.server.call("DELETE", "/v1/projects/" + project_id, who)
        return self.server.call("DELETE", "/v1/trash/" + project_id, who)[0] == 200

    def forget_rebuilt(self):
        shutil.rmtree(self.path("tmp", "git-inspection"), ignore_errors=True)

    def lose(self, item):
        path = self.path("blobs", "assets", item[0])
        if os.path.exists(path):
            os.remove(path)
        if self.r2:
            self.server.r2.objects.pop(self.r2_key(item), None)

    def r2_key(self, item):
        return "assets/" + item[0]

    def put_back(self, item):
        if self.r2:
            self.server.r2.objects[self.r2_key(item)] = {"body": item[1], "type": "audio/wav", "encoding": ""}
        else:
            with open(self.path("blobs", "assets", item[0]), "wb") as handle:
                handle.write(item[1])


def saving_checks(run, checks):
    first, second, third, branch_only = sound("first"), sound("second"), sound("third"), sound("branch")
    original = run.create("sam", "Songs", [first, second])
    both = [first[0], second[0]]
    checks["a commit is saved and comes back the same"] = run.save(original, "sam", {"first.wav": first[1], "second.wav": second[1]}, both)
    checks["its sounds are stored once"] = run.points_at(original, first, second)
    checks["a small save comes back the same"] = run.save(original, "sam", {"first.wav": b"removed"}, [second[0]], delta=True)
    record = run.record(original)
    checks["the history keeps a removed sound"] = first[0] not in record["assets"] and first[0] in record["historyAssets"] and run.points_at(original, first, second)
    checks["it counts once"] = record["historyAssetBytes"] == min(len(first[1]), record["fullHistoryBytes"] - record["historyBytes"]) and record["historyBytes"] == len(run.stored(original))
    worktree = {"second.wav": second[1], "notes.txt": b"not committed"}
    checks["uncommitted files are saved"] = run.save(original, "sam", {}, [second[0]], worktree=worktree)
    entries = run.history(original, "sam").entries
    checks["and come back the same"] = all(entries.get(name) == content for name, content in worktree.items())
    with zipfile.ZipFile(io.BytesIO(run.stored(original))) as archive:
        checks["and point at stored sounds too"] = "second.wav" not in archive.namelist() and "notes.txt" in archive.namelist()
    checks["they can be committed"] = run.save(original, "sam", {"notes.txt": b"committed"}, [second[0]])

    server, path = run.server, "/v1/projects/" + original
    checks["a branch is made"] = server.call("POST", path + "/branches", "sam", {"name": "ideas"})[0] == 200 and run.intact(original, "sam")
    checks["a branch is saved"] = run.save(original, "sam", {"branch.wav": branch_only[1]}, [second[0], branch_only[0]], [branch_only], branch="ideas")
    checks["the branch keeps its sound"] = run.points_at(original, branch_only) and run.has(branch_only)
    checks["the first branch is saved again"] = run.save(original, "sam", {"notes.txt": b"back"}, [second[0]], branch="main") and run.record(original)["gitBranch"] == "main"
    checks["a branch is renamed"] = server.call("PATCH", path + "/branches", "sam", {"branch": "ideas", "name": "drafts"})[0] == 200 and run.intact(original, "sam")

    uncommitted = sound("uncommitted")
    checks["an uncommitted sound is saved"] = run.save(original, "sam", {}, [second[0], uncommitted[0]], [uncommitted], worktree={"new.wav": uncommitted[1]}) and run.points_at(original, second)
    checks["and kept while the project has it"] = run.has(uncommitted) and uncommitted[0] in run.record(original)["historyAssets"]
    checks["it leaves with the save that drops it"] = run.save(original, "sam", {"notes.txt": b"no new sound"}, [second[0]]) and run.gone(uncommitted)

    server.call("POST", path + "/visibility", "sam", {"visibility": "public"})
    remixed = server.call("POST", path + "/remix", "alice", {})[1]
    remix = str(remixed.get("id", "") or (remixed.get("project") or {}).get("id", ""))
    checks["a remix has the whole history"] = run.intact(remix, "alice") and run.points_at(remix, first, second)
    checks["a remix is saved"] = run.save(remix, "alice", {"third.wav": third[1]}, [second[0], third[0]], [third])
    run.expected[original] = {}
    pull = server.call("POST", path + "/pulls", "alice", {"sourceProjectId": remix, "title": "Third", "body": ""})[1].get("pull") or {}
    merged = server.call("POST", "%s/pulls/%s/merge" % (path, pull.get("index")), "sam", {})[1]
    checks["a pull request merges"] = merged.get("merged") is True and run.intact(original, "sam") and run.history(remix, "alice").head() in run.history(original, "sam").objects and run.points_at(original, third)
    checks["a branch is deleted"] = server.call("DELETE", path + "/branches", "sam", {"branch": "drafts"})[0] == 200 and "drafts" not in run.history(original, "sam").refs and run.intact(original, "sam")
    return original, remix, (first, second, third)


def failure_checks(run, checks, original, sounds):
    path = "/v1/projects/%s/workspace.mwp" % original
    run.forget_rebuilt()
    checks["a history is rebuilt from stored files"] = run.intact(original, "sam")
    run.forget_rebuilt()
    run.lose(sounds[0])
    checks["a missing sound fails the download"] = run.server.call("GET", path, "sam")[0] >= 400
    run.put_back((sounds[0][0], b"RIFF changed"))
    checks["a changed sound fails the download"] = run.server.call("GET", path, "sam")[0] >= 400
    run.lose(sounds[0])
    run.put_back(sounds[0])
    checks["the history is fine once the sound is back"] = run.intact(original, "sam")


def needed_checks(run, checks, original, remix, sounds):
    first, second, third = sounds
    checks["the original is deleted"] = run.purge(original, "sam")
    time.sleep(0.5)
    run.forget_rebuilt()
    checks["the remix keeps every sound"] = all(run.has(item) for item in sounds) and run.intact(remix, "alice")

    released, reported, doomed = sound("released"), sound("reported"), sound("doomed")
    album = run.create("sam", "Album", [released])
    server = run.server
    checks["a release is made"] = server.call("POST", "/v1/projects/%s/releases" % album, "sam", {"version": "1.0", "channel": "stable"})[0] in (200, 201)
    server.upload(album, "sam", run.sb3([]))
    single = run.create("bob", "Single", [released, reported, doomed])
    live = run.create("sam", "Reported", [reported])
    server.call("POST", "/v1/projects/%s/visibility" % live, "sam", {"visibility": "public"})
    os.makedirs(run.path("report-evidence", live), exist_ok=True)
    checks["a report is made"] = server.call("POST", "/v1/reports", "alice", {"type": "project", "target": live, "reason": "Smoke report", "category": "other"})[0] in (200, 201) and os.path.exists(run.path("report-evidence", live, "meta.json"))
    report = next(item["id"] for item in server.call("GET", "/v1/admin/reports", "mist")[1]["reports"] if item.get("target") == live)
    checks["resolving a report"] = server.call("POST", "/v1/admin/reports/resolve", "mist", {"id": report})[0] == 200 and not os.path.exists(run.path("report-evidence", live, "meta.json"))
    checks["keeps the live project's sound"] = run.has(reported)

    broken = run.path("projects", "broken.json")
    with open(broken, "w") as handle:
        handle.write("not json")
    checks["a project is deleted next to an unreadable one"] = run.purge(single, "bob") and all(run.has(item) for item in (released, reported, doomed))
    os.remove(broken)
    checks["the last project with a sound takes it along"] = run.purge(live, "sam") and run.gone(reported)
    checks["the interrupted cleanup finishes"] = run.gone(doomed)
    checks["a release keeps its sound"] = run.has(released)
    checks["until its project is deleted"] = run.purge(album, "sam") and run.gone(released)
    return remix


def return_checks(run, checks, remix, sounds):
    server = run.server
    checks["the remix points at stored files"] = run.record(remix)["workspaceKey"].endswith(".assets.mwp")
    run.intact(remix, "alice")
    server.halt()
    cached = glob.glob(run.path("tmp", "git-inspection", "*.mwp"))
    for path in cached:
        os.truncate(path, os.path.getsize(path) // 2)
    checks["damaged cached copies are in the way"] = len(cached) > 0
    finished = subprocess.run([server.binary, "history-expand"], cwd=server.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    record = run.record(remix)
    checks["full archives are restored"] = finished.returncode == 0 and not record["workspaceKey"].endswith(".assets.mwp") and "historyAssets" not in record
    checks["no pointing archive is left"] = not glob.glob(run.path("blobs", "project-workspaces", "*.assets.mwp"))
    if run.older:
        server.binary = os.path.abspath(run.older)
    server.start()
    checks["an older version reads the history"] = run.intact(remix, "alice")
    checks["the last project goes"] = run.purge(remix, "alice")
    checks["and its sounds with it"] = all(run.gone(item) for item in sounds[1:])


def history_reference_checks(smoke, binary, keep, r2=False, older=None):
    run = References(smoke, binary, keep, r2, older)
    checks = {}
    try:
        original, remix, sounds = saving_checks(run, checks)
        failure_checks(run, checks, original, sounds)
        needed_checks(run, checks, original, remix, sounds)
        return_checks(run, checks, remix, sounds)
    finally:
        run.server.stop()
    return checks
