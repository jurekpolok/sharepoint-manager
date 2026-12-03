"""File classification: which files a check flags. Pure functions, no I/O."""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from datetime import datetime

from .config import Settings

CATEGORIES: dict[str, frozenset[str]] = {
    "video": frozenset({"mp4", "mov", "mxf", "avi", "mkv", "m4v", "wmv"}),
    "audio": frozenset({"wav", "aif", "aiff"}),
    "diskimage": frozenset({"iso", "dmg", "vhd", "vhdx", "vmdk"}),
    "archive": frozenset({"zip", "7z", "rar", "tar", "gz", "tgz"}),
    "mailbox": frozenset({"pst", "ost"}),
    "executable": frozenset({"exe", "msi", "dll", "bat", "cmd", "ps1", "pkg", "app"}),
}
_BY_EXTENSION = {ext: category for category, exts in CATEGORIES.items() for ext in exts}
OTHER = "other"

# What a file is, for each site's picture of its files. Unlike CATEGORIES these flag nothing: they describe every file.
# Extensions outside these lists count as "other", so the per-library counters stay small.
FILE_TYPES: dict[str, frozenset[str]] = {
    "documents": frozenset({"doc", "docx", "docm", "dot", "dotx", "odt", "rtf", "txt", "md", "pages"}),
    "spreadsheets": frozenset({"xls", "xlsx", "xlsm", "xlsb", "csv", "ods", "numbers"}),
    "presentations": frozenset({"ppt", "pptx", "pptm", "pps", "ppsx", "odp", "key"}),
    "pdf": frozenset({"pdf"}),
    "images": frozenset({"jpg", "jpeg", "png", "gif", "bmp", "tif", "tiff", "heic", "heif", "webp", "svg",
                         "cr2", "cr3", "nef", "arw", "dng", "raf", "orf"}),
    "design": frozenset({"psd", "psb", "ai", "indd", "idml", "eps", "afdesign", "afphoto", "sketch", "xd", "fig",
                         "prproj", "aep", "drp"}),
    "video": CATEGORIES["video"] | {"webm", "mpg", "mpeg", "3gp", "mts", "m2ts", "vob"},
    "audio": CATEGORIES["audio"] | {"mp3", "m4a", "aac", "flac", "ogg", "wma", "opus"},
    "archives": CATEGORIES["archive"] | {"bz2", "xz", "zst", "cab"},
    "diskimages": CATEGORIES["diskimage"] | {"img", "vdi", "ova"},
    "email": CATEGORIES["mailbox"] | {"msg", "eml", "mbox"},
    "executables": CATEGORIES["executable"],
    "code": frozenset({"html", "htm", "css", "js", "ts", "json", "xml", "py", "sql", "sh", "yml", "yaml", "aspx",
                       "java", "cs", "c", "cpp", "h", "php"}),
    "onenote": frozenset({"one", "onetoc2", "onepkg"}),
}
_TYPE_BY_EXTENSION = {ext: kind for kind, exts in FILE_TYPES.items() for ext in exts}
_EXTENSION = re.compile(r"[a-z0-9]{1,16}")


def file_type(ext: str) -> str:
    """The file type of an extension (from `extension()`), "other" if it isn't on the list."""
    return _TYPE_BY_EXTENSION.get(ext, OTHER)


def counted_extension(ext: str) -> str:
    """The extension as counted per library: itself if it's on the list, otherwise "other"."""
    return ext if ext in _TYPE_BY_EXTENSION else OTHER


def extension(name: str | None) -> str:
    """The extension of a file name, lower-cased, or "" when what follows the last dot is not one: letters and digits
    only, so the rest of a name ("Q3 report v1.2 Acme takeover") is never stored or logged as an extension."""
    if not name or "." not in name:
        return ""
    tail = name.rsplit(".", 1)[1].lower()[:16]
    return tail if _EXTENSION.fullmatch(tail) else ""


def category_of(name: str | None) -> str:
    return _BY_EXTENSION.get(extension(name), OTHER)


@dataclass(frozen=True)
class Classification:
    category: str
    is_large: bool
    is_cold: bool
    unexpected: bool = False  # a media, archive or program file at least SPM_CATEGORY_MIN_BYTES big


    @property
    def flagged(self) -> bool:
        """Flagged files are the only ones whose name and URL are stored (GDPR data minimisation)."""
        return self.unexpected or self.is_large or self.is_cold

    @property
    def finding_types(self) -> list[str]:
        types = []
        if self.unexpected:
            types.append("Category")
        if self.is_large:
            types.append("LargeFile")
        if self.is_cold:
            types.append("ColdLarge")
        return types


def classify(name: str | None, size: int, last_modified: datetime | None, now: datetime,
             settings: Settings) -> Classification:
    age_days = (now - last_modified).days if last_modified else 0
    category = category_of(name)
    return Classification(
        category=category,
        is_large=size >= settings.large_file_bytes,
        is_cold=size >= settings.cold_min_bytes and age_days > settings.cold_days,
        unexpected=category != OTHER and size >= settings.category_min_bytes,
    )


def hash_hex(quick_xor_hash: str | None) -> str | None:
    """quickXorHash is base64 and may contain '/', which Table keys can't hold; store it as hex."""
    if not quick_xor_hash:
        return None
    try:
        return base64.b64decode(quick_xor_hash, validate=True).hex()
    except (binascii.Error, ValueError):
        return None
