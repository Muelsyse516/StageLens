"""生成逐页课件预览，并在本地读取 PDF 或图片简历。"""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
import os
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
import unicodedata
from zipfile import BadZipFile

import pymupdf
from PIL import Image
from lxml.etree import XMLSyntaxError
from pptx import Presentation
from pptx.exc import PackageNotFoundError
from member4.core.documents.resume_profile import DOMAIN_TERMS, ResumeProfile, parse_profile
from member4.core.documents.ocr import (
    DocumentParseError, IMAGE_SUFFIXES, MAX_EDGE, MAX_PAGES, PageInfo, read_images, read_page,
)


@dataclass(frozen=True)
class SlidePreview:
    page_number: int
    png: bytes


@dataclass(frozen=True)
class ResumeDocument:
    text: str
    keywords: tuple[str, ...]
    profile: ResumeProfile = ResumeProfile()
    pages: tuple[PageInfo, ...] = ()


_PDF_FILTER = 'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}'
_CONVERSION_DIRECTORY = Path(__file__).resolve().parents[2] / ".stagecoach"
_PDF_LOCK = Lock()

# 归并同义写法，供题库按统一技能名称组题。
_RESUME_TERMS = {
    **DOMAIN_TERMS,
    "Python": ("Python",),
    "Java": ("Java",),
    "C++": ("C++", "C++11", "C++14", "C++17", "C++20", "C++23", "CPP"),
    "C#": ("C#",),
    "Go": ("Golang", "Go语言", "Go 语言", "Go"),
    "JavaScript": ("JavaScript", "JS"),
    "TypeScript": ("TypeScript", "TS"),
    "React": ("React", "React.js"),
    "Vue": ("Vue", "Vue.js"),
    "Spring Boot": ("Spring Boot", "SpringBoot"),
    "FastAPI": ("FastAPI",),
    "Django": ("Django",),
    "SQL": ("SQL", "结构化查询语言"),
    "MySQL": ("MySQL",),
    "PostgreSQL": ("PostgreSQL", "Postgres"),
    "Redis": ("Redis",),
    "Linux": ("Linux",),
    "Git": ("Git",),
    "Docker": ("Docker", "容器化"),
    "Kubernetes": ("Kubernetes", "K8s"),
    "机器学习": ("机器学习", "machine learning"),
    "深度学习": ("深度学习", "deep learning"),
    "计算机视觉": ("计算机视觉", "computer vision"),
    "自然语言处理": ("自然语言处理", "NLP"),
    "大语言模型": ("大语言模型", "大模型", "LLM"),
    "PyTorch": ("PyTorch",),
    "TensorFlow": ("TensorFlow",),
    "OpenCV": ("OpenCV",),
    "MediaPipe": ("MediaPipe",),
    "数据分析": ("数据分析", "data analysis"),
    "A/B 测试": ("A/B测试", "A/B 测试", "A/B test"),
    "用户研究": ("用户研究", "用户调研"),
    "项目管理": ("项目管理", "project management"),
    "需求分析": ("需求分析",),
    "Node.js": ("Node.js", "NodeJS", "Node JS"),
    "Next.js": ("Next.js", "NextJS", "Next JS"),
    "Vite": ("Vite",),
    "Tailwind CSS": ("Tailwind CSS", "TailwindCSS"),
    "RAG": ("RAG", "检索增强生成", "retrieval augmented generation", "retrieval-augmented generation"),
    "Agent": ("Agent", "Agents", "智能体"),
    "Transformer": ("Transformer", "Transformers"),
    "LoRA": ("LoRA", "低秩适配"),
    "向量数据库": ("向量数据库", "vector database", "向量检索"),
    "论文": ("论文", "论文发表", "学术论文", "research paper"),
    "数学建模": ("数学建模", "mathematical modeling", "MCM", "ICM"),
    "挑战杯": ("挑战杯",),
    "大创": ("大创", "大学生创新创业训练计划", "大学生创新训练项目"),
    "消融实验": ("消融实验", "ablation study"),
    "调研访谈": ("用户访谈", "调研访谈", "深度访谈"),
    "团队协作": ("团队协作", "跨团队协作", "跨部门协作"),
    "需求优先级": ("需求优先级", "需求排序"),
}
# 只合并已知英文术语内部的单个空格，保留普通英文句子和跨栏间隔。
_SPACED_TERMS = re.compile(
    r"(?<![a-z0-9_])(?:"
    + "|".join(" ?".join(map(re.escape, name)) for name in sorted({
        alias for aliases in _RESUME_TERMS.values() for alias in aliases
        if alias.isascii() and " " not in alias and len(alias) >= 3
    }, key=lambda word: (-len(word), word)))
    + r")(?![a-z0-9_])", re.I | re.ASCII,
)
_TERM_PATTERNS = {
    keyword: re.compile(
        r"(?<![A-Za-z0-9_])(?:" + "|".join(
            {"Go": r"(?-i:Go)", "JS": r"(?<!\.)(?<!Node )(?<!Next )JS"}.get(alias, re.escape(alias))
            for alias in aliases
        )
        + r")(?![A-Za-z0-9_])",
        re.IGNORECASE | re.ASCII,
    )
    for keyword, aliases in _RESUME_TERMS.items()
}
_SECTION = re.compile(
    r"^(?:(?:[•●▪■◆·*#—–-]+|(?:[\d一二三四五六七八九十]+|[ivx]+)[.、):：]|"
    r"\((?:[\d一二三四五六七八九十]+|[ivx]+)\))\s*)*"
    r"(?:(?P<evidence>项目(?:经历|经验|成果)|(?:科研|研究)(?:经历|经验|成果)|论文(?:成果|发表)|"
    r"(?:竞赛|工作|实习|校园|获奖|实践)(?:经历|经验|成果)|获奖(?:情况|荣誉)|荣誉奖项|"
    r"projects?(?: experience)?|research(?: experience| projects| achievements)?|publications?|"
    r"competitions?|(?:(?:work|professional|internship|campus) )?experience|awards?(?: and honors)?|honors?)"
    r"|(?:基本信息|个人信息|联系方式|教育背景|教育经历|专业技能|职业技能|技能|自我评价|荣誉证书|资格证书|证书|certifications?|"
    r"education(?: background)?|(?:technical )?skills|profile|summary|contact))"
    r"(?=\s*(?:$|[:：|｜—/\-]|\())", re.IGNORECASE,
)


