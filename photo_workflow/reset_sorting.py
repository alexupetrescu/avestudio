"""Back up the stopped local workspace before an explicitly requested sorting reset."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tarfile

from .recognition import MODEL, DEFAULT_THRESHOLD, DEFAULT_MARGIN
from .store import Store


def reset(data, backup):
    data, backup = Path(data).resolve(), Path(backup).resolve()
    if backup.is_relative_to(data) or backup.exists():
        raise ValueError('Choose a new backup file outside the workspace data folder.')
    store = Store(data)
    if any(j['status'] in ('running', 'queued') for j in store.list()):
        raise ValueError('The workspace must be idle and the web container stopped.')
    backup.parent.mkdir(parents=True, exist_ok=True)
    # The caller stops the container before this operation. Preserve DB/WAL and
    # every original/local portrait, preview and manifest together.
    paths = sorted(p for p in data.rglob('*') if p.is_file())
    expected = {}
    with tarfile.open(backup, 'w:gz') as archive:
        for path in paths:
            if path.is_symlink():
                raise ValueError('Unexpected linked file in workspace data.')
            relative = path.relative_to(data).as_posix()
            expected[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
            archive.add(path, arcname=relative, recursive=False)
    with tarfile.open(backup, 'r:gz') as archive:
        actual = {m.name: hashlib.sha256(archive.extractfile(m).read()).hexdigest() for m in archive.getmembers() if m.isfile()}
    if actual != expected:
        raise ValueError('Backup verification failed. Sorting was not reset.')
    counts = store.reset_sorting(MODEL, DEFAULT_THRESHOLD, DEFAULT_MARGIN)
    report = {'backup_files_verified': len(expected), 'cleared': counts, 'model': MODEL,
              'preserved': ['classrooms', 'children', 'package orders', 'reference portraits', 'original JPEGs']}
    backup.with_suffix(backup.suffix + '.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', required=True)
    parser.add_argument('--backup', required=True)
    args = parser.parse_args()
    print(json.dumps(reset(args.data, args.backup)))
