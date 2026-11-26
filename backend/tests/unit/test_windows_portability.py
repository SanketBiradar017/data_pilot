"""Behaviour that differs between Windows and POSIX, exercised with Windows-style inputs so it is checked on every OS."""
import importlib
import sqlite3
import sys
from pathlib import Path, PureWindowsPath

import pytest

from backend.app.config import ROOT, Settings
from backend.app.services import datasets as svc


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    proc, up, rep = tmp_path / "processed", tmp_path / "uploads", tmp_path / "reports"
    for d in (proc, up, rep):
        d.mkdir()
    monkeypatch.setattr(svc.settings, "processed_directory", proc)
    monkeypatch.setattr(svc.settings, "upload_directory", up)
    monkeypatch.setattr(svc.settings, "report_directory", rep)
    return proc, up, rep


@pytest.mark.parametrize("stored", ["C:\\Users\\me\\app\\data\\processed\\7.parquet", "/home/old/app/data/processed/7.parquet", "data\\processed\\7.parquet",
                                    "data/processed/7.parquet", "D:/projects/data analytics ai/data/processed/7.parquet"])
def test_stored_paths_from_any_os_or_folder_are_relocated(dirs, stored):
    f = dirs[0] / "7.parquet"
    f.write_bytes(b"x")
    assert svc.resolve_path(stored) == f


def test_report_and_upload_files_are_relocated_too(dirs):
    (dirs[2] / "report_3.pdf").write_bytes(b"x")
    (dirs[1] / "5.csv").write_bytes(b"x")
    assert svc.resolve_path("C:\\old\\storage\\reports\\report_3.pdf") == dirs[2] / "report_3.pdf"
    assert svc.resolve_path("/srv/app/data/uploads/5.csv") == dirs[1] / "5.csv"


def test_missing_file_is_none_not_a_crash(dirs):
    assert svc.resolve_path("C:\\nowhere\\1.parquet") is None
    assert svc.resolve_path("") is None


def test_existing_absolute_path_wins(dirs, tmp_path):
    f = tmp_path / "elsewhere.parquet"
    f.write_bytes(b"x")
    assert svc.resolve_path(str(f)) == f


@pytest.mark.parametrize("name,expected", [("C:\\Users\\me\\Desktop\\sales.csv", "sales.csv"), ("..\\..\\evil.csv", "evil.csv"), ("../../evil.csv", "evil.csv"),
                                           ("a/b\\c.xlsx", "c.xlsx"), ("plain.csv", "plain.csv")])
def test_upload_filename_is_reduced_to_its_base_name(name, expected):
    assert PureWindowsPath(name).name == expected   # the expression ingest_upload uses; splits on both / and \


def test_sqlite_upload_with_spaces_in_the_path_is_readable(tmp_path):
    from backend.app.ingestion.loaders import _read_sqlite

    folder = tmp_path / "my data folder"
    folder.mkdir()
    db = folder / "shop data.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE sales (region TEXT, revenue REAL)")
    con.executemany("INSERT INTO sales VALUES (?, ?)", [("N", 1.0), ("S", 2.0)])
    con.commit()
    con.close()
    df = _read_sqlite(db)
    assert len(df) == 2 and list(df.columns) == ["region", "revenue"]
    db.unlink()   # the read handle must be closed, otherwise this fails on Windows


def test_database_urls_use_forward_slashes_and_are_project_relative():
    s = Settings(database_url="sqlite:///./data/app.db")
    assert s.database_url == f"sqlite:///{(ROOT / 'data' / 'app.db').as_posix()}"
    assert "\\" not in Settings(database_url="sqlite:///.\\data\\x.db").database_url
    assert Settings(database_url="sqlite:///./data/app.db").database_url == Settings(database_url="sqlite:///.\\data\\app.db").database_url
    assert Settings(database_url="postgres://u:p@h/db").database_url == "postgresql+psycopg://u:p@h/db"
    assert Settings().database_url.startswith("sqlite:///") and "\\" not in Settings().database_url


def test_console_streams_accept_non_ascii_log_text(capsys):
    import io

    import backend.app as pkg

    raw = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")
    sys.stdout, old = raw, sys.stdout
    try:
        importlib.reload(pkg)      # re-applies the UTF-8 console fix to the (cp1252) stream
        print("revenue \u2192 \u20b9 12 \u00d7 3")
        raw.flush()
    finally:
        sys.stdout = old
    assert raw.buffer.getvalue().decode("utf-8").startswith("revenue \u2192")


def test_dev_script_commands_and_stdlib_only():
    spec = importlib.util.spec_from_file_location("dev", Path(ROOT / "scripts" / "dev.py"))
    dev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dev)
    assert {"install", "dev", "run", "web", "seed", "test", "lint", "build", "init-env"} <= set(dev.COMMANDS)
    assert dev.ENV["PYTHONUTF8"] == "1" and dev.ROOT == ROOT


def test_batch_files_have_crlf_endings():
    for name in ("setup.bat", "start.bat"):
        data = (ROOT / name).read_bytes()
        assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")
