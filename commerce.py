import json, math, time, secrets, sqlite3, os
from contextlib import contextmanager, closing
from typing import Literal
from pydantic import BaseModel, Field, model_validator, ConfigDict

cities = {
    "Bengaluru": (12.9716, 77.5946),
    "Delhi": (28.6139, 77.209),
    "Mumbai": (19.076, 72.8777),
    "Chennai": (13.0827, 80.2707),
    "Hyderabad": (17.385, 78.4867),
    "Pune": (18.5204, 73.8567),
}
restaurants = {
    r["id"]: {k: v for k, v in r.items() if k != "description"}
    for r in json.load(open("data/restaurants.json"))
}
dishes = {d["id"]: d for d in json.load(open("data/dishes.json"))}


def allergies(values):
    result = set()
    for v in values:
        key = v.strip().lower().replace(" ", "_").replace("-", "_").removesuffix("s")
        if key in ("nut", "all_nut"):
            result.update(["peanut", "tree_nut"])
        elif key:
            result.add(
                {
                    "milk": "dairy",
                    "groundnut": "peanut",
                    "soya": "soy",
                    "wheat": "gluten",
                    "tree_nut": "tree_nut",
                    "prawn": "shellfish",
                    "shrimp": "shellfish",
                }.get(key, key)
            )
    if result - {"peanut", "tree_nut", "egg", "dairy", "gluten", "shellfish", "soy"}:
        raise ValueError(
            "Unsupported allergen. Only catalogue allergens can be checked."
        )
    return sorted(result)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: str = "Bengaluru"
    address: str = Field("City centre", min_length=1, max_length=250)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    diet: Literal["veg", "nonveg", "jain", "eggetarian"] = "veg"
    allergens: list[str] = []
    budget: int | None = Field(None, ge=0, le=1000000)

    @model_validator(mode="after")
    def validate_profile(self):
        self.city = (
            self.city.strip()
            .title()
            .replace("Bangalore", "Bengaluru")
            .replace("New Delhi", "Delhi")
        )
        if self.city not in cities or (self.lat is None) != (self.lng is None):
            raise ValueError(
                "Choose a supported city and supply both coordinates or neither"
            )
        self.allergens = allergies(self.allergens)
        return self


db = os.getenv("DB_PATH", "twiggy.db")


def connect():
    return sqlite3.connect(db, timeout=10)


with closing(connect()) as c:
    c.executescript("""CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE,pw TEXT,state TEXT);
 CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY,uid TEXT,expires REAL);""")


