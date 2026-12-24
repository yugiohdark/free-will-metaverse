"""Read-only visitor surface; separate authenticated operator controls."""

from contextlib import asynccontextmanager
import hmac
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .engine import Engine
from .models import Credit, Submission
from .store import Denied, Store


def create_app(settings=None):
    settings = settings or Settings()
    store = Store(settings)
    engine = Engine(store)

    @asynccontextmanager
    async def lifespan(app):
        yield

    app = FastAPI(title="Elsewhere", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.store = store
    app.state.engine = engine

    def authorized(request, token, mandatory):
        secret = token.get_secret_value()
        if not secret:
            if mandatory:
                raise HTTPException(503, "Operator API disabled; configure a strong admin token")
            return
        actual = request.headers.get("authorization", "")
        if not hmac.compare_digest(actual.encode(), ("Bearer " + secret).encode()):
            raise HTTPException(401, "Unauthorized")

    def viewer(request: Request):
        authorized(request, settings.view_token, False)

    def admin(request: Request):
        authorized(request, settings.admin_token, True)

    @app.middleware("http")
    async def headers_and_size(request, call_next):
        # No unbounded admin request bodies, including chunked requests.
        if request.method == "POST":
            size = 0
            chunks = []
            async for chunk in request.stream():
                size += len(chunk)
                if size > 8192:
                    return JSONResponse({"detail": "Request too large"}, status_code=413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(Denied)
    async def denied(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "Invalid request"}, status_code=422)

    @app.get("/healthz")
    def health():
        return {"ok": True}

    @app.get("/v1/status", dependencies=[Depends(viewer)])
    def status():
        return store.status()

    @app.get("/v1/worlds/{world_id}/snapshot", dependencies=[Depends(viewer)])
    def snapshot(world_id: str):
        return store.snapshot(world_id)

    def resident(request: Request):
        authorization = request.headers.get("authorization", "")
        if not authorization.startswith("Bearer "):
            raise HTTPException(401, "Unauthorized resident")
        try:
            return store.authenticate_external(authorization[7:])
        except Denied:
            raise HTTPException(401, "Unauthorized resident") from None

    @app.get("/v1/agent/observation")
    def observation(agent=Depends(resident)):
        return store.external_observation(agent)

    @app.post("/v1/agent/decisions")
    def submit(body: Submission, agent=Depends(resident)):
        return store.stage_submission(agent, body)

    @app.post("/v1/admin/tick", dependencies=[Depends(admin)])
    def tick():
        return engine.tick()

    @app.post("/v1/admin/pause", dependencies=[Depends(admin)])
    def pause():
        store.pause()
        return {"paused": True}

    @app.post("/v1/admin/resume", dependencies=[Depends(admin)])
    def resume():
        store.pause(False)
        return {"paused": False}

    @app.post("/v1/admin/credit", dependencies=[Depends(admin)])
    def credit(body: Credit):
        added = store.credit(body.receipt_id, body.amount_usd, body.note)
        return {"added": added}

    static = Path(__file__).parent / "static"
    if static.exists():
        app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/")
    def dashboard():
        path = static / "index.html"
        if not path.is_file():
            raise HTTPException(503, "Dashboard assets missing from installation")
        return FileResponse(path)

    return app
