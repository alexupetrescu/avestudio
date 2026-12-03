"""Verified backup and complete reset of an explicitly selected, stopped local workspace."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
from .store import Store


def reset(data, backup):
    data, backup = Path(data).resolve(), Path(backup).resolve()
    if data == Path(data.anchor) or not (data / 'workspace.sqlite3').is_file() or backup.is_relative_to(data) or backup.exists():
        raise ValueError('Choose an existing application data folder and a new backup outside it.')
    store = Store(data)
    if any(row['status'] in ('running', 'queued') for row in store.list()):
        raise ValueError('Finish or pause processing and stop the app before resetting.')
    with store.connect() as db:
        counts = {table: db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] for table in ('jobs', 'assets', 'cache')}
    backup.parent.mkdir(parents=True, exist_ok=True)
    expected = {}
    with tarfile.open(backup, 'w:gz') as archive:
        for path in sorted(data.rglob('*')):
            if path.is_symlink():
                raise ValueError('Unexpected linked file in local data. Nothing was cleared.')
            if path.is_file():
                relative = path.relative_to(data).as_posix()
                expected[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
                archive.add(path, arcname=relative, recursive=False)
    with tarfile.open(backup, 'r:gz') as archive:
        actual = {m.name: hashlib.sha256(archive.extractfile(m).read()).hexdigest() for m in archive.getmembers() if m.isfile()}
    if not expected or actual != expected:
        raise ValueError('Backup verification failed. Nothing was cleared.')
    # Delete only immediate children of this verified application data directory.
    for path in data.iterdir():
        if path.is_symlink() or path.resolve().parent != data:
            raise ValueError('Unsafe local data path. Reset stopped.')
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    report = {'verified_backup_files': len(expected), 'cleared': counts, 'models_and_original_photos': 'untouched'}
    backup.with_suffix('.report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', required=True)
    parser.add_argument('--backup', required=True)
    args = parser.parse_args()
    print(json.dumps(reset(args.data, args.backup)))
