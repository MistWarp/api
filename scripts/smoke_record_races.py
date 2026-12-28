import concurrent.futures
import json
import os
import random
import threading
import time

from smoke_history_references import References, sound

OWNER = "lena"
BLOCKED_URL = "https://example.com/race.js"


class Races(References):
    def __init__(self, smoke, binary, keep, references):
        super().__init__(smoke, binary, keep, False, None, references)
        for who in (OWNER, "wes"):
            self.server.call("POST", "/v1/agreement/accept", who, {})
        self.sound = sound("race")

    def prepare_commit(self, project_id, who, content, extensions=None, sounds=()):
        history = self.history(project_id, who)
        head = history.commit(history.tree_with(history.tree_of(history.head()), "race.txt", content), [history.head()], "Race")
        project = self.sb3([name for name, _ in sounds or [self.sound]], sounds) if extensions is None else extensions
        fields = {"git": json.dumps(history.metadata(head, True))}
        if extensions is not None:
            fields["extensions"] = json.dumps({BLOCKED_URL: "class Race {}"})
        files = {"project": project, "workspace": history.archive(head, True)}
        return lambda: (self.server.form("/v1/projects/%s/upload" % project_id, who, fields, files, timeout=60)[0], head)

    def commit(self, project_id, who, content):
        return self.prepare_commit(project_id, who, content)()

    def kept(self, record, head):
        return record["gitHead"] == head and os.path.exists(self.path("blobs", record["workspaceKey"])) and os.path.exists(self.path("blobs", record["jsonKey"]))

    def trashed(self, project_id):
        path = self.path("trash", project_id + ".json")
        if not os.path.exists(path):
            return None
        with open(path) as handle:
            return json.load(handle)

    def live(self, project_id):
        return os.path.exists(self.path("projects", project_id + ".json"))

    def edit(self, project_id, change):
        record = self.record(project_id)
        change(record)
        path = self.path("projects", project_id + ".json")
        with open(path + ".smoke", "w") as handle:
            json.dump(record, handle)
        os.replace(path + ".smoke", path)


class Change:
    def __init__(self, act, check, public=True, prepare=None, waits=False, statuses=(200, 201), extension=False):
        self.act, self.check, self.public, self.prepare = act, check, public, prepare
        self.waits, self.statuses, self.extension = waits, statuses, extension


