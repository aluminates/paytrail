"""Stamp and signature detection on a POD photo (grounding-dino by default)."""

from __future__ import annotations

from paytrail.read.ocr import prepare_image
from paytrail.read.sie_client import SIEGateway


def stamp_and_signature(gateway: SIEGateway, data: bytes) -> tuple[float, float]:
    """Best detector score for each of (stamp, signature); 0.0 when none was found."""
    image = prepare_image(data) if gateway.live else data
    labels = gateway.k.model_options("detect")["labels"]
    stamp = signature = 0.0
    for obj in gateway.detect(image):
        label, score = str(obj.get("label", "")), float(obj.get("score", 0))
        if label == labels[0]:
            stamp = max(stamp, score)
        elif label == labels[1]:
            signature = max(signature, score)
    return stamp, signature
