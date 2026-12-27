import argparse
import hashlib
import json
import os
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from scripts.guard import inspect_file
from scripts.install_config import BASE_IMAGES, COMPONENTS, RELEASE, ROOT, location
from scripts.install_engine import content_tag, docker, file_hash, image_id, pin_images


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode().strip()


def build(platform: str, commit: str) -> dict:
    images = {}
    for component in (*COMPONENTS, *BASE_IMAGES):
        name = f"procurement-ai-{component}:build-{commit[:12]}-{platform.split('/')[-1]}"
        common = (
            "buildx",
            "build",
            "--load",
            "--platform",
            platform,
            "--provenance=false",
            "--tag",
            name,
        )
        if component in BASE_IMAGES:
            docker(*common, "-", data=("FROM " + BASE_IMAGES[component] + "\n").encode())
        else:
            docker(*common, "--file", "deploy/Dockerfile", "--target", component, ".")
        images[component] = image_id(name)
    return pin_images(images)


def archive_images(path: Path, images: dict, platform: str):
    tags = []
    for name, digest in images.items():
        tag = content_tag(name, digest)
        meta = json.loads(docker("image", "inspect", tag, capture=True))[0]
        if meta["Id"] != digest or meta["Os"] + "/" + meta["Architecture"] != platform:
            raise ValueError(f"Другая платформа или сборка {name}")
        tags.append(tag)
    docker("image", "save", "--output", str(path), *tags)
    with tarfile.open(path, "r:") as bundle:
        stream = bundle.extractfile("manifest.json")
        if not stream:
            raise ValueError("Нет перечня образов")
        manifest = json.load(stream)
        if set(tags) != {tag for row in manifest for tag in row["RepoTags"]}:
            raise ValueError("Проверьте метки образов")
        checked = set()
        for row in manifest:
            for name in [row["Config"], *row["Layers"]]:
                if PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts:
                    raise ValueError("Неожиданный путь внутри архива Docker")
                if name in checked:
                    continue
                handle = bundle.extractfile(name)
                if not handle:
                    raise ValueError("Отсутствует слой Docker")
                if name.startswith("blobs/sha256/"):
                    if hashlib.file_digest(handle, "sha256").hexdigest() != name.split("/")[-1]:
                        raise ValueError("Контрольная сумма слоя не совпадает")
                checked.add(name)


def pack(output: Path, platform: str) -> Path:
    if git("status", "--porcelain"):
        raise ValueError("Подготовьте чистую проверенную версию")
    commit = git("rev-parse", "HEAD")
    name = f"procurement-ai-{RELEASE}-{platform.replace('/', '-')}-{commit[:12]}"
    dest = output / (name + ".zip")
    sums = output / (name + ".sha256")
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    if dest.exists() or sums.exists():
        raise FileExistsError("Комплект уже существует")
    with tempfile.TemporaryDirectory(dir=output) as temp:
        folder = Path(temp)
        source = folder / "source.zip"
        git("archive", "--format=zip", "-o", str(source), commit)
        with zipfile.ZipFile(source) as code:
            for entry in code.infolist():
                if not entry.is_dir():
                    inspect_file(entry.filename, code.read(entry))
        images = build(platform, commit)
        if git("rev-parse", "HEAD") != commit or git("status", "--porcelain"):
            raise ValueError("Источники изменились при сборке")
        archive = folder / "images.tar"
        archive_images(archive, images, platform)
        manifest = dict(
            release=RELEASE, commit=commit, platform=platform, images=images, sha256=file_hash(archive)
        )
        with zipfile.ZipFile(source, "a") as package:
            package.write(archive, "images.tar")
            package.writestr("images.json", json.dumps(manifest, sort_keys=True, indent=2) + "\n")
        with zipfile.ZipFile(source) as package:
            if package.testzip():
                raise ValueError("Не удалось проверить автономный комплект")
        digest = file_hash(source)
        with sums.open("x") as f:
            f.write(f"{digest}  {dest.name}\n")
        source.rename(dest)
    return dest


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Собрать комплект для установки без интернета")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--platform", required=True, choices=["linux/amd64", "linux/arm64"])
    options = parser.parse_args()
    print(pack(location(options.out), options.platform))
