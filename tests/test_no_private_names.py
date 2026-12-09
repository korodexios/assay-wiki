"""assay-wiki is public: it names none of the owner's machines, private projects or networks.

The guarded words are the owner's host and private project names and private network
prefixes. They are kept as SHA-256 digests, so this file does not spell out what it keeps
out. A hit names the file and the line, never the word. To guard one more word, add the
digest of its lower-case, hyphen-joined form (sha256("some-name")) or of an address's
first three octets.
"""

from __future__ import annotations

import fnmatch
import hashlib
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

GUARDED = frozenset(
    {
        "2359742ec2d406d3beb47bf356472862771ab2fb71f66ea9bb27141b748ed7ca",
        "78193ef266c1e3c2ce4ea2a86d7fc87e8c52799653faaac8536533a1c9300f82",
        "5cac09c9f76214b8bac7d27880c154ad5a5ba1daf7be894d0b25dc67736c79d7",
        "48f667f420c8de07c840dac616ec74c1cdd307dc8801ff5418b0d12d5de31e57",
        "3795b688e05a1a2ef29f8e6c6577b7ffe0e86b4a19715de8e5f61ed9d1fac55c",
        "ff9686302eb9a8d955f6ee6ae618bbb1893ab4366dafeb459957037fe144eb9c",
        "948db20e153677460f3251a4df88b2c01f89ac08551e8ffe7418edaa3a139c37",
        "f495384497e3d6c5b7f8c87343191b35b099c8fbcf76bc27c37ed520a5b51af4",
        "bb5e9f582026095daab24141e8d7c4ce4d985a30b0e6e1a7a815340539472f87",
        "61091bd615a3ccfd29a7a47f9755093e0bf594ba4e47244e6f1b3b03b1a29845",
        "527a46c1e84d9aac074c57a73c263e7a18df910ec86f2a8c44a79c4deb7cee54",
        "ab80b03eefb8b9271a766a6b27fab36ae39924b736397f56bbbe78f163d6bf86",
        "156bccb496938435b7848f32994bbfc2c6c01b985e4d21f128167f5e78ed606c",
        "2880bcbca78a3415df47df0cd9d0de51b84658d730459a3c097022db8c2db655",
        "3c5f82c5e85e9d252c65dc4c65d3c2b6f8a9dc5f550df43e951bb27a654e3aa8",
    }
)

WORD = re.compile(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*")
# A camelCase hump starts a new part: 'someName' is checked as 'some-name' and 'name'.
PART = re.compile(r"[-_]|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# A host address, or a network written as '10.1.2.x' or '10.1.2.*'.
ADDRESS = re.compile(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3})\.(?:\d{1,3}\b|[x*](?![a-z0-9]))")
SKIPPED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "build",
    "dist",
    "node_modules",
    "htmlcov",
    "var",
    "data",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def candidates(line: str) -> Iterator[str]:
    """Yield every word, every hyphen-joined run of a compound word, and every /24 prefix."""
    for match in WORD.finditer(line):
        parts = [part.lower() for part in PART.split(match.group()) if part]
        for start in range(len(parts)):
            for end in range(start + 1, len(parts) + 1):
                yield "-".join(parts[start:end])
    for match in ADDRESS.finditer(line.lower()):
        yield match.group(1)


def ignored_patterns() -> list[str]:
    """Return the plain patterns of .gitignore: what a checkout without git must skip too."""
    try:
        lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [
        line.strip().rstrip("/")
        for line in lines
        if line.strip() and not line.lstrip().startswith(("#", "!"))
    ]


def is_ignored(relative: Path, patterns: list[str]) -> bool:
    """Return True when *relative* or one of its folders matches a .gitignore pattern."""
    posix = relative.as_posix()
    for raw in patterns:
        pattern = raw.strip("/")
        if "/" in pattern:
            if fnmatch.fnmatch(posix, pattern):
                return True
        elif any(fnmatch.fnmatch(part, pattern) for part in relative.parts):
            return True
    return False


def shipped_files() -> list[Path]:
    """Return the tracked files, or every file outside build and cache folders without git."""
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True, timeout=30
        ).stdout.decode("utf-8")
    except (OSError, subprocess.SubprocessError):
        patterns = ignored_patterns()
        return [
            path
            for path in ROOT.rglob("*")
            if path.is_file()
            and not SKIPPED_DIRS.intersection(path.relative_to(ROOT).parts)
            and not is_ignored(path.relative_to(ROOT), patterns)
        ]
    return [ROOT / name for name in listed.split("\0") if name and (ROOT / name).is_file()]


