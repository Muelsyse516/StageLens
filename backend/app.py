from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.routes import session, settings
from backend.schemas import ROOT

app = FastAPI(title="StageLens", version="1.0")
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
if (ROOT / "frontend" / "index.html").exists():
    app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True))
else:

    @app.get("/")
    def home():
        return RedirectResponse("/docs")
