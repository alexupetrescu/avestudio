"""Same embedding family as the website; loaded only after Run matching."""
from __future__ import annotations

import os

from .bundles import MODEL


class FaceEngine:
    model = MODEL

    def __init__(self, device='auto'):
        import torch
        from facenet_pytorch import MTCNN, InceptionResnetV1
        threads = max(1, int(os.environ.get('WORKFLOW_CPU_THREADS', '4')))
        torch.set_num_threads(threads)
        if device not in ('auto', 'cpu', 'cuda'):
            raise ValueError('Choose auto, CPU or CUDA.')
        if device == 'cuda' and not torch.cuda.is_available():
            raise ValueError('CUDA is not available in this container. Choose CPU or the GPU Compose profile.')
        self.device = 'cuda' if device == 'cuda' or (device == 'auto' and torch.cuda.is_available()) else 'cpu'
        self.torch = torch
        self.detector = MTCNN(keep_all=True, min_face_size=40, thresholds=[0.6, 0.7, 0.8],
                              post_process=True, device=self.device)
        self.embedder = InceptionResnetV1(pretrained='vggface2').eval().to(self.device)

    def faces(self, source):
        from PIL import Image, ImageOps
        with Image.open(source) as original:
            image = ImageOps.exif_transpose(original).convert('RGB')
        image.thumbnail((1600, 1600))
        boxes, probabilities = self.detector.detect(image)
        if boxes is None:
            return []
        tensors = self.detector.extract(image, boxes, None)
        if tensors is None:
            return []
        if tensors.dim() == 3:
            tensors = tensors.unsqueeze(0)
        with self.torch.inference_mode():
            vectors = self.embedder(tensors.to(self.device)).cpu().numpy()
        result = []
        for box, probability, vector in zip(boxes, probabilities, vectors):
            if probability is None or probability < 0.95:
                continue
            result.append({'box': [float(box[0] / image.width), float(box[1] / image.height),
                                   float(box[2] / image.width), float(box[3] / image.height)],
                           'embedding': [float(v) for v in vector]})
        return result


def suggestions(faces, references, threshold=0.9, margin=0.15):
    import numpy as np
    found, details = set(), []
    for face in faces:
        vector = np.asarray(face['embedding'], dtype=np.float32)
        scores = sorted((min(float(np.linalg.norm(vector - np.asarray(v, dtype=np.float32))) for v in vectors), child)
                        for child, vectors in references.items() if vectors)
        best = scores[0] if scores else None
        gap = scores[1][0] - best[0] if len(scores) > 1 else None
        accepted = bool(best and best[0] <= threshold and (gap is None or gap >= margin))
        if accepted:
            found.add(best[1])
        details.append({'box': face['box'], 'child_id': best[1] if best else None,
                        'distance': round(best[0], 4) if best else None,
                        'gap': round(gap, 4) if gap is not None else None, 'accepted': accepted})
    return sorted(found), details
