import argparse
import base64
import concurrent.futures
import difflib
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import uuid
import zipfile
import zlib

from smoke_fast_uploads import fast_upload_checks
from smoke_history_references import history_reference_checks
from smoke_record_races import copy_race_checks, record_race_checks

PROJECT_JSON = {
    "targets": [{
        "isStage": True, "name": "Stage", "variables": {}, "lists": {}, "broadcasts": {}, "blocks": {},
        "comments": {}, "currentCostume": 0, "costumes": [], "sounds": [], "volume": 100, "layerOrder": 0,
        "tempo": 60, "videoTransparency": 50, "videoState": "on", "textToSpeechLanguage": None,
    }],
    "monitors": [], "extensions": [], "meta": {"semver": "3.0.0", "vm": "0.2.0", "agent": "smoke"},
}

USERS = {"sam": "u_sam", "alice": "u_alice", "bob": "u_bob", "dee": "u_dee", "mist": "u_mist", "lena": "u_lena", "vic": "u_vic", "wes": "u_wes"}
FULL_STORAGE = {"u_dee"}
ORGS = {
    "studio": {
        "id": "o_studio", "username": "studio", "display_name": "Smoke Studio", "bio": "Games", "member_count": 3,
        "members": [
            {"id": "u_sam", "username": "sam", "admin": True, "perms": ["admin"], "public": True},
            {"id": "u_alice", "username": "alice", "admin": False, "perms": ["billing"], "public": True},
            {"id": "u_dee", "username": "dee", "admin": False, "perms": ["apps"], "public": False},
        ],
    },
}
GHOST_ORGS = {"ghoststudio": "o_ghost"}
GONE_USERS = {"gone_user"}
BUSY_USERS = {"busy_user"}
BANNED_USERS = {"banned_user"}
SLOW_USERS = {"slow_user": "u_slow"}
SLOW_LEDGER_USERS = {"u_lena"}
SLOW_ORG_LISTS = {"u_vic", "u_wes"}
ROTUR_DELAY = 4
EXPECTED_ERRORS = {"patch team unknown user", "patch transfer unknown", "patch team rotur unavailable", "patch transfer rotur unavailable", "upload unsaved first save of the day", "upload extension store failure", "upload extension store failure with history", "upload json store failure", "upload metadata save failure"}
CHECK_STEPS = {"org studio thumbnail checks", "org challenge checks", "sync pull reads stay inside the pull", "sync pull hides remix commits when seeInside is off", "sync merged pull reads stay inside the pull", "sync pull already merged completes even if base branch was renamed", "sync pull follows the remix", "sync prepared heads", "sync result", "sync pull diff uses the live base", "sync pull merge result", "sync remix is dirty", "sync refusals are enforced", "sync dirty refusals are enforced"}
SCOPED_SESSIONS = {"sam_editor": ("sam", "editor")}
CHECK_STEPS.add("staged project checks")
CHECK_STEPS.add("editor history checks")
CHECK_STEPS.add("fast upload checks")
CHECK_STEPS.add("fast upload r2 checks")
CHECK_STEPS.add("store moderation checks")
CHECK_STEPS.add("r2 checks")
CHECK_STEPS.add("history replacement approval checks")
CHECK_STEPS.add("small thumbnail checks")
CHECK_STEPS.add("featured checks")
CHECK_STEPS.add("exposure checks")
CHECK_STEPS.add("tagged create checks")
CHECK_STEPS.add("AI disclosure checks")
CHECK_STEPS.add("build kind checks")
CHECK_STEPS.add("player sound checks")
CHECK_STEPS.add("history reference checks")
CHECK_STEPS.add("history reference r2 checks")
CHECK_STEPS.add("report evidence checks")
CHECK_STEPS.add("record race checks")
CHECK_STEPS.add("record race checks with full histories")
CHECK_STEPS.add("copy race checks")
CHECK_STEPS.add("copy race checks with full histories")
VOLATILE_NAMES = {"token", "viewKey", "expires", "created", "edited", "firstSeen", "historyBytes"}
UNORDERED = {"largest"}
VOLATILE_FIELDS = {("notifications", "id"), ("largest", "bytes"), ("", "mistwarp"), ("comment", "id"), ("item", "id"), ("items", "id"), ("platform_data", "commentId")}
SAVE_PATH = re.compile(r"^/v1/projects/([^/]+)(/upload)?$")
HEX = re.compile(r"^[0-9a-f]{32,64}$")
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T")


def store_moderation_checks(server):
    path = "/v1/admin/store/extensions"
    transfer = path + "/clock/transfer"
    body = {"currentOwner": "sam", "owner": "alice"}
    listing = {"name": "Clock", "blockId": "clock", "description": "Tells the time", "legacyUrls": ["https://extensions.mistium.com/clock.js"],
               "version": "1", "owner": "sam", "source": "Scratch.extensions.register(new Clock())"}
    return {
        "admin imports": server.call("POST", path, "mist", listing)[0] == 201,
        "private list": server.call("GET", path, "sam")[0] == 403,
        "anonymous denied": server.call("POST", transfer, None, body)[0] == 401,
        "owner denied": server.call("POST", transfer, "sam", body)[0] == 403,
        "admin transfers": server.call("POST", transfer, "mist", body)[0] == 200,
        "admin removes": server.call("POST", path + "/clock/remove", "mist", {"reason": "Test"})[0] == 200,
        "removed remains discoverable": any(item["author"] == "alice" and item["status"] == "removed"
                                           for item in server.call("GET", path, "mist")[1].get("extensions", [])),
    }


def featured_checks(server):
    first_status, first, _ = server.call("GET", "/v1/projects/featured")
    again_status, again, _ = server.call("GET", "/v1/projects/featured")
    picks = [entry["id"] for entry in first.get("projects", [])]
    listed = {entry["id"] for entry in server.call("GET", "/v1/explore?limit=50")[1].get("projects", [])}
    return {
        "featured answers": first_status in (200, 404) and again_status == first_status,
        "featured keeps the day's picks": picks == [entry["id"] for entry in again.get("projects", [])],
        "featured only lists shared projects": set(picks) <= listed,
        "featured leads with its first pick": first_status == 404 or first["project"]["id"] == picks[0],
        "someone is featured": bool(picks) or not listed,
    }


def exposure_checks(server):
    def record(body, origin="https://mistwarp.org"):
        return server.call("POST", "/v1/events/projects", None, body, origin=origin)[0]

    def row():
        status, report, _ = server.call("GET", "/v1/admin/discovery", "mist")
        found = [entry for entry in report.get("projects", []) if entry["id"] == project_id]
        return status, report, found[0] if found else {}

    project_id = server.call("POST", "/v1/projects", "sam", {"title": "Seen"})[1].get("id", "")
    server.upload(project_id, "sam", default_sb3())
    server.call("POST", "/v1/projects/" + project_id + "/visibility", "sam", {"visibility": "public"})
    before = row()[2]
    results = {
        "a shown project counts": record({"surface": "related", "shown": [project_id, project_id, "nope"]}) == 202,
        "an opened project counts": record({"surface": "related", "opened": project_id}) == 202,
        "other places are refused": record({"surface": "elsewhere", "shown": [project_id]}) == 400,
        "other sites are ignored": record({"surface": "related", "shown": [project_id]}, "https://example.com") == 202,
        "only admins see the counts": server.call("GET", "/v1/admin/discovery", "sam")[0] == 403,
    }
    status, report, after = row()
    results["admins see each project"] = status == 200 and after.get("shown") == before["shown"] + 1 and after.get("opened") == before["opened"] + 1
    results["admins see each place"] = report["surfaces"]["related"] == {"shown": 1, "opened": 1}
    results["counts survive a second look"] = row()[2] == after
    server.call("DELETE", "/v1/projects/" + project_id, "sam")
    return project_id, results


def ai_disclosure_checks(server):
    def project(who="sam"):
        return server.call("GET", path, who)[1].get("project", {})

    def queued():
        reports = server.call("GET", "/v1/admin/reports", "mist")[1].get("reports", [])
        return [entry for entry in reports if entry.get("category") == "undisclosed_ai" and not entry.get("resolved")]

    def explore(ai):
        entries = server.call("GET", "/v1/explore?limit=50&ai=" + ai)[1].get("projects", [])
        return {entry["id"]: entry.get("aiLevel") for entry in entries}

    reporters = ("alice", "bob", "vic")
    for name in reporters:
        server.age_profile(name)
    created_status, made, _ = server.call("POST", "/v1/projects", "sam", {"title": "AI", "aiDisclosure": {"level": "none"}})
    project_id = made.get("id", "")
    path = "/v1/projects/" + project_id
    server.upload(project_id, "sam", default_sb3())
    server.call("POST", path + "/visibility", "sam", {"visibility": "public"})
    report = {"uses": ["art"], "details": "Six fingers"}
    results = {
        "a project can be created with a disclosure": created_status == 201 and project()["aiDisclosure"]["level"] == "none",
        "an unknown level is refused": server.call("PUT", path, "sam", {"aiDisclosure": {"level": "lots"}})[0] == 400,
        "strangers can't set the label": server.call("PUT", path, "alice", {"aiDisclosure": {"level": "generated"}})[0] == 403,
        "the editor can't change the label": server.call("PUT", path, "sam_editor", {"aiDisclosure": {"level": "generated"}})[0] == 403,
        "creators can't report themselves": server.call("POST", path + "/ai-report", "sam", report)[0] == 400,
        "reports say what looks AI-made": server.call("POST", path + "/ai-report", "alice", {"uses": []})[0] == 400,
        "a signed-out report is refused": server.call("POST", path + "/ai-report", None, report)[0] == 401,
    }
    server.call("POST", path + "/ai-report", "alice", report)
    server.call("POST", path + "/ai-report", "alice", report)
    server.call("POST", path + "/ai-report", "bob", report)
    results["two people reporting asks nothing"] = "aiLabelRequest" not in project()
    server.call("POST", path + "/ai-report", "vic", report)
    asked = project()
    results["the third person asks the creator"] = asked.get("aiLabelRequest", {}).get("uses") == ["art"]
    results["reports never add a label"] = asked["aiDisclosure"]["level"] == "none"
    results["only the creator sees the request"] = "aiLabelRequest" not in project("alice")
    results["moderators wait for the creator"] = queued() == []
    server.call("PUT", path, "sam", {"aiDisclosure": {"level": "none"}})
    queue = queued()
    results["a no goes to moderators"] = len(queue) == 1 and queue[0]["target"] == project_id and "Six fingers" in queue[0]["context"]
    review = queue[0]["id"] if queue else ""
    evidence = "/v1/admin/reports/evidence/" + project_id
    results["the review keeps a copy"] = server.call("GET", evidence, "mist")[1].get("exists") is True
    results["a moderator picks a real label"] = server.call("POST", "/v1/admin/reports/action", "mist", {"id": review, "action": "label_ai", "level": "none"})[0] == 400
    labelled = server.call("POST", "/v1/admin/reports/action", "mist", {"id": review, "action": "label_ai", "level": "generated", "uses": ["art"]})[0]
    results["a moderator can add the label"] = labelled == 200 and project()["aiDisclosure"] == {"level": "generated", "uses": ["art"], "setBy": "moderator"} and queued() == []
    results["labelling it removes the copy"] = server.call("GET", evidence, "mist")[1].get("exists") is False
    locked_status, locked, _ = server.call("PUT", path, "sam", {"aiDisclosure": {"level": "none"}})
    results["the creator can't undo it"] = locked_status == 403 and locked.get("code") == "ai_label_locked"
    results["labelled projects can't be reported"] = server.call("POST", path + "/ai-report", "bob", report)[0] == 409
    results["explore can hide it"] = explore("").get(project_id) == "generated" and project_id not in explore("hide-generated") and project_id not in explore("hide-ai")
    server.call("PUT", path, "mist", {"aiDisclosure": {"level": ""}})
    results["an appeal can lift the label"] = project()["aiDisclosure"]["level"] == ""
    second = server.call("POST", "/v1/projects", "sam", {"title": "AI again"})[1].get("id", "")
    path = "/v1/projects/" + second
    server.upload(second, "sam", default_sb3())
    server.call("POST", path + "/visibility", "sam", {"visibility": "public"})
    for name in reporters:
        server.call("POST", path + "/ai-report", name, report)
    results["moderators aren't asked to answer"] = "aiLabelRequest" in project() and "aiLabelRequest" not in project("mist") and project("mist").get("labelsAiAsModerator") is True
    server.call("PUT", path, "sam", {"aiDisclosure": {"level": "none"}})
    waiting = len(queued())
    server.call("PUT", path, "mist", {"aiDisclosure": {"level": "generated"}})
    results["labelling from the project page settles the review"] = waiting == 1 and queued() == [] and "aiLabelRequest" not in project()
    server.call("DELETE", path, "sam")
    path = "/v1/projects/" + project_id
    server.call("DELETE", path, "sam")
    return project_id, results


def player_sound_checks(server):
    def project(project_id):
        return server.call("GET", "/v1/projects/" + project_id, "sam")[1].get("project", {})

    def add(source, copy, who="mist"):
        return server.form("/v1/admin/player-sounds", who, {"source": source}, {"sound": copy})[0]

    def make(title):
        content = project_with_costumes([])
        content["targets"][0]["sounds"] = [{"name": "song", "assetId": source, "md5ext": source + ".wav", "dataFormat": "wav", "rate": 48000, "sampleCount": 60000}]
        project_id = server.call("POST", "/v1/projects", "sam", {"title": title})[1].get("id", "")
        server.upload(project_id, "sam", sb3_archive(content, {source + ".wav": wav}))
        return project_id

    def purge(project_id):
        server.call("DELETE", "/v1/projects/" + project_id, "sam")
        return server.call("DELETE", "/v1/trash/" + project_id, "sam")[0]

    def copies_survive_visits():
        waves = [b"RIFF" + bytes([number]) * 4000 for number in range(20)]
        names = [hashlib.md5(data).hexdigest() for data in waves]
        content = project_with_costumes([])
        content["targets"][0]["sounds"] = [{"name": name, "assetId": name, "md5ext": name + ".wav", "dataFormat": "wav", "rate": 48000, "sampleCount": 2000} for name in names]
        project_id = server.call("POST", "/v1/projects", "sam", {"title": "Many songs"})[1].get("id", "")
        server.upload(project_id, "sam", sb3_archive(content, {name + ".wav": data for name, data in zip(names, waves)}))
        added = threading.Event()

        def visit():
            while not added.is_set():
                server.call("GET", "/v1/projects/" + first, "sam")

        visitors = [threading.Thread(target=visit) for _ in range(2)]
        for visitor in visitors:
            visitor.start()
        for name in names:
            add(name, b"OggS " + name.encode())
        added.set()
        for visitor in visitors:
            visitor.join()
        kept = len(project(project_id).get("playerSounds", {}))
        return purge(project_id) == 200 and kept == len(names)

    wav = b"RIFF" + b"smoke song" * 12000
    source = hashlib.md5(wav).hexdigest()
    opus = b"OggS smoke copy"
    copy = hashlib.md5(opus).hexdigest()
    blob = "/blobs/assets/" + copy + ".ogg"
    first, second = make("Song"), make("Same song")
    results = {
        "no copy, no list": "playerSounds" not in project(first),
        "the song waits for a copy": {"source": source, "bytes": len(wav)} in server.call("GET", "/v1/admin/player-sounds", "mist")[1].get("waiting", []),
        "only admins see the list": server.call("GET", "/v1/admin/player-sounds", "sam")[0] == 403,
        "only admins add copies": add(source, opus, "sam") == 403,
        "only admins turn copies off": server.call("PATCH", "/v1/admin/player-sounds", "sam", {"enabled": False})[0] == 403,
        "a copy of an unknown sound is refused": add("0" * 32, opus) == 400,
        "a copy that is not Ogg is refused": add(source, b"RIFF nope") == 400,
        "a copy is added": add(source, opus) == 201,
        "adding it again is fine": add(source, opus) == 201,
        "the project lists its copy": project(first).get("playerSounds") == {source: copy},
        "every project with the song lists it": project(second).get("playerSounds") == {source: copy},
        "the copy can be fetched": server.call("GET", blob)[1].get("sha256") == hashlib.sha256(opus).hexdigest(),
        "the song itself is unchanged": server.call("GET", "/blobs/assets/" + source + ".wav")[1].get("sha256") == hashlib.sha256(wav).hexdigest(),
        "nothing waits any more": server.call("GET", "/v1/admin/player-sounds", "mist")[1].get("waiting") == [],
        "a bad switch is refused": server.call("PATCH", "/v1/admin/player-sounds", "mist", {"enabled": "no"})[0] == 400,
    }
    server.call("PATCH", "/v1/admin/player-sounds", "mist", {"enabled": False})
    results["copies can be turned off"] = "playerSounds" not in project(first)
    server.call("PATCH", "/v1/admin/player-sounds", "mist", {"enabled": True})
    results["and on again"] = project(first).get("playerSounds") == {source: copy}
    better = b"OggS better smoke copy"
    better_blob = "/blobs/assets/" + hashlib.md5(better).hexdigest() + ".ogg"
    results["a copy can be replaced"] = add(source, better) == 201 and server.call("GET", better_blob)[0] == 200
    results["the replaced copy is deleted"] = server.call("GET", blob)[0] == 404
    results["replacing it back works"] = add(source, opus) == 201 and server.call("GET", better_blob)[0] == 404
    results["no copy is lost while people visit"] = copies_survive_visits()
    results["one project goes"] = purge(first) == 200
    results["the other keeps the copy"] = project(second).get("playerSounds") == {source: copy} and server.call("GET", blob)[0] == 200
    results["the last project goes"] = purge(second) == 200
    results["and takes the copy along"] = server.call("GET", blob)[0] == 404 and server.call("GET", "/v1/admin/player-sounds", "mist")[1].get("copies") == 0
    return (first, second), results


