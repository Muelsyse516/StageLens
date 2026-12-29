import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

import pymupdf
from pptx import Presentation


def keywords(text):
    tokens = re.findall(
        r"[a-zA-Z][\w+#.-]{1,25}|[\u4e00-\u9fff]{2,14}", text, flags=re.ASCII
    )
    words = [
        w.strip(".-")
        for w in tokens
        if w not in {"项目经历", "教育背景", "技能", "个人简历", "负责", "工作经历"}
        and "@" + w not in text
    ]
    return [w for w, _ in Counter(words).most_common(8)]


def render_pptx(source, folder):
    office = shutil.which("soffice")
    if office:
        subprocess.run(
            [
                office,
                "-env:UserInstallation=" + (folder / "profile").as_uri(),
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(folder),
                str(source),
            ],
            timeout=60,
            check=True,
        )
        return source.with_suffix(".pdf")
    if not hasattr(subprocess, "CREATE_NO_WINDOW"):
        raise RuntimeError("需要 LibreOffice 或 Windows PowerPoint，请另存 PDF 上传")
    # 将 Office 自动化隔离到短生命周期进程，避免阻塞服务或干扰其他 COM 用户。
    subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), str(source)],
        timeout=60,
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return source.with_suffix(".pdf")


def powerpoint_pdf(source):
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    deck = app = None
    try:
        app = win32com.client.DispatchEx("PowerPoint.Application")
        deck = app.Presentations.Open(str(source), ReadOnly=True, WithWindow=False)
        try:
            deck.SaveAs(str(source.with_suffix(".pdf")), 32)
        finally:
            deck.Close()
    finally:
        del deck, app
        pythoncom.CoUninitialize()
    return source.with_suffix(".pdf")


def parse(source: Path, folder: Path, resume=False):
    slides = []
    if source.suffix == ".pptx":
        with ZipFile(source) as archive:
            if sum(i.file_size for i in archive.infolist()) > 150_000_000:
                raise ValueError("课件解压后过大")
        slides = [
            "\n".join(s.text for s in page.shapes if s.has_text_frame)
            for page in Presentation(str(source)).slides
        ]
        if len(slides) > 100:
            raise ValueError("最多支持100页")
        source = render_pptx(source, source.parent)
    pages = []
    with pymupdf.open(source) as doc:
        if not doc.is_pdf or doc.needs_pass or not 1 <= len(doc) <= 100:
            raise ValueError("请上传未加密的1至100页文档")
        for i, page in enumerate(doc):
            text = page.get_text().strip() or (slides[i] if i < len(slides) else "")
            pages.append(text[:10000])
            if not resume:
                scale = 1440 / max(page.rect.width, page.rect.height)
                page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).save(
                    str(folder / f"{i}.png")
                )
    return pages


if __name__ == "__main__":
    powerpoint_pdf(Path(sys.argv[1]))
