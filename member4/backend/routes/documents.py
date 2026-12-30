"""课件预览的服务端缓存和逐页读取接口。"""

import asyncio
from collections.abc import Iterator
from contextlib import asynccontextmanager, closing, contextmanager
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from threading import Lock
from time import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from member4.core.documents.ocr import IMAGE_SUFFIXES
from member4.core.documents.parser import DocumentParseError, ResumeDocument, analyze_resume_text, extract_resume, iter_courseware


_RUNTIME = Path(__file__).resolve().parents[2] / ".stagecoach"
_PREVIEW_ROOT = _RUNTIME / "courseware"
_TTL_SECONDS = 3600
_CLEANUP_INTERVAL_SECONDS = 900
_MAX_FILE = 80 * 1024 * 1024
_MAX_RENDERED = 256 * 1024 * 1024
_CACHE_LOCK = Lock()
_ACTIVE_SCRATCH: set[Path] = set()


@contextmanager
def _scratch_directory(root: Path, *, prefix: str) -> Iterator[Path]:
    with _CACHE_LOCK:
        root.mkdir(parents=True, exist_ok=True)
        temporary = TemporaryDirectory(prefix=prefix, dir=root)
        path = Path(temporary.name).resolve()
        _ACTIVE_SCRATCH.add(path)
    try:
        yield path
    finally:
        try:
            temporary.cleanup()
        finally:
            with _CACHE_LOCK:
                _ACTIVE_SCRATCH.discard(path)


@contextmanager
def local_upload(upload: UploadFile, allowed: set[str], *, workspace: Path, max_bytes: int) -> Iterator[Path]:
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in allowed:
        raise HTTPException(status_code=422, detail=f"请选择 {'、'.join(sorted(allowed))} 格式文件。")
    too_large = f"文件超过 {max_bytes // (1024 * 1024)} MiB 上限。"
    if upload.size is not None and upload.size > max_bytes:
        raise HTTPException(status_code=413, detail=too_large)

    with _scratch_directory(workspace, prefix="document-upload-") as directory:
        source = directory / f"upload{suffix}"
        size = 0
        with source.open("wb") as target:
            while chunk := upload.file.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(status_code=413, detail=too_large)
                target.write(chunk)
        if size == 0:
            raise HTTPException(status_code=422, detail="文件为空，请重新选择。")
        yield source


class PreviewPage(BaseModel):
    page_number: int
    image_url: str


class CoursewarePreview(BaseModel):
    id: UUID
    pages: list[PreviewPage]


def _remove_expired(parent: Path, managed_names: str) -> None:
    cutoff = time() - _TTL_SECONDS
    root = parent.resolve()
    if root != parent.absolute():
        return
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    for entry in entries:
        try:
            if entry in _ACTIVE_SCRATCH or not re.fullmatch(managed_names, entry.name) or entry.resolve() != entry:
                continue
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry)
        except (ValueError, OSError):
            # 缓存清理独立于本次文档转换，Windows 正在读取的页面可等下次清理。
            continue


def _cleanup_cached_pages() -> None:
    with _CACHE_LOCK:
        _remove_expired(_PREVIEW_ROOT, r"[0-9a-f]{32}|pending-[a-z0-9_]{8}")
        _remove_expired(_RUNTIME, r"document-upload-[a-z0-9_]{8}")


@asynccontextmanager
async def _cache_lifespan(_app):
    await asyncio.to_thread(_cleanup_cached_pages)
    stop = asyncio.Event()

    async def sweep() -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=_CLEANUP_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                await asyncio.to_thread(_cleanup_cached_pages)

    task = asyncio.create_task(sweep())
    try:
        yield
    finally:
        stop.set()
        await task


router = APIRouter(prefix="/api/documents", tags=["文档解析"], lifespan=_cache_lifespan)


@router.post("/resume", summary="本地提取简历正文、经历与关键词")
def parse_resume(file: UploadFile, response: Response) -> ResumeDocument:
    response.headers["Cache-Control"] = "no-store"
    try:
        with local_upload(file, IMAGE_SUFFIXES | {".pdf"}, workspace=_RUNTIME, max_bytes=20 * 1024 * 1024) as source:
            return extract_resume(source)
    except DocumentParseError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


class CorrectedResume(BaseModel):
    text: str


@router.post("/resume/text", summary="根据校对后的文字重新提取简历要点")
def reparse_resume(body: CorrectedResume, response: Response) -> ResumeDocument:
    response.headers["Cache-Control"] = "no-store"
    try:
        return analyze_resume_text(body.text)
    except DocumentParseError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/courseware", summary="生成供逐页加载的课件预览")
def cache_courseware(file: UploadFile, response: Response) -> CoursewarePreview:
    response.headers["Cache-Control"] = "no-store"
    preview_id = uuid4()
    pages = []
    rendered = 0
    try:
        with local_upload(file, {".ppt", ".pptx", ".pdf"}, workspace=_RUNTIME, max_bytes=_MAX_FILE) as source:
            _cleanup_cached_pages()
            with _scratch_directory(_PREVIEW_ROOT, prefix="pending-") as current:
                with closing(iter_courseware(source, max_edge=1600)) as previews:
                    for page in previews:
                        rendered += len(page.png)
                        if rendered > _MAX_RENDERED:
                            raise HTTPException(status_code=413, detail="课件预览超过缓存容量，请分段生成。")
                        (current / f"{page.page_number}.png").write_bytes(page.png)
                        pages.append(PreviewPage(
                            page_number=page.page_number,
                            image_url=f"/api/documents/courseware/{preview_id}/{page.page_number}.png",
                        ))
                with _CACHE_LOCK:
                    current.rename(_PREVIEW_ROOT / preview_id.hex)
    except DocumentParseError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return CoursewarePreview(id=preview_id, pages=pages)


def _cached_page(preview_id: UUID, page_number: int) -> Path | None:
    path = _PREVIEW_ROOT / preview_id.hex / f"{page_number}.png"
    try:
        if (page_number >= 1 and path.is_file() and path.resolve().parent == _PREVIEW_ROOT.absolute() / preview_id.hex
                and path.parent.stat().st_mtime >= time() - _TTL_SECONDS):
            return path
    except OSError:
        pass
    return None


def resolve_courseware_image(url: str) -> Path | None:
    """只将本路由生成的正式页图地址解析到缓存目录。"""
    match = re.fullmatch(r"/api/documents/courseware/([0-9a-f-]{36})/([1-9][0-9]{0,7})\.png", urlsplit(url).path)
    if match is not None:
        try:
            return _cached_page(UUID(match[1]), int(match[2]))
        except ValueError:
            return None
    return None


@router.get("/courseware/{preview_id}/{page_number}.png", summary="读取单张课件页图")
def courseware_page(preview_id: UUID, page_number: int) -> FileResponse:
    with _CACHE_LOCK:
        path = _cached_page(preview_id, page_number)
        if path is None:
            raise HTTPException(status_code=404, detail="该课件预览页不存在或已过期，请重新生成预览。")
        try:
            os.utime(path.parent, None)
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail="课件预览已过期，请重新生成预览。") from error
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=60"})
