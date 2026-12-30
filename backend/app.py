from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.routes import session, settings
from backend.schemas import ROOT
from member4.backend.member4_week1 import app as review_app


@asynccontextmanager
async def lifespan(app):
    # Mounted applications do not receive lifespan events from Starlette.
    async with review_app.router.lifespan_context(review_app):
        yield
        for s in list(session.sessions.values()):
            s.stop.set()


app = FastAPI(title="StageLens", version="1.0", lifespan=lifespan)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
)


@app.middleware("http")
async def local(request, call_next):
    origin = request.headers.get("origin")
    if origin and origin.split("://")[-1] != request.headers.get("host"):
        return JSONResponse({"detail": "请使用同源页面"}, 403)
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse(
        {"detail": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]}, 422
    )


app.include_router(settings.router)
app.include_router(session.router)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(ROOT / "frontend" / "index.html")


app.mount("/studio", StaticFiles(directory=ROOT / "frontend"))
app.mount("/", review_app)
