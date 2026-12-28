import tempfile
from pathlib import Path

from scripts.install_config import BASE_IMAGES, RELEASE, ROOT, binding, operation_keys, save, tls_files
from scripts.install_engine import Installation, certificates, prepare_images
from scripts.install_recovery import archive


def ready(app: Installation):
    if app.state["phase"] != "ready":
        raise ValueError("Обслуживание доступно только после успешной установки")
    app.assert_volumes()


def upgrade(app: Installation, backup: Path, local: bool):
    ready(app)
    images = prepare_images(local)
    if app.state.get("storage_images") == BASE_IMAGES:
        images = {**images, **{name: app.state["images"][name] for name in BASE_IMAGES}}
    elif any(images[name] != app.state["images"][name] for name in BASE_IMAGES):
        raise ValueError("Изменения версий хранилищ требуют отдельной процедуры переноса")
    if backup.exists():
        raise ValueError("Выберите новую папку для копии перед обновлением")
    candidate = Installation(app.path, {**app.state, "images": images, "profiled": True})
    candidate.check()
    app.stop_app()
    try:
        archive(candidate, "backup", backup)
    except Exception:
        app.compose("start", "api", "worker", "web")
        raise
    operation_keys(app.path, app.state["db"])
    for name in ("company.yaml", "files.conf"):
        save(app.path, name, (ROOT / "deploy" / name).read_text())
    app.record(
        phase="updating", release=RELEASE, images=images, storage_images=BASE_IMAGES, profiled=True
    )
    app.start()
    app.check()


def renew(app: Installation, args):
    ready(app)
    previous = app.state.copy()
    domain = args.domain or (None if previous["local"] else previous["host"])
    cert, key, ca = args.cert, args.key, args.ca
    if not previous["local"] and not any((cert, key, ca, args.domain)):
        cert, key = app.path / "site-cert", app.path / "site-key"
        trust = app.path / "site-ca"
        ca = trust if trust.stat().st_size else None
    address = binding(
        args.listen or previous["listen"],
        previous["port"] if args.port is None else args.port,
        domain,
        cert,
        key,
    )
    if ca and address["local"]:
        raise ValueError("Укажите сертификат и домен для собственной цепочки доверия")

    def restart():
        app.compose(
            "up",
            "--no-build",
            "-d",
            "--force-recreate",
            "--wait",
            "--wait-timeout",
            "180",
            "--pull",
            "never",
            "files",
            "api",
            "worker",
            "web",
        )
        app.check()

    with tempfile.TemporaryDirectory(dir=app.path) as folder:
        path = Path(folder)
        tls_files(path, address, certificates(previous["images"]), cert, key, ca)
        originals = {item.name: (app.path / item.name).read_text() for item in path.iterdir()}
        app.stop_app()
        try:
            for filename in originals:
                save(app.path, filename, (path / filename).read_text())
            app.record(**address)
            restart()
        except Exception:
            for filename, content in originals.items():
                save(app.path, filename, content)
            app.record(**previous)
            restart()
            raise
    app.info()
