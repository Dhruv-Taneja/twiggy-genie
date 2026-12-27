import json, hashlib, hmac, time, secrets
from contextvars import ContextVar
from contextlib import asynccontextmanager, closing
from typing import Literal, Annotated
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from pydantic import BaseModel, Field
from mcp.server.fastmcp import FastMCP, Context
from commerce import (
    Profile,
    Result,
    Dish,
    Restaurant,
    restaurants,
    dishes,
    state,
    connect,
    check,
    eta,
    cart,
    checkout,
    edit,
    track,
    fail,
    allergies,
)

mcp = FastMCP("Twiggy Genie", host="0.0.0.0", stateless_http=True, json_response=True)
transport = mcp.streamable_http_app()


@asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield


app = FastAPI(lifespan=lifespan)
local_user = ContextVar("uid", default=None)


def user(ctx):
    return local_user.get() or ctx.request_context.request.state.uid


def digest(t):
    return hashlib.sha256(t.encode()).hexdigest()


@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.url.path
    if (
        path.startswith("/mcp")
        or path.startswith("/api/")
        and path not in ["/api/eval/token", "/api/signup", "/api/login"]
    ):
        header = request.headers.get("authorization", "")
        with closing(connect()) as c:
            row = c.execute(
                "SELECT uid FROM sessions WHERE hash=? AND expires>?",
                (digest(header[7:]), time.time()),
            ).fetchone()
        if header[:7].lower() != "bearer " or not row:
            return JSONResponse(
                {"error": "Bearer token required"},
                401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        request.state.uid = row[0]
        local_user.set(row[0])
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


def session(c, uid):
    token = secrets.token_urlsafe(32)
    c.execute(
        "INSERT INTO sessions VALUES(?,?,?)",
        (digest(token), uid, time.time() + 86400 * 7),
    )
    return {"token": token}


def register(p, email=None, pw=None):
    uid = secrets.token_hex(16)
    with closing(connect()) as c, c:
        data = json.dumps(
            dict(profile=p.model_dump(), cart={}, orders={}, preview=None)
        )
        if not c.execute(
            "INSERT OR IGNORE INTO users VALUES(?,?,?,?)", (uid, email, pw, data)
        ).rowcount:
            raise HTTPException(409, "Email taken")
        return session(c, uid)


class Login(BaseModel):
    email: str = Field(pattern=r"^[^@ ]+@[^@ ]+\.[^@ ]+$", max_length=200)
    password: str = Field(min_length=8, max_length=128)


def password(s, salt):
    return (
        salt
        + ":"
        + hashlib.scrypt(s.encode(), salt=salt.encode(), n=2**14, r=8, p=1).hex()
    )


@app.post("/api/signup")
def signup(data: Login):
    return register(
        Profile(), data.email.lower(), password(data.password, secrets.token_hex(16))
    )


@app.post("/api/login")
def login(data: Login):
    with closing(connect()) as c, c:
        row = c.execute(
            "SELECT id,pw FROM users WHERE email=?", (data.email.lower(),)
        ).fetchone()
        if not row or not hmac.compare_digest(
            row[1], password(data.password, row[1].split(":")[0])
        ):
            raise HTTPException(401, "Invalid login")
        return session(c, row[0])


@app.post("/api/eval/token")
def token(profile: Profile):
    return register(profile)


@app.get("/api/profile")
def profile(request: Request):
    with state(request.state.uid) as u:
        return u["profile"]


@app.put("/api/profile")
def update(request: Request, p: Profile):
    with state(request.state.uid) as u:
        u.update(profile=p.model_dump(), cart={}, preview=None, waiting=None)
        return u["profile"]


@app.get("/")
def home():
    return FileResponse("index.html")


@app.get("/health")
def health():
    return {"restaurants": len(restaurants), "dishes": len(dishes)}


@mcp.tool()
def search_restaurants(
    ctx: Context,
    query: str = "",
    city: str = "",
    cuisine: str = "",
    veg: bool = False,
    max_price: int | None = None,
    min_rating: float = 0,
    max_eta: int | None = None,
    min_spice: int = 1,
    max_spice: int = 5,
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] | None = None,
    allergens: list[str] | None = None,
) -> Result:
    """Find open restaurants with matching dishes. max_eta in minutes, price in INR. Profile constraints always apply."""
    with state(user(ctx)) as u:
        p = u["profile"]
    extra = dict(p, allergens=allergies(allergens or []), diet=diet or p["diet"])
    matches = {}
    for d in dishes.values():
        r = restaurants[d["restaurant_id"]]
        if (
            city
            and city.lower() != r["city"].lower()
            or cuisine.lower() not in r["cuisine"].lower()
            or r["rating"] < min_rating
        ):
            continue
        if check(p, d) or check(extra, d) or veg and d["veg_type"] != "veg":
            continue
        if (
            max_price is not None
            and d["price"] > max_price
            or not min_spice <= d["spice_level"] <= max_spice
        ):
            continue
        if query.lower() not in " ".join([d["name"], r["name"], r["cuisine"]]).lower():
            continue
        minutes = eta(p, d)
        if max_eta is not None and minutes > max_eta:
            continue
        matches.setdefault(r["id"], []).append(Dish(**d, eta_minutes=minutes))
    return Result(
        restaurants=sorted(
            [
                Restaurant(
                    **restaurants[i],
                    eta_minutes=min(x.eta_minutes for x in ds),
                    dishes=ds,
                )
                for i, ds in matches.items()
            ],
            key=lambda r: -r.rating,
        )
    )


