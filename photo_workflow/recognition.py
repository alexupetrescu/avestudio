"""Public interface to the YuNet + SFace engine shared with the website."""
from .opencv_engine import (
    MODEL, FACE_CACHE_TAG, DEFAULT_THRESHOLD, DEFAULT_MARGIN, FaceEngine, suggestions, valid_embedding,
)
