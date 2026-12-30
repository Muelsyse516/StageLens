"""成员四的独立验收网页和 API 文档。"""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from member4.backend.routes.settings import router
from member4.backend.routes.video import router as video_router
from member4.backend.routes.documents import router as documents_router
from member4.backend.routes.review import practice_router, router as formal_report_router
from member4.backend.routes.week1_preview import router as preview_router
from member4.backend.routes.week2_preview import router as scoring_router
from member4.backend.routes.week3_preview import router as report_router


_FRONTEND = Path(__file__).resolve().parents[1] / "frontend"

app = FastAPI(title="StageLens 成员四验收", docs_url=None)
app.state.report_export_images = {
    f"/review-assets/{name}": _FRONTEND / "member4_week3" / name
    for name in ("demo-slide-1.png", "demo-slide-2.png", "demo-frame.png")
}
app.include_router(router)
app.include_router(router, prefix="/review", include_in_schema=False)
app.include_router(video_router)
app.include_router(preview_router)
app.include_router(scoring_router)
app.include_router(report_router)
app.include_router(formal_report_router, prefix="/api/reports")
app.include_router(documents_router)
app.include_router(practice_router)
app.mount("/docs-assets", StaticFiles(directory=_FRONTEND / "vendor" / "swagger-ui"), name="docs_assets")
app.mount("/week1", StaticFiles(directory=_FRONTEND / "member4_week1"), name="week1_assets")
app.mount("/week2-assets", StaticFiles(directory=_FRONTEND / "member4_week2"), name="week2_assets")
app.mount("/js", StaticFiles(directory=_FRONTEND / "js"), name="shared_frontend")
app.mount("/review-assets", StaticFiles(directory=_FRONTEND / "member4_week3"), name="report_assets")


@app.get("/", include_in_schema=False)
@app.get("/documents", include_in_schema=False)
def home():
    return FileResponse(_FRONTEND / "member4_week1" / "index.html")


@app.get("/week2", include_in_schema=False)
def week2():
    return FileResponse(_FRONTEND / "member4_week2" / "index.html")


@app.get("/week3", include_in_schema=False)
def week3():
    return FileResponse(_FRONTEND / "member4_week3" / "index.html")


@app.get("/vendor/echarts.min.js", include_in_schema=False)
def echarts_script():
    return FileResponse(_FRONTEND / "vendor" / "echarts.min.js", media_type="application/javascript")


@app.get("/docs", include_in_schema=False)
def workbench_docs(request: Request):
    return get_swagger_ui_html(
        openapi_url=request.url_for("openapi").path,
        title=f"{app.title} - 接口文档",
        swagger_js_url=request.url_for("docs_assets", path="swagger-ui-bundle.js").path,
        swagger_css_url=request.url_for("docs_assets", path="swagger-ui.css").path,
        swagger_favicon_url=request.url_for("docs_assets", path="favicon-32x32.png").path,
        swagger_ui_parameters={"validatorUrl": None},
    )