def render_courseware(path: str | Path, *, dpi: int = 120) -> list[SlidePreview]:
    """按原始页序返回 PNG 图片，页码从 1 开始。"""
    return list(iter_courseware(path, dpi=dpi))


def iter_courseware(
    path: str | Path, *, dpi: int = 120, max_edge: int | None = None,
) -> Iterator[SlidePreview]:
    """逐页生成 PNG。网页可限制长边像素，调用方可随时结束迭代。"""
    source = Path(path).resolve()
    suffix = source.suffix.lower()
    if dpi <= 0:
        raise ValueError("DPI 必须大于 0。")
    if max_edge is not None and max_edge <= 0:
        raise ValueError("图片长边必须大于 0。")
    if suffix == ".pdf":
        yield from _iter_pdf(source, dpi, max_edge)
        return
    if suffix not in {".ppt", ".pptx"}:
        raise DocumentParseError("课件格式须为 PDF、PPT 或 PPTX。")
    if not source.is_file():
        raise DocumentParseError("找不到课件文件。")

    expected_pages = None
    if suffix == ".pptx":
        try:
            expected_pages = len(Presentation(str(source)).slides)
        except (PackageNotFoundError, BadZipFile, XMLSyntaxError, OSError, ValueError, KeyError) as error:
            raise DocumentParseError("无法读取 PPTX 的幻灯片结构。") from error
        if not expected_pages:
            raise DocumentParseError("PPTX 中没有幻灯片。")

    # 在项目的运行目录中隔离 LibreOffice 配置和输出，避免并发转换共享配置。
    _CONVERSION_DIRECTORY.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="impress-", dir=_CONVERSION_DIRECTORY) as directory:
        work = Path(directory)
        pdf = _convert_powerpoint(source, work)
        yield from _iter_pdf(pdf, dpi, max_edge, expected_pages=expected_pages)


def _resume_pages(source: Path):
    if source.suffix.lower() in IMAGE_SUFFIXES:
        return read_images(source)
    pages = []
    with _PDF_LOCK:
        document = _open_pdf(source)
    try:
        with _PDF_LOCK:
            count = document.page_count
        if count > MAX_PAGES:
            raise DocumentParseError(f"简历最多支持 {MAX_PAGES} 页，请拆分上传。")
        for index in range(count):
            with _PDF_LOCK:
                page = document[index]
                text = page.get_text(sort=True).strip()
                rect = page.rect
                # 部分扫描仪会叠加页码、水印等少量可选文字。
                sparse_scan = len(text) < 80 and any(
                    pymupdf.Rect(item["bbox"]).get_area() >= rect.get_area() * .4
                    for item in page.get_image_info()
                )
                if text and not sparse_scan and text.count("�") < len(text) * .2:
                    pages.append((text, PageInfo(index + 1, "text")))
                    continue
                scale = min(3, MAX_EDGE / max(rect.width, rect.height))
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False)
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                del pix, page
            # OCR 子进程运行时，其他用户仍能预览课件。
            with image:
                result = read_page(image, index + 1)
                pages.append(result if result[0] or not text else (text, PageInfo(index + 1, "text")))
    except DocumentParseError:
        raise
    except (RuntimeError, ValueError, ZeroDivisionError) as exc:
        raise DocumentParseError("简历 PDF 页面无法渲染，请检查文件或重新导出。") from exc
    finally:
        with _PDF_LOCK:
            document.close()
    return pages


def extract_resume(path: str | Path, *, max_keywords: int = 12) -> ResumeDocument:
    """对可复制文字直接解析，扫描页和图片在本地 OCR。"""
    source = Path(path)
    if source.suffix.lower() not in IMAGE_SUFFIXES | {".pdf"}:
        raise DocumentParseError("请选择 PDF 或受支持的简历图片。")
    pages = _resume_pages(source)
    text = "\n\n".join(value for value, _ in pages if value)
    if not text:
        prefix = "PDF 没有文字层，" if source.suffix.lower() == ".pdf" else ""
        raise DocumentParseError(prefix + "本地 OCR 未识别到文字，请上传清晰、正向的简历。")
    return analyze_resume_text(text, max_keywords=max_keywords, pages=tuple(info for _, info in pages))