def changes_to_race(run):
    server = run.server

    def post(who, suffix, body=None, method="POST"):
        return lambda project_id: server.call(method, "/v1/projects/%s%s" % (project_id, suffix), who, body, timeout=60)

    def visible(wanted):
        return lambda record: record.get("visibility") == wanted and (record.get("shared") is True) == (wanted == "public")

    def report(project_id):
        server.call("POST", "/v1/reports", "alice", {"type": "project", "target": project_id, "reason": "Smoke race", "category": "other"})

    def act_on_report(action, extra=None):
        def act(project_id):
            reports = server.call("GET", "/v1/admin/reports", "mist")[1]["reports"]
            wanted = next(item["id"] for item in reports if item.get("target") == project_id)
            return server.call("POST", "/v1/admin/reports/action", "mist", dict({"id": wanted, "action": action}, **(extra or {})), timeout=60)
        return act

    def hide(project_id):
        server.call("POST", "/v1/admin/projects/%s/hide" % project_id, "mist", {"reason": "Smoke race"})

    def credit(project_id):
        return server.call("PATCH", "/v1/projects/%s/commits/%s" % (project_id, run.record(project_id)["gitHead"]), OWNER, {"coAuthors": ["bob"]}, timeout=60)

    def drop_release(project_id):
        return server.call("DELETE", "/v1/projects/%s/releases/%s" % (project_id, run.record(project_id)["publicRelease"]), OWNER, timeout=60)

    release = {"version": "1.0", "channel": "stable"}
    return {
        "a view": Change(post(None, "/view"), lambda record: record["views"] == 1),
        "a like": Change(post("alice", "/react", {"type": "heart"}), lambda record: record["loves"] == ["alice"]),
        "a library save": Change(post("bob", "/save"), lambda record: record.get("saves") == 1),
        "going private": Change(post(OWNER, "/visibility", {"visibility": "private"}), visible("private")),
        "publishing": Change(post(OWNER, "/publish"), visible("public"), public=False),
        "unpublishing": Change(post(OWNER, "/unpublish"), visible("private")),
        "a new view key": Change(post(OWNER, "", method="GET"), lambda record: record.get("viewKey"), public=False, prepare=lambda project_id: run.edit(project_id, lambda record: record.pop("viewKey"))),
        "a moderator hiding it": Change(lambda project_id: server.call("POST", "/v1/admin/projects/%s/hide" % project_id, "mist", {"reason": "Smoke race"}), lambda record: record.get("moderationHidden") and visible("private")(record)),
        "a moderator restoring it": Change(lambda project_id: server.call("POST", "/v1/admin/projects/%s/restore" % project_id, "mist", {}), lambda record: "moderationHidden" not in record and visible("public")(record), prepare=hide),
        "a report unsharing it": Change(act_on_report("unshare_project"), visible("private"), prepare=report),
        "a report labelling it": Change(act_on_report("label_ai", {"level": "generated", "uses": []}), lambda record: record.get("aiDisclosure", {}).get("level") == "generated", prepare=report),
        "a blocked extension": Change(lambda project_id: server.call("POST", "/v1/admin/extensions/url-policy", "mist", {"url": BLOCKED_URL, "blocked": True}), visible("private"), extension=True),
        "a deleted account": Change(lambda project_id: server.call("DELETE", "/v1/me/data", "wes", {"username": "wes"}), lambda record: record["loves"] == [], prepare=lambda project_id: server.call("POST", "/v1/projects/%s/react" % project_id, "wes", {"type": "heart"})),
        "a thumbnail": Change(lambda project_id: server.form("/v1/projects/%s/thumbnail" % project_id, OWNER, {}, {"thumbnail": b"\x89PNG race"}), lambda record: server.thumbnail(record["id"]) is not None),
        "a new title": Change(post(OWNER, "", {"title": "Renamed"}, "PUT"), lambda record: record["title"] == "Renamed", waits=True),
        "commit credits": Change(credit, lambda record: "bob" in json.dumps(record.get("commitMetadata")), waits=True),
        "a release": Change(post(OWNER, "/releases", release), lambda record: record.get("publicRelease"), waits=True),
        "a release of the commit before it": Change(post(OWNER, "/releases", {**release, "commit": "before"}), lambda record: not record.get("publicRelease"), waits=True, statuses=(409,)),
        "a deleted release": Change(drop_release, lambda record: record.get("publicRelease") == "", prepare=lambda project_id: post(OWNER, "/releases", release)(project_id), waits=True),
        "an extension index": Change(lambda project_id: server.call("POST", "/v1/admin/projects/%s/extensions/index" % project_id, "mist", {"sources": {}}, timeout=60), lambda record: True, waits=True, statuses=(200, 409)),
    }


def race_one_change(run, name, change, saving, checks):
    server = run.server
    created = server.call("POST", "/v1/projects", OWNER, {"title": name})[1]
    project_id = created["id"]
    sb3, extensions = run.sb3([run.sound[0]], [run.sound]), {}
    later = None
    if change.extension:
        sb3 = run.smoke.sb3_archive(run.smoke.project_with_costumes([], {"race": BLOCKED_URL}))
        extensions, later = {"extensions": json.dumps({BLOCKED_URL: "class Race {}"})}, sb3
    first = server.form("/v1/projects/%s/upload" % project_id, OWNER, extensions, {"project": sb3}, timeout=60)[0]
    if change.public:
        server.call("POST", "/v1/projects/%s/publish" % project_id, OWNER, {})
    if change.prepare:
        change.prepare(project_id)
    before = run.record(project_id)["workspaceKey"]
    commit = run.prepare_commit(project_id, OWNER, name.encode(), later)
    result = {}
    upload = threading.Thread(target=lambda: result.update(upload=commit()))
    saving.wait()
    upload.start()
    time.sleep(1.5)
    during = upload.is_alive() and run.record(project_id)["workspaceKey"] == before
    status = change.act(project_id)[0]
    quick = upload.is_alive()
    upload.join()
    saved, head = result["upload"]
    time.sleep(0.5)
    record = run.record(project_id)
    checks[name + " lands during a save"] = first == 200 and during and status in change.statuses and saved == 200
    if not change.waits:
        checks[name + " does not wait for it"] = quick
    checks[name + " is kept"] = bool(change.check(record))
    checks["the history is kept after " + name] = run.kept(record, head)


