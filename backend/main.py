import re
import asyncio
from time import monotonic
from typing import Literal
from pydantic import BaseModel
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.requests import HTTPConnection
from starlette.middleware.trustedhost import TrustedHostMiddleware
from swagger_ui_bundle import swagger_ui_path

from backend.config import ROOT
from backend.database.db import connect, init_db
from backend.services.activity_log import record
from backend.routers import applications, cv, documents, jobs, offers, settings, library
from backend.services.rome_service import seed


@asynccontextmanager
async def lifespan(app):
    init_db()
    seed()
    record("Démarrage de Seek")
    try:
        yield
    finally:
        record("Arrêt de Seek")


def record_start(request: HTTPConnection):
    if request.scope["type"] != "http":
        return
    if request.url.path.startswith("/api/") and request.url.path != "/api/console/client" and request.method not in {"GET", "HEAD", "OPTIONS"}:
        route = request.scope["route"].path
        record(f"{request.method} {route}", "En cours")


app = FastAPI(
    dependencies=[Depends(record_start)],
    title="Seek",
    version="1.0",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
    telemetry={
        "tracing": False,
        "metrics": False,
        "logs": False,
        "auto_configure": False,
    },
)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
)
for module in (settings, cv, documents, jobs, offers, applications, library):
    app.include_router(module.router, prefix="/api")


@app.websocket("/desktop/window")
async def desktop_window(socket: WebSocket):
    origin = socket.headers.get("origin")
    scheme = "https" if socket.url.scheme == "wss" else "http"
    if origin != f"{scheme}://{socket.url.netloc}":
        await socket.close(code=1008)
        return
    await socket.accept()
    windows = getattr(socket.app.state, "browser_windows", None)
    if windows is None:
        await socket.close()
        return
    windows.opened()
    try:
        while True:
            await socket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        windows.closed()


@app.get("/api/console")
def console(before: int | None = Query(None, ge=1), level: Literal["info","erreur","avertissement"] | None = None,
            q: str = Query("",max_length=200)):
    with connect() as db:
        return [dict(row) for row in db.execute(
            """SELECT * FROM activity_log WHERE (? IS NULL OR id < ?) AND (? IS NULL OR level=?)
               AND (instr(lower(event),lower(?)) OR instr(lower(detail),lower(?))) ORDER BY id DESC LIMIT 100""",
            (before, before, level, level, q, q),
        )]


class ClientEvent(BaseModel):
    view: Literal["radar", "jobs", "studio", "dossier", "crm", "settings", "console"]
    event: Literal["Erreur JavaScript", "Échec d’une opération", "Promesse rejetée"]


@app.post("/api/console/client", status_code=204)
def client_event(data: ClientEvent):
    record("Interface · " + data.view, data.event, "erreur")


@app.middleware("http")
async def local_origin(request: Request, call_next):
    origin = request.headers.get("origin", "")
    extension = (
        bool(re.fullmatch(r"(?:chrome|moz)-extension://[a-zA-Z0-9-]+", origin))
        and request.url.path == "/api/offers/import-extension"
    )
    if origin and origin != str(request.base_url).rstrip("/") and not extension:
        return JSONResponse({"detail": "Origine refusée."}, 403)
    if request.method == "OPTIONS" and extension:
        response = Response(status_code=204)
    else:
        path = request.url.path
        logged = path.startswith("/api/") and path not in {"/api/console", "/api/console/client"}
        started = monotonic()
        try:
            response = await call_next(request)
        except Exception as exc:
            if logged:
                operation = request.method + " " + getattr(request.scope.get("route"), "path", "API")
                await asyncio.to_thread(record, operation, type(exc).__name__, "erreur")
            raise
        if logged:
            matched = request.scope.get("route")
            operation = request.method + " " + getattr(matched, "path", "API")
            await asyncio.to_thread(record, operation,
                f"HTTP {response.status_code} · {round((monotonic()-started)*1000)} ms",
                "erreur" if response.status_code >= 400 else "info")
    if extension:
        response.headers.update(
            {
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": "POST, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type",
                "Vary": "Origin",
            }
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith(("/api","/static")) or request.url.path == "/":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return JSONResponse(
        {
            "detail": "Champs invalides : "
            + ", ".join(".".join(map(str, e["loc"])) for e in exc.errors())
        },
        422,
    )


@app.exception_handler(Exception)
async def internal_error(request, exc):
    return JSONResponse(
        {
            "detail": "L’opération locale a échoué. Vérifiez les paramètres et réessayez."
        },
        500,
    )


app.mount("/static", StaticFiles(directory=ROOT / "frontend"), name="static")


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(ROOT / "frontend/index.html")


app.mount("/docs-assets", StaticFiles(directory=swagger_ui_path), name="docs-assets")


@app.get("/docs", include_in_schema=False)
def docs():
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title="Seek - API",
        swagger_js_url="/docs-assets/swagger-ui-bundle.js",
        swagger_css_url="/docs-assets/swagger-ui.css",
        swagger_favicon_url="/docs-assets/favicon-32x32.png",
        swagger_ui_parameters={"validatorUrl": None},
    )
