"""Verify built packages include code/artwork and exclude private runtime files."""
from pathlib import Path
import tarfile
import zipfile

from check_public_source import forbidden_path

ROOT = Path(__file__).resolve().parents[1]
wheels = list((ROOT / "dist").glob("*.whl"))
sources = list((ROOT / "dist").glob("*.tar.gz"))
assert len(wheels) == 1 and len(sources) == 1, "Expected one wheel and one source archive"
with zipfile.ZipFile(wheels[0]) as wheel:
    wheel_names = set(wheel.namelist())
with tarfile.open(sources[0]) as archive:
    source_names = {str(Path(member.name).relative_to(Path(member.name).parts[0])) for member in archive.getmembers() if member.isfile()}
expected = {path.name for path in ROOT.glob("*.py")}
expected |= {str(path.relative_to(ROOT)) for path in (ROOT / "assets").rglob("*") if path.is_file() and "__pycache__" not in path.parts}
assert expected <= wheel_names, f"Missing wheel files: {sorted(expected - wheel_names)}"
assert expected <= source_names, f"Missing source files: {sorted(expected - source_names)}"
for name in wheel_names | source_names:
    assert not forbidden_path(name), f"Forbidden distribution member: {name}"
    assert ".github" not in Path(name).parts, "Workflow configuration must not be packaged"
assert not any(name.startswith("tests/") for name in wheel_names), "Test fixtures belong in source only"
print("Source archive and wheel contents verified.")
