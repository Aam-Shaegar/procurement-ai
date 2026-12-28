import argparse
import shlex
import sys
from unittest.mock import Mock

import pytest

from scripts import install, install_setup
from scripts.install_setup import command, instructions, wizard


def setup_args(path):
    return argparse.Namespace(home=path, network=None, local_images=True, action="setup")


def reply(monkeypatch, *items):
    source = iter(items)
    monkeypatch.setattr("builtins.input", lambda label: next(source))


def test_local_defaults_do_not_disclose_invites_or_credentials(tmp_path, monkeypatch, capsys):
    home = tmp_path / "Отдел снабжения 'склад'"
    reply(monkeypatch, "factory", "", "", "", "", "Да")
    args, keys = wizard(home, setup_args(home))
    assert args.listen == "127.0.0.1" and args.port == 18769 and args.domain is None
    assert keys["org"] == "factory" and keys["login"] == "director" and keys["zone"] == "Europe/Moscow"
    assert not home.exists()
    instructions(home, True)
    log = capsys.readouterr().out
    assert str(home / "site-ca") in log and "Ввести приглашение" in log
    assert "127.0.0.1" in log and "https://localhost:18769/" in log
    assert keys["archive"] not in log and keys["mfa"] not in log
    assert shlex.split(command(home, "invite")) == [
        sys.executable,
        "-m",
        "scripts.install",
        "--home",
        str(home),
        "invite",
    ]


def test_company_domain_checked_before_confirmation(tmp_path, monkeypatch, capsys):
    check = Mock()
    monkeypatch.setattr(install_setup, "verify_tls", check)
    home = tmp_path / "settings"
    certificate, secret, ca = (tmp_path / name for name in ("server", "key", "ca"))
    answers = (
        "company",
        "admin",
        "UTC",
        "2",
        "10.1.1.2",
        "Orders.Example.ORG",
        str(certificate),
        str(secret),
        str(ca),
        "",
    )
    reply(monkeypatch, *answers, "да")
    args, keys = wizard(home, setup_args(home))
    check.assert_called_once_with(certificate, secret, ca, "orders.example.org")
    assert args.domain == "orders.example.org" and args.port == 8443
    assert args.key == secret and keys["zone"] == "UTC" and keys["login"] == "admin"
    assert "https://orders.example.org:8443/" in capsys.readouterr().out
    check.side_effect = ValueError("certificate failure")
    reply(monkeypatch, *answers)
    with pytest.raises(ValueError, match="certificate"):
        wizard(home, setup_args(home))
    assert not home.exists()


def test_cancel_before_images_or_files(tmp_path, monkeypatch, capsys):
    home = tmp_path / "settings"
    monkeypatch.setattr(install.os, "umask", Mock())
    prepare = Mock()
    monkeypatch.setattr(install, "prepare_images", prepare)
    for result in ("", "нет", "ok"):
        reply(monkeypatch, "factory", "", "", "", "", result)
        install.run(setup_args(home))
        assert not home.exists() and not prepare.called
    for cause in (EOFError, KeyboardInterrupt):
        monkeypatch.setattr("builtins.input", Mock(side_effect=cause))
        install.run(setup_args(home))
        assert not home.exists() and not prepare.called
    assert capsys.readouterr().out.count("отменена") == 5
    with pytest.raises(ValueError, match="занят"):
        wizard(tmp_path, setup_args(tmp_path))


@pytest.mark.parametrize(
    "answers",
    [
        [""],
        ["bad org", "", ""],
        ["factory", "bad login", ""],
        ["factory", "", "Unknown/Zone"],
        ["factory", "", "", "0"],
        ["factory", "", "", "", "-1"],
        ["factory", "", "", "", "65536"],
        ["factory", "", "", "2", "10.1.1.1", "orders", ""],
    ],
)
def test_bad_interactive_input_never_reaches_docker(tmp_path, monkeypatch, answers):
    home = tmp_path / "settings"
    reply(monkeypatch, *answers)
    with pytest.raises(ValueError):
        wizard(home, setup_args(home))
    assert not home.exists()
