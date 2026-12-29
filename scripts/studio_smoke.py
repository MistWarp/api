import sys
import time

from e2e_smoke import Server, default_sb3


def check(server):
    def call(method, path, user=None, body=None, expected=200):
        status, data, _ = server.call(method, "/v1" + path, user, body)
        assert status == expected, (method, path, status, data)
        return data

    def studio():
        return call("GET", path)["space"]

    host = call("POST", "/spaces", "sam", {"title": "Game makers", "kind": "studio"}, 201)["space"]
    path = "/spaces/" + host["_id"]
    call("POST", path + "/follow", "alice")
    assert not studio()["members"]
    call("POST", path + "/membership", "alice")
    call("POST", path + "/membership", "alice")
    assert studio()["members"] == ["alice"]
    call("DELETE", path + "/follow", "alice")
    assert call("GET", "/me/spaces", "alice")["spaces"][0]["joined"]
    root = call("POST", path + "/comments", "alice", {"content": "Introductions\nWhat are you making?"}, 201)["comment"]
    call("POST", path + "/comments", "sam", {"content": "A game", "parent": root["id"]}, 201)
    call("POST", path + "/comments/" + root["id"] + "/pin", "sam", {"pinned": True})
    assert len(call("GET", path + "/comments")["comments"]) == 2
    block = path + "/blocked-members/alice"
    call("POST", block, "bob", expected=403)
    call("PUT", "/me/profile", "alice", {"bio": "Curator"})
    call("POST", path + "/curators", "sam", {"username": "alice"}, 201)
    call("POST", block, "sam")
    call("POST", path + "/invitations/respond", "alice", {"accepted": True}, 404)
    call("POST", path + "/curators", "sam", {"username": "alice"}, 403)
    assert not studio()["members"] and "blockedMembers" not in studio()
    call("POST", path + "/membership", "alice", expected=403)
    call("POST", path + "/comments", "alice", {"content": "Hello"}, 403)
    call("POST", path + "/react", "alice", {"type": "heart"}, 403)
    call("DELETE", block, "sam")
    call("POST", path + "/membership", "alice")
    now = int(time.time() * 1000)
    event = {"title": "Try a game", "kind": "challenge", "studioId": host["_id"], "eventType": "feedback",
             "startsAt": now - 7200000, "endsAt": now - 3600000, "openSubmissions": True}
    call("POST", "/spaces", "bob", event, 403)
    call("POST", "/spaces", "sam", dict(event, eventType="other"), 400)
    ended = call("POST", "/spaces", "sam", event, 201)["space"]
    assert ended["phase"] == "finished" and ended["studioTitle"] == host["title"], ended
    assert studio()["events"][0]["_id"] == ended["_id"]
    live = call("POST", "/spaces", "sam", dict(event, eventType="jam", endsAt=now + 3600000), 201)["space"]
    assert live["phase"] == "submissions"
    call("POST", "/spaces/" + live["_id"] + "/join", "alice")
    call("PUT", "/spaces/" + live["_id"], "sam", {"visibility": "private"})
    assert len(studio()["events"]) == 1
    call("POST", path + "/curators", "sam", {"username": "alice"}, 201)
    call("POST", path + "/invitations/respond", "alice", {"accepted": True})
    promoted = call("GET", path, "alice")["space"]
    assert promoted["canManage"] and promoted["joined"] and "alice" not in promoted["members"]
    call("DELETE", path + "/membership", "alice")
    muted = call("GET", path, "alice")["space"]
    assert muted["canManage"] and not muted["joined"]
    call("DELETE", path + "/curators/alice", "sam")
    assert not studio()["members"]
    call("PUT", path, "sam", {"openSubmissions": True})
    call("POST", "/agreement/accept", "alice", {})
    project = call("POST", "/projects", "alice", {"title": "Waterfall"}, 201)["id"]
    status, upload, _ = server.upload(project, "alice", default_sb3())
    assert status == 200, upload
    call("POST", "/projects/" + project + "/visibility", "alice", {"visibility": "public"})
    attachment = path + "/projects/" + project
    call("POST", attachment, "alice")
    call("POST", path + "/membership", "bob")
    call("PUT", path, "sam", {"visibility": "private"})
    assert call("DELETE", attachment, "alice") == {"ok": True}
    assert call("DELETE", attachment, "alice") == {"ok": True}
    assert not call("GET", path, "sam")["space"]["projects"]
    call("POST", attachment, "alice", expected=404)
    call("POST", path + "/membership", "alice", expected=404)
    call("DELETE", path + "/membership", "alice", expected=404)
    assert "studioId" not in call("GET", "/spaces/" + ended["_id"])["space"]


if __name__ == "__main__":
    instance = Server(sys.argv[1], False)
    try:
        check(instance)
    finally:
        instance.stop()
