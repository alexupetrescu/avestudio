"""Local YuNet detection and SFace recognition, independent of Django and FaceNet."""
from __future__ import annotations

import math
import os
from contextlib import nullcontext
from pathlib import Path

MODEL = 'opencv-sface-2021dec-yunet-2023mar-aligned-original-128-v1'
EMBEDDING_SIZE = 128
DEFAULT_THRESHOLD = 0.85
DEFAULT_MARGIN = 0.12
DETECTION_SCORE = 0.90
FACE_CACHE_TAG = MODEL + ':detection-v2-score090'
DETECTION_EDGE = 2048
MIN_FACE_PIXELS = 64


def valid_embedding(vector):
    return (isinstance(vector, list) and len(vector) == EMBEDDING_SIZE
            and all(type(v) in (int, float) and math.isfinite(v) for v in vector)
            and 0.99 < sum(v * v for v in vector) ** 0.5 < 1.01)


class FaceEngine:
    model = MODEL
    device = 'cpu'

    def __init__(self, device='auto'):
        import cv2
        from .model_files import model_files
        if device not in ('auto', 'cpu'):
            raise ValueError('YuNet + SFace uses the local CPU. Choose Automatic or CPU.')
        cv2.setNumThreads(max(1, int(os.environ.get('WORKFLOW_CPU_THREADS', '4'))))
        default = Path(__file__).parent / '.models'
        detector, recognizer = model_files(os.environ.get('WORKFLOW_MODELS', default))
        self.cv = cv2
        self.detector = cv2.FaceDetectorYN.create(str(detector), '', (320, 320), DETECTION_SCORE, 0.3, 5000)
        self.embedder = cv2.FaceRecognizerSF.create(str(recognizer), '')

    def _detect(self, image):
        """Return landmarks in original pixel coordinates, preserving full-res crops."""
        cv = self.cv
        height, width = image.shape[:2]
        scale = min(1.0, DETECTION_EDGE / max(width, height))
        sample = cv.resize(image, (round(width * scale), round(height * scale))) if scale < 1 else image
        self.detector.setInputSize((sample.shape[1], sample.shape[0]))
        _, faces = self.detector.detect(sample)
        if faces is None:
            return []
        result = []
        for detected in faces:
            face = detected.copy()
            face[[0, 2, 4, 6, 8, 10, 12]] *= width / sample.shape[1]
            face[[1, 3, 5, 7, 9, 11, 13]] *= height / sample.shape[0]
            result.append(face)
        return result

    def faces(self, source):
        import numpy as np
        from PIL import Image, ImageOps
        cv = self.cv
        with (nullcontext(source) if isinstance(source, Image.Image) else Image.open(source)) as original:
            image = cv.cvtColor(np.asarray(ImageOps.exif_transpose(original).convert('RGB')), cv.COLOR_RGB2BGR)
        height, width = image.shape[:2]
        result = []
        for face in self._detect(image):
            x, y, w, h = [float(v) for v in face[:4]]
            eyes = float(np.linalg.norm(face[4:6] - face[6:8]))
            aligned = self.embedder.alignCrop(image, face)
            sharpness = float(cv.Laplacian(cv.cvtColor(aligned, cv.COLOR_BGR2GRAY), cv.CV_64F).var())
            issues = []
            if min(w, h) < MIN_FACE_PIXELS or eyes < 16:
                issues.append('Face is too small in the original image; choose a closer portrait.')
            if sharpness < 10:
                issues.append('Face detail is too soft; choose a sharper portrait.')
            vector = np.asarray(self.embedder.feature(aligned), dtype=np.float32).reshape(-1)
            length = float(np.linalg.norm(vector))
            embedding = (vector / length).tolist() if math.isfinite(length) and length > 0 else []
            if not valid_embedding(embedding):
                issues.append('Recognition features are invalid.')
            result.append({'box': [max(0.0, x / width), max(0.0, y / height),
                                   min(1.0, (x + w) / width), min(1.0, (y + h) / height)],
                           'embedding': embedding, 'usable': not issues,
                           'quality': {'width_px': round(w), 'height_px': round(h), 'eye_distance_px': round(eyes, 1),
                                       'sharpness': round(sharpness, 1), 'detection_score': round(float(face[14]), 4),
                                       'issues': issues}})
        return result


def suggestions(faces, references, threshold=DEFAULT_THRESHOLD, margin=DEFAULT_MARGIN, people=None):
    import numpy as np
    found, details = set(), []
    for face in faces:
        vector = np.asarray(face['embedding'], dtype=np.float32)
        if not valid_embedding(face['embedding']):
            details.append({'box': face['box'], 'child_id': None, 'distance': None, 'gap': None,
                            'accepted': False, 'reason': 'Invalid recognition features.', 'candidates': []})
            continue
        scores = sorted((min(float(np.linalg.norm(vector - np.asarray(v, dtype=np.float32))) for v in vectors if valid_embedding(v)), child)
                        for child, vectors in references.items() if any(valid_embedding(v) for v in vectors))
        best = scores[0] if scores else None
        gap = scores[1][0] - best[0] if len(scores) > 1 else None
        accepted = bool(face.get('usable', True) and best and best[0] <= threshold and (gap is None or gap >= margin))
        if accepted:
            found.add(best[1])
        reason = ('; '.join(face.get('quality', {}).get('issues', [])) if not face.get('usable', True)
                  else 'No enrolled reference.' if not best else 'Below the required similarity.' if best[0] > threshold
                  else 'Too close to another child.' if gap is not None and gap < margin else 'Passed current matching settings.')
        details.append({'box': face['box'], 'child_id': best[1] if best else None,
                        'distance': round(best[0], 4) if best else None,
                        'gap': round(gap, 4) if gap is not None else None, 'accepted': accepted,
                        'reason': reason, 'quality': face.get('quality', {}),
                        'candidates': [{'child_id': child, 'distance': round(distance, 4)} for distance, child in scores[:3]]})
        if accepted and people and best[1] in people:
            identities = sorted((min(float(np.linalg.norm(vector - np.asarray(value, dtype=np.float32))) for value in values), person)
                                for person, values in people[best[1]].items() if values)
            if identities and identities[0][0] <= threshold and (len(identities) == 1 or identities[1][0] - identities[0][0] >= margin):
                details[-1]['person_id'] = identities[0][1]
    return sorted(found), details
