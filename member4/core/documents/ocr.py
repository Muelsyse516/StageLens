"""本地简历 OCR，限制单页解码开销并按版面还原行列。"""
from dataclasses import dataclass
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
from threading import BoundedSemaphore

from PIL import Image, ImageOps

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
MAX_EDGE = 2200
MAX_PAGES = 20
_SLOTS = BoundedSemaphore(1)
_ENV = Path(__file__).resolve().parents[2] / ".venv-ocr"
_EXE = _ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


class DocumentParseError(ValueError):
    """输入文档无法读取或转换。"""


@dataclass(frozen=True)
class PageInfo:
    page: int
    method: str
    confidence: float | None = None
    low_confidence_blocks: int = 0
    review_snippets: tuple[str, ...] = ()


def _recognize(png: bytes) -> list:
    interpreter = os.getenv("STAGELENS_OCR_PYTHON") or str(_EXE)
    if not _SLOTS.acquire(timeout=30):
        raise DocumentParseError("本地 OCR 正忙，请稍后重试。")
    try:
        proc = subprocess.run(
            [interpreter, "-I", str(Path(__file__).with_name("ocr_worker.py"))],
            input=png, capture_output=True, timeout=45, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return json.loads(proc.stdout)
    except subprocess.TimeoutExpired as exc:
        raise DocumentParseError("本地 OCR 识别超时，请裁掉空白或拆分后重试。") from exc
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        raise DocumentParseError("本地 OCR 启动或识别失败，请检查 .venv-ocr 和 requirements_ocr.txt，或使用文字版 PDF。") from exc
    finally:
        _SLOTS.release()


def _rows(blocks):
    cells = []
    for box, value, confidence in blocks:
        if not value.strip():
            continue
        xs, ys = zip(*box)
        cells.append((sum(ys) / len(ys), min(xs), max(xs), max(ys)-min(ys), value.strip(), confidence))
    rows = []
    for cell in sorted(cells):
        if not rows or cell[0] - rows[-1][0][0] > .5 * max(cell[3], rows[-1][0][3]):
            rows.append([])
        rows[-1].append(cell)
    lines = []
    for row in rows:
        parts = []
        right = 0
        for _, x, end, height, value, _ in sorted(row, key=lambda c: c[1]):
            if parts:
                parts.append("    " if x - right > height else " ")
            parts.append(value)
            right = end
        line = "".join(parts)
        lines.append(re.sub(r"(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])", "", line))
    return "\n".join(lines), [c[-1] for c in cells]


def read_page(image: Image.Image, number: int):
    image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        image = Image.new("RGB", rgba.size, "white")
        image.paste(rgba, mask=rgba.getchannel("A"))
    image = image.convert("RGB")
    if all(high - low < 5 for low, high in image.getextrema()):
        return "", PageInfo(number, "blank")
    with BytesIO() as buffer:
        image.save(buffer, format="PNG")
        blocks = _recognize(buffer.getvalue())
        text, scores = _rows(blocks)
    if not scores:
        return "", PageInfo(number, "blank")
    uncertain = [value.strip() for _, value, score in blocks if score < .85 and value.strip()]
    return text, PageInfo(number, "ocr", round(sum(scores)/len(scores), 3),
                          len(uncertain), tuple(uncertain[:5]))


def read_images(source: Path):
    try:
        with Image.open(source, formats=["JPEG", "PNG", "WEBP", "BMP", "TIFF"]) as image:
            pages = []
            for index in range(MAX_PAGES + 1):
                try:
                    image.seek(index)
                except EOFError:
                    break
                if index == MAX_PAGES:
                    raise DocumentParseError(f"单次最多识别 {MAX_PAGES} 页，请拆分上传。")
                if image.width * image.height > 32_000_000 or max(image.size) > 16000:
                    raise DocumentParseError("图片分辨率过大，请缩小到 3200 万像素以内，长边不超过 16000。")
                pages.append(read_page(ImageOps.exif_transpose(image), index + 1))
                if image.format != "TIFF":
                    break
            return pages
    except DocumentParseError:
        raise
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError, TypeError) as exc:
        raise DocumentParseError("图片损坏、尺寸过大或格式不支持，请重新导出为 PNG 或 JPG。") from exc
