import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import time
from pathlib import Path
from typing import IO

from scripts.install_config import BASE_IMAGES, COMPONENTS, RELEASE, ROOT, save

NETWORK_ERRORS = (OSError, http.client.HTTPException)


def docker(*args: str, env: dict | None = None, capture=False, data=None, stdin=None) -> bytes:
    variables = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "PA_"))}
    proc = subprocess.run(
        ["docker", "--log-level", "error", *args],
        cwd=ROOT,
        env={**variables, **(env or {})},
        check=True,
        input=data,
        stdin=stdin,
        stdout=subprocess.PIPE if capture else None,
    )
    return proc.stdout or b""


def image_id(tag: str) -> str:
    value = docker("image", "inspect", "-f", "{{.Id}}", tag, capture=True).decode().strip()
    if not re.fullmatch("sha256:[0-9a-f]{64}", value):
        raise ValueError("Docker не вернул идентификатор образа")
    return value


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return stream_hash(stream)


def stream_hash(stream: IO[bytes]) -> str:
    digest = hashlib.sha256()
    while part := stream.read(1024 * 1024):
        digest.update(part)
    return digest.hexdigest()


def validate_images(images: dict):
    if set(images) != set(COMPONENTS) | BASE_IMAGES.keys() or any(
        not re.fullmatch("sha256:[a-f0-9]{64}", item) for item in images.values()
    ):
        raise ValueError("Проверьте комплект образов")


def image_names() -> dict:
    return {**BASE_IMAGES, **{c: f"procurement-ai-{c}:{RELEASE}" for c in COMPONENTS}}


def content_tag(name: str, digest: str) -> str:
    return f"procurement-ai-{name}:content-{digest.removeprefix('sha256:')}"


def pin_images(images: dict) -> dict:
    validate_images(images)
    for name in (*COMPONENTS, *BASE_IMAGES):
        digest = images[name]
        alias = content_tag(name, digest)
        docker("image", "tag", digest, alias)
        if image_id(alias) != digest:
            raise ValueError("Docker изменил идентификатор при закреплении образа")
    return images


def prepare_images(local=False) -> dict:
    docker("compose", "version", capture=True)
    pack = ROOT / "images.json"
    if pack.exists():
        manifest = json.loads(pack.read_text())
        archive = ROOT / "images.tar"
        if manifest["release"] != RELEASE or file_hash(archive) != manifest["sha256"]:
            raise ValueError("Не совпадают версия или контрольная сумма пакета Docker")
        ids = manifest["images"]
        validate_images(ids)
        docker("image", "load", "--input", str(archive))
        if any(image_id(content_tag(name, ref)) != ref for name, ref in ids.items()):
            raise ValueError("Несовместимые образы. Проверьте архитектуру Docker")
        return pin_images(ids)
    tags = image_names()
    if not local:
        for image in BASE_IMAGES.values():
            docker("pull", image)
        for component in COMPONENTS:
            docker(
                "build", "-f", "deploy/Dockerfile", "--target", component, "-t", tags[component], "."
            )
    return pin_images({key: image_id(tag) for key, tag in tags.items()})


def certificates(images: dict) -> dict:
    raw = docker(
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--log-driver=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--entrypoint",
        "/app/.venv/bin/python",
        images["maintenance"],
        "-m",
        "scripts.installation_tls",
        capture=True,
    )
    return json.loads(raw)


