"""Build a self-contained Python executable without downloading packages."""
from pathlib import Path
import tempfile
import shutil
import zipapp


def main():
    root = Path(__file__).resolve().parent
    out = root / 'dist' / 'codex-watch-kor'
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        pkg = Path(tmp) / 'codex_watch_kor'
        pkg.mkdir()
        for file in (root / 'codex_watch_kor').glob('*.py'):
            shutil.copy(file, pkg)
        zipapp.create_archive(tmp, out, interpreter='/usr/bin/env python3',
                              main='codex_watch_kor.__main__:main')
    print(out)


if __name__ == '__main__':
    main()
