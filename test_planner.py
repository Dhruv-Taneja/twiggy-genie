import unittest, json
from unittest.mock import patch
import httpx
import planner
from genie import parse


def tool_reply(name, args):
    fn = {"name": name, "arguments": json.dumps(args)}
    return httpx.Response(
        200, json={"choices": [{"message": {"tool_calls": [{"function": fn}]}}]}
    )


@patch.dict("os.environ", {"OPENROUTER_API_KEY": "mock-only"})
class TestPlanner(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        planner.recent.clear()

    async def test_no_checkout_tool(self):
        with patch(
            "httpx.AsyncClient.post", return_value=tool_reply("place_order", {})
        ):
            self.assertIsNone((await planner.choose("pizza"))[0])

    async def test_no_relaxation(self):
        _, _, args = parse("spicy under 300 in 30 minutes no peanuts")
        plan = planner.Search(max_price=999, max_eta=80, allergens=["soy"])
        merged = planner.narrow(args, plan)
        self.assertEqual(
            (merged["max_price"], merged["max_eta"], merged["min_spice"]), (300, 30, 4)
        )
        self.assertEqual(merged["allergens"], ["peanut", "soy"])

    async def test_rate_limit(self):
        with patch("httpx.AsyncClient.post", return_value=httpx.Response(429)):
            self.assertEqual(await planner.choose("paneer"), (None, "HTTP 429"))

    async def test_search(self):
        with patch(
            "httpx.AsyncClient.post",
            return_value=tool_reply(
                "search_restaurants", {"max_eta": 30, "query": "dosa"}
            ),
        ):
            plan, _ = await planner.choose("aadhe ghante mein dosa")
            self.assertEqual(plan.max_eta, 30)

    async def test_bad_args(self):
        with patch(
            "httpx.AsyncClient.post",
            return_value=tool_reply("search_restaurants", {"confirmation_id": "fake"}),
        ):
            self.assertIsNone((await planner.choose("food"))[0])
