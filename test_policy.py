import unittest
from unittest.mock import patch
from commerce import Profile, edit, checkout, track, dishes, restaurants, check


def user(**kwargs):
    return dict(profile=Profile(**kwargs).model_dump(), cart={}, orders={})


def add(u, item="D0001", quantity=1):
    return edit(u, item, quantity, "add", None, None)


class Policy(unittest.TestCase):
    def test_expiry(self):
        u = user()
        add(u)
        v = checkout(u)
        with patch("commerce.time.time", return_value=v.expires_at + 1):
            self.assertFalse(checkout(u, v.confirmation_id).ok)

    def test_isolation_and_edit(self):
        a, b = user(), user()
        add(a)
        add(b)
        v = checkout(a)
        checkout(b)
        self.assertFalse(checkout(b, v.confirmation_id).ok)
        add(a)
        self.assertFalse(checkout(a, v.confirmation_id).ok)

    def test_high_value(self):
        u = user()
        add(u, quantity=6)
        v = checkout(u)
        w = checkout(u, v.confirmation_id)
        self.assertFalse(w.ok)
        self.assertFalse(u["orders"])
        self.assertFalse(checkout(u, v.confirmation_id).ok)
        order = checkout(u, w.confirmation_id)
        self.assertEqual(order.status, "PLACED")
        self.assertFalse(track(user(), order.order_id).ok)
        with patch(
            "commerce.time.time",
            return_value=u["orders"][order.order_id]["created"] + 81,
        ):
            self.assertEqual(track(u, order.order_id).status, "DELIVERED")
            self.assertFalse(track(u, order.order_id, True).ok)

    def test_closed_and_allergy(self):
        for d in dishes.values():
            r = restaurants[d["restaurant_id"]]
            if not r["is_open"] or d["allergens"]:
                u = user(city=r["city"], diet="nonveg", allergens=d["allergens"])
                self.assertFalse(add(u, d["id"]).ok)
                self.assertFalse(u["cart"])

    def test_diet(self):
        for diet in ["veg", "jain", "eggetarian"]:
            for d in dishes.values():
                if (
                    d["veg_type"] == "nonveg"
                    or diet != "eggetarian"
                    and d["veg_type"] == "egg"
                    or diet == "jain"
                    and not d["jain_friendly"]
                ):
                    self.assertTrue(check(Profile(diet=diet).model_dump(), d))

    def test_budget(self):
        u = user(budget=500)
        self.assertTrue(add(u).ok)
        self.assertFalse(add(u).ok)
        self.assertEqual(u["cart"], {"D0001": 1})
