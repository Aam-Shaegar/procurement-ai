import ast
import io
import re
import subprocess
import sys
import tokenize
import zipfile
from pathlib import Path, PurePosixPath

BLOCKED = re.compile(
    r"(?i)(^|/)(\.env[^/]*|\.local|\.venv|\.idea|\.vscode|node_modules|__pycache__|"
    r"\.DS_Store|.*cache.*|weights|data|datasets?|artifacts|build|dist|tmp|logs?|coverage|"
    r"backup|checkpoints?|playwright-report|test-results|private)(/|$)|"
    r"\.(?:pem|key|crt|pfx|dt|cf|cfe|1cd|log|bak|sqlite|db|env|dump|tar|gz|zip|bin|"
    r"jsonl|docx?|xlsx?|xlsm|pkl|parquet|npy|npz|onnx|pt|joblib|pyc|png|jpe?g|pdf)$"
)
LEAK = re.compile(
    r"(?i)-----BEGIN (?:\w+ )?PRIVATE KEY-----|gh[pousr]_[\w]{32,}|github_pat_[\w]{40,}|"
    r"AKIA[A-Z0-9]{16}|(?:postgres(?:ql)?|https?)://[^/\s:]+:[^/\s]+@|"
    r"(?:secret|token|password|api_key)\s*[:=]\s*['" + '"' + r"][\w/+!@.-]{12,}['" + '"' + r"]|"
    r"/U[s]ers/[^/\s]+/|(?i:File|Srvr)\s*=\s*['" + '"' + r"][\\/a-z]:?\\"
)
TOP = {
    "procurement",
    "migrations",
    "scripts",
    "tests",
    "web",
    "docs",
    "deploy",
    "examples",
    "extension",
    ".github",
    ".hooks",
    ".gitignore",
    ".gitattributes",
    ".dockerignore",
    "README.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "pyproject.toml",
    "uv.lock",
    "Makefile",
}


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def inspect_file(name: str, data: bytes) -> None:
    path = PurePosixPath(name)
    if (
        not path.parts
        or path.parts[0] not in TOP
        or ".." in path.parts
        or BLOCKED.search(name)
        or len(data) > 2_000_000
        or b"\0" in data
        or (name.endswith(".csv") and path.parent != PurePosixPath("examples"))
    ):
        raise ValueError(f"Недопустимый файл: {name}")
    source = data.decode()
    if LEAK.search(source):
        raise ValueError(f"Возможный секрет: {name}")
    if path.suffix == ".py":
        if any(
            t.type == tokenize.COMMENT for t in tokenize.generate_tokens(io.StringIO(source).readline)
        ):
            raise ValueError(f"Комментарий: {name}")
        for node in ast.walk(ast.parse(source)):
            if (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                raise ValueError(f"Строка документации: {name}:{node.lineno}")
    if path.suffix in {
        ".sql",
        ".bsl",
        ".css",
        ".toml",
        ".yml",
        ".yaml",
        ".conf",
        ".sh",
        ".xml",
    } or name.endswith(("Dockerfile", "Makefile", "pre-commit")):
        code = re.sub(r"""'(?:''|[^'])*'|"(?:""|[^"])*" """.strip(), "", source)
        marker = {".sql": r"--|/\*", ".bsl": r"//", ".css": r"/\*", ".xml": r"<!--"}.get(
            path.suffix, r"(?m)^\s*#"
        )
        if re.search(marker, code):
            raise ValueError(f"Комментарий: {name}")


def owner() -> str:
    roots = git("rev-list", "--max-parents=0", "--all").decode().splitlines()
    if len(roots) != 1:
        raise ValueError("Ожидалась одна история владельца")
    return git("show", "-s", "--format=%an <%ae>", roots[0]).decode().strip()


def authorship(author: str, committer: str, message: str, expected: str) -> None:
    if (
        author != expected
        or committer != expected
        or re.search(r"(?im)^\s*co-authored-by\s*:", message)
    ):
        raise ValueError("В истории допускается только учётная запись владельца без соавторов")


def check_commit(message: str) -> None:
    author, committer = (
        git("var", field).decode().strip().rsplit(" ", 2)[0]
        for field in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT")
    )
    authorship(author, committer, message, owner())


def check_git(history: bool) -> int:
    seen: set[tuple[str, str]] = set()
    commits = git("rev-list", "--all").decode().split() if history else [""]
    expected = owner() if history and commits else ""
    for commit in commits:
        if commit:
            author, committer, message = (
                git("show", "-s", "--format=%an <%ae>%x00%cn <%ce>%x00%B", commit)
                .decode()
                .split("\x00", 2)
            )
            authorship(author, committer, message, expected)
        entries = git("ls-tree", "-r", "-z", commit) if commit else git("ls-files", "-s", "-z")
        for entry in entries.split(b"\0"):
            if not entry:
                continue
            info, name = entry.decode().split("\t", 1)
            mode, kind, oid = info.split()
            if mode not in ("100644", "100755"):
                raise ValueError(f"Ссылка: {name}")
            key = (name, oid if commit else kind)
            if key not in seen:
                inspect_file(name, git("cat-file", "blob", key[1]))
                seen.add(key)
    return len(seen)


if __name__ == "__main__":
    target = sys.argv[1]
    if target == "commit":
        check_commit(Path(sys.argv[2]).read_text() if len(sys.argv) > 2 else "")
    elif target in {"index", "history"}:
        print("Проверено версий файлов", check_git(target == "history"))
    else:
        with zipfile.ZipFile(Path(target)) as archive:
            for item in archive.infolist():
                if not item.is_dir():
                    inspect_file(item.filename, archive.read(item))
        print("Архив проверен")
