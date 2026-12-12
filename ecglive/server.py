"""Web server: pages, a small JSON API and one WebSocket with the live data.

Endpoints
    GET  /                     control page: scan, connect, name, disconnect straps; the fixed view addresses
    GET  /<who>/<view>         live view (web/view.js reads who and view from the address, options from the query)
                               who  = all | a strap's name (Kennung, e.g. p1) | a strap ID (e.g. 1496B436)
                               view = panels joined by '+' (ecg, tacho, rmssd, bpm) or 'all'
    GET  /<who>                redirect to /<who>/all
    GET  /static/...           the page assets (web/)
    GET  /ws                   WebSocket: every hub message (hub.py) as JSON text
    GET  /api/straps           the strap list
    POST /api/scan             scan for nearby straps (reply = the scan result)
    POST /api/connect          {"address": str, "name": str}
    POST /api/disconnect       {"address": str}
    POST /api/alias            {"id": str, "alias": str}   ('' clears the name)
    POST /api/forget           {"id": str}                 drop a remembered strap
    POST /api/color            {"id": str, "color": int}   0..15; swaps with the strap that had it
    POST /api/settings         {"rmssd_window_s": number}

Errors: a 4xx reply has the JSON body {"code": str, "params": {}}; the page shows web/i18n.json problem.<code> in its own language.
'unknown_strap' (404) and 'bad_request' (400, params.detail in English: a malformed request, i.e. a bug in the page) are used here,
the rest come from problems.Problem raised by the hub.

Security: binds to localhost by default. Every request with an Origin header must come from this server's own origin, and POSTs must
be application/json, so other websites open in the same browser cannot drive the straps (CSRF / cross-site WebSocket).
The views may be embedded in other pages (iframes in slides); they only display data.

Test: .venv/bin/python -m unittest tests.test_server
"""
import asyncio
import json
import logging
from pathlib import Path

from aiohttp import WSMsgType, web

from . import config
from .hub import Hub
from .problems import Problem

log = logging.getLogger("ecglive.server")
WEB = Path(__file__).resolve().parent / "web"
HUB = web.AppKey("hub", Hub)
WHO = r"{who:[A-Za-z0-9][A-Za-z0-9_-]{0,15}}"
VIEW = r"{view:[a-z]+(\+[a-z]+){0,5}}"


def _fail(cls, problem):
    return cls(text=json.dumps(problem.as_dict()), content_type="application/json")


def _bad(detail):
    return _fail(web.HTTPBadRequest, Problem("bad_request", detail=detail))


def _unknown():
    return _fail(web.HTTPNotFound, Problem("unknown_strap"))


@web.middleware
async def same_origin(request, handler):
    origin = request.headers.get("Origin")
    if origin is not None and origin != f"{request.scheme}://{request.host}":
        raise _fail(web.HTTPForbidden, Problem("bad_request", detail="cross-origin request refused"))
    if request.method == "POST" and request.content_type != "application/json":
        raise _fail(web.HTTPUnsupportedMediaType, Problem("bad_request", detail="application/json required"))
    return await handler(request)


def _page(name):
    async def handler(_request):
        return web.FileResponse(WEB / name, headers={"Cache-Control": "no-cache"})
    return handler


async def _who_only(request):
    raise web.HTTPFound(f"/{request.match_info['who']}/all")


async def _json_object(request):
    try:
        body = await request.json()
    except ValueError:
        raise _bad("invalid JSON") from None
    if not isinstance(body, dict):
        raise _bad("JSON object required")
    return body


async def _json_body(request, *fields, allow_empty=()):
    """The string fields of a JSON object body, validated."""
    body = await _json_object(request)
    out = []
    for f in fields:
        v = body.get(f)
        if not isinstance(v, str) or len(v) > 64 or (not v and f not in allow_empty):
            raise _bad(f"field '{f}' must be a {'' if f in allow_empty else 'non-empty '}string")
        out.append(v)
    return out


async def api_straps(request):
    return web.json_response(request.app[HUB].strap_list())


async def api_scan(request):
    return web.json_response(await request.app[HUB].scan())


