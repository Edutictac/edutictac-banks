"""Comprobaciones locales de la copia que se distribuye con las aplicaciones."""
from pathlib import Path
import subprocess


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync-banks.sh"


def test_sync_uses_its_own_repository_by_default(tmp_path):
    destination = tmp_path / "app"
    subprocess.run(["bash", SCRIPT, destination], cwd=tmp_path, check=True)
    package = destination / "edutictac_banks"
    for filename in ("__init__.py", "net.py", "data/icon_terms.txt"):
        assert (package / filename).read_bytes() == (SCRIPT.parents[1] / "edutictac_banks" / filename).read_bytes()
    assert not (package / "__pycache__").exists()
    assert (package / "VERSION.txt").is_file()


def test_invalid_source_preserves_installed_copy(tmp_path):
    destination = tmp_path / "app"
    previous = destination / "edutictac_banks" / "__init__.py"
    previous.parent.mkdir(parents=True)
    previous.write_text("# anterior")
    result = subprocess.run(["bash", SCRIPT, destination, tmp_path / "missing"], cwd=tmp_path)
    assert result.returncode != 0
    assert previous.read_text() == "# anterior"


def test_sync_refuses_to_replace_its_own_source(tmp_path):
    package = tmp_path / "edutictac_banks"
    package.mkdir()
    original = package / "__init__.py"
    original.write_text("# original")
    result = subprocess.run(["bash", SCRIPT, tmp_path, tmp_path], cwd=tmp_path)
    assert result.returncode != 0
    assert original.read_text() == "# original"


def test_sync_refuses_a_source_inside_the_replaced_directory(tmp_path):
    source = tmp_path / "edutictac_banks" / "repo"
    package = source / "edutictac_banks"
    package.mkdir(parents=True)
    original = package / "__init__.py"
    original.write_text("# original")
    result = subprocess.run(["bash", SCRIPT, tmp_path, source], cwd=tmp_path)
    assert result.returncode != 0
    assert original.read_text() == "# original"
