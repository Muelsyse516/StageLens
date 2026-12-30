"""把第 1 周已有模块接到本地验收网页。"""

from base64 import b64encode
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response, UploadFile
from pydantic import BaseModel

from member4.backend.routes.documents import local_upload, parse_resume
from member4.backend.routes.review import create_questions
from member4.core.documents.parser import DocumentParseError, iter_courseware


_RUNTIME = Path(__file__).resolve().parents[2] / ".stagecoach"
_MAX_UPLOAD = 20 * 1024 * 1024
_MAX_PREVIEW = 24 * 1024 * 1024

router = APIRouter(prefix="/api/week1", tags=["第 1 周验收"])


class PreviewPage(BaseModel):
    page_number: int
    png_base64: str


@router.post("/courseware", summary="旧验收入口：整包 Base64 课件预览", deprecated=True)
def preview_courseware(file: UploadFile, response: Response) -> list[PreviewPage]:
    response.headers["Cache-Control"] = "no-store"
    pages = []
    size = 0
    try:
        with local_upload(file, {".ppt", ".pptx", ".pdf"}, workspace=_RUNTIME, max_bytes=_MAX_UPLOAD) as source:
            with closing(iter_courseware(source, max_edge=1600)) as previews:
                for page in previews:
                    size += len(page.png)
                    if size > _MAX_PREVIEW:
                        raise HTTPException(status_code=413, detail="生成的预览超过 24 MiB，请分段预览课件。")
                    pages.append(PreviewPage(
                        page_number=page.page_number,
                        png_base64=b64encode(page.png).decode("ascii"),
                    ))
    except DocumentParseError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return pages


router.add_api_route("/resume", parse_resume, methods=["POST"], deprecated=True)


router.add_api_route("/questions", create_questions, methods=["POST"], summary="生成本地练习题单")
