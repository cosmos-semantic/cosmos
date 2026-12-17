"""Text processing for Cosmos retrieval: redaction, tokenization, chunking, symbols.

Everything here is deterministic and dependency-free. It is shared by the
index builder (``index.py``) and the query path so that documents and queries
are tokenized identically.

Ported from the 2026-09-15 snapshot (``runtime/cosmos_runtime/retrieval``):
the sensitive-data patterns and the symbol-definition patterns. Changed on
review: the Bearer pattern now needs a credential-length value (the snapshot
redacted the English phrase "Bearer tokens"), and chunks are line based so
every result carries an exact line range.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

# ---------------------------------------------------------------------------
# Sensitive data: never stored in chunk text, never turned into index terms.
# ---------------------------------------------------------------------------

SENSITIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{12,}"),  # not the tail of "task-..."
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"api[_-]?key\s*[:=]\s*[\"']?[A-Za-z0-9_\-]{16,}[\"']?", re.IGNORECASE),
    re.compile(r"password\s*[:=]\s*[\"'][^\"'\n]+[\"']", re.IGNORECASE),
    re.compile(r"secret\s*[:=]\s*[\"'][^\"'\n]+[\"']", re.IGNORECASE),
    re.compile(r"token\s*[:=]\s*[\"'][^\"'\n]{8,}[\"']", re.IGNORECASE),
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/-]{16,}=*"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"(?<![\w-])\d{4}([- ]?)\d{4}\1\d{4}\1\d{4}(?![\w-])"),  # card-like; not UUID segments
)

REDACTED = "[REDACTED]"

# Path shapes that are never indexed even when tracked by git.
SENSITIVE_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(^|/)\.env(\.[^/]*)?$"),
    re.compile(r"\.(pem|key|p12|pfx|keystore|jks)$", re.IGNORECASE),
    re.compile(r"(^|/)id_(rsa|dsa|ecdsa|ed25519)(\.pub)?$"),
    re.compile(r"(^|/)\.npmrc$|(^|/)\.pypirc$|(^|/)\.netrc$"),
)


def redact(text: str) -> tuple[str, int]:
    """Replace sensitive substrings; return the text and the redaction count.

    Line structure is preserved (a multi-line key block becomes one
    ``[REDACTED]`` per line) so chunk line ranges stay exact.
    """

    def _replace(match: re.Match[str]) -> str:
        return "\n".join([REDACTED] * (match.group(0).count("\n") + 1))

    count = 0
    for pattern in SENSITIVE_PATTERNS:
        text, n = pattern.subn(_replace, text)
        count += n
    return text, count


def is_sensitive_path(path: str) -> bool:
    return any(p.search(path) for p in SENSITIVE_PATH_PATTERNS)


# ---------------------------------------------------------------------------
# Tokenization (code aware, lower-cased, lightly stemmed).
# ---------------------------------------------------------------------------

STOPWORDS = frozenset(
    """a an and are as at be but by for from has have if in into is it its of on or
    that the their then there these this to was were will with not no do does did
    can could should would may might must we you your our they them he she i me my
    so than too very just also only via per each any all some such other more most
    self none true false null undefined return import def let var const""".split()
)

_RAW_TOKEN = re.compile(r"[A-Za-z0-9_]+")
_CAMEL_PART = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")


def stem(word: str) -> str:
    """A tiny deterministic suffix stemmer (not Porter; intentionally small)."""
    if len(word) <= 3:
        return word
    rules = (
        ("ications", "y"), ("ication", "y"), ("ational", "ate"),
        ("ies", "y"), ("ied", "y"), ("sses", "ss"),
    )
    for suffix, replacement in rules:
        if word.endswith(suffix) and len(word) - len(suffix) >= 2:
            return word[: -len(suffix)] + replacement
    if word.endswith("ing") and len(word) >= 6:
        base = word[:-3]
        return base[:-1] if len(base) > 2 and base[-1] == base[-2] and base[-1] not in "lsz" else base
    if word.endswith("ed") and len(word) >= 5:
        base = word[:-2]
        return base[:-1] if len(base) > 2 and base[-1] == base[-2] and base[-1] not in "lsz" else base
    if word.endswith("es") and len(word) >= 5 and word[-3] in "sxz":
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) >= 4:
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    """Split text into index terms.

    ``session_start`` and ``sessionStart`` both yield ``session`` and
    ``start``; multi-part identifiers additionally yield the joined compound
    (``sessionstart``) so exact identifier queries score higher.
    """
    terms: list[str] = []
    for raw in _RAW_TOKEN.findall(text):
        parts: list[str] = []
        for piece in raw.split("_"):
            if piece:
                parts.extend(_CAMEL_PART.findall(piece))
        lowered = [p.lower() for p in parts]
        for part in lowered:
            if len(part) < 2 or part in STOPWORDS:
                continue
            terms.append(stem(part))
        if len(lowered) > 1:
            compound = "".join(lowered)
            if len(compound) <= 64:
                terms.append(compound)
    return terms


def path_terms(path: str) -> list[str]:
    return tokenize(re.sub(r"[/\\.\-]", " ", path))


# ---------------------------------------------------------------------------
# Symbols (ported from the snapshot HybridRetriever) and chunk boundaries.
# ---------------------------------------------------------------------------

CODE_EXTENSIONS = frozenset({".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".cs"})
MARKDOWN_EXTENSIONS = frozenset({".md", ".markdown", ".mdx"})

SYMBOL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+([A-Za-z_][A-Za-z0-9_]*)[ \t]*\("),
    re.compile(r"^[ \t]*class[ \t]+([A-Za-z_][A-Za-z0-9_]*)[ \t]*[(:]"),
    re.compile(r"^[ \t]*(?:export[ \t]+)?(?:default[ \t]+)?(?:async[ \t]+)?function\*?[ \t]+([A-Za-z_$][A-Za-z0-9_$]*)[ \t]*[(<]"),
    re.compile(r"^[ \t]*(?:export[ \t]+)?(?:default[ \t]+)?(?:abstract[ \t]+)?class[ \t]+([A-Za-z_$][A-Za-z0-9_$]*)"),
    re.compile(r"^[ \t]*(?:export[ \t]+)?(?:interface|type|enum)[ \t]+([A-Za-z_$][A-Za-z0-9_$]*)"),
    re.compile(r"^[ \t]*(?:export[ \t]+)?(?:const|let|var)[ \t]+([A-Za-z_$][A-Za-z0-9_$]*)[ \t]*(?::[^=]+)?=[ \t]*(?:async[ \t]*)?(?:\(|function)"),
    re.compile(r"^func[ \t]+(?:\([^)]*\)[ \t]*)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*\("),
    re.compile(r"^[ \t]*(?:pub(?:\([a-z]+\))?[ \t]+)?fn[ \t]+([A-Za-z_][A-Za-z0-9_]*)"),
)

_MD_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$")
_TOP_LEVEL_CODE = re.compile(
    r"^(?:(?:async[ \t]+)?def|class|(?:export[ \t]+)?(?:default[ \t]+)?(?:async[ \t]+)?function|"
    r"(?:export[ \t]+)?(?:abstract[ \t]+)?class|(?:export[ \t]+)?(?:interface|type|enum)|func|(?:pub[ \t]+)?fn|"
    r"export[ \t]+const|@)[ \t(]?"
)
_METHOD_CODE = re.compile(r"^[ \t]{2,4}(?:async[ \t]+)?def[ \t]")


def extract_symbol(line: str, extension: str) -> str | None:
    if extension in MARKDOWN_EXTENSIONS:
        match = _MD_HEADING.match(line)
        return match.group(2).strip() if match else None
    if extension in CODE_EXTENSIONS:
        for pattern in SYMBOL_PATTERNS:
            match = pattern.match(line)
            if match:
                return match.group(1)
    return None


def _is_boundary(line: str, extension: str, previous_blank: bool) -> bool:
    if extension in MARKDOWN_EXTENSIONS:
        return bool(_MD_HEADING.match(line))
    if extension in CODE_EXTENSIONS:
        if _TOP_LEVEL_CODE.match(line):
            # A decorator line starts the definition; a def right after a
            # decorator is not a second boundary.
            return previous_blank or line.startswith("@")
        return bool(_METHOD_CODE.match(line)) and previous_blank
    return previous_blank and bool(line.strip())


@dataclass
class Chunk:
    start_line: int  # 1-based, inclusive
    end_line: int  # 1-based, inclusive
    text: str
    symbols: list[str] = field(default_factory=list)


def chunk_lines(
    lines: list[str],
    extension: str,
    *,
    max_lines: int = 60,
    min_lines: int = 12,
    max_chars: int = 3200,
    overlap: int = 4,
) -> list[Chunk]:
    """Split a file into line-ranged chunks.

    Chunks end at natural boundaries (markdown headings, top-level
    definitions, paragraph breaks) once they hold ``min_lines`` lines, and are
    hard-cut at ``max_lines``/``max_chars`` with ``overlap`` lines carried
    into the next chunk.
    """
    chunks: list[Chunk] = []
    n = len(lines)
    start = 0
    while start < n:
        chars = 0
        end = start  # exclusive
        hard_cut = False
        while end < n:
            line = lines[end]
            size = end - start
            if size >= min_lines and _is_boundary(line, extension, end > 0 and not lines[end - 1].strip()):
                break
            if size >= max_lines or (size > 0 and chars + len(line) > max_chars):
                hard_cut = True
                break
            chars += len(line) + 1
            end += 1
        body = lines[start:end]
        if any(part.strip() for part in body):
            symbols = [s for s in (extract_symbol(l, extension) for l in body) if s]
            chunks.append(Chunk(start + 1, end, "\n".join(body), symbols))
        if end >= n:
            break
        start = max(end - overlap, start + 1) if hard_cut else end
    return chunks


def iter_query_terms(query: str) -> Iterable[str]:
    return tokenize(query)