def race_or_stop(run, name, change, saving, checks):
    try:
        race_one_change(run, name, change, saving, checks)
    except Exception as error:
        saving.abort()
        if not isinstance(error, threading.BrokenBarrierError):
            raise RuntimeError("could not race " + name) from error


def changes_during_saves(run, checks):
    changes = changes_to_race(run)
    saving = threading.Barrier(len(changes))
    with concurrent.futures.ThreadPoolExecutor(len(changes)) as pool:
        for job in [pool.submit(race_or_stop, run, name, change, saving, checks) for name, change in changes.items()]:
            job.result()


def deletions_during_saves(run, checks):
    server = run.server

    def slow_save(title, act):
        project_id = server.call("POST", "/v1/projects", OWNER, {"title": title})[1]["id"]
        server.form("/v1/projects/%s/upload" % project_id, OWNER, {}, {"project": run.sb3([run.sound[0]], [run.sound])}, timeout=60)
        commit = run.prepare_commit(project_id, OWNER, title.encode())
        result = {}
        upload = threading.Thread(target=lambda: result.update(upload=commit()))
        upload.start()
        time.sleep(1.5)
        during = upload.is_alive()
        status = act(project_id)[0]
        upload.join()
        time.sleep(0.5)
        return project_id, during and status == 200, result["upload"][1]

    def trash(project_id):
        return server.call("DELETE", "/v1/projects/" + project_id, OWNER, timeout=60)

    project_id, deleted, head = slow_save("Deleted", trash)
    record = run.trashed(project_id)
    checks["a project deleted during a save stays deleted"] = deleted and record is not None and not run.live(project_id)
    checks["and its trashed copy has the save"] = record is not None and run.kept(record, head)
    restored = server.call("POST", "/v1/projects/%s/restore" % project_id, OWNER, {})[0]
    checks["it can be restored"] = restored == 200 and run.trashed(project_id) is None and run.kept(run.record(project_id), head)


def stale_writes(run, checks, saves=12):
    server = run.server
    project_id = run.create("sam", "Hammered", [run.sound])
    server.call("POST", "/v1/projects/%s/publish" % project_id, "sam", {})
    path = "/v1/projects/" + project_id
    stop = threading.Event()
    counts = {"saves": 0}

    def repeat(send):
        turn = 0
        while not stop.is_set():
            send(turn)
            turn += 1

    def library(turn):
        server.call("POST" if turn % 2 == 0 else "DELETE", path + "/save", "bob")

    senders = [
        lambda turn: server.call("POST", path + "/visibility", "sam", {"visibility": ("public", "unlisted")[turn % 2]}),
        lambda turn: server.call("POST", path + "/visibility", "sam", {"visibility": ("unlisted", "public")[turn % 2]}),
        lambda turn: server.call("POST", path + "/react", "alice", {"type": "heart"}),
        lambda turn: server.call("POST", path + "/react", "bob", {"type": "heart"}),
        lambda turn: server.call("PUT", path, "sam", {"title": "Hammered %d" % turn}),
        library,
    ]
    threads = [threading.Thread(target=repeat, args=(sender,)) for sender in senders]
    for thread in threads:
        thread.start()
    head, failed = "", 0
    try:
        for number in range(saves):
            status, head = run.commit(project_id, "sam", b"%d" % number)
            failed += status != 200
    except Exception:
        failed += 1
    finally:
        stop.set()
        for thread in threads:
            thread.join()
    time.sleep(1)
    checks["every save works while the project changes"] = failed == 0
    checks["no change brings back a deleted history"] = run.kept(run.record(project_id), head)
    server.call("POST", path + "/view")
    checks["the history still opens"] = server.call("GET", path + "/workspace.mwp", "sam")[0] == 200