@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> Result:
    """Eligible dishes at one restaurant."""
    if restaurant_id not in restaurants:
        return fail("Unknown restaurant")
    if not restaurants[restaurant_id]["is_open"]:
        return fail("Restaurant closed")
    with state(user(ctx)) as u:
        p = u["profile"]
    return Result(
        items=[
            Dish(**d, eta_minutes=eta(p, d))
            for d in dishes.values()
            if d["restaurant_id"] == restaurant_id and not check(p, d)
        ]
    )


@mcp.tool()
def add_to_cart(
    ctx: Context,
    dish_id: str = "",
    quantity: Annotated[int, Field(strict=True, ge=1, le=100)] = 1,
    action: Literal["add", "set", "remove", "clear", "swap"] = "add",
    restaurant_id: str | None = None,
    replace_id: str | None = None,
) -> Result:
    """Add or edit items. For swap specify replace_id and new dish_id. Edits invalidate confirmations."""
    with state(user(ctx)) as u:
        return edit(u, dish_id, quantity, action, restaurant_id, replace_id)


@mcp.tool()
def view_cart(ctx: Context) -> Result:
    """Return the authenticated user's cart."""
    with state(user(ctx)) as u:
        return cart(u)


@mcp.tool()
def preview_order(ctx: Context) -> Result:
    """Show total and address to user. Wait for yes before placing. Expires in 300 seconds."""
    with state(user(ctx)) as u:
        return checkout(u)


@mcp.tool()
def place_order(ctx: Context, confirmation_id: str) -> Result:
    """Only after explicit yes. Above INR 2000 ask again with the returned new ID."""
    with state(user(ctx)) as u:
        return checkout(u, confirmation_id)


@mcp.tool()
def track_order(ctx: Context, order_id: str) -> Result:
    """Read current simulated delivery status."""
    with state(user(ctx)) as u:
        return track(u, order_id)


@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> Result:
    """Cancel before preparation starts."""
    with state(user(ctx)) as u:
        return track(u, order_id, True)


async def invoke(name, args):
    result = await mcp.call_tool(name, args)
    return result[1]


@app.post("/api/tools/{name}")
async def commerce(name: str, args: dict):
    try:
        return await invoke(name, args)
    except Exception as e:
        raise HTTPException(400, "Invalid tool or arguments") from e


class Message(BaseModel):
    use_ai: bool = False
    text: str = Field(min_length=1, max_length=600)


@app.get("/api/conversation")
def conversation(request: Request):
    with state(request.state.uid) as u:
        preview = u.get("preview")
        pending = bool(
            preview
            and preview["until"] > time.time()
            and preview["id"] == u.get("waiting")
            and preview["cart"] == u["cart"]
            and preview["id"] == u.get("shown")
        )
        return dict(
            turns=u.get("turns", []),
            pending=pending,
            second=bool(pending and preview["second"]),
            has_orders=bool(u["orders"]),
        )


@app.delete("/api/conversation")
def forget_chat(request: Request):
    with state(request.state.uid) as u:
        u.update(turns=[], shown=None, preview=None, waiting=None)
        return {"ok": True}


@app.post("/api/chat")
async def chat(request: Request, msg: Message):
    from genie import respond

    async def stream():
        shown = None
        reply = []
        trace = []
        async for event in respond(request.state.uid, msg.text, invoke, msg.use_ai):
            if "delta" in event:
                reply.append(event["delta"])
            elif "planner" in event:
                trace.append(event["planner"])
            elif "tool" in event:
                if (event["tool"] == "preview_order" and event["ok"]) or (
                    event["tool"] == "place_order" and not event["ok"]
                ):
                    with state(request.state.uid) as current:
                        shown = (current.get("preview") or {}).get("id")
                trace.append(
                    ("✓ " if event["ok"] else "• ")
                    + event["tool"]
                    + (f" · {event['count']} matches" if event.get("count") else "")
                )
            yield json.dumps(event) + "\n"
        with state(request.state.uid) as u:
            turn = {"text": msg.text, "reply": "".join(reply), "trace": trace}
            u["turns"] = (u.get("turns", []) + [turn])[-20:]
            u["shown"] = shown if shown == u.get("waiting") else None

    return StreamingResponse(
        stream(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"}
    )


@app.get("/api/events")
async def events(request: Request):
    import asyncio

    async def stream():
        last = None
        while True:
            with state(request.state.uid) as u:
                oid = next(reversed(u["orders"]), None)
                if not oid:
                    return
                status = track(u, oid).status
            if status != last:
                yield (
                    "data: " + json.dumps({"status": status, "order_id": oid}) + "\n\n"
                )
            if status in ["CANCELLED", "DELIVERED"]:
                return
            last = status
            await asyncio.sleep(2)

    return StreamingResponse(stream(), media_type="text/event-stream")


app.mount("/", transport)
