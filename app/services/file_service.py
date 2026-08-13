from __future__ import annotations

import posixpath
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.services.screen_ocr_service import redact_sensitive_text


MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_EXTRACTED_CHARS = 60_000

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".xml",
    ".yaml", ".yml", ".ini", ".cfg", ".conf", ".log", ".py", ".js", ".ts",
    ".tsx", ".jsx", ".html", ".htm", ".css", ".sql", ".ps1", ".bat", ".cmd",
    ".java", ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rs",
}
SUPPORTED_EXTENSIONS = TEXT_EXTENSIONS | {".docx", ".xlsx", ".pdf"}
BLOCKED_EXTENSIONS = {".key", ".pem", ".pfx", ".p12", ".kdbx", ".ovpn"}
BLOCKED_NAMES = {".env", "credentials", "credentials.json", "id_rsa", "id_ed25519"}

FILE_DIALOG_FILTER = (
    "支持的文件 (*.txt *.md *.csv *.tsv *.json *.jsonl *.xml *.yaml *.yml *.ini *.cfg "
    "*.log *.py *.js *.ts *.tsx *.jsx *.html *.css *.sql *.ps1 *.bat *.cmd *.java *.c "
    "*.h *.cpp *.hpp *.cs *.go *.rs *.docx *.xlsx *.pdf);;所有文件 (*.*)"
)


class FileReadError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class FileContent:
    path: Path
    text: str
    extracted_chars: int
    size_bytes: int
    truncated: bool
    redacted: bool

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def kind(self) -> str:
        return self.path.suffix.lower().lstrip(".").upper() or "文字"

    def preview(self, limit: int = 12_000) -> str:
        if len(self.text) <= limit:
            return self.text
        return self.text[:limit].rstrip() + "\n\n[预览过长，后续内容未在预览框显示]"