def build_kind_checks(server):
    def sb3(**changes):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("project.json", json.dumps({**PROJECT_JSON, **changes}))
        return buffer.getvalue()

    def shared(built):
        entries = server.call("GET", "/v1/explore?limit=50&built=" + built)[1].get("projects", [])
        return {entry["id"]: entry.get("builtWith") for entry in entries}

    compiled = sb3(meta={"semver": "3.0.0", "vm": "0.2.0", "agent": "goboscript (3.2.0)"})
    project_id = server.call("POST", "/v1/projects", "sam", {"title": "Compiled"})[1].get("id", "")
    path = "/v1/projects/" + project_id
    server.upload(project_id, "sam", compiled)
    server.call("POST", path + "/visibility", "sam", {"visibility": "public"})
    results = {
        "an upload is recognised": server.call("GET", path)[1]["project"]["builtWith"] == "code",
        "the creator can't set it": server.call("PUT", path, "sam", {"builtWith": ""})[1]["project"]["builtWith"] == "code",
        "explore can pick it": shared("code") == {project_id: "code"} and project_id not in shared("blocks") and project_id not in shared("javascript"),
    }
    remix_id = server.call("POST", path + "/remix", "alice", {})[1].get("id", "")
    results["a remix keeps it"] = server.call("GET", "/v1/projects/" + remix_id, "alice")[1]["project"]["builtWith"] == "code"
    server.upload(project_id, "sam", default_sb3())
    results["the next upload decides again"] = server.call("GET", path)[1]["project"]["builtWith"] == ""
    server.call("DELETE", "/v1/projects/" + remix_id, "alice")
    server.call("DELETE", path, "sam")
    return project_id, results


def report_evidence_checks(server):
    def evidence(project_id, who="mist"):
        status, body, _ = server.call("GET", "/v1/admin/reports/evidence/" + project_id, who)
        return body if status == 200 else {}

    def local(url):
        return urllib.parse.urlsplit(url)._replace(scheme="", netloc="").geturl()

    def report(project_id, who):
        return server.call("POST", "/v1/reports", who, {"type": "project", "target": project_id, "reason": "Smoke report", "category": "other"})[0]

    def reports_on(project_id):
        reports = server.call("GET", "/v1/admin/reports", "mist")[1].get("reports", [])
        return [entry["id"] for entry in reports if entry.get("target") == project_id and not entry.get("resolved")]

    def resolve(report_id):
        return server.call("POST", "/v1/admin/reports/resolve", "mist", {"id": report_id})[0]

    def opens(name, base="/blobs/assets"):
        status, body, _ = server.call("GET", base + "/" + name)
        return status == 200 and body.get("sha256") == hashlib.sha256(pictures[name]).hexdigest()

    def make(title, names):
        project_id = server.call("POST", "/v1/projects", "sam", {"title": title})[1].get("id", "")
        server.upload(project_id, "sam", sb3_archive(project_with_costumes(names), {name: pictures[name] for name in names}))
        server.call("POST", "/v1/projects/" + project_id + "/visibility", "sam", {"visibility": "public"})
        return project_id

    def copy_opens(project_id, expected):
        found = evidence(project_id)
        status, body, _ = server.call("GET", local(found.get("projectJsonUrl", "/missing")))
        names = [costume["md5ext"] for target in body.get("targets", []) for costume in target["costumes"]]
        return status == 200 and names == expected and all(opens(name, local(found["assetsBase"])) for name in names)

    folder = os.path.join(server.dir, "data", "report-evidence")
    results = {"a new install has the evidence folder": os.path.isdir(folder)}
    pictures = dict(svg_asset("evidence " + label) for label in ("own", "shared", "later", "lonely"))
    own, shared, later, lonely = pictures
    reported, other = make("Reported", [own, shared]), make("Other", [shared])
    path = "/v1/projects/" + reported
    server.form(path + "/thumbnail", "sam", {}, {"thumbnail": opaque_png(480, 360)})
    thumbnail = server.thumbnail(reported)
    results["a release is made"] = server.call("POST", path + "/releases", "sam", {"version": "1.0", "channel": "stable"})[0] in (200, 201)

    results["nothing is kept before a report"] = evidence(reported).get("exists") is False
    results["a report is made"] = report(reported, "alice") == 201
    first = evidence(reported)
    config = first.get("config", {})
    results["a report keeps a copy"] = first.get("exists") is True and config.get("title") == "Reported" and config.get("owner") == "sam"
    results["the copy has no keys to the live project"] = first.get("exists") is True and "viewKey" not in config and "bannedViewKey" not in config
    results["only admins see it"] = evidence(reported, "sam") == {} and evidence(reported, None) == {}
    results["the copy opens"] = copy_opens(reported, [own, shared])
    json_path = "/blobs/evidence/" + reported + "/project.json"
    results["project.json needs its key"] = server.call("GET", json_path)[0] == 404 and server.call("GET", json_path + "?k=wrong")[0] == 404
    results["other files don't open from the copy"] = first.get("exists") is True and server.call("GET", "/blobs/evidence/" + reported + "/assets/" + later)[0] == 404
    kept = os.path.join(folder, reported, "thumbnail.png")
    results["the thumbnail is kept"] = False
    if thumbnail and os.path.exists(kept):
        with open(kept, "rb") as handle:
            results["the thumbnail is kept"] = handle.read().decode("latin-1") == thumbnail

    server.upload(reported, "sam", sb3_archive(project_with_costumes([later]), {later: pictures[later]}))
    server.call("PUT", path, "sam", {"title": "Nothing to see"})
    results["the copy survives an edit"] = server.read_project(reported)["assets"] == [later] and copy_opens(reported, [own, shared])
    results["a second report keeps the first copy"] = report(reported, "bob") == 201 and evidence(reported) == first and first.get("exists") is True
    server.call("POST", path + "/unpublish", "sam", {})
    results["the copy survives deleting"] = server.call("DELETE", path, "sam")[0] == 200 and copy_opens(reported, [own, shared])
    waiting = reports_on(reported)
    results["the copy stays while a report is open"] = len(waiting) == 2 and resolve(waiting[0]) == 200 and copy_opens(reported, [own, shared])
    results["the last report removes the copy"] = first.get("exists") is True and resolve(waiting[-1]) == 200 and evidence(reported).get("exists") is False and not os.path.exists(os.path.join(folder, reported))
    results["its project.json link closes"] = server.call("GET", local(first.get("projectJsonUrl", "/missing")))[0] == 404
    results["a release keeps its files"] = opens(own)
    results["other projects keep their files"] = opens(shared)
    results["the trashed project keeps its files"] = opens(later)

    results["a live project is reported"] = report(other, "alice") == 201 and evidence(other).get("exists") is True
    results["resolving it keeps the project's files"] = resolve((reports_on(other) or [""])[0]) == 200 and opens(shared) and server.call("GET", "/v1/projects/" + other + "/project.json")[0] == 200
    with server.faulty("report-evidence"):
        results["a report is saved without a copy"] = report(other, "alice") == 201 and len(reports_on(other)) == 1 and evidence(other).get("exists") is False
    with open(server.log.name) as handle:
        results["and the log says so"] = "report evidence for project " + other in handle.read()
    results["the next report keeps a copy"] = report(other, "bob") == 201 and evidence(other).get("exists") is True

    purged = make("Purged", [lonely])
    results["a project to purge is reported"] = report(purged, "alice") == 201
    server.call("POST", "/v1/projects/" + purged + "/unpublish", "sam", {})
    server.call("DELETE", "/v1/projects/" + purged, "sam")
    results["the copy survives purging"] = server.call("DELETE", "/v1/trash/" + purged, "sam")[0] == 200 and copy_opens(purged, [lonely])
    results["files nothing uses go with the copy"] = resolve((reports_on(purged) or [""])[0]) == 200 and server.call("GET", "/blobs/assets/" + lonely)[0] == 404

    for waiting in reports_on(other):
        resolve(waiting)
    server.call("DELETE", "/v1/trash/" + reported, "sam")
    server.call("POST", "/v1/projects/" + other + "/unpublish", "sam", {})
    server.call("DELETE", "/v1/projects/" + other, "sam")
    return (reported, other, purged), results


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def opaque_png(width, height):
    rows = b"".join(b"\x00" + bytes((x * y * channel) % 251 for x in range(width) for channel in (3, 5, 7)) for y in range(height))

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def default_sb3():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("project.json", json.dumps(PROJECT_JSON))
    return buffer.getvalue()


