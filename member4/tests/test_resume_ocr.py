"""本地图片、混合 PDF、校对与跨专业 OCR 回归。"""
from io import BytesIO
import os

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pymupdf
import pytest

from member4.backend.member4_week1 import app
from member4.core.documents import ocr


@pytest.fixture
def client():
    with TestClient(app) as browser:
        yield browser


def upload(client, name, data):
    return client.post("/api/documents/resume", files={"file": (name, data)})


def fixture_image(fmt="PNG"):
    with BytesIO() as stream:
        image = Image.new("RGB", (250, 320), "white")
        ImageDraw.Draw(image).rectangle((10, 10, 80, 50), fill="black")
        image.save(stream, fmt, **({"save_all": True, "append_images": [image]} if fmt == "TIFF" else {}))
        return stream.getvalue()


def mock_blocks(_):
    return [([[110, 10], [180, 10], [180, 30], [110, 30]], "护理学", .8),
            ([[10, 9], [105, 9], [105, 30], [10, 30]], "专业：", .98)]


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "BMP", "TIFF", "WEBP"])
def test_images(client, monkeypatch, fmt):
    monkeypatch.setattr(ocr, "_recognize", mock_blocks)
    response = upload(client, "test." + fmt, fixture_image(fmt))
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert len(data["pages"]) == (2 if fmt == "TIFF" else 1)
    assert data["pages"][0]["review_snippets"] == ["护理学"]
    assert data["text"].startswith("专业： 护理学")


def test_mixed_pdf(client, monkeypatch):
    monkeypatch.setattr(ocr, "_recognize", mock_blocks)
    with pymupdf.open() as doc:
        doc.new_page().insert_text((30, 50), "Python SQL")
        page = doc.new_page(width=250, height=320)
        page.insert_image(page.rect, stream=fixture_image())
        page.insert_text((10, 310), "2")
        doc.new_page()
        data = upload(client, "test.pdf", doc.tobytes()).json()
    assert [p["method"] for p in data["pages"]] == ["text", "ocr", "blank"]
    assert data["text"] == "Python SQL\n\n专业： 护理学"


def test_invalid_and_correction(client, monkeypatch):
    assert upload(client, "broken.jpg", b"bad").status_code == 422
    monkeypatch.setenv("STAGELENS_OCR_PYTHON", "nonexistent-ocr-python.exe")
    assert upload(client, "test.png", fixture_image()).status_code == 422
    url = "/api/documents/resume/text"
    assert client.post(url, json={"text": " "}).status_code == 422
    response = client.post(url, json={"text": "教育背景\n专业：小学教育\n工作经历\n负责教学设计"})
    assert "教学设计" in response.json()["keywords"]
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.skipif(not os.path.isfile(os.getenv("STAGELENS_OCR_PYTHON") or ocr._EXE), reason="缺少本地 OCR 环境")
@pytest.mark.parametrize("major,task", [
    ("财务管理", "银行对账"), ("小学教育", "教学设计"), ("软件工程", "Python"),
    ("法学", "合同审查"), ("土木工程", "工程测量"),
])
def test_offline_ocr(client, major, task):
    with pymupdf.open() as doc:
        page = doc.new_page(width=480, height=300)
        page.insert_text((30, 50), f"教育背景\n专业：{major}\n实习经历\n负责{task}，完成三轮复查。",
                         fontname="china-s", fontsize=23, lineheight=1.8)
        image = page.get_pixmap(matrix=pymupdf.Matrix(2, 2)).tobytes("jpeg")
    data = upload(client, "sample.jpg", image).json()
    assert data["pages"][0]["method"] == "ocr"
    assert major in data["profile"]["majors"], data["text"]
    assert task in data["keywords"], data["text"]
