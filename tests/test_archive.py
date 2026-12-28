import json
from dataclasses import dataclass

import pytest
from cryptography.fernet import Fernet, InvalidToken

from scripts.archive import Archive, fingerprint, validate_file
from scripts.recovery import isolation


def test_profiled_backup_validates_configuration_and_accepts_prior_format(tmp_path):
    key = Fernet.generate_key()
    store = Archive(tmp_path, key, "b" * 64)
    manifest = {"format": 1, "objects": [], "parts": [store.put("db-0", b"sample")]}
    store.put("manifest", json.dumps(manifest).encode())
    assert store.inspect() == manifest
    with pytest.raises(ValueError):
        Archive(tmp_path, key, "not-an-id")
    manifest["profile"] = "b" * 64
    (tmp_path / "manifest").write_bytes(Fernet(key).encrypt(json.dumps(manifest).encode()))
    assert store.inspect() == manifest
    for wrong in ("", "c" * 64):
        with pytest.raises(ValueError, match="Комплект восстановления"):
            Archive(tmp_path, key, wrong).inspect()


def test_sealed_backup(tmp_path):
    key = Fernet.generate_key()
    store = Archive(tmp_path, key)
    parts = [store.put("db-0", b"first"), store.put("db-1", b"second")]
    manifest = {"format": 1, "parts": parts}
    assert list(store.stream(manifest)) == [b"first", b"second"]
    with pytest.raises(InvalidToken):
        Archive(tmp_path, Fernet.generate_key()).read("db-0")
    (tmp_path / "db-0").write_bytes((tmp_path / "db-1").read_bytes())
    with pytest.raises(ValueError, match="манифестом"):
        list(store.stream(manifest))
    (tmp_path / "db-0").write_bytes(b"damaged")
    with pytest.raises(InvalidToken):
        list(store.stream(manifest))
    with pytest.raises(FileExistsError):
        store.put("db-0", b"test")


def test_file_check():
    data = b"test"
    row = {"digest": fingerprint(data), "org": "lab", "length": 4}
    validate_file(row, data)
    for wrong in [dict(row, length=0), dict(row, org="../lab"), dict(row, digest="0" * 64)]:
        with pytest.raises(ValueError):
            validate_file(wrong, data)


@dataclass
class Target:
    bucket: str

    @property
    def client(self):
        return self

    def list_objects_v2(self, **kwargs):
        return {"KeyCount": int(self.bucket == "used-restore")}

    def list_object_versions(self, **kwargs):
        return {"DeleteMarkers": [1]} if self.bucket == "old-restore" else {}


def test_restore_never_over_existing():
    manifest = {"source": "previous_restore", "bucket": "old-restore"}
    for db, bucket in [
        ("prod", "new-restore"),
        ("previous_restore", "new-restore"),
        ("new_restore", "main"),
        ("new_restore", "old-restore"),
        ("new_restore", "used-restore"),
    ]:
        with pytest.raises(ValueError):
            isolation(db, Target(bucket), manifest, db + "/" + bucket)
    with pytest.raises(ValueError, match="история"):
        isolation(
            "new_restore",
            Target("old-restore"),
            dict(manifest, bucket="prod"),
            "new_restore/old-restore",
        )
    with pytest.raises(ValueError):
        isolation("new_restore", Target("new-restore"), manifest, "")
    isolation("new_restore", Target("new-restore"), manifest, "new_restore/new-restore")