class FakeRotur(BaseHTTPRequestHandler):
    slow_ledger_reads = 0
    slow_ledger_guard = threading.Lock()

    def answer(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/v2/storage-ledger/objects"):
            if urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("user_id", [""])[0] in SLOW_LEDGER_USERS:
                with FakeRotur.slow_ledger_guard:
                    FakeRotur.slow_ledger_reads += 1
                time.sleep(ROTUR_DELAY)
                with FakeRotur.slow_ledger_guard:
                    FakeRotur.slow_ledger_reads -= 1
            self.answer(200, {"objects": []})
            return
        if self.path.startswith("/v2/storage-ledger/"):
            self.answer(404, {"code": "not_found"})
            return
        if self.path.startswith("/v2/integrations/mistwarp/"):
            self.answer_org_integration()
            return
        name = self.path.split("?", 1)[0][len("/profile/"):] if self.path.startswith("/profile/") else ""
        if name in ORGS:
            self.answer(200, {"id": ORGS[name]["id"], "username": name, "account_type": "org"})
            return
        if name in GHOST_ORGS:
            self.answer(200, {"id": GHOST_ORGS[name], "username": name, "account_type": "org"})
            return
        if name in GONE_USERS:
            self.answer(404, {"error": "User not found"})
            return
        if name in BUSY_USERS:
            self.answer(503, {"error": "Service unavailable"})
            return
        if name in BANNED_USERS:
            self.answer(403, {"error": "User is banned"})
            return
        if name in SLOW_USERS:
            time.sleep(ROTUR_DELAY)
            self.answer(200, {"id": SLOW_USERS[name], "username": name})
            return
        if name not in USERS:
            self.close_connection = True
            return
        self.answer(200, {"id": USERS[name], "username": name})

    def answer_org_integration(self):
        if self.headers.get("X-Commerce-Key") != "smoke":
            self.answer(403, {"error": "invalid service key"})
            return
        parts = self.path.split("?", 1)[0].split("/")
        if parts[4] == "orgs" and len(parts) == 6:
            wanted = urllib.parse.unquote(parts[5])
            org = ORGS.get(wanted) or next((value for value in ORGS.values() if value["id"] == wanted), None)
            self.answer(200, org) if org else self.answer(404, {"code": "not_org", "not_org": True})
            return
        if parts[4] == "users" and len(parts) == 7 and parts[6] == "orgs":
            if parts[5] in SLOW_ORG_LISTS:
                time.sleep(ROTUR_DELAY)
            mine = []
            for org in ORGS.values():
                for member in org["members"]:
                    if member["id"] == parts[5]:
                        mine.append({"id": org["id"], "username": org["username"], "display_name": org["display_name"], "perms": member["perms"]})
            self.answer(200, {"orgs": mine})
            return
        self.answer(404, {"code": "not_found"})

    def do_POST(self):
        if not self.path.startswith("/v2/storage-ledger/"):
            self.close_connection = True
            return
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/v2/storage-ledger/reservations" and request.get("user_id") in FULL_STORAGE:
            self.answer(413, {"usage": 1000, "max": 1000, "available": 0, "needed": request.get("bytes", 0)})
            return
        self.answer(201 if self.path == "/v2/storage-ledger/reservations" else 200, {"ok": True})

    def do_DELETE(self):
        self.answer(200, {"ok": True})

    def log_message(self, *args):
        pass


class FakeR2(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def answer(self, status, body=b"", content_type="application/xml"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def key(self):
        return urllib.parse.unquote(urllib.parse.urlsplit(self.path).path).split("/", 2)[-1]

    def do_PUT(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.objects[self.key()] = {"body": body, "type": self.headers.get("Content-Type"), "encoding": self.headers.get("Content-Encoding")}
        self.answer(200)

    def do_GET(self):
        stored = self.server.objects.get(self.key())
        if stored is None:
            self.answer(404, b"<Error><Code>NoSuchKey</Code></Error>")
            return
        self.answer(200, stored["body"], stored["type"])

    def do_DELETE(self):
        self.server.objects.pop(self.key(), None)
        self.answer(204)

    def log_message(self, *args):
        pass


class Fault:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        os.chmod(self.path, 0o555)

    def __exit__(self, *args):
        os.chmod(self.path, 0o755)


class Server:
    def __init__(self, binary, keep, r2=False, settings=None):
        self.binary = os.path.abspath(binary)
        self.keep = keep
        self.dir = tempfile.mkdtemp(prefix="mw-smoke-")
        self.port = free_port()
        self.base = "http://127.0.0.1:%d" % self.port
        self.rotur = ThreadingHTTPServer(("127.0.0.1", 0), FakeRotur)
        threading.Thread(target=self.rotur.serve_forever, daemon=True).start()
        data = os.path.join(self.dir, "data")
        os.makedirs(os.path.join(data, "sessions"))
        with open(os.path.join(self.dir, ".env"), "w") as env:
            rotur = "http://127.0.0.1:%d" % self.rotur.server_address[1]
            env.write("PORT=%d\nAPP_URL=http://127.0.0.1:%d\nROTUR_BASE=%s\nROTUR_LOCAL_API_URL=%s\nROTUR_SERVICE_SECRET=smoke\nCOMMERCE_SERVICE_KEY=smoke\n" % (self.port, self.port, rotur, rotur))
            self.r2 = None
            if r2:
                self.r2 = ThreadingHTTPServer(("127.0.0.1", 0), FakeR2)
                self.r2.objects = {}
                threading.Thread(target=self.r2.serve_forever, daemon=True).start()
                env.write("R2_ENDPOINT=http://127.0.0.1:%d\nR2_BUCKET=smoke\nR2_ACCESS_KEY_ID=smoke\nR2_SECRET_ACCESS_KEY=smoke\n" % self.r2.server_address[1])
            for name, value in (settings or {}).items():
                env.write("%s=%s\n" % (name, value))
        with open(os.path.join(data, "agreement.json"), "w") as handle:
            json.dump({"version": 1, "text": "", "updatedAt": 1700000000000}, handle)
        with open(os.path.join(data, "agreement.md"), "w") as handle:
            handle.write("Smoke test agreement")
        with open(os.path.join(data, "userids.json"), "w") as handle:
            json.dump({"users": {uid: name for name, uid in USERS.items()}}, handle)
        for name, uid in USERS.items():
            with open(os.path.join(data, "sessions", "tok_%s.json" % name), "w") as handle:
                json.dump({"username": name, "userId": uid, "createdAt": int(time.time() * 1000)}, handle)
        for token, (name, scope) in SCOPED_SESSIONS.items():
            with open(os.path.join(data, "sessions", "tok_%s.json" % token), "w") as handle:
                json.dump({"username": name, "userId": USERS[name], "scope": scope, "parent": "tok_" + name, "createdAt": int(time.time() * 1000), "expiresAt": int(time.time() * 1000) + 86400000}, handle)
        self.start()

    def start(self):
        self.log = open(os.path.join(self.dir, "server.log"), "a")
        self.process = subprocess.Popen([self.binary], cwd=self.dir, stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(300):
            if self.process.poll() is not None:
                raise RuntimeError("server exited early, see " + self.log.name)
            try:
                urllib.request.urlopen(self.base + "/v1/health", timeout=1)
                return
            except urllib.error.HTTPError:
                return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError("server did not start, see " + self.log.name)

    def halt(self):
        self.process.terminate()
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
        self.log.close()

    def stop(self):
        self.halt()
        if self.r2:
            self.r2.shutdown()
            self.r2.server_close()
        self.rotur.shutdown()
        self.rotur.server_close()
        if not self.keep:
            shutil.rmtree(self.dir)

    def call(self, method, path, who=None, body=None, raw=None, content_type="application/json", timeout=30, origin=None):
        data = raw if raw is not None else (None if body is None else json.dumps(body).encode("utf-8"))
        request = urllib.request.Request(self.base + path, data=data, method=method)
        if who:
            request.add_header("Authorization", "Bearer tok_" + who)
        if origin:
            request.add_header("Origin", origin)
        if data is not None:
            request.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status, text, headers = response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            status, text, headers = error.code, error.read(), error.headers
        except (TimeoutError, socket.timeout, urllib.error.URLError) as error:
            return 599, {"timedOut": str(error)}, {}
        if text[:2] == b"\x1f\x8b":
            text = gzip.decompress(text)
        try:
            parsed = json.loads(text or b"{}")
        except ValueError:
            parsed = {"rawBytes": len(text), "sha256": hashlib.sha256(text).hexdigest()}
        return status, parsed, headers

    def upload(self, project_id, who, sb3):
        return self.form("/v1/projects/%s/upload" % project_id, who, {}, {"project": sb3})

    def form(self, path, who, fields, files, timeout=30):
        boundary = uuid.uuid4().hex
        body = b""
        for name, value in fields.items():
            body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n" % (boundary, name)).encode() + value.encode() + b"\r\n"
        for name, value in files.items():
            body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s.bin\"\r\n"
                     "Content-Type: application/octet-stream\r\n\r\n" % (boundary, name, name)).encode() + value + b"\r\n"
        body += ("--%s--\r\n" % boundary).encode()
        return self.call("POST", path, who, raw=body, content_type="multipart/form-data; boundary=" + boundary, timeout=timeout)

    def faulty(self, folder):
        path = os.path.join(self.dir, "data", folder)
        os.makedirs(path, exist_ok=True)
        return Fault(path)

    def thumbnail(self, project_id):
        path = os.path.join(self.dir, "data", "thumbnails", project_id + ".png")
        if not os.path.exists(path):
            return None
        with open(path, "rb") as handle:
            return handle.read().decode("latin-1")

    def profile(self, username):
        path = os.path.join(self.dir, "data", "users", username + ".json")
        if not os.path.exists(path):
            return {}
        with open(path) as handle:
            return json.load(handle)

    def age_profile(self, username):
        profile = self.profile(username) or {"userId": USERS[username], "username": username, "bio": "", "featuredProject": "", "followers": [], "following": []}
        profile["created"] = 1700000000000
        folder = os.path.join(self.dir, "data", "users")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, username + ".json"), "w") as handle:
            json.dump(profile, handle)

    def extension_policy(self):
        path = os.path.join(self.dir, "data", "extensions.json")
        if not os.path.exists(path):
            return {}
        with open(path) as handle:
            return json.load(handle)

    def read_project(self, project_id):
        with open(os.path.join(self.dir, "data", "projects", project_id + ".json")) as handle:
            return json.load(handle)

    def extension_records(self):
        folder = os.path.join(self.dir, "data", "extensions")
        records = {}
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if name.endswith(".json") and name != "index.json":
                with open(os.path.join(folder, name)) as handle:
                    records[name] = json.load(handle)
        return records

    def blob_inventory(self):
        inventory = {}
        root = os.path.join(self.dir, "data", "blobs")
        for folder, _, names in os.walk(root):
            for name in names:
                path = os.path.relpath(os.path.join(folder, name), root)
                prefix = path.split(os.sep)[0]
                if prefix in ("assets", "project-json"):
                    inventory.setdefault(prefix, []).append(path)
                else:
                    inventory[prefix] = inventory.get(prefix, 0) + 1
        for prefix, value in inventory.items():
            if isinstance(value, list):
                value.sort()
        return inventory


SMOKE_AUTHOR = b"Smoke <smoke@mistwarp.org> 1700000000 +0000"
ZERO_HEAD = "0" * 40
EMBEDDED_HEX = re.compile(r"[0-9a-f]{32,64}")
CONTENT_NAME = re.compile(r"^(assets/)?[0-9a-f]{32}\.[a-z0-9]+$|^project-json/[0-9a-f]{64}\.json\.gz$")
ACCESS_KEY = re.compile(r"([?&]k=)[A-Za-z0-9]+")
BACKPACK_FOLDER = re.compile(r"(/blobs/backpack/)[A-Za-z0-9]{32}/")
EMBEDDED_TIME = re.compile(r"(?<![0-9])1[0-9]{12}(?![0-9])")


def sb3_archive(project_json, files=None, compression=zipfile.ZIP_STORED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        if project_json is not None:
            archive.writestr("project.json", json.dumps(project_json, ensure_ascii=False))
        for name, content in (files or {}).items():
            archive.writestr(name, content)
    return buffer.getvalue()


def corrupt_zip(name, content):
    data = bytearray(zip_files({name: content}))
    data[30 + len(name) + 5] ^= 0xFF
    return bytes(data)


def zip_files(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in sorted(files.items()):
            archive.writestr(name, content)
    return buffer.getvalue()


def svg_asset(label):
    content = ("<svg xmlns=\"http://www.w3.org/2000/svg\"><text>%s</text></svg>" % label).encode()
    return hashlib.md5(content).hexdigest() + ".svg", content


def project_with_costumes(names, extension_urls=None, targets=True):
    project = json.loads(json.dumps(PROJECT_JSON))
    if not targets:
        project.pop("targets")
        return project
    project["targets"][0]["costumes"] = [
        {"name": "c%d" % index, "assetId": name.split(".")[0], "md5ext": name, "dataFormat": "svg", "rotationCenterX": 0, "rotationCenterY": 0}
        for index, name in enumerate(names)
    ]
    if extension_urls:
        project["extensionURLs"] = extension_urls
        project["extensions"] = list(extension_urls)
    return project


def git_object(kind, body):
    raw = b"%s %d\x00" % (kind.encode(), len(body)) + body
    return hashlib.sha1(raw).hexdigest(), zlib.compress(raw)


class History:
    def __init__(self, data):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.entries = {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}
        self.branch = self.entries[".git/HEAD"].decode().strip()[len("ref: refs/heads/"):]
        self.refs = {name[len(".git/refs/heads/"):]: value.decode().strip() for name, value in self.entries.items() if name.startswith(".git/refs/heads/")}
        self.objects = {name[len(".git/objects/"):].replace("/", ""): value for name, value in self.entries.items() if name.startswith(".git/objects/")}
        self.added = {}

    def head(self):
        return self.refs[self.branch]

    def read(self, oid):
        raw = zlib.decompress(self.objects.get(oid) or self.added[oid])
        header, body = raw.split(b"\x00", 1)
        return header.split(b" ")[0].decode(), body

    def tree_of(self, commit):
        return self.read(commit)[1].split(b"\n", 1)[0].decode()[len("tree "):]

    def entries_of(self, tree):
        body = self.read(tree)[1]
        entries, position = [], 0
        while position < len(body):
            space = body.index(b" ", position)
            nul = body.index(b"\x00", space)
            entries.append((body[position:space], body[space + 1:nul], body[nul + 1:nul + 21]))
            position = nul + 21
        return entries

    def files(self, tree, prefix=""):
        found = {}
        for mode, name, raw_oid in self.entries_of(tree):
            path = prefix + name.decode()
            if mode in (b"40000", b"040000"):
                found.update(self.files(raw_oid.hex(), path + "/"))
            else:
                found[path] = self.read(raw_oid.hex())[1]
        return found

    def add(self, kind, body):
        oid, compressed = git_object(kind, body)
        if oid not in self.objects:
            self.added[oid] = compressed
        return oid

    def tree_with(self, tree, name, content):
        blob = self.add("blob", content)
        entries = [entry for entry in self.entries_of(tree) if entry[1] != name.encode()]
        entries.append((b"100644", name.encode(), bytes.fromhex(blob)))
        entries.sort(key=lambda entry: entry[1] + (b"/" if entry[0] in (b"40000", b"040000") else b""))
        return self.add("tree", b"".join(mode + b" " + entry_name + b"\x00" + raw_oid for mode, entry_name, raw_oid in entries))

    def commit(self, tree, parents, message):
        lines = [b"tree " + tree.encode()] + [b"parent " + parent.encode() for parent in parents]
        lines += [b"author " + SMOKE_AUTHOR, b"committer " + SMOKE_AUTHOR]
        return self.add("commit", b"\n".join(lines) + b"\n\n" + message.encode() + b"\n")

    def archive(self, head, delta, extra=None, worktree=None):
        refs = dict(self.refs) if not delta else {}
        refs[self.branch] = head
        manifest = self.metadata(head, delta)
        manifest.update(extra or {})
        manifest.update({"format": "mistwarp-project", "version": 1, "commits": [], "graph": {}})
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("mwp.json", json.dumps(manifest))
            archive.writestr(".git/HEAD", "ref: refs/heads/%s\n" % self.branch)
            for branch, oid in sorted(refs.items()):
                archive.writestr(".git/refs/heads/" + branch, oid + "\n")
            objects = dict(self.added) if delta else dict(self.objects, **self.added)
            for oid, compressed in sorted(objects.items()):
                archive.writestr(".git/objects/%s/%s" % (oid[:2], oid[2:]), compressed)
            for name, content in sorted((worktree or {}).items()):
                archive.writestr(name, content)
        return buffer.getvalue()

    def metadata(self, head, delta):
        return {"head": head, "branch": self.branch, "delta": delta, "baseHead": self.head() if delta else None, "worktree": False}


def raw_get(server, path, who):
    request = urllib.request.Request(server.base + path, method="GET")
    request.add_header("Authorization", "Bearer tok_" + who)
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read()
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


def real_id(ids, alias):
    return next(real for real, known in ids.items() if known == alias)


def committed_workspace(server, ids, alias, who, message, delta=False, same_tree=False):
    history = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, alias), who))
    tree = history.tree_of(history.head())
    if not same_tree:
        tree = history.tree_with(tree, "smoke-notes.txt", message.encode())
    head = history.commit(tree, [history.head()], message)
    return history.archive(head, delta), json.dumps(history.metadata(head, delta))


def staged_part(server, step, path, who, kind, data, name, chunks=1):
    status, started = step(name + " start", "POST", path + "/upload-parts", who, {"kind": kind, "name": "", "size": len(data), "chunks": chunks})
    token = started.get("token", "") if isinstance(started, dict) else ""
    cut = (len(data) + chunks - 1) // chunks
    for index in range(chunks):
        part = data[index * cut:(index + 1) * cut]
        status, chunk = step("%s chunk %d" % (name, index), "POST", path + "/upload-parts/%s/chunk" % token, who, form=({"index": str(index)}, {"chunk": part}))
        for field, sent in (("received", min(len(data), (index + 1) * cut)), ("size", len(data))):
            if isinstance(chunk, dict) and chunk.get(field) == sent:
                chunk[field] = "<bytes sent>"
    return token


def complete_part(step, path, who, token, name):
    step(name, "POST", path + "/upload-parts/%s/complete" % token, who, {})


def editor_history_checks(server):
    project_id = server.call("POST", "/v1/projects", "sam", {"title": "Editor history"})[1]["id"]
    path = "/v1/projects/" + project_id
    sb3 = default_sb3()
    server.upload(project_id, "sam", sb3)

    def project():
        return server.call("GET", path + "/editor", "sam")[1]["project"]

    def workspace():
        return History(raw_get(server, path + "/workspace.mwp", "sam"))

    def save(opened, name, worktree=False, rewind=False, start=None, match=None, local_parent=False):
        history = workspace()
        base = history.head()
        history.branch = name
        tip = history.refs.get(start or name, base)
        history.refs[name] = base
        if local_parent:
            tree = history.tree_with(history.tree_of(tip), "level.txt", b"intermediate")
            tip = history.commit(tree, [tip], "Local change")
        oid = tip
        if rewind:
            oid = initial["gitHead"]
        elif not worktree:
            tree = history.tree_of(history.refs[match]) if match else history.tree_with(history.tree_of(tip), "level.txt", (name + " work").encode())
            oid = history.commit(tree, [tip], "Edit " + name)
        metadata = history.metadata(oid, True)
        metadata["worktree"] = worktree
        data = history.archive(oid, True, {"worktree": worktree}, {"level.txt": b"edits"} if worktree else {})
        form = {"git": json.dumps(metadata), "expectedHead": opened["gitHead"],
                "expectedEdited": str(opened["edited"]), "expectedRevision": opened.get("saveRevision", "")}
        return server.form(path + "/upload", "sam", form, {"workspace": data, "project": sb3})[:2]

    initial = project()
    server.call("PUT", path, "sam", {"title": "A new title"})
    stable = project()
    code, reply = save(initial, "main", worktree=True)
    edits = project()
    stale_status, stale = save(initial, "main", worktree=True)
    stale_boot_code, stale_boot = server.form(path + "/history/bootstrap", "sam", {
        "expectedRevision": initial.get("saveRevision", "")
    }, {})[:2]
    boot_code, boot = server.form(path + "/history/bootstrap", "sam", {
        "expectedRevision": edits.get("saveRevision", "")
    }, {})[:2]
    draft_code, draft = save(edits, "draft")
    draft_head = project()
    main_code, main = save(draft_head, "main")
    main_head = project()
    empty_code, empty = save(main_head, "draft")
    merge_status, prepared = server.call("POST", path + "/branches/merge", "sam", {"source": "draft", "target": "main"})[:2]
    listing = server.call("GET", path + "/commits", "sam")[1]
    changed_code, _ = save(main_head, "main", worktree=True)
    changed = project()
    merge_data = {
        "mergeSourceBranch": "draft", "mergeTargetBranch": "main",
        "mergeSourceHead": draft_head["gitHead"], "mergeTargetHead": main_head["gitHead"],
        "expectedRevision": prepared.get("expectedRevision", "")
    }
    restore_data = {
        "restoreCommit": initial["gitHead"], "expectedHead": main_head["gitHead"],
        "expectedRevision": listing.get("saveRevision", "")
    }
    stale_merge_code, stale_merge = server.form(path + "/upload", "sam", merge_data, {
        "project": sb3, "mergeTree": zip_files({"level.txt": b"merged"})
    })[:2]
    stale_restore_code, stale_restore = server.form(path + "/upload", "sam", restore_data, {"project": sb3})[:2]
    dirty_prepare_status, dirty_prepare = server.call("POST", path + "/branches/merge", "sam", {
        "source": "draft", "target": "main"
    })[:2]
    dirty_merge_code, dirty_merge = server.form(path + "/upload", "sam", dict(merge_data, expectedRevision=""), {
        "project": sb3, "mergeTree": zip_files({"level.txt": b"merged"})
    })[:2]
    intact = project().get("saveRevision") == changed.get("saveRevision")
    switch_code, switched = save(changed, "draft", worktree=True)
    after_switch = project()
    rewind_status, rewind = save(after_switch, "main", rewind=True)
    final = workspace()
    kept_revision = project().get("saveRevision") == after_switch.get("saveRevision")
    fresh_empty_code, fresh_empty = save(after_switch, "empty", start="main", match="main")
    equal_code, _ = save(after_switch, "sibling", start="main", match="draft")
    sibling = project()
    local_code, _ = save(sibling, "unpublished", start="main", match="sibling", local_parent=True)
    return {
        "first branch commit compares against its parent": equal_code == 200 and sibling["gitBranch"] == "sibling",
        "new branch compares an unpublished parent": local_code == 200 and project()["gitBranch"] == "unpublished",
        "new branch empty commit rejected": fresh_empty_code == 409 and fresh_empty.get("code") == "no_changes",
        "changed during preparation": changed_code == 200 and changed["gitHead"] == main_head["gitHead"] and changed.get("saveRevision") != main_head.get("saveRevision") and intact,
        "merge into a dirty project refused": dirty_prepare_status == 409 and dirty_prepare.get("code") == "uncommitted_changes",
        "legacy merge preserves uncommitted work": dirty_merge_code == 409 and dirty_merge.get("code") == "uncommitted_changes",
        "stale branch merge refused": merge_status == 200 and prepared.get("expectedRevision") == main_head.get("saveRevision") and stale_merge_code == 409 and stale_merge.get("code") == "head_changed",
        "stale restore refused": listing.get("saveRevision") == main_head.get("saveRevision") and stale_restore_code == 409 and stale_restore.get("code") == "head_changed",
        "metadata permits saving": bool(initial.get("saveRevision")) and initial.get("saveRevision") == stable.get("saveRevision") and code == 200,
        "worktree changes the revision only": initial["gitHead"] == edits["gitHead"] and initial.get("saveRevision") != edits.get("saveRevision") and reply.get("project", {}).get("saveRevision") == edits.get("saveRevision"),
        "stale same-head save refused": stale_status == 409 and stale.get("code") == "head_changed",
        "stale bootstrap refused": stale_boot_code == 409 and stale_boot.get("code") == "head_changed",
        "existing bootstrap reused": boot_code == 200 and boot.get("saveRevision") == edits.get("saveRevision") and boot.get("head") == edits["gitHead"],
        "empty commit checked against its own branch": empty_code == 409 and empty.get("code") == "no_changes",
        "sibling commit saved": main_code == draft_code == 200 and main_head["gitHead"] != draft_head["gitHead"],
        "switch preserved both tips": switch_code == 200 and after_switch["gitBranch"] == "draft" and final.refs.get("main") == main_head["gitHead"] and final.refs.get("draft") == draft_head["gitHead"],
        "rewind refused": rewind_status == 409 and rewind.get("code") == "history_diverged" and kept_revision,
    }


def r2_checks(binary, keep):
    server = Server(binary, keep, r2=True)
    stored = server.r2.objects
    checks = {}
    try:
        server.call("POST", "/v1/agreement/accept", "sam", {})
        body, thumbnail = b"<svg/>", b"\x89PNG backpack"
        fields = {"type": "costume", "mime": "image/svg+xml", "name": "Cat", "thumbnailMime": "image/png"}
        status, added, _ = server.form("/v1/me/backpack", "sam", fields, {"body": body, "thumbnail": thumbnail})
        checks["backpack item saved"] = status in (200, 201)
        checks["backpack bytes reach r2"] = sorted(item["body"] for item in stored.values()) == sorted([body, thumbnail])
        listed = server.call("GET", "/v1/me/backpack", "sam")[1].get("items") or [{}]
        status, _, _ = server.call("DELETE", "/v1/me/backpack/" + str(listed[0].get("id")), "sam")
        checks["backpack delete clears r2"] = status == 200 and not stored
        created = server.call("POST", "/v1/projects", "sam", {"title": "R2"})[1]
        project_id = str(created.get("id", ""))
        project = server.read_project(project_id)
        server.halt()
        key = "projects/%s/project.json" % project_id
        project.update({"pendingJson": True, "jsonGzip": True, "jsonKey": key, "edited": 1700000000000})
        project.update({name: 1700000000000 for name, value in project.items() if isinstance(value, (int, float)) and value > 1.6e12})
        with open(os.path.join(server.dir, "data", "projects", project_id + ".json"), "w") as handle:
            json.dump(project, handle)
        os.makedirs(os.path.join(server.dir, "data", "staging"), exist_ok=True)
        staged = gzip.compress(json.dumps(PROJECT_JSON).encode())
        with open(os.path.join(server.dir, "data", "staging", project_id + ".json"), "wb") as handle:
            handle.write(staged)
        try:
            server.start()
            checks["starts with a staged project due"] = True
        except RuntimeError:
            checks["starts with a staged project due"] = False
        checks["staged project reaches r2"] = [(item["body"], item["encoding"]) for item in stored.values()] == [(staged, "gzip")]
        checks["staged project is no longer pending"] = not server.read_project(project_id).get("pendingJson")
        if checks["starts with a staged project due"]:
            status, parsed, _ = server.call("GET", "/v1/projects/%s/project.json" % project_id, "sam")
            checks["staged project reads back"] = status == 200 and parsed == PROJECT_JSON
    finally:
        server.stop()
    return checks


def upload_flow(server, step, ids, steps):
    status, bare = step("create project for an sb3 without project.json", "POST", "/v1/projects", "sam", {"title": "No project.json"})
    ids[str(bare.get("id", "")) if isinstance(bare, dict) else ""] = "<no-json>"
    for name, sb3 in (("upload sb3 without project.json", sb3_archive(None, {"readme.txt": "no project here"})), ("upload after an sb3 without project.json", sb3_archive(project_with_costumes([])))):
        step(name, "POST", "/v1/projects/<no-json>/upload", "sam", form=({}, {"project": sb3}), timeout=5)
    status, created = step("history create", "POST", "/v1/projects", "sam", {"title": "History smoke"})
    ids[str(created.get("id", ""))] = "<history>"
    path = "/v1/projects/<history>"
    asset_name, asset_content = svg_asset("first")
    other_name, other_content = svg_asset("second")
    plain = sb3_archive(project_with_costumes([]))

    def upload(name, fields=None, files=None, who="sam"):
        return step(name, "POST", path + "/upload", who, form=(fields or {}, files if files is not None else {"project": plain}))

    def head_and_edited():
        status, project = server.call("GET", "/v1/projects/" + real_id(ids, "<history>"), "sam")[:2]
        return str(project.get("gitHead") or (project.get("project") or {}).get("gitHead") or ""), str(project.get("edited") or (project.get("project") or {}).get("edited") or "")

    upload("upload refused for stranger", who="alice")
    upload("upload missing project file", files={})
    upload("upload invalid sb3", files={"project": b"not a zip"})
    upload("upload corrupt sb3", files={"project": corrupt_zip("project.json", json.dumps(project_with_costumes([])))})
    upload("upload without targets", files={"project": sb3_archive(project_with_costumes([], targets=False))})
    upload("upload missing asset", files={"project": sb3_archive(project_with_costumes([asset_name]))})
    upload("upload asset hash mismatch", files={"project": sb3_archive(project_with_costumes([asset_name]), {asset_name: other_content})})
    upload("upload invalid extension sources", {"extensions": "not json"})
    upload("upload unsavable extension url", files={"project": sb3_archive(project_with_costumes([], {"bad": "ftp://example.com/x.js"}))})
    upload("upload unread extension source", files={"project": sb3_archive(project_with_costumes([], {"ext": "https://example.com/ext.js"}))})
    with_asset = sb3_archive(project_with_costumes([asset_name], {"ext": "https://example.com/ext.js"}), {asset_name: asset_content})
    upload("upload with asset and extension", {"extensions": json.dumps({"https://example.com/ext.js": "class SmokeExtension {}"})},
           {"project": with_asset, "thumbnail": b"\x89PNG smoke thumbnail"})
    steps.append({"step": "extension records after an upload", "status": 0, "body": server.extension_records()})
    uploaded = server.call("GET", "/v1/projects/" + real_id(ids, "<history>"), "sam")[1].get("project", {})
    steps.append({"step": "extension flag checks", "status": 0, "body": {
        "a project with an extension says so": uploaded.get("usesExtensions") is True,
    }})
    step("check assets", "POST", path + "/assets/check", "sam", {"assets": [asset_name, other_name]})
    step("check invalid asset name", "POST", path + "/assets/check", "sam", {"assets": ["nope"]})
    step("check assets not a list", "POST", path + "/assets/check", "sam", {"assets": "x"})
    sparse = sb3_archive(project_with_costumes([asset_name], {"ext": "https://example.com/ext.js"}))
    upload("upload sparse", {"extensions": json.dumps({"https://example.com/ext.js": "class SmokeExtension {}"})}, {"project": sparse})
    upload("upload second asset", files={"project": sb3_archive(project_with_costumes([asset_name, other_name]), {other_name: other_content})})
    wide_name, wide_content = svg_asset("\u00fcn\u00efc\u00f6d\u00e9 \u2713 " * 400)
    wide_project = project_with_costumes([asset_name, other_name, wide_name])
    wide_project["targets"][0]["variables"] = {"wide": ["\u00e9\u2713", "\u00e9\u2713\U0001F600" * 3000]}
    upload("upload non-ascii project", files={"project": sb3_archive(wide_project, {wide_name: wide_content})})
    big_content = b"\0" * (10 * 1024 * 1024 + 1)
    big_name = hashlib.md5(big_content).hexdigest() + ".svg"
    upload("upload oversized asset", files={"project": sb3_archive(project_with_costumes([big_name]), {big_name: big_content}, zipfile.ZIP_DEFLATED)})
    with server.faulty("extensions"):
        upload("upload extension store failure", {"extensions": json.dumps({"https://example.com/fault.js": "class FaultExtension {}"})},
               {"project": sb3_archive(project_with_costumes([], {"ext": "https://example.com/fault.js"}))})
    workspaces_before = server.blob_inventory().get("project-workspaces", 0)
    archive, metadata = committed_workspace(server, ids, "<history>", "sam", "Extension store failure")
    with server.faulty("extensions"):
        upload("upload extension store failure with history", {"git": metadata, "extensions": json.dumps({"https://example.com/fault.js": "class FaultExtension {}"})},
               {"project": sb3_archive(project_with_costumes([], {"ext": "https://example.com/fault.js"})), "workspace": archive})
    steps.append({"step": "history left by the extension store failure", "status": 0, "body": {
        "newWorkspaceBlobs": server.blob_inventory().get("project-workspaces", 0) - workspaces_before,
    }})
    unpublished = project_with_costumes([])
    unpublished["meta"]["agent"] = "unpublished"
    with server.faulty(os.path.join("blobs", "project-json")):
        upload("upload json store failure", files={"project": sb3_archive(unpublished), "thumbnail": b"\x89PNG unpublished thumbnail"})
    unsaved = project_with_costumes([])
    unsaved["meta"]["agent"] = "unsaved"
    with server.faulty("projects"):
        upload("upload metadata save failure", files={"project": sb3_archive(unsaved), "thumbnail": b"\x89PNG unsaved thumbnail"})
    steps.append({"step": "thumbnail after failed uploads", "status": 0, "body": server.thumbnail(real_id(ids, "<history>"))})
    history_path = "/v1/projects/" + real_id(ids, "<history>")
    server.form(history_path + "/thumbnail", "sam", {}, {"thumbnail": opaque_png(960, 720)})
    thumb_url = server.call("GET", history_path, "sam")[1].get("project", {}).get("thumbUrl", "").replace(server.base, "")
    plain_path = thumb_url.split("?", 1)[0]
    full_status, full, full_headers = server.call("GET", thumb_url)
    small_status, small, small_headers = server.call("GET", thumb_url + "&w=240")
    odd_status, odd, _ = server.call("GET", thumb_url + "&w=abc")
    steps.append({"step": "small thumbnail checks", "status": 0, "body": {
        "the full thumbnail is a png": full_status == 200 and full_headers.get("Content-Type") == "image/png",
        "a small one is a smaller jpeg": small_status == 200 and small_headers.get("Content-Type") == "image/jpeg" and small.get("rawBytes", 0) < full.get("rawBytes", 0),
        "an unreadable width gives the full thumbnail": odd_status == 200 and odd == full,
        "a private small thumbnail needs its key": server.call("GET", plain_path + "?w=240")[0] == 404,
    }})

    steps.append({"step": "featured checks", "status": 0, "body": featured_checks(server)})
    seen_project, seen_results = exposure_checks(server)
    ids[seen_project] = "<seen>"
    steps.append({"step": "exposure checks", "status": 0, "body": seen_results})

    created_status, tagged, _ = server.call("POST", "/v1/projects", "sam", {"title": "Tagged", "tags": ["Games", "bad tag!", 3]})
    tagged_path = f"/v1/projects/{tagged.get('id')}"
    tagged_tags = server.call("GET", tagged_path, "sam")[1].get("project", {}).get("tags")
    odd_status, odd_created, _ = server.call("POST", "/v1/projects", "sam", {"title": "Odd tags", "tags": "games"})
    steps.append({"step": "tagged create checks", "status": 0, "body": {
        "a project can be created with tags": created_status == 201 and tagged_tags == ["games", "3"],
        "tags that are not a list are ignored": odd_status == 201,
    }})
    for made, name in ((tagged, "<tagged>"), (odd_created, "<odd-tags>")):
        ids[str(made.get("id", ""))] = name
        server.call("DELETE", f"/v1/projects/{made.get('id')}", "sam")

    ai_project, ai_results = ai_disclosure_checks(server)
    ids[ai_project] = "<ai>"
    steps.append({"step": "AI disclosure checks", "status": 0, "body": ai_results})
    build_project, build_results = build_kind_checks(server)
    ids[build_project] = "<build>"
    steps.append({"step": "build kind checks", "status": 0, "body": build_results})
    song_projects, song_results = player_sound_checks(server)
    for index, song_project in enumerate(song_projects):
        ids[song_project] = "<song %d>" % index
    steps.append({"step": "player sound checks", "status": 0, "body": song_results})
    evidence_projects, evidence_results = report_evidence_checks(server)
    for index, evidence_project in enumerate(evidence_projects):
        ids[evidence_project] = "<evidence %d>" % index
    steps.append({"step": "report evidence checks", "status": 0, "body": evidence_results})

    head, edited = head_and_edited()
    upload("upload stale edited", {"expectedEdited": "1"})
    upload("upload stale head", {"expectedHead": ZERO_HEAD})
    upload("upload replace without head", {"replaceHistory": "true"})
    upload("upload replace without workspace", {"replaceHistory": "true", "expectedHead": head})
    upload("upload invalid git metadata", {"git": "not json"})
    upload("upload stale delta base", {"git": json.dumps({"delta": True, "baseHead": ZERO_HEAD})})
    upload("upload invalid restore commit", {"restoreCommit": "xyz"})
    upload("upload invalid workspace token", {"workspaceToken": "!!"})
    upload("upload expired workspace token", {"workspaceToken": "abc123"})
    upload("upload invalid merge tree token", {"mergeTreeToken": "!!"})
    upload("upload unsafe workspace", files={"project": plain, "workspace": b"not a zip"})
    missing = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<history>"), "sam"))
    missing_head = missing.commit(missing.tree_of(missing.head()), [missing.head()], "Missing worktree asset")
    upload("upload missing worktree asset", {"git": json.dumps(missing.metadata(missing_head, False))},
           {"project": plain, "workspace": missing.archive(missing_head, False, {"worktreeAssets": {"costume.svg": "0" * 32 + ".svg"}})})
    unrelated = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<history>"), "sam"))
    unrelated_root = unrelated.commit(unrelated.add("tree", b"100644 other.txt\x00" + bytes.fromhex(unrelated.add("blob", b"other"))), [], "Unrelated history")
    unrelated.objects = {}
    unrelated.refs = {unrelated.branch: unrelated_root}
    upload("upload unrelated history", {"git": json.dumps(unrelated.metadata(unrelated_root, False))},
           {"project": plain, "workspace": unrelated.archive(unrelated_root, False)})
    upload("upload replace as editor session", {"replaceHistory": "true", "expectedHead": head}, who="sam_editor")

    unchanged = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<history>"), "sam"))
    upload("upload unchanged workspace", {"git": json.dumps(unchanged.metadata(unchanged.head(), False))},
           {"project": plain, "workspace": unchanged.archive(unchanged.head(), False)})
    archive, metadata = committed_workspace(server, ids, "<history>", "sam", "Same tree", same_tree=True)
    upload("upload same tree commit", {"git": metadata}, {"project": plain, "workspace": archive})
    archive, metadata = committed_workspace(server, ids, "<history>", "sam", "Full save")
    upload("upload full workspace", {"git": metadata}, {"project": plain, "workspace": archive})
    archive, metadata = committed_workspace(server, ids, "<history>", "sam", "Delta save", delta=True)
    upload("upload delta workspace", {"git": metadata}, {"project": plain, "workspace": archive})
    archive, metadata = committed_workspace(server, ids, "<history>", "sam", "Staged save", delta=True)
    token = staged_part(server, step, path, "sam", "workspace", archive, "stage workspace", chunks=2)
    upload("upload unfinished staged workspace", {"git": metadata, "workspaceToken": token})
    complete_part(step, path, "sam", token, "complete staged workspace")
    replay_complete, _ = step("retry staged workspace completion", "POST",
                              path + "/upload-parts/%s/complete" % token, "sam", {})
    snapshot_token = staged_part(server, step, path, "sam", "project", plain, "stage project", chunks=2)
    chunk_path = path + "/upload-parts/%s/chunk" % snapshot_token
    replay_status, replay = step("retry stored project chunk", "POST", chunk_path, "sam",
                                 form=({"index": "0"}, {"chunk": plain[:(len(plain) + 1) // 2]}))
    changed_status, _ = step("retry project chunk with different bytes", "POST", chunk_path, "sam",
                             form=({"index": "0"}, {"chunk": b"changed"}))
    complete_part(step, path, "sam", snapshot_token, "complete staged project")
    fields = {"git": metadata, "workspaceToken": token, "projectToken": snapshot_token}
    foreign_status, _ = step("staged project token refused for another project", "POST",
                             "/v1/projects/<no-json>/upload", "sam", form=({"projectToken": snapshot_token}, {}))
    stale_status, _ = upload("staged project refuses stale save", dict(fields, expectedHead=ZERO_HEAD), {})
    sibling_status, _ = upload("staged project can retry after a bad workspace token", dict(fields, workspaceToken="missing"), {})
    save_status, saved = upload("upload staged project and workspace", fields, {})
    reused_project, _ = upload("upload reused project token", {"projectToken": snapshot_token}, {})
    reused_workspace, _ = upload("upload reused workspace token", {"workspaceToken": token})
    abandoned = staged_part(server, step, path, "sam", "project", plain, "stage abandoned project")
    discard_path = path + "/upload-parts/%s/discard" % abandoned
    foreign_discard, _ = step("stranger cannot discard project upload", "POST", discard_path, "alice", {})
    discard_status, _ = step("discard abandoned project upload", "POST", discard_path, "sam_editor", {})
    discard_retry, _ = step("retry project discard", "POST", discard_path, "sam_editor", {})
    discarded_status, _ = upload("discarded project token refused", {"projectToken": abandoned}, {})
    steps.append({"step": "staged project checks", "status": 0, "body": {
        "workspace completion can be retried": replay_complete == 201,
        "chunk retry did not duplicate bytes": replay_status == 200 and replay.get("received") == len(plain),
        "changed bytes are rejected": changed_status == 400,
        "token is bound to the project": foreign_status == 400,
        "stale save leaves the upload available": stale_status == 409 and save_status == 200,
        "bad workspace leaves the project archive available": sibling_status == 400 and save_status == 200,
        "staged save advances history": saved.get("project", {}).get("gitHead") == json.loads(metadata)["head"],
        "tokens are single use": reused_project == 400 and reused_workspace == 400,
        "only the uploader can discard, including from an editor session": foreign_discard == 400 and discard_status == 200,
        "discard is idempotent and releases the token": discard_retry == 200 and discarded_status == 400,
    }})

    first = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<history>"), "sam"))
    oldest = first.head()
    while True:
        parents = [line[7:].decode() for line in first.read(oldest)[1].split(b"\n\n", 1)[0].split(b"\n") if line.startswith(b"parent ")]
        if not parents:
            break
        oldest = parents[0]
    upload("upload restore", {"restoreCommit": oldest, "restoreMessage": "Restore the first version"})
    upload("upload restore unknown commit", {"restoreCommit": "1" * 40})

    step("create branch", "POST", path + "/branches", "sam", {"name": "feature"})
    status, listed = step("list branches", "GET", path + "/branches", "sam")
    heads = {branch.get("name"): branch.get("head") for branch in (listed.get("branches") or [])} if isinstance(listed, dict) else {}
    merged = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<history>"), "sam"))
    tree_files = merged.files(merged.tree_of(merged.head()))
    tree_files["smoke-merge.txt"] = b"merged"
    merge_tree = zip_files(tree_files)
    branch_fields = {"mergeSourceBranch": "feature", "mergeTargetBranch": "main", "mergeSourceHead": heads.get("feature", ""), "mergeTargetHead": heads.get("main", "")}
    upload("upload branch merge stale", dict(branch_fields, mergeSourceHead=ZERO_HEAD), {"project": plain, "mergeTree": merge_tree})
    upload("upload branch merge same branch", dict(branch_fields, mergeSourceBranch="main", mergeSourceHead=heads.get("main", "")), {"project": plain, "mergeTree": merge_tree})
    upload("upload branch merge invalid tree", branch_fields, {"project": plain, "mergeTree": b"not a zip"})
    upload("upload branch merge corrupt tree", branch_fields, {"project": plain, "mergeTree": corrupt_zip("smoke-merge.txt", "a corrupt merge tree")})
    upload("upload branch merge", branch_fields, {"project": plain, "mergeTree": merge_tree})
    upload("upload pull not open", {"pullId": "99"}, {"project": plain, "mergeTree": merge_tree})
    upload("upload merge tree without target", {}, {"project": plain, "mergeTree": merge_tree})

    step("share team", "PUT", path, "sam", {"collaborators": [{"username": "alice", "role": "editor"}]})
    upload("upload live editor without edited", who="alice")
    upload("upload live editor history refused", {"expectedEdited": "1", "restoreCommit": oldest}, who="alice")
    head, edited = head_and_edited()
    upload("upload live editor", {"expectedEdited": edited}, who="alice")

    private_head, _ = head_and_edited()
    step("commit summaries of a private project signed out", "GET", path + "/commit-summaries?shas=" + private_head)
    step("commit summaries of a private project as a stranger", "GET", path + "/commit-summaries?shas=" + private_head, "bob")
    step("commit summaries of a private project as an editor", "GET", path + "/commit-summaries?shas=" + private_head, "alice")
    step("share history", "POST", path + "/visibility", "sam", {"visibility": "public"})
    status, remixed = step("remix history", "POST", path + "/remix", "alice", {})
    remix_id = str(remixed.get("id", "") or (remixed.get("project") or {}).get("id", "")) if isinstance(remixed, dict) else ""
    ids[remix_id] = "<history-remix>"
    archive, metadata = committed_workspace(server, ids, "<history-remix>", "alice", "Remix change")
    step("upload remix change", "POST", "/v1/projects/<history-remix>/upload", "alice", form=({"git": metadata}, {"project": plain, "workspace": archive}))
    status, pull = step("open pull", "POST", path + "/pulls", "alice", {"sourceProjectId": remix_id, "title": "Smoke pull", "body": "From the remix"})
    pull_index = str(((pull.get("pull") or {}).get("index", "")) if isinstance(pull, dict) else "")
    step("pull changes", "GET", path + "/pulls/" + pull_index + "/diff?view=changes", "sam")
    step("pull changes as stranger", "GET", path + "/pulls/" + pull_index + "/diff?view=changes", "bob")
    status, bob_project = step("bob create", "POST", "/v1/projects", "bob", {"title": "Bob smoke"})
    ids[str(bob_project.get("id", "")) if isinstance(bob_project, dict) else ""] = "<bob>"
    with server.faulty("projects"):
        step("upload unsaved first save of the day", "POST", "/v1/projects/<bob>/upload", "bob", form=({}, {"project": sb3_archive(unsaved), "thumbnail": b"\x89PNG bob thumbnail"}))
    steps.append({"step": "after an unsaved first save of the day", "status": 0, "body": {
        "thumbnail": server.thumbnail(real_id(ids, "<bob>")), "creatingStreak": server.profile("bob").get("creatingStreak"),
    }})
    status, bob_remixed = step("remix history for bob", "POST", path + "/remix", "bob", {})
    bob_remix_id = str(bob_remixed.get("id", "") or (bob_remixed.get("project") or {}).get("id", "")) if isinstance(bob_remixed, dict) else ""
    ids[bob_remix_id] = "<history-remix-bob>"
    archive, metadata = committed_workspace(server, ids, "<history-remix-bob>", "bob", "Bob change")
    step("upload bob remix change", "POST", "/v1/projects/<history-remix-bob>/upload", "bob", form=({"git": metadata}, {"project": plain, "workspace": archive}))
    status, bob_pull = step("open bob pull", "POST", path + "/pulls", "bob", {"sourceProjectId": bob_remix_id, "title": "Bob pull", "body": "From a deleted remix"})
    bob_pull_index = str(((bob_pull.get("pull") or {}).get("index", "")) if isinstance(bob_pull, dict) else "")
    bob_remix = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % bob_remix_id, "bob"))
    bob_tree = zip_files(bob_remix.files(bob_remix.tree_of(bob_remix.head())))
    step("delete bob remix", "DELETE", "/v1/projects/<history-remix-bob>", "bob")
    head, edited = head_and_edited()
    upload("upload pull merge from deleted remix", {"pullId": bob_pull_index, "expectedHead": head}, {"project": plain, "mergeTree": bob_tree})
    remix = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % remix_id, "alice"))
    pull_tree = zip_files(remix.files(remix.tree_of(remix.head())))
    head, edited = head_and_edited()
    upload("upload pull merge stale head", {"pullId": pull_index, "expectedHead": ZERO_HEAD}, {"project": plain, "mergeTree": pull_tree})
    tree_token = staged_part(server, step, path, "sam", "mergeTree", pull_tree, "stage merge tree")
    upload("upload pull merge with unfinished tree", {"pullId": pull_index, "expectedHead": head, "mergeTreeToken": tree_token})
    complete_part(step, path, "sam", tree_token, "complete staged merge tree")
    upload("upload pull merge", {"pullId": pull_index, "expectedHead": head, "mergeTreeToken": tree_token})
    step("merged pull", "GET", path + "/pulls/" + pull_index, "sam")
    status, comment = step("comment on pull", "POST", path + "/pulls/" + pull_index + "/comments", "sam", {"content": "Thanks for this"})
    step("comment on pull without content", "POST", path + "/pulls/" + pull_index + "/comments", "sam", {})
    step("pull after a comment", "GET", path + "/pulls/" + pull_index, "sam")
    comment_id = str(((comment.get("comment") or {}).get("id", "")) if isinstance(comment, dict) else "")
    step("delete pull comment", "DELETE", path + "/pulls/" + pull_index + "/comments/" + comment_id, "sam")
    step("delete missing pull comment", "DELETE", path + "/pulls/" + pull_index + "/comments/nope", "sam")
    step("pull after deleting the comment", "GET", path + "/pulls/" + pull_index, "sam")
    head, edited = head_and_edited()
    step("credit commit co-author", "PATCH", path + "/commits/" + head, "sam", {"coAuthors": ["alice"]})
    step("credit unknown commit", "PATCH", path + "/commits/" + "1" * 40, "sam", {"coAuthors": ["alice"]})
    step("credit commit as stranger", "PATCH", path + "/commits/" + head, "bob", {"coAuthors": ["alice"]})
    step("commit co-authors", "GET", path + "/commits/" + head + "/co-authors")
    step("commit changes", "GET", path + "/commits/" + head + "/changes", "sam")
    step("commit changes signed out", "GET", path + "/commits/" + head + "/changes")
    step("changes of unknown commit", "GET", path + "/commits/" + "1" * 40 + "/changes", "sam")
    step("commit inline", "GET", path + "/commits/" + head + "?inline=1", "sam")
    status, last = server.call("GET", "/v1/projects/%s/commits/%s/last-commits" % (real_id(ids, "<history>"), head), "sam")[:2]
    last_commits = last.get("commits") or {} if isinstance(last, dict) else {}
    steps.append({"step": "commit last commits", "status": status, "body": {
        "complete": last.get("complete") if isinstance(last, dict) else None,
        "paths": {name: (last_commits.get(sha) or {}).get("message") for name, sha in ((last.get("paths") or {}) if isinstance(last, dict) else {}).items()},
    }})
    status, tree = step("commit tree", "GET", path + "/commits/" + head + "/tree", "sam")
    tree_paths = sorted(str(item.get("path", "")) for item in (tree.get("files") or [])) if isinstance(tree, dict) else []
    for tree_path in tree_paths:
        step("commit file " + tree_path, "GET", path + "/commits/" + head + "/file?path=" + urllib.parse.quote(tree_path), "sam")
    if tree_paths:
        step("commit file signed out", "GET", path + "/commits/" + head + "/file?path=" + urllib.parse.quote(tree_paths[0]))
        directory = tree_paths[-1].rpartition("/")[0]
        if directory:
            step("commit file of a directory", "GET", path + "/commits/" + head + "/file?path=" + urllib.parse.quote(directory), "sam")
    step("commit file missing", "GET", path + "/commits/" + head + "/file?path=missing.txt", "sam")
    step("commit file invalid path", "GET", path + "/commits/" + head + "/file?path=../x", "sam")
    step("commit file of unknown commit", "GET", path + "/commits/" + "1" * 40 + "/file?path=project.json", "sam")
    burst = [server.call("GET", "/v1/projects/%s/commits/%s/file?path=%s" % (real_id(ids, "<history>"), head, urllib.parse.quote(tree_path)), "sam") for tree_path in tree_paths]
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
        parallel = list(pool.map(lambda tree_path: server.call("GET", "/v1/projects/%s/commits/%s/file?path=%s" % (real_id(ids, "<history>"), head, urllib.parse.quote(tree_path)), "sam"), tree_paths * 8))
    steps.append({"step": "commit files in parallel match", "status": 0, "body": all(
        result[0] == burst[index % len(burst)][0] and result[1] == burst[index % len(burst)][1] for index, result in enumerate(parallel)
    ) if burst else True})
    step("commit summaries", "GET", path + "/commit-summaries?shas=" + head + ",nothex," + "1" * 40 + "," + head, "sam")
    step("commit summaries signed out", "GET", path + "/commit-summaries?shas=" + head)
    step("commit summaries from cache", "GET", path + "/commit-summaries?shas=" + head, "sam")
    step("commit summaries without shas", "GET", path + "/commit-summaries", "sam")
    step("rename branch", "PATCH", path + "/branches", "sam", {"branch": "feature", "name": "feature-two"})
    step("rename branch as stranger", "PATCH", path + "/branches", "bob", {"branch": "feature-two", "name": "x"})
    step("delete branch", "DELETE", path + "/branches", "sam", {"branch": "feature-two"})
    step("delete missing branch", "DELETE", path + "/branches", "sam", {"branch": "nope"})
    upload("upload merged pull again", {"pullId": pull_index}, {"project": plain, "mergeTree": pull_tree})

    head, edited = head_and_edited()
    fresh = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<history>"), "sam"))
    root_tree = fresh.add("tree", b"100644 replaced.txt\x00" + bytes.fromhex(fresh.add("blob", b"replaced")))
    root = fresh.commit(root_tree, [], "Replaced history")
    fresh.objects = {}
    fresh.refs = {fresh.branch: root}
    replacement = {"replaceHistory": "true", "expectedHead": head, "git": json.dumps(fresh.metadata(root, False))}
    replacement_files = {"project": plain, "workspace": fresh.archive(root, False)}
    project_path = "/v1/projects/" + real_id(ids, "<history>")
    revision = server.call("GET", project_path, "sam")[1].get("project", {}).get("saveRevision", "")

    def approve(who, expected):
        return server.call("POST", project_path + "/history/replacement", who, {"expectedRevision": expected})[:2]

    def replace_from_editor(approval):
        return server.form(project_path + "/upload", "sam_editor", {**replacement, "replaceApproval": approval}, replacement_files)[:2]

    unapproved = replace_from_editor("made-up")
    approved = approve("sam", revision)
    approval = str(approved[1].get("approval", ""))
    self_approved, by_stranger, outdated = approve("sam_editor", revision), approve("alice", revision), approve("sam", "stale")
    replaced = replace_from_editor(approval)
    replacement["expectedHead"] = root
    reused = replace_from_editor(approval)
    steps.append({"step": "history replacement approval checks", "status": 0, "body": {
        "an unknown approval is refused": unapproved[0] == 403 and unapproved[1].get("code") == "editor_scope",
        "the account can approve a replacement": approved[0] == 200 and approval != "",
        "the editor cannot approve its own replacement": self_approved[0] == 403,
        "a stranger cannot approve a replacement": by_stranger[0] in (403, 404),
        "an approval needs the current save": outdated[0] == 409,
        "the editor can replace history with an approval": replaced[0] == 200,
        "an approval works once": reused[0] == 403 and reused[1].get("code") == "editor_scope",
    }})
    replacement["expectedHead"] = head_and_edited()[0]
    upload("upload replace history", replacement, replacement_files)
    step("history after replace", "GET", path + "/branches", "sam")
    step("history quota", "GET", "/v1/me/quota", "sam")
    step("get history project", "GET", path, "sam")


def update_flow(server, step, ids):
    status, created = step("update create", "POST", "/v1/projects", "sam", {"title": "Update smoke"})
    ids[str(created.get("id", ""))] = "<update>"
    path = "/v1/projects/<update>"

    def patch(name, body, who="sam"):
        return step(name, "PUT", path, who, body)

    patch("patch anonymous", {"title": "x"}, who=None)
    patch("patch by stranger", {"title": "x"}, who="alice")
    patch("patch null title", {"title": None})
    patch("patch null description", {"description": None, "notes": None})
    patch("patch text", {"title": "  Updated smoke  ", "description": "About", "instructions": "Press space", "notes": "Thanks"})
    patch("patch empty title", {"title": "   "})
    patch("patch long title", {"title": "t" * 101})
    patch("patch long description", {"description": "d" * 5001})
    patch("patch long instructions", {"instructions": "i" * 5001})
    patch("patch long notes", {"notes": "n" * 5001})
    patch("patch non-ascii description", {"description": "\u00e9\u2713" * 2400})
    patch("patch long non-ascii notes", {"notes": "\u00e9" * 5001})
    patch("patch credit without role", {"credits": [{"who": "Ada"}, {"who": None, "role": "Art"}]})
    patch("patch credits", {"credits": [
        {"who": "Ada", "role": "Art", "url": "https://example.com/ada"},
        {"who": "Bo", "role": "Music", "url": None},
        {"who": "", "role": "skipped"},
        {"who": "w" * 61, "role": "skipped"},
    ]})
    patch("patch credit bad url", {"credits": [{"who": "Ada", "role": "Art", "url": "ftp://example.com"}]})
    patch("patch credit long url", {"credits": [{"who": "Ada", "role": "Art", "url": "https://example.com/" + "u" * 500}]})
    patch("patch too many credits", {"credits": [{"who": "A", "role": "B"}] * 51})
    patch("patch flags", {"commentsOff": True, "remixable": False, "seeInside": True})
    patch("patch price", {"price": 5})
    patch("patch zero price", {"price": 0, "remixable": True})
    patch("patch remix share", {"remixShare": 20})
    patch("patch remix share too high", {"remixShare": 80})
    patch("patch null tag", {"tags": [None, "Games"]})
    patch("patch tags", {"tags": ["Games", "games", "Puzzle", "a", "b", "c", "d", "e", "f", "g", "h", "i", "j"]})
    items = [
        {"id": "Sword", "name": "Sword", "visual": {"type": "image", "url": "data:image/png;base64,AAAB"}},
        {"id": "gem", "name": "Gem", "image": "data:image/png;base64,AAAC"},
        {"id": "hat", "name": "Hat", "visual": {"type": "costume", "assetId": "abcdefgh12", "dataFormat": "PNG"}, "gameAwardable": False},
        {"id": "pixel", "name": "Pixel", "visual": {"type": "image", "url": "data:image/png;base64,AAAA"}},
    ]
    product = {"id": "pack", "name": "Pack", "description": "Starter", "price": 10, "grantsItem": "sword", "icon": "data:image/png;base64,AAAD"}
    patch("patch product without icon", {"gameItems": items, "gameProducts": [{"id": "plain", "name": "Plain", "price": 1}]})
    patch("patch game items and products", {"gameItems": items, "gameProducts": [product]})
    patch("patch product bad id", {"gameProducts": [dict(product, id="Bad Id")]})
    patch("patch product duplicate id", {"gameProducts": [product, product]})
    patch("patch product bad name", {"gameProducts": [dict(product, name="")]})
    patch("patch product bad price", {"gameProducts": [dict(product, price=2000)]})
    patch("patch product bad icon", {"gameProducts": [dict(product, icon="ftp://example.com/i.png")]})
    patch("patch product linked icon", {"gameProducts": [dict(product, icon="https://example.com/i.png")]})
    patch("patch product big icon", {"gameProducts": [dict(product, icon="data:image/png;base64," + "A" * 100001)]})
    patch("patch product bad grant", {"gameProducts": [dict(product, grantsItem="BAD!")]})
    patch("patch product undefined grant", {"gameProducts": [dict(product, grantsItem="ghost")]})
    patch("patch too many products", {"gameProducts": [product] * 51})
    patch("patch item bad id", {"gameItems": [dict(items[0], id="Bad Id")]})
    patch("patch item bad name", {"gameItems": [dict(items[0], name="")]})
    patch("patch item http image", {"gameItems": [dict(items[0], visual={"type": "image", "url": "http://example.com/s.png"})]})
    patch("patch item linked image", {"gameItems": [dict(items[0], visual={"type": "image", "url": "https://example.com/s.png"})]})
    patch("patch item big data image", {"gameItems": [dict(items[0], visual={"type": "image", "url": "data:image/png;base64," + "A" * 100001})]})
    patch("patch item bad costume", {"gameItems": [dict(items[0], visual={"type": "costume", "assetId": "short", "dataFormat": "png"})]})
    patch("patch item without visual", {"gameItems": [{"id": "plain", "name": "Plain"}]})
    patch("patch too many items", {"gameItems": [items[1]] * 101})
    patch("patch items dropping a granted item", {"gameItems": [items[1]]})
    patch("patch inventory bad mode", {"inventoryPolicy": {"mode": "some"}})
    patch("patch inventory too large", {"inventoryPolicy": {"mode": "all", "allowedItems": ["p:x"] * 101}})
    patch("patch inventory bad item", {"inventoryPolicy": {"mode": "allowlist", "allowedItems": ["nope"]}})
    patch("patch inventory bad project", {"inventoryPolicy": {"mode": "allowlist", "allowedProjects": ["../x"]}})
    patch("patch inventory", {"inventoryPolicy": {"mode": "Allowlist", "allowedItems": ["p1:sword", "p1:sword"], "allowedProjects": ["p1", "p1"]}})
    patch("patch compatibility", {"compatibility": {"mobile": True, "keyboard": False, "controller": "yes"}})
    patch("patch branding bad accent", {"branding": {"accentColor": "red"}})
    patch("patch branding long tagline", {"branding": {"tagline": "t" * 121}})
    patch("patch branding without plan", {"branding": {"accentColor": "#123456", "tagline": "Hi"}})
    patch("patch branding cleared", {"branding": {}})
    patch("patch vanity without plan", {"vanitySlug": "smoke-game"})
    patch("patch null vanity", {"vanitySlug": None})
    patch("patch vanity cleared", {"vanitySlug": ""})
    patch("patch group tag ignored", {"groupTag": "somegroup"})
    patch("patch nameless teammate", {"collaborators": [{"role": "editor"}]})
    patch("patch team share too high", {"collaborators": [{"username": "alice", "role": "editor", "share": 60}]})
    patch("patch team unknown user", {"collaborators": [{"username": "ghost_user", "role": "editor"}]})
    patch("patch team duplicate", {"collaborators": [{"username": "alice", "role": "editor"}, {"username": "Alice", "role": "tester"}]})
    patch("patch team total share", {"collaborators": [{"username": "alice", "role": "editor", "share": 40}, {"username": "bob", "role": "tester", "share": 40}]})
    patch("patch team", {"collaborators": [
        {"username": "alice", "role": "Maintainer", "share": 10},
        {"username": "bob", "role": "tester"},
        {"username": "sam", "role": "editor"},
        {"username": "carol", "role": "owner"},
    ]})
    patch("patch team same roles", {"collaborators": [{"username": "alice", "role": "maintainer", "share": 10}, {"username": "bob", "role": "editor"}]})
    step("alice notifications", "GET", "/v1/notifications", "alice")
    step("bob notifications", "GET", "/v1/notifications", "bob")
    patch("patch remix share as maintainer", {"remixShare": 5}, who="alice")
    patch("patch team as maintainer", {"collaborators": []}, who="alice")
    patch("patch title as maintainer", {"title": "Maintained"}, who="alice")
    patch("patch editor session allowed", {"title": "From the editor"}, who="sam_editor")
    patch("patch editor session refused", {"collaborators": []}, who="sam_editor")
    patch("patch transfer as maintainer", {"owner": "bob"}, who="alice")
    patch("patch transfer unknown", {"owner": "ghost_user"})
    patch("patch transfer", {"owner": "bob", "title": "Given away"})
    patch("patch after transfer", {"title": "Mine again"})
    step("get updated project", "GET", path, "bob")
    for name, body in (
        ("patch credits not a list", {"credits": "x"}),
        ("patch credit not an object", {"credits": ["Ada"]}),
        ("patch tags not a list", {"tags": "games"}),
        ("patch compatibility not an object", {"compatibility": "mobile"}),
        ("patch team not a list", {"collaborators": "alice"}),
        ("patch teammate not an object", {"collaborators": ["alice"]}),
        ("patch after bad input", {"title": "Still saving"}),
    ):
        step(name, "PUT", path, "bob", body, timeout=5)
    patch("patch team deleted user", {"collaborators": [{"username": "gone_user", "role": "editor"}]}, who="bob")
    patch("patch transfer to deleted user", {"owner": "gone_user"}, who="bob")
    patch("patch team rotur unavailable", {"collaborators": [{"username": "busy_user", "role": "editor"}]}, who="bob")
    patch("patch transfer rotur unavailable", {"owner": "busy_user"}, who="bob")
    patch("patch team banned user", {"collaborators": [{"username": "banned_user", "role": "editor"}]}, who="bob")
    patch("patch transfer to banned user", {"owner": "banned_user"}, who="bob")


def slow_rotur_flow(server, step, steps, ids):
    status, created = step("slow rotur create", "POST", "/v1/projects", "sam", {"title": "Slow Rotur smoke"})
    project_id = str(created.get("id", "")) if isinstance(created, dict) else ""
    ids[project_id] = "<slow-rotur>"
    results = {}

    def save_team():
        results["teamSave"] = server.call("PUT", "/v1/projects/" + project_id, "sam", {"collaborators": [{"username": "slow_user", "role": "editor"}]})[0]

    saving = threading.Thread(target=save_team)
    saving.start()
    time.sleep(0.5)
    waited = {}

    def timed(name, send):
        started = time.time()
        results[name] = send()
        waited[name] = time.time() - started >= ROTUR_DELAY / 2

    others = [
        threading.Thread(target=timed, args=("rename", lambda: server.call("PUT", "/v1/projects/" + project_id, "sam", {"title": "Renamed during a slow lookup"})[0])),
        threading.Thread(target=timed, args=("upload", lambda: server.upload(project_id, "sam", sb3_archive(project_with_costumes([])))[0])),
    ]
    for other in others:
        other.start()
    for other in others + [saving]:
        other.join()
    stored = server.read_project(project_id)
    steps.append({"step": "saves during a slow Rotur lookup", "status": 0, "body": {
        "statuses": results, "waitedForRotur": waited, "team": stored.get("collaborators"), "title": stored.get("title"),
    }})


def slow_ledger_flow(server, step, steps, ids):
    status, created = step("slow ledger create", "POST", "/v1/projects", "sam", {"title": "Slow ledger smoke"})
    project_id = str(created.get("id", "")) if isinstance(created, dict) else ""
    ids[project_id] = "<slow-ledger>"
    step("slow ledger upload", "POST", "/v1/projects/<slow-ledger>/upload", "sam", form=({}, {"project": sb3_archive(project_with_costumes([]))}))
    step("slow ledger share", "POST", "/v1/projects/<slow-ledger>/visibility", "sam", {"visibility": "public"})
    step("accept agreement lena", "POST", "/v1/agreement/accept", "lena", {})
    results = {}
    waited = {}

    def remix():
        results["remix"] = server.call("POST", "/v1/projects/%s/remix" % project_id, "lena", {}, timeout=60)[0]

    remixing = threading.Thread(target=remix)
    remixing.start()
    time.sleep(0.5)
    asset_name, asset_content = svg_asset("slow ledger")
    started = time.time()
    results["upload"] = server.upload(project_id, "sam", sb3_archive(project_with_costumes([asset_name]), {asset_name: asset_content}))[0]
    waited["upload"] = time.time() - started >= ROTUR_DELAY / 2
    remixing.join()
    time.sleep(0.5)
    for _ in range(ROTUR_DELAY * 20):
        if not FakeRotur.slow_ledger_reads:
            break
        time.sleep(0.1)
    steps.append({"step": "upload during a remix with a slow storage ledger", "status": 0, "body": {
        "statuses": results, "waitedForLedger": waited,
    }})


def locks_flow(server, step, steps, ids):
    status, created = step("locks create", "POST", "/v1/projects", "sam", {"title": "Locks smoke"})
    ids[str(created.get("id", "")) if isinstance(created, dict) else ""] = "<locks>"
    path = "/v1/projects/<locks>"
    shared = "/v1/projects/<history>"
    step("react invalid", "POST", shared + "/react", "alice", {"type": "wow"})
    step("react heart", "POST", shared + "/react", "alice", {"type": "heart"})
    step("react broken heart", "POST", shared + "/react", "alice", {"type": "brokenheart"})
    step("react missing project", "POST", "/v1/projects/nope/react", "alice", {"type": "heart"})
    step("react on a private project", "POST", path + "/react", "alice", {"type": "heart"})
    asset_name, asset_content = svg_asset("staged asset")
    for label, name, content in (("staged asset", asset_name, asset_content), ("mismatched asset", svg_asset("never sent")[0], b"<svg/>")):
        status, started = step("stage " + label + " start", "POST", path + "/upload-parts", "sam", {"kind": "asset", "name": name, "size": len(content), "chunks": 1})
        token = started.get("token", "") if isinstance(started, dict) else ""
        step("stage " + label + " chunk", "POST", path + "/upload-parts/%s/chunk" % token, "sam", form=({"index": "0"}, {"chunk": content}))
        complete_part(step, path, "sam", token, "complete " + label)
    step("check staged asset", "POST", path + "/assets/check", "sam", {"assets": [asset_name]})

    for name, fields, files in (
        ("backpack unsupported type", {"type": "sound", "mime": "text/plain"}, {"body": b"x"}),
        ("backpack missing body", {"type": "costume", "mime": "image/svg+xml"}, {}),
        ("backpack add", {"type": "costume", "mime": "image/svg+xml", "name": "Cat"}, {"body": b"<svg xmlns=\"http://www.w3.org/2000/svg\"/>"}),
        ("backpack add with thumbnail", {"type": "costume", "mime": "image/svg+xml", "name": "Dog", "thumbnailMime": "image/png"}, {"body": b"<svg/>", "thumbnail": b"\x89PNG backpack"}),
    ):
        step(name, "POST", "/v1/me/backpack", "sam", form=(fields, files))
    status, listed = step("backpack list", "GET", "/v1/me/backpack", "sam")
    items = [item.get("id", "") for item in (listed.get("items") or [])] if isinstance(listed, dict) else []
    first = items[0] if items else "none"
    step("backpack rename", "PATCH", "/v1/me/backpack/" + first, "sam", {"name": "Renamed"})
    step("backpack rename missing", "PATCH", "/v1/me/backpack/nope", "sam", {"name": "Renamed"})
    step("backpack rename without name", "PATCH", "/v1/me/backpack/" + first, "sam", {})
    step("backpack delete", "DELETE", "/v1/me/backpack/" + first, "sam")
    step("backpack delete missing", "DELETE", "/v1/me/backpack/" + first, "sam")
    step("backpack bulk delete", "POST", "/v1/me/backpack/delete", "sam", {"ids": items[1:] + ["nope"]})
    step("backpack bulk delete empty", "POST", "/v1/me/backpack/delete", "sam", {"ids": []})
    step("backpack after deletes", "GET", "/v1/me/backpack", "sam")
    step("quota after backpack", "GET", "/v1/me/quota", "sam")

    records = server.extension_records()
    known_hash = sorted(records)[0][:-len(".json")] if records else "0" * 64
    step("admin extension policy refused", "POST", "/v1/admin/extensions/policy", "sam", {"hash": known_hash, "status": "trusted"})
    step("admin extension policy invalid", "POST", "/v1/admin/extensions/policy", "mist", {"hash": "nope", "status": "trusted"})
    step("admin extension policy unknown", "POST", "/v1/admin/extensions/policy", "mist", {"hash": "f" * 64, "status": "trusted"})
    step("admin extension policy trusted", "POST", "/v1/admin/extensions/policy", "mist", {"hash": known_hash, "status": "trusted"})
    step("admin extension url blocked", "POST", "/v1/admin/extensions/url-policy", "mist", {"url": "https://example.com/blocked.js", "blocked": True})
    step("admin extension url blocked again", "POST", "/v1/admin/extensions/url-policy", "mist", {"url": "https://example.com/blocked.js", "blocked": True})
    step("admin extension url bad", "POST", "/v1/admin/extensions/url-policy", "mist", {"url": "ftp://example.com/x.js", "blocked": True})
    steps.append({"step": "extension policy after blocking", "status": 0, "body": {"blockedUrls": server.extension_policy().get("blockedUrls")}})
    step("admin extension url unblocked", "POST", "/v1/admin/extensions/url-policy", "mist", {"url": "https://example.com/blocked.js", "blocked": False})
    steps.append({"step": "extension policy after unblocking", "status": 0, "body": {"blockedUrls": server.extension_policy().get("blockedUrls")}})
    steps.append({"step": "extension records after policy changes", "status": 0, "body": server.extension_records()})


def volatile_key(key):
    return key in VOLATILE_NAMES


def concurrent_flow(server, step, steps, ids):
    status, created = step("concurrent create", "POST", "/v1/projects", "sam", {"title": "Concurrent smoke"})
    project_id = str(created.get("id", "")) if isinstance(created, dict) else ""
    ids[project_id] = "<concurrent>"
    content = b"<svg xmlns=\"http://www.w3.org/2000/svg\"/>" + b" " * (9 * 1024 * 1024)
    name = hashlib.md5(content).hexdigest() + ".svg"
    sb3 = sb3_archive(project_with_costumes([name]), {name: content})
    results = {}

    def upload():
        results["upload"] = server.form("/v1/projects/%s/upload" % project_id, "sam", {}, {"project": sb3})[0]

    uploading = threading.Thread(target=upload)
    uploading.start()
    time.sleep(0.05)
    results["update"] = server.call("PUT", "/v1/projects/" + project_id, "sam", {"title": "Renamed during upload"})[0]
    uploading.join()
    stored = server.read_project(project_id)
    steps.append({"step": "concurrent update and upload", "status": 0, "body": {
        "statuses": results, "title": stored.get("title"), "assets": stored.get("assets"),
    }})


def history_commit(server, ids, alias, who, name, content):
    history = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, alias), who))
    tree = history.tree_with(history.tree_of(history.head()), name, content.encode())
    head = history.commit(tree, [history.head()], "Change " + name)
    return head, history.archive(head, False), json.dumps(history.metadata(head, False))


