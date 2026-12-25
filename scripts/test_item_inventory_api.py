import json
import unittest
import urllib.request

import test_project_sales_api

BINARY = test_project_sales_api.BINARY

IMAGE = "https://i.example/sword.png"
STATS = [{"name": "strength", "value": 12}, {"name": "speed", "value": 1.5}, {"name": "element", "value": "fire"}]


@unittest.skipUnless(BINARY, "set MWAPI_BIN to a compiled mistwarp-api binary")
class ItemInventoryApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = test_project_sales_api.ProjectSalesApiTests
        cls.api.setUpClass()
        cls.addClassCleanup(cls.api.tearDownClass)
        cls.call = cls.api.call
        cls.source = cls.make_project("Forge", {"gameItems": [{
            "id": "sword", "name": "Sword", "image": IMAGE, "kind": "weapon",
            "stats": STATS,
        }]})
        cls.arena = cls.make_project("Arena", {"inventoryPolicy": {"mode": "all"}})

    @classmethod
    def make_project(cls, title, update):
        status, created = cls.call("POST", "/projects", "sam", {"title": title})
        assert status in (200, 201), created
        assert cls.api.upload(created["id"], "sam")[0] == 200
        status, data = cls.call("POST", "/projects/%s/visibility" % created["id"], "sam", {"visibility": "public"})
        assert status == 200, data
        status, data = cls.call("PUT", "/projects/" + created["id"], "sam", update)
        assert status == 200, data
        return created["id"]

    def own_sword(self):
        product = {"id": "sword", "name": "Sword", "price": 0, "grantsItem": "sword"}
        status, data = self.call("PUT", "/projects/" + self.source, "sam", {"gameProducts": [product]})
        self.assertEqual(status, 200, data)
        status, data = self.call("POST", "/projects/%s/products/sword/purchase/intent" % self.source, "bob", {"returnUrl": ""})
        return status, data

    def inventory(self, who):
        status, data = self.call("GET", "/me/game-inventory", who)
        self.assertEqual(status, 200, data)
        return data["inventory"]["items"]

    def test_an_item_keeps_its_stats_and_can_be_binned(self):
        status, data = self.own_sword()
        self.assertEqual(status, 200, data)
        item, = self.inventory("bob")
        self.assertEqual((item["kind"], item["stats"]), ("weapon", STATS), json.dumps(item))
        self.assertEqual(item["originProjectId"], self.source)
        url = "/me/game-inventory/" + item["id"]
        self.assertEqual(self.call("DELETE", url)[0], 401)
        self.assertEqual(self.call("DELETE", "/me/game-inventory/nope", "bob")[0], 400)
        self.assertFalse(self.call("DELETE", url, "alice")[1]["removed"])
        self.assertEqual(len(self.inventory("bob")), 1)
        self.assertTrue(self.call("DELETE", url, "bob")[1]["removed"])
        self.assertEqual(self.inventory("bob"), [])
        self.assertFalse(self.call("DELETE", url, "bob")[1]["removed"])

    def test_another_game_reads_the_stats(self):
        self.own_sword()
        status, data = self.call("POST", "/projects/%s/data-capability" % self.arena, "bob", {"context": "play"})
        self.assertEqual(status, 200, data)
        request = urllib.request.Request(self.api.base + "/projects/%s/me/inventory" % self.arena, headers={
            "Authorization": "Bearer tok_bob", "X-MistWarp-Game-Data": data["capability"],
        })
        with urllib.request.urlopen(request, timeout=20) as response:
            item, = json.load(response)["inventory"]["items"]
        self.assertEqual((item["originProjectId"], item["stats"]), (self.source, STATS))


if __name__ == "__main__":
    unittest.main()
