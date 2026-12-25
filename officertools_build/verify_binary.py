"""Exercise the packaged application without a display or network."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile


def verify(executable: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="officertools-smoke-") as directory:
        root = Path(directory)
        sample = root / "样本.txt"
        content = "OfficerTools binary smoke check\n".encode()
        sample.write_bytes(content)
        output = root / "输出"
        subprocess.run(
            [str(executable.resolve()), "zip-batch", "--run",
             f"files={sample}", f"--out={output}"],
            check=True, timeout=300, cwd=root,
        )
        archives = list(output.glob("*.zip"))
        if len(archives) != 1:
            raise RuntimeError(f"Expected one ZIP from packaged program, got {archives}")
        with ZipFile(archives[0]) as archive:
            if archive.namelist() != [sample.name] or archive.read(sample.name) != content:
                raise RuntimeError("Packaged program did not preserve the sample name and content")
        print(f"Packaged ZIP conversion passed: {executable}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