def project_head(server, ids, alias, who):
    project = server.call("GET", "/v1/projects/" + real_id(ids, alias), who)[1]
    return str(project.get("gitHead") or (project.get("project") or {}).get("gitHead") or ""), project.get("remixFrom") or (project.get("project") or {}).get("remixFrom") or {}


def synced_tree(server, ids, alias, who, head, merge):
    history = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, alias), who))
    files = history.files(history.tree_of(head))
    for change in merge.get("changes") or []:
        if change.get("deleted"):
            files.pop(change["path"], None)
        else:
            files[change["path"]] = base64.b64decode(change.get("content") or "")
    return zip_files(files)


def org_flow(server, step, steps, ids):
    step("org page for a person", "GET", "/v1/orgs/bob")
    step("my orgs", "GET", "/v1/me/orgs", "alice")
    step("org create refused for billing", "POST", "/v1/projects", "alice", {"title": "Not allowed", "org": "studio"})
    step("org create for a person", "POST", "/v1/projects", "dee", {"title": "Not an org", "org": "bob"})
    status, created = step("org create", "POST", "/v1/projects", "dee", {"title": "Studio game", "org": "studio"})
    ids[str(created.get("id", "")) if isinstance(created, dict) else ""] = "<org-project>"
    path = "/v1/projects/<org-project>"
    step("org project as publisher", "GET", path, "sam")
    step("org project edit as publisher", "PUT", path, "sam", {"title": "Studio game 2"})
    step("org project edit as billing", "PUT", path, "alice", {"title": "Nope"})
    status, mine = step("org own create", "POST", "/v1/projects", "bob", {"title": "Bob's game"})
    ids[str(mine.get("id", "")) if isinstance(mine, dict) else ""] = "<bob-project>"
    step("org transfer refused for an outsider", "PUT", "/v1/projects/<bob-project>", "bob", {"owner": "studio"})
    step("org transfer to an org that can't own content", "PUT", "/v1/projects/<bob-project>", "bob", {"owner": "ghoststudio"})
    status, given = step("org transfer by member", "POST", "/v1/projects", "dee", {"title": "Dee's game"})
    ids[str(given.get("id", "")) if isinstance(given, dict) else ""] = "<dee-project>"
    step("org transfer", "PUT", "/v1/projects/<dee-project>", "dee", {"owner": "studio"})
    step("org move out refused for a publisher", "PUT", "/v1/projects/<dee-project>", "dee", {"owner": "dee"})
    step("org transfer back", "PUT", "/v1/projects/<dee-project>", "sam", {"owner": "dee"})
    status, studio = step("org space create", "POST", "/v1/spaces", "dee", {"title": "Studio space", "kind": "studio", "org": "studio"})
    studio = studio.get("space", {}) if isinstance(studio, dict) else {}
    ids[str(studio.get("_id", studio.get("id", "")))] = "<org-studio>"
    time.sleep(0.01)
    status, thumbed = step("org studio thumbnail by publisher", "POST", "/v1/spaces/<org-studio>/thumbnail", "sam", form=({}, {"thumbnail": b"\x89PNG studio thumbnail"}))
    status, studio_after = step("org studio after thumbnail", "GET", "/v1/spaces/<org-studio>", "sam")
    studio_after = studio_after.get("space", {}) if isinstance(studio_after, dict) else {}
    steps.append({"step": "org studio thumbnail checks", "status": 0, "body": {
        "the thumbnail is saved": status == 200 and isinstance(thumbed, dict) and bool(thumbed.get("thumbnailUrl")),
        "the returned url matches the saved space": isinstance(thumbed, dict) and thumbed.get("thumbnailUrl") == studio_after.get("thumbnailUrl"),
    }})
    status, own_space = step("org own space create", "POST", "/v1/spaces", "sam", {"title": "Sam's space", "kind": "collection"})
    own_space = own_space.get("space", {}) if isinstance(own_space, dict) else {}
    ids[str(own_space.get("_id", own_space.get("id", "")))] = "<sam-space>"
    step("org space move refused for billing", "PUT", "/v1/spaces/<sam-space>", "alice", {"owner": "studio"})
    step("org space move to an org that can't own content", "PUT", "/v1/spaces/<sam-space>", "sam", {"owner": "ghoststudio"})
    step("org space move", "PUT", "/v1/spaces/<sam-space>", "sam", {"owner": "studio"})
    step("org space managed by publisher", "PUT", "/v1/spaces/<sam-space>", "dee", {"title": "Studio collection"})
    step("org space move out refused for a publisher", "PUT", "/v1/spaces/<sam-space>", "dee", {"owner": "dee"})
    step("org page", "GET", "/v1/orgs/studio")
    step("org page as member", "GET", "/v1/orgs/studio", "dee")
    org_challenge_flow(server, step, steps, ids, path)
    step("org project delete by billing", "DELETE", path, "alice")
    step("org project delete by publisher", "DELETE", path, "dee")


