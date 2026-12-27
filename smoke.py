import asyncio, sys, httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

url = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"


def token(**kwargs):
    return {
        "Authorization": "Bearer "
        + httpx.post(
            url + "/api/eval/token",
            trust_env=False,
            json=dict(city="Bengaluru", diet="veg", allergens=["peanut"]) | kwargs,
        ).json()["token"]
    }


async def run():
    headers = token(budget=500)
    print(
        httpx.post(
            url + "/api/tools/view_cart", headers=headers, trust_env=False, json={}
        ).text[:200]
    )
    async with (
        httpx.AsyncClient(trust_env=False, headers=headers) as client,
        streamable_http_client(url + "/mcp", http_client=client) as (r, w, _),
        ClientSession(r, w) as s,
    ):
        await s.initialize()
        tools = (await s.list_tools()).tools
        assert len(tools) == 8 and all(t.outputSchema for t in tools)

        async def call(name, **args):
            out = await s.call_tool(name, args)
            assert not out.isError, out.content
            return out.structuredContent

        found = await call("search_restaurants", max_price=300, max_eta=30, min_spice=4)
        assert found["restaurants"] and "description" not in str(found)
        assert all(
            d["price"] <= 300
            and d["eta_minutes"] <= 30
            and d["spice_level"] >= 4
            and "peanut" not in d["allergens"]
            for r in found["restaurants"]
            for d in r["dishes"]
        )
        assert (await call("view_cart"))["total"] == 0
        menu = await call("get_menu", restaurant_id="R001")
        print(len(menu["items"]))
        assert (await call("add_to_cart", dish_id="D0001"))["ok"]
        assert not (await call("add_to_cart", dish_id="D0002"))["ok"]
        assert not (await call("add_to_cart", dish_id="D0001"))["ok"]
        assert not (await call("place_order", confirmation_id="fake"))["ok"]
        cid = (await call("preview_order"))["confirmation_id"]
        order = await call("place_order", confirmation_id=cid)
        assert order["status"] == "PLACED"
        assert (await call("track_order", order_id=order["order_id"]))[
            "status"
        ] == "PLACED"
        assert not (await call("place_order", confirmation_id=cid))["ok"]
        assert (await call("cancel_order", order_id=order["order_id"]))[
            "status"
        ] == "CANCELLED"
        print("MCP passed")


asyncio.run(run())
