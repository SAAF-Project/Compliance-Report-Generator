# MIT License
#
# Copyright (c) 2026 SAAF-Project contributors
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""Check this repo against the nine SAAF quality standards.

Standard library only. Exit code 1 when a standard is missing or, without
--allow-placeholders, when template placeholders are still in the files.
Source of the standards: SAAF-Project docs/conventions/quality-standards.md
Regular-file discovery adapted from SAAF agent-template #24 (36ac58c), MIT.
"""
import argparse
import logging
import os
import re
import stat
import subprocess
import sys
from pathlib import Path, PurePath
from typing import Callable, Dict, List, Optional, Tuple

logging.basicConfig(level=logging.INFO, format="%(message)s")
LOG = logging.getLogger("standards")
ROOT = Path(__file__).parents[1]
TRACKED_LINKS: set[Path] = set()
README_MIN_BYTES = 500
# What a README has to cover, and the words a heading may use for it. The template uses the first of each.
README_SECTIONS = {
    "what it does": ("what it does", "what this", "overview", "purpose", "about"),
    "input and output": ("input", "output"),
    "install and run": ("install", "run", "usage", "getting started", "quick start", "quickstart", "demo"),
    "limitations": ("limitation", "limits", "coverage gaps", "known issues"),
}
PLACEHOLDER = re.compile(
    r"\[[^\]\n]*(placeholder|agent name|repo-name|your-github-handle|contact address|one sentence|two or three sentences|"
    r"name or team|for example|list the variable|what the agent|which model|link to the plan|who owns this|yyyy-mm-dd|"
    r"csv, columns|using the findings)[^\]\n]*\]|\[(?:name|url)\]", re.I)
# The criteria template marks what is still to be written with an ellipsis.
ELLIPSIS_FILES = {"AUDIT-CRITERIA.md"}
MANIFESTS = {"requirements.txt", "pyproject.toml", "poetry.lock", "uv.lock", "Pipfile.lock", "package.json",
             "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "go.mod", "Cargo.toml"}
SKIP_DIRS = {".git", ".venv", "node_modules", "vendor", "__pycache__"}
# LLM checks: every criterion in AUDIT-CRITERIA.md has a number and a tag; llm_checks.yaml holds one check per [llm] one.
LLM_CHECK_FILES = ("llm_checks.yaml", "evals/llm_checks.yaml")
CRITERION_ID = re.compile(r"(?<![\w-])([A-Z]{1,4}-\d+(?:\.\d+)?)(?![\w-])")
CRITERION_TAG = re.compile(r"\[(llm|code)\]", re.I)
CHECK_ID = re.compile(r"^\s*-\s*id:\s*[\"']?([A-Za-z]{1,4}-\d+(?:\.\d+)?)[\"']?\s*(?:#.*)?$", re.M)


def git_output(*args: str) -> Optional[bytes]:
    env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        env.pop(name, None)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        return subprocess.check_output(["git", "-C", str(ROOT), *args], env=env, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return None


def tracked_link_paths() -> set[Path]:
    # Scope listing to the chosen directory without attributing the parent commit to it.
    if git_output("rev-parse", "--show-toplevel") is None:
        root = ROOT.absolute()
        for directory in (root, *root.parents):
            try:
                (directory / ".git").lstat()
            except (FileNotFoundError, NotADirectoryError):
                continue
            raise OSError("Git checkout could not be inspected; standards were not assessed.")
        return set()
    raw = git_output("ls-files", "--stage", "-z", "--", ".")
    if raw is None:
        raise OSError("Git index could not be read; standards were not assessed.")
    if not raw and git_output("rev-parse", "--verify", "HEAD"):
        index_path = git_output("rev-parse", "--git-path", "index")
        if not index_path or not (ROOT / os.fsdecode(index_path.rstrip(b"\r\n"))).is_file():
            raise OSError("Git index is missing; standards were not assessed.")
    links = set()
    for row in raw.split(b"\0"):
        metadata, separator, path = row.partition(b"\t")
        if separator and metadata.startswith((b"120000 ", b"160000 ")):
            links.add(Path(os.fsdecode(path)))
    return links


def inside_repository(path: Path) -> bool:
    try:
        parts = path.relative_to(ROOT).parts
    except ValueError:
        return False
    current = ROOT
    for part in parts:
        current /= part
        if part == ".." or current.relative_to(ROOT) in TRACKED_LINKS:
            return False
        try:
            entry = current.lstat()
        except OSError:
            return False
        reparse_point = getattr(entry, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if stat.S_ISLNK(entry.st_mode) or reparse_point:
            return False
    return True


def repository_file(path: Path) -> bool:
    return inside_repository(path) and path.is_file()


def files() -> List[Path]:
    found = []
    for folder, directories, filenames in os.walk(ROOT):
        directory = Path(folder)
        directories[:] = [name for name in directories if name not in SKIP_DIRS and inside_repository(directory / name)]
        for name in filenames:
            path = directory / name
            if name not in SKIP_DIRS and repository_file(path):
                found.append(path)
    return found


def anywhere(name: str) -> bool:
    return any(repository_file(ROOT / folder / name) for folder in ("", ".github", "docs"))


def readme_ok() -> bool:
    path = ROOT / "README.md"
    if not repository_file(path) or path.stat().st_size < README_MIN_BYTES:
        return False
    headings = [line.lstrip("#").strip().lower() for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("#")]
    missing = [name for name, words in README_SECTIONS.items() if not any(word in heading for heading in headings for word in words)]
    for name in missing:
        LOG.info("     README.md has no heading for '%s' (a heading with one of: %s)", name, ", ".join(README_SECTIONS[name]))
    return not missing


TEST_PATH = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]+\.py$|\.(test|spec)\.[jt]sx?$")


def is_test_path(path: PurePath) -> bool:
    """Match on forward slashes on every OS: str() of a Windows path uses backslashes."""
    return bool(TEST_PATH.search(path.as_posix()))


def has_tests() -> bool:
    return any(is_test_path(p.relative_to(ROOT)) for p in files())


def has_ci() -> bool:
    folder = ROOT / ".github" / "workflows"
    return inside_repository(folder) and folder.is_dir() and any(
        p.suffix in {".yml", ".yaml"} and repository_file(p) for p in folder.iterdir()
    )


CHECKS: List[Tuple[str, Callable[[], bool]]] = [
    ("README.md explains the agent", readme_ok),
    ("agent.yaml", lambda: repository_file(ROOT / "agent.yaml") or repository_file(ROOT / "agent.yml")),
    ("AUDIT-CRITERIA.md", lambda: repository_file(ROOT / "AUDIT-CRITERIA.md")),
    # The SAAF-Project organisation policy (SAAF-Project/.github) covers every repo; a file of its own is optional.
    ("SECURITY.md (organisation policy)", lambda: True),
    ("LICENSE", lambda: any(repository_file(ROOT / n) for n in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING"))),
    ("Tests", has_tests),
    ("Dependencies", lambda: any(p.name in MANIFESTS for p in files())),
    ("CI", has_ci),
    ("CODEOWNERS", lambda: anywhere("CODEOWNERS")),
]


def tagged_criteria(text: str) -> Dict[str, str]:
    """The numbered criteria of AUDIT-CRITERIA.md: number to tag ("llm" or "code").

    A criterion is a line, or a table cell with the cell before it, that holds a number (CO-1.2, M-3, N-1) and a tag.
    The order does not matter: "- [llm] CO-1.2 Given ...", "- CO-1.2 [llm] Given ..." and "| M-1 | ✓ [code] ... |" all count.
    """
    found: Dict[str, str] = {}
    for line in text.splitlines():
        if not CRITERION_TAG.search(line):
            continue
        cells = [c for c in line.split("|")] if line.lstrip().startswith("|") else [line]
        number: Optional[str] = None
        for cell in cells:
            ids = CRITERION_ID.findall(cell)
            tag = CRITERION_TAG.search(cell)
            if ids:
                number = ids[0].upper()
            if tag and number:
                found.setdefault(number, tag.group(1).lower())
                number = None
    return found


def check_ids(text: str) -> List[str]:
    """The ids of the checks in llm_checks.yaml, in the order they appear."""
    return [m.group(1).upper() for m in CHECK_ID.finditer(text)]


def unwritten_checks(text: str) -> List[str]:
    """The ids of the checks that still hold a template placeholder."""
    marks = [(m.start(), m.group(1).upper()) for m in CHECK_ID.finditer(text)]
    ends = [start for start, _ in marks[1:]] + [len(text)]
    # Keep the download usable on Python 3.9, where zip has no strict argument.
    return [number for (start, number), end in zip(marks, ends) if PLACEHOLDER.search(text[start:end])]  # noqa: B905


def llm_checks_report(criteria_text: Optional[str], checks_text: Optional[str], where: str = "llm_checks.yaml") -> List[str]:
    """What does not line up between the [llm] criteria and the checks. A report: it never fails the run."""
    if criteria_text is None:
        return []
    wanted = sorted(number for number, tag in tagged_criteria(criteria_text).items() if tag == "llm")
    if checks_text is None:
        return [f"LLM checks: no llm_checks.yaml yet, {len(wanted)} criteria are tagged [llm]"] if wanted else []
    ids = check_ids(checks_text)
    unwritten = unwritten_checks(checks_text)
    written = set(ids) - set(unwritten)
    lines = [f"LLM checks: {len(written & set(wanted))} of {len(wanted)} criteria tagged [llm] have a check in {where}"]
    lines += [f"     check {number} is still a placeholder" for number in dict.fromkeys(unwritten)]
    lines += [f"     no check for {number}" for number in wanted if number not in ids]
    lines += [f"     check {number} has no criterion tagged [llm] with that number" for number in dict.fromkeys(ids) if number not in wanted]
    lines += [f"     check {number} appears more than once" for number in dict.fromkeys(ids) if ids.count(number) > 1]
    return lines


def read(path: Path) -> Optional[str]:
    return path.read_text(encoding="utf-8") if repository_file(path) else None


def placeholders() -> List[str]:
    hits: List[str] = []
    for name in ("README.md", "agent.yaml", "CODEOWNERS", "AUDIT-CRITERIA.md", "llm_checks.yaml"):
        path = ROOT / name
        if not repository_file(path):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if PLACEHOLDER.search(line) or (name in ELLIPSIS_FILES and "…" in line):
                hits.append(f"{name}:{number}: {line.strip()[:80]}")
    return hits


def main() -> int:
    global TRACKED_LINKS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-placeholders", action="store_true", help="do not fail on template placeholders")
    args = parser.parse_args()
    try:
        TRACKED_LINKS = tracked_link_paths()
    except OSError as error:
        LOG.error("%s", error)
        return 1
    failed = 0
    for number, (label, check) in enumerate(CHECKS, start=1):
        ok = check()
        failed += 0 if ok else 1
        LOG.info("%s  %02d  %s", "ok " if ok else "NO ", number, label)
    checks_file = next((name for name in LLM_CHECK_FILES if repository_file(ROOT / name)), None)
    for line in llm_checks_report(read(ROOT / "AUDIT-CRITERIA.md"), read(ROOT / checks_file) if checks_file else None, checks_file or "llm_checks.yaml"):
        LOG.info("%s", line)
    left = placeholders()
    for hit in left:
        LOG.info("     placeholder left: %s", hit)
    LOG.info("%d of %d standards in place, %d placeholders left", len(CHECKS) - failed, len(CHECKS), len(left))
    if failed or (left and not args.allow_placeholders):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