def org_challenge_flow(server, step, steps, ids, project_path):
    step("accept agreement vic", "POST", "/v1/agreement/accept", "vic", {})
    step("accept agreement wes", "POST", "/v1/agreement/accept", "wes", {})
    step("profile wes", "PUT", "/v1/me/profile", "wes", {"bio": "Curator"})
    step("org challenge entry save", "POST", project_path + "/upload", "dee", form=({}, {"project": sb3_archive(project_with_costumes([]))}))
    step("org challenge entry share", "POST", project_path + "/visibility", "dee", {"visibility": "public"})
    now = int(time.time() * 1000)
    status, created = step("org challenge create", "POST", "/v1/spaces", "dee", {"title": "Studio jam", "kind": "challenge", "org": "studio", "visibility": "public", "openSubmissions": True, "votingMode": "audience", "startsAt": now - 3600000, "endsAt": now + 3600000})
    created = created.get("space", {}) if isinstance(created, dict) else {}
    ids[str(created.get("_id", created.get("id", "")))] = "<org-challenge>"
    challenge = "/v1/spaces/<org-challenge>"
    entered, _ = step("org challenge entry by publisher", "POST", challenge + "/projects/<org-project>", "sam")
    invited, _ = step("org challenge curator invite", "POST", challenge + "/curators", "sam", {"username": "bob"})
    invited_again, _ = step("org challenge curator invite again", "POST", challenge + "/curators", "sam", {"username": "bob"})
    cancelled, _ = step("org challenge curator invite cancel", "DELETE", challenge + "/invitations/bob", "sam")
    not_curator, _ = step("org challenge curator remove when not one", "DELETE", challenge + "/curators/bob", "sam")
    reinvited, _ = step("org challenge curator invite after cancel", "POST", challenge + "/curators", "sam", {"username": "bob"})
    step("org challenge curator invite for wes", "POST", challenge + "/curators", "sam", {"username": "wes"})
    accepted, _ = step("org challenge curator accepts", "POST", challenge + "/invitations/respond", "wes", {"accepted": True})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        slow_edit = pool.submit(step, "org challenge edit by a curator removed meanwhile", "PUT", challenge, "wes", {"rules": "Be kind"})
        time.sleep(ROTUR_DELAY / 4)
        removal = pool.submit(step, "org challenge curator removed", "DELETE", challenge + "/curators/wes", "sam")
        stale_curator = [slow_edit.result()[0], removal.result()[0]]
    commented, comment_body = step("org challenge comment", "POST", challenge + "/comments", "bob", {"content": "Good luck"})
    comment_id = ((comment_body or {}).get("comment") or {}).get("id", "") if isinstance(comment_body, dict) else ""
    step("org challenge second comment", "POST", challenge + "/comments", "alice", {"content": "Have fun"})
    uncommented, _ = step("org challenge comment delete", "DELETE", challenge + "/comments/" + str(comment_id), "bob")
    followed, follow_body = step("org challenge follow", "POST", challenge + "/follow", "bob", {})
    unfollowed, unfollow_body = step("org challenge unfollow", "DELETE", challenge + "/follow", "bob")
    status, counted_space = step("org challenge counts", "GET", challenge, "bob")
    counted_space = counted_space.get("space", {}) if isinstance(counted_space, dict) else {}
    joined, _ = step("org challenge join", "POST", challenge + "/join", "bob", {})
    submitter_left, _ = step("org challenge leave refused for the submitter", "DELETE", challenge + "/join", "sam")
    left, left_body = step("org challenge leave", "DELETE", challenge + "/join", "bob")
    step("org challenge to judging", "PUT", challenge, "dee", {"endsAt": now - 1000, "judgingEndsAt": now + 3600000})
    own, _ = step("org challenge vote on own entry", "PUT", challenge + "/entries/<org-project>/vote", "dee", {"value": 4})
    vote = challenge + "/entries/<org-project>/vote"
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        slow = pool.submit(step, "org challenge vote while Rotur is slow", "PUT", vote, "vic", {"value": 3})
        time.sleep(ROTUR_DELAY / 4)
        fast = pool.submit(step, "org challenge vote by an outsider", "PUT", vote, "bob", {"value": 5})
        votes = [slow.result()[0], fast.result()[0]]
    status, got = step("org challenge after votes", "GET", challenge, "dee")
    space = got.get("space", {}) if isinstance(got, dict) else {}
    entries = [entry for entry in space.get("projects", []) if isinstance(entry, dict)]
    counted = sum(int(entry.get("audienceVoteCount", 0)) for entry in entries)
    removed, removed_body = step("org challenge entry removed by the submitter", "DELETE", challenge + "/projects/<org-project>", "sam")
    remaining = ((removed_body or {}).get("space") or {}).get("projects", []) if isinstance(removed_body, dict) else None
    deleted, _ = step("org challenge delete", "DELETE", challenge, "sam")
    gone, _ = step("org challenge after delete", "GET", challenge, "sam")
    steps.append({"step": "org challenge checks", "status": 0, "body": {
        "publisher entered the org project": entered == 200 and len(entries) == 1,
        "one participant recorded": space.get("participantCount") == 1,
        "an outsider joins and leaves": joined == 200 and left == 200 and isinstance(left_body, dict) and left_body.get("joined") is False,
        "the submitter cannot leave": submitter_left == 400,
        "the submitter removes the entry": removed == 200 and remaining == [],
        "an org admin deletes the challenge": deleted == 200 and gone == 404,
        "a curator removed during their edit cannot save it": accepted == 200 and stale_curator == [409, 200],
        "comments and follows keep their counts": [commented, uncommented, followed, unfollowed] == [201, 200, 200, 200] and counted_space.get("commentCount") == 1 and (follow_body or {}).get("followers") == 1 and (unfollow_body or {}).get("followers") == 0,
        "curator invites are kept once and can be cancelled": [invited, invited_again, cancelled, not_curator, reinvited] == [201, 400, 200, 200, 201],
        "own entry vote refused": own == 403,
        "outside votes saved": votes == [200, 200],
        "both votes counted": counted == 2,
    }})


