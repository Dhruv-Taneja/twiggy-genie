"""Constrained dialogue policy. Only an exact affirmative can enter checkout."""

import re, asyncio
import planner
from commerce import state, restaurants, dishes


def parse(t):
    def number(pattern):
        m = re.search(pattern, t)
        return int(m[1]) if m else None

    limit = number(
        r"(?:under|below|budget(?: of)?|within|max|less than|up to|₹)\s*₹?\s*(\d+)"
    )
    minutes = number(r"(\d+)\s*(?:mins?|minutes?)\b")
    count = number(
        r"(?:^|\b(?:order|add|for|make it|get me) )(\d+)\b(?!\s*(?:min|rupee))"
    ) or (2 if re.search(r"\b(two|double|do plate)\b", t) else 1)
    diet = (
        "jain"
        if "jain" in t
        else "veg"
        if re.search(r"(?<!non )(?<!non-)\b(veg|vegetarian|no meat)\b", t)
        else None
    )
    avoid = []
    for key in [
        "peanut",
        "dairy",
        "milk",
        "egg",
        "soy",
        "tree nut",
        "gluten",
        "shellfish",
        "nut",
        "groundnut",
        "wheat",
    ]:
        if re.search(
            r"(?:no |without |avoid |allergic to |exclude )[^,.]{0,35}\b"
            + key
            + r"s?\b|\b"
            + key
            + r"s?[- ]free",
            t,
        ):
            avoid.append(key)
    cuisine = next(
        (
            c
            for c in sorted(set(r["cuisine"] for r in restaurants.values()))
            if c.lower().rstrip("s") in t
        ),
        None,
    )
    words = set(
        re.findall("[a-z]+", t.replace("biryanis", "biryani").replace("dosas", "dosa"))
    )
    vocab = set(" ".join(d["name"].lower() for d in dishes.values()).split()) - {
        "veg",
        "bowl",
        "(large)",
        "(special)",
    }
    keys = (words & vocab) - set(avoid)
    mild = any(
        w in t for w in ["less spicy", "mild", "not spicy", "kam teekha", "no spice"]
    )
    hot = not mild and any(w in t for w in ["spicy", "teekha", "tikha"])
    return (
        count,
        keys,
        dict(
            cuisine=cuisine or "",
            max_price=limit // count if limit is not None else None,
            max_eta=minutes,
            diet=diet,
            allergens=avoid,
            min_spice=4 if hot else 1,
            max_spice=2 if mild else 5,
        ),
    )