class Installation:
    def __init__(self, path: Path, state: dict):
        self.path = path
        self.state = state
        validate_images(state["images"])
        if not re.fullmatch(r"procurement-company-[a-f0-9]{16}", state["project"]):
            raise ValueError("Неизвестный проект установки")

    def record(self, **changes):
        self.state.update(changes)
        save(self.path, "instance.json", self.state, 0o600)

    def compose(self, *args, **kwargs):
        config = self.state
        network = self.path / "networks.json"
        env = {
            "PA_PATH": str(self.path),
            "PA_DB_NAME": config["db"],
            "PA_PORT": str(config["port"]),
            "PA_LISTEN": config["listen"],
            **{"PA_" + name.upper(): ref for name, ref in config["images"].items()},
        }
        return docker(
            "compose",
            "--progress",
            "quiet",
            "--env-file",
            os.devnull,
            "-p",
            config["project"],
            "-f",
            str(self.path / "company.yaml"),
            *(["-f", str(network)] if network.exists() else []),
            *args,
            env=env,
            **kwargs,
        )

    def task(self, name, *args, options=(), **kwargs):
        return self.compose("run", "--no-deps", "--rm", "-T", *options, name, *args, **kwargs)

    def assert_volumes(self):
        project = self.state["project"]
        volumes = (
            docker(
                "volume",
                "ls",
                "--filter",
                "label=com.docker.compose.project=" + project,
                "--format",
                "{{.Name}}",
                capture=True,
            )
            .decode()
            .splitlines()
        )
        if not {project + "_database", project + "_objects"}.issubset(volumes):
            raise ValueError(
                "Отсутствует том рабочей установки. Проверьте сервер Docker или восстановите копию в отдельной папке"
            )

    def start_services(self, *services):
        if self.state["phase"] not in ("new", "restoring"):
            self.assert_volumes()
        self.compose(
            "up", "--no-build", "-d", "--wait", "--wait-timeout", "180", "--pull", "never", *services
        )

    def provision(self, empty=False):
        self.compose("--profile", "maintenance", "config", "--quiet")
        if self.state["phase"] == "updating":
            self.assert_volumes()
            self.compose(
                "up",
                "--no-build",
                "-d",
                "--force-recreate",
                "--wait",
                "--wait-timeout",
                "180",
                "--pull",
                "never",
                "objects",
            )
        self.start_services("db", "objects", "files")
        existing = self.state["phase"] in ("ready", "updating")
        flags = ["--empty"] if empty else ["--existing"] if existing else []
        self.task("provision", "provision", *flags)

    def stop_app(self):
        self.compose("stop", "web", "worker", "api")

    def start(self):
        if self.state["phase"] in ("restoring", "quarantine"):
            raise ValueError("Сначала завершите восстановление и сверьте заказы")
        if self.state["phase"] not in ("new", "ready", "updating"):
            raise ValueError("Проверьте этап в status и завершите suspend или reopen")
        self.provision()
        self.start_services("api", "worker", "web")
        self.health()
        self.record(phase="ready")
        self.info()

    def info(self):
        config = self.state
        print(f"Кабинет https://{config['host']}:{config['port']}/")
        print("Организация", config["org"], "· рабочий часовой пояс", config["zone"])
        if config["local"]:
            print(
                "Локальная проверка. Корневой сертификат для отдельного профиля", self.path / "site-ca"
            )
        if config["phase"] == "ready":
            print("Если компания ещё не активирована, выполните invite в закрытом терминале")
        if config["phase"] in ("suspending", "reopening"):
            print("Повторите прерванную команду с прежним номером обращения", config["operation"])
        if config["phase"] == "suspended":
            print("Доступ приостановлен. Доступны команды export и reopen")
        if config["phase"] == "restoring":
            print("Восстановление не завершено. Сохраните цель в изоляции и используйте новую папку")
        if config["phase"] == "quarantine":
            print("Копия в изоляции. Сверьте заказы и выполните resume")
            if config.get("operation"):
                print("Для повтора используйте прежний номер обращения", config["operation"])

    def probe_site(self) -> tuple[int, bool, int]:
        state = self.state
        address = "127.0.0.1" if state["listen"] == "0.0.0.0" else state["listen"]
        ca = self.path / "site-ca"
        context = ssl.create_default_context(cafile=ca if ca.stat().st_size else None)
        host = state["host"]
        with (
            socket.create_connection((address, state["port"]), timeout=2) as conn,
            context.wrap_socket(conn, server_hostname=host) as stream,
        ):
            certificate = stream.getpeercert()
            deadline = certificate.get("notAfter") if certificate else None
            if not isinstance(deadline, str):
                raise ssl.SSLError("Не удалось определить срок действия сертификата кабинета")
            expiration = ssl.cert_time_to_seconds(deadline)
            days = int((expiration - time.time()) / 86400)
            stream.settimeout(5)
            stream.sendall(
                f"GET /ready HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode("ascii")
            )
            response = http.client.HTTPResponse(stream)
            response.begin()
            ready = response.status == 200 and json.loads(response.read(1024)) == {"status": "ok"}
            return response.status, ready, days

    def health(self):
        for attempt in range(10):
            try:
                _, ok, days = self.probe_site()
                if not ok:
                    raise ConnectionError("Кабинет пока не готов")
                print("Проверены HTTPS и готовность API · дней до истечения сертификата", days)
                if days < 30:
                    print("Запланируйте замену сертификата командой renew")
                return
            except ssl.SSLCertVerificationError:
                raise
            except NETWORK_ERRORS:
                if attempt == 9:
                    raise
                time.sleep(1)

    def service_issues(self) -> tuple[list[str], list[str]]:
        required = {"db", "objects", "files", "api", "worker", "web"}
        status = self.compose("ps", "--format", "json", capture=True).decode().strip()
        services = (
            json.loads(status)
            if status.startswith("[")
            else [json.loads(row) for row in status.splitlines()]
        )
        running = {row["Service"] for row in services if row["State"] == "running"}
        faults = [row["Service"] for row in services if row.get("Health") in ("starting", "unhealthy")]
        return sorted(required - running), sorted(faults)

    def check(self):
        missing, faults = self.service_issues()
        if missing:
            raise ValueError("Не запущены сервисы " + ", ".join(missing))
        if faults:
            raise ValueError("Не прошли проверку готовности " + ", ".join(faults))
        self.health()
        self.task("check")

    def invite(self):
        self.health()
        self.task("onboard", "onboard", "--org=" + self.state["org"], "--login=" + self.state["login"])