def remix_sync_flow(server, step, steps, ids):
    plain = sb3_archive(project_with_costumes([]))
    status, created = step("sync original create", "POST", "/v1/projects", "sam", {"title": "Sync original"})
    ids[str(created.get("id", "")) if isinstance(created, dict) else ""] = "<sync-original>"
    original = "/v1/projects/<sync-original>"
    step("sync original first save", "POST", original + "/upload", "sam", form=({}, {"project": plain}))
    step("sync original share", "POST", original + "/visibility", "sam", {"visibility": "public"})
    status, remixed = step("sync remix create", "POST", original + "/remix", "alice", {})
    ids[str(remixed.get("id", "") or (remixed.get("project") or {}).get("id", "")) if isinstance(remixed, dict) else ""] = "<sync-remix>"
    remix = "/v1/projects/<sync-remix>"
    step("sync with nothing new", "POST", remix + "/remix/sync", "alice", {})

    upstream, archive, metadata = history_commit(server, ids, "<sync-original>", "sam", "original-notes.txt", "from the original")
    step("sync original change", "POST", original + "/upload", "sam", form=({"git": metadata}, {"project": plain, "workspace": archive}))
    first, archive, metadata = history_commit(server, ids, "<sync-remix>", "alice", "remix-notes.txt", "first remix change")
    step("sync remix change", "POST", remix + "/upload", "alice", form=({"git": metadata}, {"project": plain, "workspace": archive}))
    status, pull = step("sync remix pull", "POST", original + "/pulls", "alice", {"sourceProjectId": real_id(ids, "<sync-remix>"), "title": "Remix notes", "body": ""})
    pull_path = original + "/pulls/" + str(((pull.get("pull") or {}).get("index", "")) if isinstance(pull, dict) else "")
    second, archive, metadata = history_commit(server, ids, "<sync-remix>", "alice", "remix-notes.txt", "second remix change")
    step("sync remix second change", "POST", remix + "/upload", "alice", form=({"git": metadata}, {"project": plain, "workspace": archive}))
    status, opened = step("sync pull after a new remix commit", "GET", pull_path, "sam")
    status, diff = step("sync pull diff after a new remix commit", "GET", pull_path + "/diff?view=changes", "sam")
    status, remix_project = server.call("GET", "/v1/projects/" + real_id(ids, "<sync-remix>"), "alice")[:2]
    remix_from = remix_project.get("remixFrom") or (remix_project.get("project") or {}).get("remixFrom") or {}
    steps.append({"step": "sync pull follows the remix", "status": 0, "body": {
        "pullHeadIsLatest": (opened.get("pull") or {}).get("headCommit") == second,
        "diffHeadIsLatest": ((diff.get("pull") or {}).get("headCommit") == second) if isinstance(diff, dict) else False,
        "firstWasRecorded": (pull.get("pull") or {}).get("headCommit") == first,
        "ahead": remix_from.get("ahead"), "behind": remix_from.get("behind"),
    }})

    stranger_status, _ = step("sync by a stranger", "POST", remix + "/remix/sync", "bob", {})
    not_remix_status, _ = step("sync a project that is not a remix", "POST", original + "/remix/sync", "sam", {})
    signed_out_status, _ = step("sync signed out", "POST", remix + "/remix/sync", None, {})
    status, prepared = step("sync prepare", "POST", remix + "/remix/sync", "alice", {})
    merge = prepared.get("merge") or {} if isinstance(prepared, dict) else {}
    steps.append({"step": "sync prepared heads", "status": 0, "body": {
        "sourceIsOriginal": prepared.get("sourceHead") == upstream, "targetIsRemix": prepared.get("expectedHead") == second,
        "paths": sorted(change.get("path") for change in merge.get("changes") or []),
    }})
    tree = synced_tree(server, ids, "<sync-remix>", "alice", second, merge)
    no_head_status, no_head_body = step("sync upload without the remix head", "POST", remix + "/upload", "alice", form=({"syncHead": upstream}, {"project": plain, "mergeTree": tree}))
    moved_orig_status, moved_orig_body = step("sync upload with a moved original", "POST", remix + "/upload", "alice", form=({"syncHead": ZERO_HEAD, "expectedHead": second}, {"project": plain, "mergeTree": tree}))
    stranger_up_status, _ = step("sync upload by a stranger", "POST", remix + "/upload", "bob", form=({"syncHead": upstream, "expectedHead": second}, {"project": plain, "mergeTree": tree}))
    with_pull_status, _ = step("sync upload with a pull", "POST", remix + "/upload", "alice", form=({"syncHead": upstream, "expectedHead": second, "pullId": "1"}, {"project": plain, "mergeTree": tree}))
    steps.append({"step": "sync refusals are enforced", "status": 0, "body": {
        "strangerSyncRefused": stranger_status == 404,
        "notRemixNotFound": not_remix_status == 404,
        "signedOutUnauthorized": signed_out_status == 401,
        "missingExpectedHeadConflict": no_head_status == 409 and isinstance(no_head_body, dict) and no_head_body.get("code") == "head_changed",
        "movedOriginalConflict": moved_orig_status == 409 and isinstance(moved_orig_body, dict) and moved_orig_body.get("code") == "original_changed",
        "strangerUploadForbidden": stranger_up_status == 403,
        "combinedPullBadRequest": with_pull_status == 400,
    }})
    step("sync upload", "POST", remix + "/upload", "alice", form=({"syncHead": upstream, "expectedHead": second}, {"project": plain, "mergeTree": tree}))
    synced, remix_from = project_head(server, ids, "<sync-remix>", "alice")
    history = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<sync-remix>"), "alice"))
    parents = [line.decode()[len("parent "):] for line in history.read(synced)[1].split(b"\n") if line.startswith(b"parent ")]
    message = history.read(synced)[1].split(b"\n\n", 1)[1].decode().strip()
    files = history.files(history.tree_of(synced))
    steps.append({"step": "sync result", "status": 0, "body": {
        "parentsAreRemixThenOriginal": parents == [second, upstream], "message": message,
        "hasOriginalFile": files.get("original-notes.txt") == b"from the original",
        "keepsRemixFile": files.get("remix-notes.txt") == b"second remix change",
        "ahead": remix_from.get("ahead"), "behind": remix_from.get("behind"),
    }})
    step("sync again", "POST", remix + "/remix/sync", "alice", {})
    status, synced_diff = step("sync pull diff after syncing", "GET", pull_path + "/diff?view=changes", "sam")
    synced_diff_pull = (synced_diff.get("pull") or {}) if isinstance(synced_diff, dict) else {}
    steps.append({"step": "sync pull diff uses the live base", "status": 0, "body": {
        "baseIsOriginalHead": synced_diff_pull.get("baseCommit") == upstream,
        "baseMovedFromRecorded": synced_diff_pull.get("baseCommit") != (pull.get("pull") or {}).get("baseCommit"),
        "headIsSynced": synced_diff_pull.get("headCommit") == synced,
    }})

    pull_index = str((pull.get("pull") or {}).get("index", "")) if isinstance(pull, dict) else ""
    remix_id, original_id = real_id(ids, "<sync-remix>"), real_id(ids, "<sync-original>")

    def pull_read(sha, who):
        path = "/v1/projects/%s/commits/%s/file?path=remix-notes.txt&pull=%s&pullTarget=%s" % (remix_id, sha, pull_index, original_id)
        return server.call("GET", path, who)[0]

    def pull_archive(who):
        return server.call("GET", "/v1/projects/%s/workspace.mwp?pull=%s" % (remix_id, pull_index), who)[0]

    steps.append({"step": "sync pull reads stay inside the pull", "status": 0, "body": {
        "recordedHeadReadable": pull_read(first, None) == 200,
        "liveHeadReadable": pull_read(synced, None) == 200,
        "archiveRefusedSignedOut": pull_archive(None) == 404,
        "archiveRefusedToOtherViewers": pull_archive("bob") == 404,
        "archiveAllowedToTheOwner": pull_archive("sam") == 200,
    }})

    hide_status = server.call("PUT", "/v1/projects/" + remix_id, "alice", {"seeInside": False})[0]
    timeline_status, hidden_timeline = server.call("GET", "/v1/projects/%s/pulls/%s/timeline" % (original_id, pull_index), None)[:2]
    diff_status = server.call("GET", "/v1/projects/%s/pulls/%s/diff?view=changes" % (original_id, pull_index), "sam")[0]
    pull_merge_hidden_status = server.call("POST", "/v1/projects/%s/pulls/%s/merge" % (original_id, pull_index), "sam", {})[0]
    pull_upload_hidden_status = server.form(
        "/v1/projects/%s/upload" % original_id, "sam",
        {"pullId": str(pull_index), "expectedHead": project_head(server, ids, "<sync-original>", "sam")[0], "mergeSourceHead": synced},
        {"project": plain, "mergeTree": zip_files({"original-notes.txt": b"x"})},
    )[0]
    file_hidden_status = pull_read(synced, None)
    unhide_status = server.call("PUT", "/v1/projects/" + remix_id, "alice", {"seeInside": True})[0]
    steps.append({"step": "sync pull hides remix commits when seeInside is off", "status": 0, "body": {
        "hideOk": hide_status == 200,
        "unhideOk": unhide_status == 200,
        "timelineOk": timeline_status == 200,
        "commitsHidden": isinstance(hidden_timeline, dict) and hidden_timeline.get("commits") == [],
        "targetCommitsHidden": isinstance(hidden_timeline, dict) and hidden_timeline.get("targetCommits") == [],
        "diffForbidden": diff_status == 403,
        "mergeForbidden": pull_merge_hidden_status == 403,
        "uploadForbidden": pull_upload_hidden_status == 403,
        "fileHidden": file_hidden_status == 404,
    }})

    status, merged = step("sync pull merge after syncing", "POST", pull_path + "/merge", "sam", {})
    status, closed = step("sync pull after merging", "GET", pull_path, "sam")
    original_head = project_head(server, ids, "<sync-original>", "sam")[0]
    steps.append({"step": "sync pull merge result", "status": 0, "body": {
        "fastForwarded": isinstance(merged, dict) and merged.get("merged") is True,
        "recordsMergedHead": (closed.get("pull") or {}).get("headCommit") == synced,
        "originalHasRemixFile": History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<sync-original>"), "sam")).files(
            History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<sync-original>"), "sam")).tree_of(original_head)).get("remix-notes.txt") == b"second remix change",
    }})
    steps.append({"step": "sync merged pull reads stay inside the pull", "status": 0, "body": {
        "mergedHeadReadable": pull_read(synced, None) == 200,
        "otherRemixCommitRefused": pull_read(second, None) == 404,
    }})

    already_pull_status, already_pull = server.call("POST", "/v1/projects/%s/pulls" % original_id, "alice", {"sourceProjectId": remix_id, "title": "Already in target", "body": ""})[:2]
    already_pull_idx = str(((already_pull.get("pull") or {}).get("index", "")) if isinstance(already_pull, dict) else "")
    rename_out_status = server.call("PATCH", "/v1/projects/%s/branches" % original_id, "sam", {"branch": "main", "name": "release"})[0]
    already_merge_status, already_merged = server.call("POST", "/v1/projects/%s/pulls/%s/merge" % (original_id, already_pull_idx), "sam", {})[:2]
    rename_back_status = server.call("PATCH", "/v1/projects/%s/branches" % original_id, "sam", {"branch": "release", "name": "main"})[0]

    already_dirty_pull_status, already_dirty_pull = server.call("POST", "/v1/projects/%s/pulls" % original_id, "alice", {"sourceProjectId": remix_id, "title": "Already in dirty target", "body": ""})[:2]
    already_dirty_pull_idx = str(((already_dirty_pull.get("pull") or {}).get("index", "")) if isinstance(already_dirty_pull, dict) else "")
    orig_history = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<sync-original>"), "sam"))
    orig_worktree = dict(orig_history.files(orig_history.tree_of(orig_history.head())), **{"original-notes.txt": b"dirty target worktree"})
    orig_dirty_manifest = dict(orig_history.metadata(orig_history.head(), False), worktree=True)
    server.form("/v1/projects/%s/upload" % original_id, "sam", {"git": json.dumps(orig_dirty_manifest)}, {
        "project": plain, "workspace": orig_history.archive(orig_history.head(), False, {"worktree": True}, orig_worktree),
    })
    already_dirty_merge_status, already_dirty_merged = server.call("POST", "/v1/projects/%s/pulls/%s/merge" % (original_id, already_dirty_pull_idx), "sam", {})[:2]

    _, remix_third_archive, remix_third_meta = history_commit(server, ids, "<sync-remix>", "alice", "remix-notes.txt", "third remix change")
    server.form("/v1/projects/%s/upload" % remix_id, "alice", {"git": remix_third_meta}, {"project": plain, "workspace": remix_third_archive})
    unmerged_pull_status, unmerged_pull = server.call("POST", "/v1/projects/%s/pulls" % original_id, "alice", {"sourceProjectId": remix_id, "title": "Not in target", "body": ""})[:2]
    unmerged_pull_idx = str(((unmerged_pull.get("pull") or {}).get("index", "")) if isinstance(unmerged_pull, dict) else "")
    dirty_pull_merge_status, dirty_pull_merge_body = server.call("POST", "/v1/projects/%s/pulls/%s/merge" % (original_id, unmerged_pull_idx), "sam", {})[:2]
    dirty_pull_upload_status, dirty_pull_upload_body = server.form(
        "/v1/projects/%s/upload" % original_id, "sam",
        {"pullId": unmerged_pull_idx, "expectedHead": orig_history.head(), "mergeSourceHead": project_head(server, ids, "<sync-remix>", "alice")[0]},
        {"project": plain, "mergeTree": zip_files({"original-notes.txt": b"x"})},
    )[:2]

    upstream, archive, metadata = history_commit(server, ids, "<sync-original>", "sam", "original-notes.txt", "second original change")
    step("sync original second change", "POST", original + "/upload", "sam", form=({"git": metadata}, {"project": plain, "workspace": archive}))
    server.call("PATCH", "/v1/projects/%s/branches" % original_id, "sam", {"branch": "main", "name": "release"})
    missing_branch_status, missing_branch_body = server.call("POST", "/v1/projects/%s/pulls/%s/merge" % (original_id, unmerged_pull_idx), "sam", {})[:2]
    server.call("PATCH", "/v1/projects/%s/branches" % original_id, "sam", {"branch": "release", "name": "main"})
    steps.append({"step": "sync pull already merged completes even if base branch was renamed", "status": 0, "body": {
        "opened": already_pull_status == 201 and bool(already_pull_idx),
        "renamed": rename_out_status == 200 and rename_back_status == 200,
        "completed": already_merge_status == 200 and isinstance(already_merged, dict) and already_merged.get("merged") is True and already_merged.get("alreadyMerged") is True,
        "completedWhenTargetDirty": already_dirty_pull_status == 201 and already_dirty_merge_status == 200 and isinstance(already_dirty_merged, dict) and already_dirty_merged.get("merged") is True and already_dirty_merged.get("alreadyMerged") is True,
        "unmergedRefusedWhenBranchMissing": missing_branch_status == 409 and isinstance(missing_branch_body, dict) and missing_branch_body.get("code") == "target_branch_missing" and missing_branch_body.get("branch") == "main",
        "unmergedRefusedWhenTargetDirty": dirty_pull_merge_status == 409 and isinstance(dirty_pull_merge_body, dict) and dirty_pull_merge_body.get("code") == "uncommitted_changes",
        "uploadRefusedWhenTargetDirty": dirty_pull_upload_status == 409 and isinstance(dirty_pull_upload_body, dict) and dirty_pull_upload_body.get("code") == "uncommitted_changes",
    }})
    head = project_head(server, ids, "<sync-remix>", "alice")[0]
    server.call("POST", "/v1/projects/%s/publish" % remix_id, "alice", {})
    public_stranger_sync_status = server.call("POST", "/v1/projects/%s/remix/sync" % remix_id, "bob", {})[0]
    server.call("POST", "/v1/projects/%s/unpublish" % original_id, "sam", {})
    closed_original_sync_status = server.call("POST", "/v1/projects/%s/remix/sync" % remix_id, "alice", {})[0]
    closed_original_upload_status, closed_original_upload_body = step(
        "sync upload when original source is closed", "POST", remix + "/upload", "alice",
        form=({"syncHead": upstream, "expectedHead": head}, {"project": plain, "mergeTree": zip_files({"original-notes.txt": b"x"})}),
    )
    server.call("POST", "/v1/projects/%s/publish" % original_id, "sam", {})

    history = History(raw_get(server, "/v1/projects/%s/workspace.mwp" % real_id(ids, "<sync-remix>"), "alice"))
    worktree = dict(history.files(history.tree_of(history.head())), **{"remix-notes.txt": b"not committed yet"})
    manifest = dict(history.metadata(history.head(), False), worktree=True)
    step("sync remix save without a commit", "POST", remix + "/upload", "alice", form=({"git": json.dumps(manifest)}, {
        "project": plain, "workspace": history.archive(history.head(), False, {"worktree": True}, worktree),
    }))
    status, commits = step("sync remix uncommitted state", "GET", remix + "/commits", "alice")
    steps.append({"step": "sync remix is dirty", "status": 0, "body": {"uncommitted": bool(isinstance(commits, dict) and commits.get("uncommitted"))}})
    dirty_sync_status, dirty_sync_body = step("sync with uncommitted changes", "POST", remix + "/remix/sync", "alice", {})
    dirty_upload_status, dirty_upload_body = step("sync upload with uncommitted changes", "POST", remix + "/upload", "alice", form=({"syncHead": upstream, "expectedHead": head}, {"project": plain, "mergeTree": zip_files({"original-notes.txt": b"x"})}))
    steps.append({"step": "sync dirty refusals are enforced", "status": 0, "body": {
        "prepareRefused": dirty_sync_status == 409 and isinstance(dirty_sync_body, dict) and dirty_sync_body.get("code") == "uncommitted_changes",
        "uploadRefused": dirty_upload_status == 409 and isinstance(dirty_upload_body, dict) and dirty_upload_body.get("code") == "uncommitted_changes",
        "publicStrangerSyncForbidden": public_stranger_sync_status == 403,
        "closedOriginalSyncForbidden": closed_original_sync_status == 403,
        "closedOriginalUploadForbidden": closed_original_upload_status == 403 and isinstance(closed_original_upload_body, dict) and "original" in str(closed_original_upload_body.get("error", "")),
    }})