@contextmanager
def state(uid):
    with closing(connect()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        u = json.loads(
            c.execute("SELECT state FROM users WHERE id=?", (uid,)).fetchone()[0]
        )
        yield u
        c.execute("UPDATE users SET state=? WHERE id=?", (json.dumps(u), uid))


def check(p, d):
    r = restaurants[d["restaurant_id"]]
    if not r["is_open"]:
        return "Restaurant closed"
    if r["city"] != p["city"]:
        return "Outside delivery city"
    if (
        p["diet"] in ["veg", "jain"]
        and d["veg_type"] != "veg"
        or p["diet"] == "eggetarian"
        and d["veg_type"] == "nonveg"
        or p["diet"] == "jain"
        and not d["jain_friendly"]
    ):
        return "Diet conflict"
    if set(p["allergens"]).intersection(d["allergens"]) or (
        "egg" in p["allergens"] and d["veg_type"] == "egg"
    ):
        return "Allergen conflict"
    if p["budget"] is not None and d["price"] > p["budget"]:
        return "Over budget"


def eta(p, d):
    r = restaurants[d["restaurant_id"]]
    a, b = cities[p["city"]] if p["lat"] is None else (p["lat"], p["lng"])
    h = (
        math.sin(math.radians(a - r["lat"]) / 2) ** 2
        + math.cos(math.radians(a))
        * math.cos(math.radians(r["lat"]))
        * math.sin(math.radians(b - r["lng"]) / 2) ** 2
    )
    return d["prep_minutes"] + math.ceil(12742 * math.asin(math.sqrt(min(h, 1))) * 3)


class Dish(BaseModel):
    id: str
    name: str
    restaurant_id: str
    price: int
    allergens: list[str]
    veg_type: str
    jain_friendly: bool
    spice_level: int
    rating: float
    prep_minutes: int
    eta_minutes: int
    quantity: int = 1


class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    eta_minutes: int
    dishes: list[Dish]


class Result(BaseModel):
    ok: bool = True
    error: str | None = None
    restaurants: list[Restaurant] | None = None
    items: list[Dish] | None = None
    total: int | None = None
    eta_minutes: int | None = None
    confirmation_id: str | None = None
    expires_at: float | None = None
    requires_second_confirmation: bool = False
    order_id: str | None = None
    status: str | None = None
    address: str | None = None


def fail(msg):
    return Result(ok=False, error=msg)


def cart(u):
    p = u["profile"]
    items = []
    for i, q in u["cart"].items():
        d = dishes[i]
        problem = check(p, d)
        if problem:
            return fail(problem)
        items.append(Dish(**d, eta_minutes=eta(p, d), quantity=q))
    total = sum(d.price * d.quantity for d in items)
    if p["budget"] is not None and total > p["budget"]:
        return fail(
            f"Total ₹{total} exceeds your ₹{p['budget']} budget. Reduce quantity or edit your profile."
        )
    return Result(
        items=items,
        total=total,
        eta_minutes=max((d.eta_minutes for d in items), default=0),
        address=p["address"] + ", " + p["city"],
    )


def edit(u, dish_id, quantity, action, restaurant_id, replace_id):
    updated = u["cart"].copy()
    if action == "clear":
        updated = {}
    else:
        if dish_id not in dishes:
            return fail("Unknown dish")
        if restaurant_id and dishes[dish_id]["restaurant_id"] != restaurant_id:
            return fail("Wrong restaurant")
        if action == "remove":
            updated.pop(dish_id, None)
        else:
            if action == "swap":
                if replace_id not in updated:
                    return fail("Select an item to replace")
                updated.pop(replace_id)
            updated[dish_id] = quantity + (
                updated.get(dish_id, 0) if action == "add" else 0
            )
            if updated[dish_id] > 100:
                return fail("Maximum 100 units")
    if len({dishes[i]["restaurant_id"] for i in updated}) > 1:
        return fail("One restaurant per order. Clear the cart first.")
    result = cart(dict(u, cart=updated))
    if result.ok:
        u.update(cart=updated, preview=None)
    return result


def checkout(u, confirmation_id=None):
    result = cart(u)
    if not result.ok:
        return result
    if not result.items:
        return fail("Cart empty")
    if confirmation_id is None:
        u["preview"] = {
            "id": secrets.token_urlsafe(24),
            "until": time.time() + 300,
            "second": False,
            "cart": u["cart"].copy(),
        }
    v = u.get("preview")
    if (
        not v
        or v["until"] <= time.time()
        or v["cart"] != u["cart"]
        or confirmation_id is not None
        and confirmation_id != v["id"]
    ):
        return fail("Invalid or expired confirmation. Preview again.")
    if confirmation_id is None or result.total > 2000 and not v["second"]:
        if confirmation_id is not None:
            v.update(second=True, id=secrets.token_urlsafe(24))
            result.ok = False
            result.error = "Above ₹2,000. Obtain a second explicit yes and use the new confirmation ID."
        result.requires_second_confirmation = result.total > 2000
        result.confirmation_id = v["id"]
        result.expires_at = v["until"]
        return result
    result.order_id = secrets.token_hex(8)
    result.status = "PLACED"
    u["orders"][result.order_id] = dict(
        created=time.time(), details=result.model_dump()
    )
    u.update(cart={}, preview=None)
    return result


def track(u, order_id, cancel=False):
    o = u["orders"].get(order_id)
    if not o:
        return fail("Order not found")
    result = Result(**o["details"])
    if result.status != "CANCELLED":
        result.status = [
            "PLACED",
            "ACCEPTED",
            "PREPARING",
            "OUT_FOR_DELIVERY",
            "DELIVERED",
        ][min(4, int((time.time() - o["created"]) // 20))]
        if cancel:
            if result.status not in ("PLACED", "ACCEPTED"):
                return fail("Too late to cancel")
            o["details"]["status"] = result.status = "CANCELLED"
    return result
