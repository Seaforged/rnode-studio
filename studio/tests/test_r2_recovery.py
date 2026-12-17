"""Synthetic, local file checks only. No actual backup, USB or network dependencies."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import r2_recovery as r
finally:
    sys.path.pop(0)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fake_image(tag, expected):
    payload = bytes([tag]) * 1024
    header = bytearray(24)
    header[0:2] = b"\xe9\x01"
    header[12] = 9
    header[23] = 1
    data = bytes(header) + bytes(4) + len(payload).to_bytes(4, "little") + payload + bytes(15) + b"\xef"
    data += hashlib.sha256(data).digest()
    return data, expected._replace(length=len(data), sha256=digest(data), runtime=data[-32:].hex())


def record(case):
    data = json.dumps(case.metadata, sort_keys=True).encode() + b"\n"
    for name in ("receipt.json", "begun.json"):
        (case.folder / name).write_bytes(data)
    case.pin = digest(data)


def package(case, monkeypatch):
    with zipfile.ZipFile(case.zip, "w") as archive:
        archive.writestr("manifest.json", json.dumps(case.manifest))
        archive.writestr(r.APP_NAME, case.new)
        archive.writestr("RNode_Firmware-source.zip", b"fixture source")
    monkeypatch.setattr(r, "ZIP_SHA256", digest(case.zip.read_bytes()))


@pytest.fixture
def case(tmp_path, monkeypatch, request):
    # Keep the real offsets and a short tail for negative cases. The complete
    # transaction test uses the actual size, without replacing the size check.
    if not getattr(request, "param", False):
        monkeypatch.setattr(r, "FLASH", 0x11000)
    old, old_pin = fake_image(1, r.OLD)
    new, new_pin = fake_image(2, r.NEW)
    monkeypatch.setattr(r, "OLD", old_pin)
    monkeypatch.setattr(r, "NEW", new_pin)
    table = b"T" * 3072
    monkeypatch.setattr(r, "TABLE_SHA256", digest(table))
    monkeypatch.setattr(r, "SOURCE_SHA256", digest(b"fixture source"))
    folder = tmp_path / "PRIVATE-SYNTHETIC"
    folder.mkdir()
    backup = folder / "before.bin"
    with backup.open("wb") as stream:
        stream.seek(0x8000)
        stream.write(table)
        stream.seek(0x10000)
        stream.write(old)
        stream.truncate(r.FLASH)
    (folder / "rollback.application.bin").write_bytes(old)
    metadata = dict(board="5653", silicon_binding=digest(b"synthetic silicon"), eeprom=digest(bytes(200)),
                    length=r.FLASH, snapshot=digest(backup.read_bytes()), partition=digest(table),
                    old=r.OLD.revision, new=r.NEW.revision, old_app=digest(old), new_app=digest(new),
                    old_run=old[-32:].hex(), new_run=new[-32:].hex())
    manifest = dict(revision=r.NEW.revision, partition_sha256=digest(table), partition="no_ota",
                    core="esp32 2.0.17", flags=r.FLAGS, fqbn="esp32:esp32:esp32s3:CDCOnBoot=cdc",
                    source_sha256=r.SOURCE_SHA256, application_only=True, length=len(new),
                    runtime=new[-32:].hex(), sha256=digest(new))
    result = SimpleNamespace(folder=folder, zip=tmp_path / "fixture.zip", metadata=metadata,
                             manifest=manifest, new=new, backup=backup)
    record(result)
    package(result, monkeypatch)
    return result


def run(c):
    return r.main(["--transaction-dir", str(c.folder), "--expected-receipt-sha256", c.pin,
                   "--firmware-zip", str(c.zip)])


@pytest.mark.parametrize("case", [True], indirect=True, ids=["full-16-MiB"])
def test_complete_transaction_is_only_a_file_match(case, capsys):
    assert case.backup.stat().st_size == 16_777_216
    case.pin = case.pin.upper()
    assert run(case) == 0
    out, err = capsys.readouterr()
    assert not err and "Device state unknown" in out and "restore disabled" in out
    for private in [str(case.folder), case.pin, *[case.metadata[k] for k in ("eeprom", "silicon_binding", "snapshot")]]:
        assert private not in out


@pytest.mark.parametrize("file", ["begun.json", "receipt.json", "before.bin", "rollback.application.bin"])
def test_required_file_missing(case, file, capsys):
    (case.folder / file).unlink()
    assert run(case) == 1
    out, err = capsys.readouterr()
    assert not out and "refused" in err and "PRIVATE-SYNTHETIC" not in err


@pytest.mark.parametrize("field,value", [
    ("board", "3B16"), ("length", float(0x11000)), ("old_app", "a" * 64), ("new_run", "b" * 64),
    ("old", "419e1f5"), ("eeprom", ""), ("silicon_binding", None), ("legacy", "unknown"),
])
def test_receipt_schema_even_with_matching_pin(case, field, value):
    case.metadata[field] = value
    record(case)
    assert run(case) == 1


def test_changed_private_binding_cannot_self_certify(case, capsys):
    trusted = case.pin
    case.metadata["eeprom"] = digest(b"other")
    record(case)
    case.pin = trusted
    assert run(case) == 1
    err = capsys.readouterr().err
    assert "trusted SHA-256" in err
    assert case.pin not in err and case.metadata["eeprom"] not in err


def test_mixed_marker(case, capsys):
    (case.folder / "begun.json").write_bytes(b"{}")
    assert run(case) == 1
    assert "marker differs" in capsys.readouterr().err


@pytest.mark.parametrize("offset,rebind,error", [
    (0x8000, True, "partition table"), (0x10000, True, "differs from rollback"),
    (0x10fff, False, "flash size or digest"),
])
def test_backup_changes(case, offset, rebind, error, capsys):
    with case.backup.open("r+b") as stream:
        stream.seek(offset)
        stream.write(b"!")
    if rebind:
        case.metadata["snapshot"] = digest(case.backup.read_bytes())
        record(case)
    assert run(case) == 1
    assert error in capsys.readouterr().err


@pytest.mark.parametrize("length", [200, 0x10fff, 0x11001])
def test_incomplete_or_oversized_backup(case, length):
    with case.backup.open("r+b") as stream:
        stream.truncate(length)
    assert run(case) == 1


def test_wrong_rollback(case):
    (case.folder / "rollback.application.bin").write_bytes(case.new)
    assert run(case) == 1


def test_corrupt_archive_refused_before_open(case, monkeypatch):
    case.zip.write_bytes(b"not a ZIP")
    monkeypatch.setattr(r.zipfile, "ZipFile", lambda *_: pytest.fail("untrusted ZIP parsed"))
    assert run(case) == 1


@pytest.mark.parametrize("field,value", [("partition", "ota"), ("flags", "-DBOARD_MODEL=0x3F"),
                                         ("application_only", 1), ("runtime", "a" * 64),
                                         ("source_sha256", "b" * 64)])
def test_manifest_drift(case, monkeypatch, field, value):
    case.manifest[field] = value
    package(case, monkeypatch)
    assert run(case) == 1


def test_duplicate_key():
    with pytest.raises(r.Rejected, match="Duplicate"):
        r.parse_record(b'{"board":"5653","board":"5653"}')


def test_network_paths_refused_before_filesystem_access(monkeypatch):
    path = Path(r"\\invalid\share\private")
    monkeypatch.setattr(Path, "lstat", lambda *_: pytest.fail("checked a network path"))
    with pytest.raises(r.Rejected, match="local"):
        r.read_file(path, 4096, "receipt")


def test_runtime_must_cover_file_except_trailer():
    data, expected = fake_image(1, r.OLD)
    changed = data[:100] + b"!" + data[101:]
    with pytest.raises(r.Rejected, match="runtime"):
        r.verify_image(changed, expected._replace(sha256=digest(changed)))


def test_no_unpinned_fallback_or_echo(capsys):
    with pytest.raises(SystemExit) as refusal:
        r.main(["--transaction-dir", "PRIVATE-SYNTHETIC", "--firmware-zip", "PRIVATE-FILE"])
    assert refusal.value.code == 2
    assert "PRIVATE" not in capsys.readouterr().err