def normalize(value, ids, key="", parent=""):
    if isinstance(value, dict):
        return {("<hex>" if HEX.match(k) else k): normalize(v, ids, k, key) for k, v in sorted(value.items())}
    if isinstance(value, list):
        items = [normalize(v, ids, key, parent) for v in value]
        return sorted(items, key=json.dumps) if key in UNORDERED else items
    if (parent, key) in VOLATILE_FIELDS:
        return "<volatile>"
    if isinstance(value, str):
        value = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:<port>", value)
        for real, alias in ids.items():
            value = value.replace(real, alias)
        if volatile_key(key) or HEX.match(value) or ISO.match(value):
            return "<volatile>"
        value = BACKPACK_FOLDER.sub(r"\1<folder>/", ACCESS_KEY.sub(r"\1<key>", value))
        if CONTENT_NAME.match(value):
            return value
        return EMBEDDED_TIME.sub("<time>", EMBEDDED_HEX.sub("<hex>", value))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if volatile_key(key) or value >= 1e12:
            return "<volatile>"
    return value


def run(binary, sb3, keep):
    server = Server(binary, keep)
    ids = {}
    steps = []

    def step(name, method, path, who=None, body=None, upload=None, headers=(), form=None, timeout=30):
        real_path = path
        for alias, real in ((a, r) for r, a in ids.items()):
            real_path = real_path.replace(alias, real)
        if upload:
            real_path = "/v1/projects/%s/upload" % upload
            status, parsed, response_headers = server.upload(upload, who, sb3)
        elif form is not None:
            status, parsed, response_headers = server.form(real_path, who, form[0], form[1], timeout)
        else:
            status, parsed, response_headers = server.call(method, real_path, who, body, timeout=timeout)
        record = {"step": name, "status": status, "body": parsed}
        for header in headers:
            record[header] = response_headers.get(header, "")
        steps.append(record)
        saved = SAVE_PATH.match(real_path)
        if saved and 200 <= status < 300 and (method, bool(saved.group(2))) in (("PUT", False), ("POST", True)):
            steps.append({"step": name + " stored", "status": 0, "body": server.read_project(saved.group(1))})
        return status, parsed

    try:
        step("agreement", "GET", "/v1/agreement")
        step("explore", "GET", "/v1/explore")
        step("explore trending", "GET", "/v1/explore?sort=trending")
        step("classroom available", "GET", "/v1/classroom/available")
        step("me", "GET", "/v1/me", "sam")
        step("accept agreement", "POST", "/v1/agreement/accept", "sam", {})
        step("accept agreement alice", "POST", "/v1/agreement/accept", "alice", {})
        step("accept agreement bob", "POST", "/v1/agreement/accept", "bob", {})
        step("accept agreement dee", "POST", "/v1/agreement/accept", "dee", {})
        status, full = step("create project on full storage", "POST", "/v1/projects", "dee", {"title": "Full storage"})
        ids[str(full.get("id", "")) if isinstance(full, dict) else ""] = "<full-storage>"
        step("upload on full storage", "POST", "", "dee", upload=str(full.get("id", "")) if isinstance(full, dict) else "")
        status, created = step("create project", "POST", "/v1/projects", "sam", {"title": "Smoke test"})
        project_id = str(created.get("id", "")) if isinstance(created, dict) else ""
        if project_id:
            ids[project_id] = "<project>"
        step("upload", "POST", "", "sam", upload=project_id)
        step("get project", "GET", "/v1/projects/<project>", "sam")
        step("get project json", "GET", "/v1/projects/<project>/project.json", "sam")
        step("quota", "GET", "/v1/me/quota", "sam")
        step("share", "POST", "/v1/projects/<project>/visibility", "sam", {"visibility": "public"})
        step("get project anon", "GET", "/v1/projects/<project>")
        status, remixed = step("remix", "POST", "/v1/projects/<project>/remix", "alice", {})
        remix_id = ""
        if isinstance(remixed, dict):
            remix_id = str(remixed.get("id", "") or (remixed.get("project") or {}).get("id", ""))
        if remix_id:
            ids[remix_id] = "<project-remix>"
        step("get remix", "GET", "/v1/projects/<project-remix>", "alice")
        step("remixes", "GET", "/v1/projects/<project>/remixes")
        step("quota alice", "GET", "/v1/me/quota", "alice")
        step("delete remix", "DELETE", "/v1/projects/<project-remix>", "alice")
        step("trash", "GET", "/v1/me/trash", "alice")
        step("purge remix", "DELETE", "/v1/trash/<project-remix>", "alice")
        step("delete shared project refused", "DELETE", "/v1/projects/<project>", "sam")
        step("unshare", "POST", "/v1/projects/<project>/unpublish", "sam", {})
        step("delete project", "DELETE", "/v1/projects/<project>", "sam")
        step("trash sam", "GET", "/v1/me/trash", "sam")
        step("missing project", "GET", "/v1/projects/nope")
        step("wrong method", "PATCH", "/v1/projects/<project>", "sam", {}, headers=("Allow",))
        step("legacy prefix", "GET", "/api/agreement")
        step("health", "GET", "/v1/health")
        upload_flow(server, step, ids, steps)
        update_flow(server, step, ids)
        concurrent_flow(server, step, steps, ids)
        slow_rotur_flow(server, step, steps, ids)
        slow_ledger_flow(server, step, steps, ids)
        locks_flow(server, step, steps, ids)
        remix_sync_flow(server, step, steps, ids)
        org_flow(server, step, steps, ids)
        steps.append({"step": "store moderation checks", "status": 0, "body": store_moderation_checks(server)})
        steps.append({"step": "editor history checks", "status": 0, "body": editor_history_checks(server)})
        time.sleep(1.5)
        for real, alias in list(ids.items()):
            if alias in ("<history>", "<history-remix>", "<update>"):
                steps.append({"step": "stored " + alias, "status": 0, "body": server.read_project(real)})
        steps.append({"step": "extension records", "status": 0, "body": server.extension_records()})
        steps.append({"step": "blob inventory", "status": 0, "body": server.blob_inventory()})
    finally:
        server.stop()
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        separate = {
            "r2 checks": pool.submit(r2_checks, binary, keep),
            "history reference checks": pool.submit(history_reference_checks, sys.modules[__name__], binary, keep),
            "history reference r2 checks": pool.submit(history_reference_checks, sys.modules[__name__], binary, keep, True),
            "fast upload checks": pool.submit(fast_upload_checks, sys.modules[__name__], binary, keep),
            "fast upload r2 checks": pool.submit(fast_upload_checks, sys.modules[__name__], binary, keep, True),
            "record race checks": pool.submit(record_race_checks, sys.modules[__name__], binary, keep),
            "record race checks with full histories": pool.submit(record_race_checks, sys.modules[__name__], binary, keep, False),
            "copy race checks": pool.submit(copy_race_checks, sys.modules[__name__], binary, keep),
            "copy race checks with full histories": pool.submit(copy_race_checks, sys.modules[__name__], binary, keep, False),
        }
        for name, job in separate.items():
            steps.append({"step": name, "status": 0, "body": job.result()})
    for record in steps:
        record["body"] = normalize(record["body"], ids)
    return steps