def analyze_resume_text(text: str, *, max_keywords: int = 12, pages: tuple[PageInfo, ...] = ()) -> ResumeDocument:
    if max_keywords < 0:
        raise ValueError("max_keywords 必须大于或等于 0。")
    if not text.strip() or len(text) > 100_000:
        raise DocumentParseError("简历文字不能为空，且最多为 10 万个字符。")

    normalized_text = unicodedata.normalize("NFKC", text)
    normalized_text = _SPACED_TERMS.sub(lambda match: match.group().replace(" ", ""), normalized_text)
    lines = [" ".join(line.split()) for line in normalized_text.splitlines()]
    full_text = " ".join(lines)
    evidence_lines = []
    evidence_section = False
    for line in lines:
        section = _SECTION.match(line)
        if section:
            evidence_section = section.group("evidence") is not None
        if evidence_section and line:
            evidence_lines.append(line)
    evidence_text = " ".join(evidence_lines)

    ranked = []
    for keyword, pattern in _TERM_PATTERNS.items():
        occurrences = list(pattern.finditer(full_text))
        if occurrences:
            evidence_count = sum(1 for _ in pattern.finditer(evidence_text))
            ranked.append((-min(3, evidence_count), -min(3, len(occurrences)), occurrences[0].start(), keyword))
    profile, phrases = parse_profile(normalized_text, _SECTION, _TERM_PATTERNS)
    experience = [row[-1] for row in sorted(ranked) if row[0] < 0]
    ordered = [*experience[:1], *phrases[:2], *profile.roles[:2], *profile.majors[:2],
               *(row[-1] for row in sorted(ranked)), *profile.skills, *phrases[2:]]
    terms = {}
    for label in ordered:
        terms.setdefault(label.casefold(), label)
    return ResumeDocument(text=text, keywords=tuple(terms.values())[:max_keywords], profile=profile, pages=pages)


def _open_pdf(path: Path) -> pymupdf.Document:
    try:
        # 先关闭源文件再交给 MuPDF，损坏的 PDF 也能在 Windows 上清理上传临时文件。
        document = pymupdf.open(stream=path.read_bytes(), filetype="pdf")
    except (OSError, pymupdf.FileDataError) as error:
        raise DocumentParseError("无法读取 PDF 文件。") from error
    if not document.is_pdf or document.needs_pass or document.page_count == 0:
        document.close()
        raise DocumentParseError("请使用未加密且至少有一页的 PDF。")
    return document


def _iter_pdf(
    path: Path, dpi: int, max_edge: int | None, *, expected_pages: int | None = None,
) -> Iterator[SlidePreview]:
    with _PDF_LOCK, _open_pdf(path) as document:
        if expected_pages is not None and document.page_count != expected_pages:
            raise DocumentParseError("转换后的页数与 PPTX 原始页数不同，无法对齐课件页码。")
        for page in document:
            if max_edge is None:
                image = page.get_pixmap(dpi=dpi, alpha=False)
            else:
                scale = min(dpi / 72, max_edge / max(page.rect.width, page.rect.height))
                image = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            yield SlidePreview(page.number + 1, image.tobytes("png"))


def find_libreoffice() -> str | None:
    """从显式配置、PATH 或 Windows 默认位置发现 LibreOffice。"""
    configured = os.environ.get("STAGELENS_SOFFICE") or os.environ.get("STAGECOACH_SOFFICE")
    executable = shutil.which(configured) if configured else shutil.which("soffice")
    if executable is None and os.name == "nt":
        for folder in ("ProgramFiles", "ProgramFiles(x86)"):
            install_dir = os.environ.get(folder)
            if install_dir:
                candidate = Path(install_dir) / "LibreOffice/program/soffice.com"
                if candidate.is_file():
                    executable = str(candidate)
                    break
    return executable


def _convert_powerpoint(source: Path, work: Path) -> Path:
    executable = find_libreoffice()
    if executable is None:
        raise DocumentParseError("请安装 LibreOffice，或把课件另存为 PDF 后预览。已安装时可用 STAGELENS_SOFFICE 指定程序路径。")

    command = [
        executable, f"-env:UserInstallation={(work / 'profile').as_uri()}",
        "--headless", "--convert-to", _PDF_FILTER, "--outdir", str(work), str(source),
    ]
    try:
        subprocess.run(command, check=True, timeout=60, capture_output=True)
    except subprocess.TimeoutExpired as error:
        raise DocumentParseError("LibreOffice 转换课件超时。") from error
    except (OSError, subprocess.CalledProcessError) as error:
        raise DocumentParseError("LibreOffice 无法转换课件。") from error

    result = work / source.with_suffix(".pdf").name
    if not result.is_file():
        raise DocumentParseError("LibreOffice 未生成 PDF，请检查课件是否损坏或加密。")
    return result
