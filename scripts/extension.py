import argparse
import hashlib
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

NAME = "ProcurementAI"
MODULE = Path("CommonModules/ПА_Обмен/Ext/Module.bsl")
SOURCE = Path(__file__).resolve().parents[1] / "extension"


def build(executable: Path, output: Path) -> str:
    output = output.resolve()
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(prefix="procurement-cfe-") as work:
        root = Path(work)
        artifact = root / f"{NAME}.cfe"
        replica = root / "replica"
        replica.mkdir()

        def run(*args: str):
            log = root / "result.log"
            log.unlink(missing_ok=True)
            result = subprocess.run(
                [
                    str(executable),
                    *args,
                    "/DisableStartupMessages",
                    "/DisableStartupDialogs",
                    "/Out",
                    str(log),
                ],
                timeout=120,
                capture_output=True,
            )
            if result.returncode or not log.exists():
                raise RuntimeError(
                    log.read_text("utf-8-sig") if log.exists() else f"Код {result.returncode}"
                )

        for index in range(2):
            base = root / f"base{index}"
            run("CREATEINFOBASE", f'File="{base}";')

            def design(*parameters: str, base: Path = base):
                run("DESIGNER", "/F", str(base), *parameters, "-Extension", NAME)

            if index == 0:
                design("/LoadConfigFromFiles", str(SOURCE))
            else:
                design("/LoadCfg", str(artifact))
            design("/UpdateDBCfg")
            design("/CheckConfig", "-Server", "-ExternalConnection", "-ExtendedModulesCheck")
            if index == 0:
                design("/DumpCfg", str(artifact))
            else:
                design("/DumpConfigToFiles", str(replica))
        if (replica / MODULE).read_text("utf-8-sig").strip() != (SOURCE / MODULE).read_text(
            "utf-8-sig"
        ).strip():
            raise ValueError("Исходный модуль изменился после загрузки CFE")
        config = ElementTree.parse(replica / "Configuration.xml")
        if config.findtext(".//{*}Name") != NAME or artifact.stat().st_size == 0:
            raise ValueError("Неверное имя или пустой файл расширения")
        shutil.copyfile(artifact, output)
    return hashlib.sha256(output.read_bytes()).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("executable", type=Path)
    parser.add_argument("output", type=Path)
    arguments = parser.parse_args()
    print(build(arguments.executable, arguments.output))