async def api_connect(request):
    address, name = await _json_body(request, "address", "name")
    try:
        strap = request.app[HUB].connect(address, name)
    except Problem as e:
        raise _fail(web.HTTPBadRequest, e) from None
    return web.json_response(strap.info())


async def api_disconnect(request):
    (address,) = await _json_body(request, "address")
    try:
        await request.app[HUB].disconnect(address)
    except KeyError:
        raise _unknown() from None
    return web.json_response({"ok": True})


async def api_alias(request):
    strap_id, alias = await _json_body(request, "id", "alias", allow_empty=("alias",))
    try:
        request.app[HUB].set_alias(strap_id, alias)
    except KeyError:
        raise _unknown() from None
    except Problem as e:
        raise _fail(web.HTTPBadRequest, e) from None
    return web.json_response({"ok": True})


async def api_forget(request):
    (strap_id,) = await _json_body(request, "id")
    try:
        request.app[HUB].forget(strap_id)
    except KeyError:
        raise _unknown() from None
    return web.json_response({"ok": True})


async def api_color(request):
    body = await _json_object(request)
    strap_id, color = body.get("id"), body.get("color")
    if not isinstance(strap_id, str) or not strap_id:
        raise _bad("field 'id' must be a non-empty string")
    try:
        request.app[HUB].set_color(strap_id, color)
    except KeyError:
        raise _unknown() from None
    except Problem as e:
        raise _fail(web.HTTPBadRequest, e) from None
    return web.json_response({"ok": True})


async def api_settings(request):
    body = await _json_object(request)
    if set(body) != {"rmssd_window_s"}:
        raise _bad("expected {rmssd_window_s}")
    try:
        request.app[HUB].set_rmssd_window(body["rmssd_window_s"])
    except Problem as e:
        raise _fail(web.HTTPBadRequest, e) from None
    return web.json_response(request.app[HUB].settings.as_dict())


async def websocket(request):
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    queue = asyncio.Queue(maxsize=config.CLIENT_QUEUE_MAX)
    too_slow = asyncio.Event()

    def deliver(text):
        try:
            queue.put_nowait(text)
        except asyncio.QueueFull:
            too_slow.set()

    async def sender():
        while True:
            await ws.send_str(await queue.get())

    unsubscribe = request.app[HUB].subscribe(deliver)
    send_task = asyncio.create_task(sender())
    slow_task = asyncio.create_task(too_slow.wait())
    recv_task = asyncio.create_task(_drain(ws))
    try:
        await asyncio.wait({send_task, slow_task, recv_task}, return_when=asyncio.FIRST_COMPLETED)
        if too_slow.is_set():
            log.warning("a browser fell %d messages behind; disconnected", config.CLIENT_QUEUE_MAX)
    finally:
        unsubscribe()
        for t in (send_task, slow_task, recv_task):
            t.cancel()
        await ws.close()
    return ws


async def _drain(ws):
    """The page sends nothing; read until the socket closes."""
    async for msg in ws:
        if msg.type == WSMsgType.ERROR:
            break


def make_app(hub):
    app = web.Application(middlewares=[same_origin], client_max_size=4096)
    app[HUB] = hub
    app.router.add_get("/", _page("control.html"))
    app.router.add_get("/ws", websocket)
    app.router.add_get("/api/straps", api_straps)
    app.router.add_post("/api/scan", api_scan)
    app.router.add_post("/api/connect", api_connect)
    app.router.add_post("/api/disconnect", api_disconnect)
    app.router.add_post("/api/alias", api_alias)
    app.router.add_post("/api/forget", api_forget)
    app.router.add_post("/api/color", api_color)
    app.router.add_post("/api/settings", api_settings)
    app.router.add_static("/static", WEB, show_index=False)
    app.router.add_get(f"/{WHO}/{VIEW}", _page("view.html"))     # after /api and /static: those names are reserved (names.RESERVED)
    app.router.add_get(f"/{WHO}", _who_only)

    async def shutdown(_app):
        await hub.close()
    app.on_shutdown.append(shutdown)
    return app