def hits(path: Path) -> Iterator[str]:
    relative = path.relative_to(ROOT).as_posix()
    if any(_digest(word) in GUARDED for word in candidates(relative)):
        yield f"{relative}: the path"
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return
    for number, line in enumerate(text.splitlines(), start=1):
        if any(_digest(word) in GUARDED for word in candidates(line)):
            yield f"{relative}:{number}"


def test_the_repository_names_no_private_host_project_or_network() -> None:
    found = [hit for path in shipped_files() for hit in hits(path)]
    assert not found, "a guarded name or address appears in:\n" + "\n".join(found)


EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Addresses a public file may carry: the project's own and documentation placeholders.
ALLOWED_EMAILS = frozenset({"korodexios@gmail.com", "noreply@anthropic.com"})
PLACEHOLDER_DOMAINS = (".example", ".invalid", ".test", "example.com", "example.org", "example.net")


def email_allowed(address: str) -> bool:
    address = address.lower()
    domain = address.rsplit("@", 1)[1]
    return address in ALLOWED_EMAILS or domain.endswith(PLACEHOLDER_DOMAINS)


def email_hits(path: Path) -> Iterator[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return
    for number, line in enumerate(text.splitlines(), start=1):
        if any(not email_allowed(m.group()) for m in EMAIL.finditer(line)):
            yield f"{path.relative_to(ROOT).as_posix()}:{number}"


def test_no_personal_email_address_is_shipped() -> None:
    found = [hit for path in shipped_files() if path.name != "uv.lock" for hit in email_hits(path)]
    assert not found, "a personal e-mail address appears in:\n" + "\n".join(found)


def test_the_email_guard_allows_only_the_project_and_placeholders() -> None:
    assert email_allowed("noreply@anthropic.com") and email_allowed("ops@lab.example")
    assert email_allowed("me@example.org") and not email_allowed("someone" + "@mail.com")


def test_the_guard_finds_words_compounds_and_addresses() -> None:
    words = set(candidates("Seed kdx-one_two at 10.1.2.3, then 10.1.2."))
    assert {"seed", "kdx-one-two", "one-two", "kdx", "10.1.2"} <= words
    assert "10.1.2" in set(candidates("host 10.1.2.3"))
    assert not set(candidates("version 10.4.0")) & {"10.4.0"}


def test_the_guard_splits_camel_case_and_finds_written_out_networks() -> None:
    words = set(candidates("const someNameDemo = parseHTTPHeader(x)"))
    assert {"some", "some-name", "name-demo", "some-name-demo", "http", "header"} <= words
    assert "10.1.2" in set(candidates("dev net 10.1.2.x, lab 10.1.3.*"))
    assert "10.1.3" in set(candidates("dev net 10.1.2.x, lab 10.1.3.*"))
    assert "10.1.2" not in set(candidates("see 10.1.2.xyz"))


def test_without_git_the_guard_skips_what_git_ignores() -> None:
    patterns = ["CLAUDE.local.md", ".env", "kdx.local.*", "var/", "data/users.json"]
    assert is_ignored(Path("CLAUDE.local.md"), patterns)
    assert is_ignored(Path("kdx.local.toml"), patterns)
    assert is_ignored(Path("var/logs/core.log"), patterns)
    assert is_ignored(Path("data/users.json"), patterns)
    assert not is_ignored(Path("CLAUDE.md"), patterns)
    assert not is_ignored(Path("data/seed.json"), patterns)
    assert "CLAUDE.md" in ignored_patterns()
