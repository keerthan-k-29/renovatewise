import http.cookiejar
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import server


class RenovateWiseApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_data_root, self.old_db_path = server.DATA_ROOT, server.DB_PATH
        server.DATA_ROOT = Path(self.temp_dir.name)
        server.DB_PATH = server.DATA_ROOT / "test.db"
        server.SESSIONS.clear()
        server.initialize_db()
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.opener = self.new_opener()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        server.SESSIONS.clear()
        server.DATA_ROOT, server.DB_PATH = self.old_data_root, self.old_db_path
        self.temp_dir.cleanup()

    @staticmethod
    def new_opener():
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(self, path, payload=None, opener=None, method=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method=method or ("POST" if data is not None else "GET"),
        )
        try:
            with (opener or self.opener).open(request) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read()
            return error.code, json.loads(raw) if raw else None

    def register(self, email="planner@example.com", name="Planner"):
        opener = self.new_opener()
        status, result = self.request("/api/register", {"name": name, "email": email, "password": "safe-pass-123"}, opener)
        self.assertEqual(status, 200)
        return opener, result["user"]

    def create_plan(self, opener, **overrides):
        payload = {"name": "Home refresh", "houseType": "2BHK", "area": 1000, "budget": 400000,
                   "categories": ["kitchen"], "priorities": {"kitchen": 4}}
        payload.update(overrides)
        return self.request("/api/plans", payload, opener)

    def assert_budget_valid(self, plan):
        self.assertEqual(sum(row["allocated"] for row in plan["categories"]) + plan["remaining"], plan["budget"])
        self.assertGreaterEqual(plan["remaining"], 0)

    def test_register_login_and_logout(self):
        opener, user = self.register()
        self.assertEqual(user["role"], "user")
        self.assertEqual(self.request("/api/me", opener=opener)[1]["user"]["email"], "planner@example.com")
        status, duplicate = self.request("/api/register", {"name": "Again", "email": "planner@example.com", "password": "safe-pass-123"})
        self.assertEqual(status, 409)
        self.assertIn("already exists", duplicate["error"])
        status, _ = self.request("/api/logout", {}, opener, method="POST")
        self.assertEqual(status, 200)
        self.assertIsNone(self.request("/api/me", opener=opener)[1]["user"])

    def test_admin_role_login_is_separate(self):
        opener = self.new_opener()
        status, result = self.request("/api/login", {"email": "admin@renovatewise.local", "password": "admin123", "role": "admin"}, opener)
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["role"], "admin")
        self.assertEqual(self.request("/api/admin/overview", opener=opener)[0], 200)
        user_opener, _ = self.register()
        self.assertEqual(self.request("/api/admin/overview", opener=user_opener)[0], 403)

    def test_register_rejects_weak_password(self):
        status, result = self.request("/api/register", {"name": "A", "email": "a@example.com", "password": "short"})
        self.assertEqual(status, 400)
        self.assertIn("8 characters", result["error"])

    def test_create_plan_with_custom_areas_and_exact_budget(self):
        opener, _ = self.register()
        status, result = self.create_plan(opener, customAreas=[{"name": "Balcony", "amount": 50000, "priority": 5}])
        self.assertEqual(status, 201)
        plan = result["plan"]
        custom = next(item for item in plan["categories"] if item["name"] == "Balcony")
        self.assertTrue(custom["isCustom"])
        self.assertEqual(custom["priority"], 5)
        self.assertEqual(custom["estimatedCost"], 50000)
        self.assert_budget_valid(plan)

    def test_custom_area_can_be_the_only_selected_area(self):
        opener, _ = self.register()
        status, result = self.create_plan(opener, categories=[], priorities={}, customAreas=[{"name": "Garden", "amount": 40000, "priority": 3}])
        self.assertEqual(status, 201)
        self.assertEqual([item["name"] for item in result["plan"]["categories"]], ["Garden"])
        self.assert_budget_valid(result["plan"])

    def test_priority_one_gets_more_than_priority_five(self):
        opener, _ = self.register()
        status, result = self.create_plan(
            opener,
            budget=100000,
            categories=[],
            priorities={},
            customAreas=[
                {"name": "Essential kitchen", "amount": 50000, "priority": 1},
                {"name": "Optional decor", "amount": 50000, "priority": 5},
            ],
        )
        self.assertEqual(status, 201)
        plan = result["plan"]
        essential = next(row for row in plan["categories"] if row["name"] == "Essential kitchen")
        optional = next(row for row in plan["categories"] if row["name"] == "Optional decor")
        self.assertGreater(essential["allocated"], optional["allocated"])
        self.assertGreater(essential["allocated"], plan["budget"] // 2)
        self.assert_budget_valid(plan)

    def test_each_priority_step_gets_a_smaller_share(self):
        opener, _ = self.register()
        labels = ["Kitchen", "Living", "Bedroom", "Bathroom", "Balcony"]
        status, result = self.create_plan(
            opener,
            budget=150000,
            categories=[],
            priorities={},
            customAreas=[
                {"name": name, "amount": 20000, "priority": index + 1}
                for index, name in enumerate(labels)
            ],
        )
        self.assertEqual(status, 201)
        plan = result["plan"]
        amounts = [next(row["allocated"] for row in plan["categories"] if row["name"] == name) for name in labels]
        self.assertTrue(all(left > right for left, right in zip(amounts, amounts[1:])), amounts)
        self.assert_budget_valid(plan)

    def test_standard_areas_build_without_custom_area_and_prioritize_one(self):
        opener, _ = self.register()
        status, result = self.create_plan(
            opener,
            budget=400000,
            categories=["living", "kitchen"],
            priorities={"kitchen": 1, "living": 5},
            customAreas=[],
        )
        self.assertEqual(status, 201)
        plan = result["plan"]
        kitchen = next(row for row in plan["categories"] if row["key"] == "kitchen")
        living = next(row for row in plan["categories"] if row["key"] == "living")
        self.assertGreater(kitchen["allocated"], plan["budget"] // 2)
        self.assertGreater(kitchen["allocated"], living["allocated"])
        self.assertFalse(any(row["isCustom"] for row in plan["categories"]))
        self.assert_budget_valid(plan)

    def test_changing_total_budget_recalculates_every_area_and_item_suggestions(self):
        opener, _ = self.register()
        status, created = self.create_plan(
            opener,
            budget=100000,
            categories=[],
            priorities={},
            customAreas=[
                {"name": "Kitchen", "amount": 40000, "priority": 1},
                {"name": "Living room", "amount": 40000, "priority": 2},
                {"name": "Balcony", "amount": 40000, "priority": 5},
            ],
        )
        self.assertEqual(status, 201)
        plan = created["plan"]
        before = {row["name"]: row["allocated"] for row in plan["categories"]}
        status, result = self.request(f"/api/plans/{plan['id']}/budget", {"budget": 200000}, opener)
        self.assertEqual(status, 200)
        updated = result["plan"]
        after = {row["name"]: row["allocated"] for row in updated["categories"]}
        self.assertEqual(updated["budget"], 200000)
        self.assertEqual(after["Kitchen"], before["Kitchen"] * 2)
        self.assertEqual(after["Living room"], before["Living room"] * 2)
        self.assertEqual(after["Balcony"], before["Balcony"] * 2)
        for row in updated["categories"]:
            self.assertGreaterEqual(len(row["suggestedItems"]), 8)
            self.assertLessEqual(len(row["suggestedItems"]), 12)
            for item in row["suggestedItems"]:
                self.assertGreater(item["priceLow"], 0)
                self.assertGreaterEqual(item["priceHigh"], item["priceLow"])
                self.assertTrue(item["description"])
                self.assertTrue(item["priority"])
        self.assert_budget_valid(updated)

    def test_item_catalogs_are_area_specific_and_budget_tiered(self):
        for category in server.CATEGORIES:
            items = server.suggest_items(category["key"], category["name"], 10000, 100000)
            self.assertGreaterEqual(len(items), 8, category["key"])
            self.assertLessEqual(len(items), 12, category["key"])
            names = [item["name"] for item in items]
            self.assertEqual(len(names), len(set(names)), category["key"])
            self.assertFalse(any(item["priority"] == "Optional / Luxury" for item in items), category["key"])
        kitchen = server.suggest_items("kitchen", "Kitchen", 500000, 100000)
        self.assertIn("Quartz countertop upgrade", [item["name"] for item in kitchen])
        self.assertTrue(any(item["priority"] == "Optional / Luxury" for item in kitchen))

    def test_bathroom_is_a_selectable_renovation_area_with_relevant_items(self):
        opener, _ = self.register()
        status, result = self.create_plan(opener, categories=["bathroom"], priorities={"bathroom": 2})
        self.assertEqual(status, 201)
        bathroom = result["plan"]["categories"][0]
        self.assertEqual(bathroom["name"], "Bathroom")
        names = [item["name"] for item in bathroom["suggestedItems"]]
        self.assertIn("Shower fittings", names)
        self.assertIn("Waterproofing", names)

    def test_budget_rebalance_reduces_priority_five_before_priority_one(self):
        opener, _ = self.register()
        status, created = self.create_plan(
            opener,
            budget=100000,
            categories=[],
            priorities={},
            customAreas=[
                {"name": "Essential kitchen", "amount": 50000, "priority": 1},
                {"name": "Optional decor", "amount": 50000, "priority": 5},
            ],
        )
        self.assertEqual(status, 201)
        plan = created["plan"]
        essential = next(row for row in plan["categories"] if row["name"] == "Essential kitchen")
        optional = next(row for row in plan["categories"] if row["name"] == "Optional decor")
        status, result = self.request(
            f"/api/plans/{plan['id']}/allocation",
            {"category": essential["key"], "amount": essential["allocated"] + 1000},
            opener,
        )
        self.assertEqual(status, 200)
        updated_essential = next(row for row in result["plan"]["categories"] if row["name"] == "Essential kitchen")
        updated_optional = next(row for row in result["plan"]["categories"] if row["name"] == "Optional decor")
        self.assertEqual(updated_essential["allocated"], essential["allocated"] + 1000)
        self.assertLess(updated_optional["allocated"], optional["allocated"])
        self.assert_budget_valid(result["plan"])

    def test_add_area_rebalances_every_area_by_priority(self):
        opener, _ = self.register()
        _, created = self.create_plan(opener)
        plan_id = created["plan"]["id"]
        status, result = self.request(f"/api/plans/{plan_id}/areas", {"name": "Study", "amount": 250000, "priority": 5}, opener)
        self.assertEqual(status, 201)
        plan = result["plan"]
        study = next(row for row in plan["categories"] if row["name"] == "Study")
        kitchen = next(row for row in plan["categories"] if row["key"] == "kitchen")
        self.assertEqual(study["estimatedCost"], 250000)
        self.assertEqual(study["priority"], 5)
        self.assertLess(study["allocated"], kitchen["allocated"])
        self.assert_budget_valid(plan)
        self.assertIn("Study", [item["categoryName"] for item in result["history"]])
        self.assertIn("All areas were rebalanced by priority", result["message"])

    def test_adding_priority_one_area_dynamically_reranks_every_area(self):
        opener, _ = self.register()
        _, created = self.create_plan(
            opener,
            budget=100000,
            categories=[],
            priorities={},
            customAreas=[
                {"name": "Essential kitchen", "amount": 50000, "priority": 1},
                {"name": "Optional decor", "amount": 50000, "priority": 5},
            ],
        )
        before = created["plan"]
        before_high = next(row["allocated"] for row in before["categories"] if row["name"] == "Essential kitchen")
        before_low = next(row["allocated"] for row in before["categories"] if row["name"] == "Optional decor")
        status, result = self.request(
            f"/api/plans/{before['id']}/areas",
            {"name": "Urgent plumbing", "amount": 2000, "priority": 1},
            opener,
        )
        self.assertEqual(status, 201)
        after = result["plan"]
        after_high = next(row["allocated"] for row in after["categories"] if row["name"] == "Essential kitchen")
        after_low = next(row["allocated"] for row in after["categories"] if row["name"] == "Optional decor")
        new_top = next(row for row in after["categories"] if row["name"] == "Urgent plumbing")
        self.assertLess(after_low, before_low)
        self.assertGreater(new_top["allocated"], after_low)
        self.assertGreater(after_high, after_low)
        self.assert_budget_valid(after)

    def test_added_area_rebalances_even_when_old_plan_had_no_reserve(self):
        opener, _ = self.register()
        _, created = self.create_plan(opener, budget=10000)
        plan_id = created["plan"]["id"]
        status, result = self.request(f"/api/plans/{plan_id}/areas", {"name": "Deck", "amount": 8000, "priority": 1}, opener)
        self.assertEqual(status, 201)
        current = result["plan"]
        self.assertEqual(len(current["categories"]), 2)
        self.assertGreater(next(row["allocated"] for row in current["categories"] if row["name"] == "Deck"), current["budget"] // 2)
        self.assert_budget_valid(current)

    def test_owner_isolation_for_plan_and_added_area(self):
        owner, _ = self.register()
        other, _ = self.register("other@example.com", "Other")
        _, created = self.create_plan(owner)
        plan_id = created["plan"]["id"]
        self.assertEqual(self.request(f"/api/plans/{plan_id}", opener=other)[0], 404)
        self.assertEqual(self.request(f"/api/plans/{plan_id}/areas", {"name": "Deck", "amount": 10000, "priority": 3}, other)[0], 404)

    def test_allocation_update_accepts_custom_area_and_preserves_budget(self):
        opener, _ = self.register()
        _, created = self.create_plan(opener, customAreas=[{"name": "Patio", "amount": 50000, "priority": 2}])
        plan = created["plan"]
        patio = next(item for item in plan["categories"] if item["name"] == "Patio")
        status, result = self.request(f"/api/plans/{plan['id']}/allocation", {"category": patio["key"], "amount": patio["allocated"] + 10000}, opener)
        self.assertEqual(status, 200)
        self.assertEqual(next(item for item in result["plan"]["categories"] if item["key"] == patio["key"])["allocated"], patio["allocated"] + 10000)
        self.assert_budget_valid(result["plan"])

    def test_duplicate_custom_area_names_are_rejected(self):
        opener, _ = self.register()
        status, result = self.create_plan(opener, customAreas=[{"name": "Balcony", "amount": 20000, "priority": 2}, {"name": "balcony", "amount": 30000, "priority": 3}])
        self.assertEqual(status, 400)
        self.assertIn("unique", result["error"])

    def test_invalid_home_budget_and_priority_are_rejected(self):
        opener, _ = self.register()
        status, _ = self.create_plan(opener, houseType="4BHK")
        self.assertEqual(status, 400)
        status, _ = self.create_plan(opener, priorities={"kitchen": 9})
        self.assertEqual(status, 400)
        status, _ = self.create_plan(opener, budget=1000)
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