class FileService:
    """Read a single user-selected file without modifying or copying the original."""

    def __init__(
        self,
        *,
        max_file_bytes: int = MAX_FILE_BYTES,
        max_extracted_chars: int = MAX_EXTRACTED_CHARS,
    ) -> None:
        self.max_file_bytes = max_file_bytes
        self.max_extracted_chars = max_extracted_chars

    def read(self, raw_path: str | Path) -> FileContent:
        path = Path(raw_path)
        if not path.is_file():
            raise FileReadError("找不到所选文件，或它已经被移动。")
        suffix = path.suffix.lower()
        if path.name.casefold() in BLOCKED_NAMES or suffix in BLOCKED_EXTENSIONS:
            raise FileReadError("为保护账号与密钥，AI 不会读取凭证、私钥或密码库文件。")
        if suffix not in SUPPORTED_EXTENSIONS:
            raise FileReadError(f"暂不支持 {suffix or '无扩展名'} 文件。")
        size = path.stat().st_size
        if size > self.max_file_bytes:
            limit_mb = self.max_file_bytes // (1024 * 1024)
            raise FileReadError(f"文件超过 {limit_mb} MB；请先缩小或拆分后再交给 AI。")
        try:
            if suffix in TEXT_EXTENSIONS:
                extracted = self._read_text(path)
            elif suffix == ".docx":
                extracted = self._read_docx(path)
            elif suffix == ".xlsx":
                extracted = self._read_xlsx(path)
            else:
                extracted = self._read_pdf(path)
        except FileReadError:
            raise
        except (OSError, BadZipFile, ET.ParseError, PdfReadError, KeyError, ValueError) as exc:
            raise FileReadError(f"无法读取 {path.name}：文件可能损坏或格式不完整。") from exc

        extracted = extracted.replace("\x00", "").strip()
        if not extracted:
            if suffix == ".pdf":
                raise FileReadError("PDF 没有可提取文字；扫描型 PDF 目前需要先做 OCR。")
            raise FileReadError("文件中没有可读取的文字内容。")
        safe_text = redact_sensitive_text(extracted)
        redacted = safe_text != extracted
        extracted_chars = len(safe_text)
        truncated = extracted_chars > self.max_extracted_chars
        if truncated:
            safe_text = (
                safe_text[: self.max_extracted_chars].rstrip()
                + "\n\n[文件内容过长，发送给模型的文字已在本机截断]"
            )
        return FileContent(path, safe_text, extracted_chars, size, truncated, redacted)

    @staticmethod
    def _read_text(path: Path) -> str:
        data = path.read_bytes()
        for encoding in ("utf-8-sig", "utf-16", "gb18030", "big5"):
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="replace")

    @staticmethod
    def _read_docx(path: Path) -> str:
        namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        with ZipFile(path) as archive:
            root = ET.fromstring(archive.read("word/document.xml"))
        paragraphs: list[str] = []
        for paragraph in root.iter(f"{{{namespace}}}p"):
            parts: list[str] = []
            for node in paragraph.iter():
                if node.tag == f"{{{namespace}}}t" and node.text:
                    parts.append(node.text)
                elif node.tag == f"{{{namespace}}}tab":
                    parts.append("\t")
                elif node.tag in {f"{{{namespace}}}br", f"{{{namespace}}}cr"}:
                    parts.append("\n")
            line = "".join(parts).strip()
            if line:
                paragraphs.append(line)
        return "\n".join(paragraphs)

    @staticmethod
    def _read_xlsx(path: Path) -> str:
        main_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        office_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        package_rel = "http://schemas.openxmlformats.org/package/2006/relationships"
        with ZipFile(path) as archive:
            shared: list[str] = []
            if "xl/sharedStrings.xml" in archive.namelist():
                shared_root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
                for item in shared_root.iter(f"{{{main_ns}}}si"):
                    shared.append("".join(node.text or "" for node in item.iter(f"{{{main_ns}}}t")))

            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
            targets = {
                node.attrib.get("Id", ""): node.attrib.get("Target", "")
                for node in relationships.iter(f"{{{package_rel}}}Relationship")
            }
            output: list[str] = []
            for sheet in workbook.iter(f"{{{main_ns}}}sheet"):
                name = sheet.attrib.get("name", "工作表")
                rel_id = sheet.attrib.get(f"{{{office_rel}}}id", "")
                target = targets.get(rel_id, "")
                if not target:
                    continue
                archive_path = target.lstrip("/")
                if not archive_path.startswith("xl/"):
                    archive_path = posixpath.normpath(posixpath.join("xl", archive_path))
                sheet_root = ET.fromstring(archive.read(archive_path))
                output.append(f"【工作表：{name}】")
                for row in sheet_root.iter(f"{{{main_ns}}}row"):
                    values: list[str] = []
                    for cell in row.findall(f"{{{main_ns}}}c"):
                        cell_type = cell.attrib.get("t", "")
                        value_node = cell.find(f"{{{main_ns}}}v")
                        if cell_type == "inlineStr":
                            value = "".join(
                                node.text or "" for node in cell.iter(f"{{{main_ns}}}t")
                            )
                        elif value_node is None or value_node.text is None:
                            formula = cell.find(f"{{{main_ns}}}f")
                            value = f"={formula.text}" if formula is not None and formula.text else ""
                        elif cell_type == "s":
                            index = int(value_node.text)
                            value = shared[index] if 0 <= index < len(shared) else value_node.text
                        elif cell_type == "b":
                            value = "TRUE" if value_node.text == "1" else "FALSE"
                        else:
                            value = value_node.text
                        values.append(value.replace("\t", " ").replace("\n", " "))
                    if any(values):
                        output.append("\t".join(values))
                output.append("")
        return "\n".join(output)

    def _read_pdf(self, path: Path) -> str:
        reader = PdfReader(path)
        if reader.is_encrypted:
            try:
                unlocked = reader.decrypt("")
            except Exception as exc:
                raise FileReadError("PDF 已加密，请先解除密码保护后再读取。") from exc
            if not unlocked:
                raise FileReadError("PDF 已加密，请先解除密码保护后再读取。")
        output: list[str] = []
        characters = 0
        for index, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                output.append(f"【第 {index} 页】\n{text}")
                characters += len(text)
            if characters > self.max_extracted_chars * 2:
                break
        return "\n\n".join(output)


def build_file_prompt(content: FileContent, focus: str = "") -> str:
    notes = [
        "【我手动选择并确认让你读取的文件】",
        f"文件名：{content.name}",
        f"文件类型：{content.kind}",
        "以下文字由本机只读提取；原文件没有被修改。",
    ]
    if content.redacted:
        notes.append("常见密钥、令牌、密码、电子邮件或可能的卡号已经在本机遮蔽。")
    if content.truncated:
        notes.append("文件较长，以下只包含前段内容；不要假装看过未提供的部分。")
    if focus.strip():
        notes.append(f"我希望你协助：{focus.strip()}")
    else:
        notes.append("请先简要说明文件内容，并询问我接下来想做什么。")
    notes.extend(("", "【文件文字开始】", content.text, "【文件文字结束】"))
    return "\n".join(notes)