def main():
    parser = argparse.ArgumentParser(description="Offline end to end smoke run of a compiled mistwarp-api binary")
    parser.add_argument("binaries", nargs="+", help="one binary to record, or two to compare")
    parser.add_argument("--sb3", help="sb3 file to upload")
    parser.add_argument("--out", help="directory for the normalized responses")
    parser.add_argument("--keep", action="store_true", help="keep each server's data directory and log")
    args = parser.parse_args()
    sb3 = open(args.sb3, "rb").read() if args.sb3 else default_sb3()
    outputs = []
    broken = False
    for binary in args.binaries:
        steps = run(binary, sb3, args.keep)
        text = json.dumps(steps, indent=2, sort_keys=True) + "\n"
        outputs.append(text)
        if args.out:
            os.makedirs(args.out, exist_ok=True)
            with open(os.path.join(args.out, os.path.basename(binary) + ".json"), "w") as handle:
                handle.write(text)
        failures = [s for s in steps if s["status"] >= 500 and s["step"] not in EXPECTED_ERRORS]
        failed_checks = [s for s in steps if s["step"] in CHECK_STEPS and any(value is False for value in (s.get("body") or {}).values())]
        missing_checks = CHECK_STEPS - {s["step"] for s in steps}
        print("%s: %d steps, %d server errors, %d failed checks" % (binary, len(steps), len(failures), len(failed_checks) + len(missing_checks)))
        for record in failed_checks:
            print("  check failed: %s %s" % (record["step"], json.dumps(record.get("body"), sort_keys=True)))
        for name in sorted(missing_checks):
            print("  check missing: %s" % name)
        failures = failures + failed_checks + [{"step": name} for name in missing_checks]
        for record in steps:
            print("  %3d %s" % (record["status"], record["step"]))
        broken = broken or bool(failures)
    if len(outputs) == 2:
        diff = list(difflib.unified_diff(outputs[0].splitlines(), outputs[1].splitlines(), args.binaries[0], args.binaries[1], lineterm=""))
        if diff:
            print("\n".join(diff))
            sys.exit(1)
        print("responses match")
    if broken:
        sys.exit(1)


if __name__ == "__main__":
    main()
