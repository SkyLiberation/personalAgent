from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from fastapi import HTTPException

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}


def source_type_from_upload(filename: str, content_type: str | None) -> str:
    suffix = Path(filename).suffix.lower()
    mime = (content_type or "").lower()
    if suffix == ".pdf" or mime == "application/pdf":
        return "pdf"
    if suffix in IMAGE_EXTENSIONS or mime.startswith("image/"):
        return "image"
    if suffix in AUDIO_EXTENSIONS or mime.startswith("audio/"):
        return "audio"
    return "note"


def normalize_upload_filename(filename: str) -> str:
    normalized_name = Path(filename).name.strip()
    if not normalized_name:
        raise HTTPException(status_code=400, detail="Missing file name.")
    return normalized_name


def validate_capture_url(raw_url: str) -> str:
    url = raw_url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=400, detail="Only http/https URLs are supported for link capture.")
    return url


def extract_html_text(html: str) -> str:
    document = BeautifulSoup(html, "html.parser")
    main_regions = [
        region for region in document.select('main, [role="main"]')
        if region.find_parent(["script", "style", "noscript"]) is None
    ]
    outer_regions = [
        region for region in main_regions
        if not any(parent is other for parent in region.parents for other in main_regions)
    ]
    # 只采用明确且唯一的主区域；不按关键词、文本长度或站点规则猜正文。
    if len(outer_regions) == 1:
        main_region = outer_regions[0]
        for navigation in list(main_region.select('nav, [role="navigation"]')):
            navigation.decompose()
        html = str(main_region)
    parser = ReadableHtmlParser()
    parser.feed(html)
    parser.close()
    return "\n".join(parser.text_parts)


class ReadableHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.text_parts: list[str] = []
        self._pending_text: list[str] = []
        self._preformatted_depth = 0
        self._ignored_stack: list[str] = []
        self._block_tags = {
            "article",
            "br",
            "dd",
            "div",
            "dl",
            "dt",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "header",
            "footer",
            "li",
            "main",
            "p",
            "section",
            "table",
            "td",
            "th",
            "title",
            "tr",
        }

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._ignored_stack.append(tag)
            return
        if self._ignored_stack:
            return
        if tag == "pre":
            if not self._preformatted_depth:
                self._flush_text()
            self._preformatted_depth += 1
            return
        if self._preformatted_depth:
            if tag == "br":
                self._pending_text.append("\n")
            return
        if tag in self._block_tags:
            self._flush_text()

    def handle_endtag(self, tag: str) -> None:
        if self._ignored_stack and self._ignored_stack[-1] == tag:
            self._ignored_stack.pop()
            return
        if self._ignored_stack:
            return
        if tag == "pre" and self._preformatted_depth:
            if self._preformatted_depth == 1:
                self._flush_text()
            self._preformatted_depth -= 1
            return
        if self._preformatted_depth:
            return
        if tag in self._block_tags:
            self._flush_text()

    def handle_data(self, data: str) -> None:
        if self._ignored_stack:
            return
        self._pending_text.append(data)

    def close(self) -> None:
        super().close()
        self._flush_text()

    def _flush_text(self) -> None:
        # 文本节点不是段落：先按源顺序连接内联内容，不能去重词语或标点。
        text = "".join(self._pending_text)
        self._pending_text.clear()
        if not self._preformatted_depth:
            text = re.sub(r"[ \t\r\n\f]+", " ", text).strip(" ")
        if text:
            self.text_parts.append(text)