async def respond(uid, text, invoke, use_ai=False):
    t = text.strip().lower().strip("!. ")
    with state(uid) as u:
        waiting = u.pop("waiting", None)
        last = next(
            (
                i
                for i in reversed(u["orders"])
                if u["orders"][i]["details"]["status"] != "CANCELLED"
            ),
            None,
        )
        previous = u["orders"][last]["details"] if last else None
        profile = u["profile"]

    async def plan():
        nonlocal waiting, t
        if not t:
            yield "What would you like to eat?"
            return
        if t in ["yes", "haan", "ha", "confirm", "yes please"]:
            if not waiting:
                yield "There is no pending approval. Say preview to review your cart."
                return
            yield "place_order", dict(confirmation_id=waiting)
            if result.get("requires_second_confirmation"):
                with state(uid) as u:
                    u["waiting"] = result["confirmation_id"]
                yield f"₹{result['total']} is above ₹2,000. Please say yes again to approve this amount."
            elif result["ok"]:
                yield "Order placed. Follow its progress here."
            else:
                yield result["error"]
            return
        if t in ("no", "nope", "nahi"):
            with state(uid) as u:
                u["preview"] = None
            yield "No order placed. Your cart is still here."
            return
        if "cancel" in t and t not in (
            "cancel",
            "cancel order",
            "cancel my order",
            "please cancel my order",
        ):
            yield "To cancel the latest order, type cancel order. To discard your cart, type clear cart."
            return
        if "track" in t or "status" in t or "cancel" in t:
            if not last:
                yield "There is no active order."
                return
            yield (
                ("cancel_order" if "cancel" in t else "track_order"),
                dict(order_id=last),
            )
            yield result["status"] or result["error"]
            return
        yield "view_cart", {}
        items = result["items"]
        if t in ["clear", "clear cart", "empty cart", "remove all"]:
            yield "add_to_cart", dict(action="clear")
            yield "Cart cleared."
            return
        if t in ["preview", "checkout", "show cart", "view cart", "cart"]:
            pass
        elif "usual" in t or "reorder" in t:
            if not previous or items:
                yield "Please start with an empty cart and at least one past order."
                return
            for d in previous["items"]:
                yield "add_to_cart", dict(dish_id=d["id"], quantity=d["quantity"])
                if not result["ok"]:
                    error = result["error"]
                    yield "add_to_cart", dict(action="clear")
                    yield error
                    return
        elif t.startswith(("make it", "remove ", "double it", "set ")):
            targets = [
                x
                for x in items
                if x["id"].lower() in t
                or any(w in t.split() for w in x["name"].lower().split())
            ] or items
            if len(targets) != 1:
                yield "Which dish should I change?"
                return
            d = targets[0]
            q = next(
                (
                    n
                    for n, w in enumerate(
                        ["zero", "one", "two", "three", "four", "five"]
                    )
                    if w in t.split()
                ),
                None,
            )
            if t == "double it":
                q = d["quantity"] * 2
            if re.search(r"\b\d+\b", t):
                q = int(re.search(r"\b\d+\b", t)[0])
            if t.startswith("remove"):
                q = 0
            if q is None or q > 100:
                yield "How many portions would you like?"
                return
            yield (
                "add_to_cart",
                dict(
                    dish_id=d["id"],
                    quantity=q or 1,
                    action="remove" if not q else "set",
                ),
            )
            if not result["ok"] or not result["items"]:
                yield result["error"] or "Cart cleared."
                return
        else:
            swap = t.startswith(("swap", "replace"))
            old = None
            if swap:
                parts = re.split(r" (?:for|with) ", t, maxsplit=1)
                candidates = [
                    x
                    for x in items
                    if any(w in parts[0].split() for w in x["name"].lower().split())
                ] or items
                if len(parts) < 2 or len(candidates) != 1:
                    yield "Which cart item should I swap, and for what?"
                    return
                old = candidates[0]
                t = parts[1]
            q, keys, args = parse(t)
            if q > 100:
                yield "How many portions, up to 100?"
                return
            if old:
                q = old["quantity"]
                if "less spicy" in t:
                    args["max_spice"] = old["spice_level"] - 1
            source = re.search(r"\bfrom (.*?)(?:,|$)", t)
            if source:
                args["query"] = source[1]
                keys = set()
            if use_ai:
                decision, label = await planner.choose(t)
                yield {
                    "planner": label
                    if decision is not None
                    else "Local fallback · " + label
                }
                if isinstance(decision, planner.Clarify):
                    yield planner.questions[decision.field]
                    return
                if isinstance(decision, planner.Search):
                    args = planner.narrow(args, decision)
            if not (
                keys
                or args.get("query")
                or args.get("max_eta")
                or args.get("min_rating")
                or source
                or args["cuisine"]
                or args["diet"]
                or args["min_spice"] > 1
                or args["max_spice"] < 5
                or args["max_price"] is not None
                or re.search(r"\b(lunch|dinner|breakfast|snack|khana|food)\b", t)
            ):
                yield "What dish or cuisine are you in the mood for?"
                return
            yield "search_restaurants", args
            options = [
                d
                for r in result["restaurants"]
                for d in r["dishes"]
                if keys <= set(d["name"].lower().split())
                and (not old or old["id"] != d["id"])
                and (
                    len(items) == int(bool(old)) or items[0]["restaurant_id"] == r["id"]
                )
            ]
            if "dessert" in t:
                options = [
                    x
                    for x in options
                    if re.search("Brownie|Jamun|Rasmalai|Chikki|Custard", x["name"])
                ]
            if "light" in t:
                options = [
                    x
                    for x in options
                    if re.search("Salad|Idli|Sprouts|Khichdi|Upma", x["name"])
                ]
            if not options:
                message = "I couldn’t find a compatible match."
                if source:
                    message += (
                        " That restaurant name did not match an eligible listing."
                    )
                if q > 1 and profile["budget"] is not None:
                    message += f" Your ₹{profile['budget']} cap allows ₹{profile['budget'] // q} per portion. Orders above ₹2,000 need a second approval."
                yield message + " Would you like a different dish or restaurant?"
                return
            cap = profile["budget"]
            if args["max_price"] is not None:
                cap = min(cap if cap is not None else 10**9, args["max_price"] * q)
            if cap is not None:
                available = cap - sum(
                    x["quantity"] * x["price"] for x in items if x != old
                )
                affordable = [x for x in options if x["price"] * q <= available]
                if affordable:
                    options = affordable
                elif args["max_price"] is not None:
                    yield "That would exceed your requested total. Would you like fewer items?"
                    return
            d = max(
                options, key=lambda x: (x["rating"], -x["eta_minutes"], -x["price"])
            )
            total = q * d["price"] + sum(
                x["quantity"] * x["price"] for x in items if x != old
            )
            if (
                total > 2000
                and profile["budget"] is not None
                and total > profile["budget"]
            ):
                yield f"₹{total} exceeds ₹2,000 and your ₹{profile['budget']} budget. Would you like fewer portions?"
                return
            yield (
                "add_to_cart",
                dict(
                    action="swap" if old else "add",
                    replace_id=old["id"] if old else None,
                    dish_id=d["id"],
                    quantity=q,
                ),
            )
            if not result["ok"]:
                yield result["error"]
                return
        yield "preview_order", {}
        if not result["ok"]:
            yield result["error"]
            return
        with state(uid) as u:
            u["waiting"] = result["confirmation_id"]
        lines = ", ".join(
            f"{x['quantity']} × {x['name']} (₹{x['price']} each)"
            for x in result["items"]
        )
        name = restaurants[result["items"][0]["restaurant_id"]]["name"]
        extra = " Above ₹2,000, I’ll ask twice." if result["total"] > 2000 else ""
        yield f"{name} · {lines}\n₹{result['total']} total · {result['eta_minutes']} min to {result['address']}.{extra}\nSay yes to place this order, or tell me what to change."

    result = {}
    async for step in plan():
        if isinstance(step, dict):
            yield step
        elif isinstance(step, str):
            for word in re.findall(r"\S+\s*", step):
                yield {"delta": word}
                await asyncio.sleep(0.008)
        else:
            name, args = step
            result = await invoke(name, args)
            yield dict(
                tool=name,
                ok=result["ok"],
                count=len(result.get("restaurants") or []),
                order_id=result.get("order_id"),
                status=result.get("status"),
            )
