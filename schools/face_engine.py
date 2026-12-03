"""Website adapter for the same pinned YuNet + SFace engine used by Photo Desk."""
from __future__ import annotations

from dataclasses import dataclass
import logging
import threading
import numpy as np
from django.conf import settings
from photo_workflow.opencv_engine import (
    MODEL, FACE_CACHE_TAG, DEFAULT_THRESHOLD, DEFAULT_MARGIN, FaceEngine, suggestions, valid_embedding,
)

logger = logging.getLogger(__name__)
_lock = threading.RLock()
_engine = None
_error = ''


def _load():
    global _engine
    with _lock:
        if _engine is None:
            _engine = FaceEngine('cpu')
        return _engine


def available():
    global _error
    try:
        _load()
        _error = ''
        return True
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        _error = str(exc)
        logger.warning('YuNet + SFace unavailable: %s', exc)
        return False


def unavailable_reason():
    return _error


@dataclass
class DetectedFace:
    box: tuple[float, float, float, float]
    prob: float
    embedding: np.ndarray
    usable: bool = True


def embed_faces(image):
    # OpenCV detector input size is mutable; serialize access to its singleton.
    with _lock:
        records = _load().faces(image)
    width, height = image.size
    return [DetectedFace(tuple(value * (width if index % 2 == 0 else height)
                               for index, value in enumerate(row['box'])),
                         row.get('quality', {}).get('detection_score', 0),
                         np.asarray(row['embedding'], dtype=np.float32), row.get('usable', True)) for row in records]


def reference_embeddings(image, allow_group=False):
    faces = embed_faces(image)
    if not allow_group and len(faces) != 1:
        return []
    return [face.embedding for face in faces if face.usable and valid_embedding(face.embedding.tolist())]


def embed_reference(image):
    vectors = reference_embeddings(image)
    return vectors[0] if vectors else None


@dataclass
class MatchResult:
    child_id: object
    distance: float
    runner_up: float


def match(embedding, references):
    # Never compare legacy 512-dimensional FaceNet vectors to SFace.
    vector = np.asarray(embedding).tolist()
    if not valid_embedding(vector):
        return None
    keys = {str(key): key for key in references}
    prepared = {str(key): [np.asarray(value).tolist() for value in values] for key, values in references.items()}
    accepted, details = suggestions([{'embedding': vector, 'box': [0, 0, 1, 1], 'usable': True}], prepared,
        threshold=float(getattr(settings, 'FACE_MATCH_THRESHOLD', DEFAULT_THRESHOLD)),
        margin=float(getattr(settings, 'FACE_MATCH_MARGIN', DEFAULT_MARGIN)))
    if not accepted:
        return None
    row = details[0]
    return MatchResult(keys[accepted[0]], row['distance'], row['distance'] + row['gap'] if row['gap'] is not None else float('inf'))


def confidence_from_distance(distance):
    threshold = float(getattr(settings, 'FACE_MATCH_THRESHOLD', DEFAULT_THRESHOLD))
    return round(max(0.0, min(1.0, 1.0 - distance / threshold)), 3)