def trash_races(run, checks, rounds=8):
    server = run.server
    lost, doubled = 0, 0
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for number in range(rounds):
            project_id = run.create("bob", "Trash %d" % number, [run.sound])
            keys = run.record(project_id)["workspaceKey"], run.record(project_id)["jsonKey"]
            server.call("DELETE", "/v1/projects/" + project_id, "bob")
            jobs = [
                pool.submit(server.call, "DELETE", "/v1/trash/" + project_id, "bob"),
                pool.submit(server.call, "POST", "/v1/projects/%s/restore" % project_id, "bob", {}),
            ]
            random.Random(number).shuffle(jobs)
            for job in jobs:
                job.result()
            if run.live(project_id):
                lost += not all(os.path.exists(run.path("blobs", key)) for key in keys)
            doubled += run.live(project_id) and run.trashed(project_id) is not None
    checks["a restored project keeps its files"] = lost == 0
    checks["a project is live or in the trash, not both"] = doubled == 0


def merge_round(run, number):
    server, owner = run.server, ("wes", "sam", "bob")[number % 3]
    original = run.create(owner, "Original %d" % number, [run.sound])
    server.call("POST", "/v1/projects/%s/publish" % original, owner, {})
    remix = server.call("POST", "/v1/projects/%s/remix" % original, "alice", {})[1]["id"]
    first = run.prepare_commit(remix, "alice", b"first", sounds=[sound("first %d" % number)])
    started = time.time()
    first()
    usual = time.time() - started
    pull = server.call("POST", "/v1/projects/%s/pulls" % original, "alice", {"sourceProjectId": remix, "title": "Race", "body": ""})[1]["pull"]["index"]
    later = run.prepare_commit(remix, "alice", b"later", sounds=[sound("later %d" % number)])
    merged = {}
    merge = threading.Thread(target=lambda: merged.update(body=server.call("POST", "/v1/projects/%s/pulls/%s/merge" % (original, pull), owner, {}, timeout=60)[1]))
    save = threading.Thread(target=later)
    save.start()
    time.sleep(max(0, usual - number % 14 * 0.01))
    merge.start()
    merge.join()
    save.join()
    return original, remix, merged["body"].get("fastForward") is True


def copy_races(run, checks, rounds=28):
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda number: merge_round(run, number), range(rounds)))
    time.sleep(1)
    records = [run.record(project_id) for original, remix, _ in results for project_id in (original, remix)]
    checks["some pulls merge while the remix is saved"] = any(merged for _, _, merged in results)
    checks["a merged project keeps its files when the remix is saved"] = all(run.kept(record, record["gitHead"]) for record in records)
    wanted = {record[key] for record in records for key in ("jsonKey", "workspaceKey")}
    stored = {folder + "/" + name for folder in ("project-json", "project-workspaces") for name in os.listdir(run.path("blobs", folder))}
    checks["the files the remix replaced are gone"] = stored == wanted


def record_race_checks(smoke, binary, keep, references=True):
    run = Races(smoke, binary, keep, references)
    checks = {}
    try:
        changes_during_saves(run, checks)
        deletions_during_saves(run, checks)
        stale_writes(run, checks)
        trash_races(run, checks)
    finally:
        run.server.stop()
    return checks


def copy_race_checks(smoke, binary, keep, references=True):
    run = Races(smoke, binary, keep, references)
    checks = {}
    try:
        copy_races(run, checks)
    finally:
        run.server.stop()
    return checks
