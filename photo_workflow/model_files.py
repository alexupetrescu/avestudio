"""Provision pinned OpenCV models at build time; runtime verification is offline."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import tempfile
import urllib.request

COMMIT = '48b10fa505aeb51fbd127fc60a5c660040e823b7'
FILES = (
    ('face_detection_yunet_2023mar.onnx', 'face_detection_yunet', 232589,
     '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'),
    ('face_recognition_sface_2021dec.onnx', 'face_recognition_sface', 38696353,
     '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79'),
    ('YuNet-LICENSE.txt', 'face_detection_yunet', 1085,
     'c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958'),
    ('SFace-LICENSE.txt', 'face_recognition_sface', 11358,
     'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30'),
)


def verified(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest() == digest


def model_files(directory, download=False):
    directory = Path(directory)
    if download:
        directory.mkdir(parents=True, exist_ok=True)
    for name, folder, size, digest in FILES:
        path = directory / name
        if verified(path, size, digest):
            if download:
                path.chmod(0o644)
            continue
        if not download:
            raise ValueError(f'Model or licence verification failed: {name}. Rebuild Photo Desk to restore the pinned files.')
        licence = name.endswith('.txt')
        host = 'raw.githubusercontent.com' if licence else 'media.githubusercontent.com/media'
        remote = 'LICENSE' if licence else name
        url = f'https://{host}/opencv/opencv_zoo/{COMMIT}/models/{folder}/{remote}'
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as target:
                temporary = Path(target.name)
                with urllib.request.urlopen(url, timeout=60) as response:
                    copied = 0
                    while block := response.read(1024 * 1024):
                        copied += len(block)
                        if copied > size:
                            raise ValueError('Model download exceeded the expected size.')
                        target.write(block)
            if not verified(temporary, size, digest):
                raise ValueError(f'Model download checksum failed: {name}')
            temporary.chmod(0o644)
            temporary.replace(path)
        finally:
            if temporary and temporary.exists():
                temporary.unlink()
    return directory / FILES[0][0], directory / FILES[1][0]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory')
    parser.add_argument('--verify-only', action='store_true')
    args = parser.parse_args()
    model_files(args.directory, download=not args.verify_only)
    print('Pinned YuNet, SFace and licence files verified.')
