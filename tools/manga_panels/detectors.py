"""Pluggable neural panel detectors (Magi and Manga109 YOLO).

All heavy ML imports (``torch``, ``transformers``, ``ultralytics``, ``numpy``) are lazy so
the rest of ``tools.manga_panels`` stays lightweight and testable without GPU packages.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from PIL import Image


@dataclass(frozen=True)
class RawPageDetection:
    """Detector output for one page in original pixel coordinates ``[x1, y1, x2, y2]``."""

    width: int
    height: int
    panels: list[list[float]]
    texts: list[list[float]]


class PanelDetector(Protocol):
    model_name: str

    def detect_batch(self, images: list[Image.Image]) -> list[RawPageDetection]: ...


class MagiDetector:
    """``ragavsachdeva/magi`` panel + speech-bubble detector (recommended on RTX 3070+)."""

    def __init__(
        self,
        *,
        model_id: str = "ragavsachdeva/magi",
        device: str = "auto",
        fp16: bool = True,
    ) -> None:
        import torch
        from transformers import AutoModel

        self._torch = torch
        if device == "auto":
            self._device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            self._device = device
        self._use_fp16 = bool(fp16 and self._device.startswith("cuda"))
        self.model_name = model_id

        self._model = AutoModel.from_pretrained(model_id, trust_remote_code=True)
        self._model = self._model.to(self._device).eval()

    def _run_model(self, np_images: list[Any]) -> list[dict[str, Any]]:
        torch = self._torch
        with torch.inference_mode():
            if self._use_fp16:
                with torch.amp.autocast("cuda", dtype=torch.float16):
                    return list(self._model.predict_detections_and_associations(np_images))
            return list(self._model.predict_detections_and_associations(np_images))

    def detect_batch(self, images: list[Image.Image]) -> list[RawPageDetection]:
        import numpy as np

        if not images:
            return []

        np_images = [np.array(img.convert("L").convert("RGB")) for img in images]
        try:
            raw_results = self._run_model(np_images)
        except self._torch.cuda.OutOfMemoryError:
            if len(np_images) == 1:
                raise
            # Retry one page at a time on oversized double-page spreads.
            self._torch.cuda.empty_cache()
            raw_results = []
            for single in np_images:
                raw_results.extend(self._run_model([single]))

        detections: list[RawPageDetection] = []
        for img, res in zip(images, raw_results, strict=True):
            panels = [[float(v) for v in box[:4]] for box in res.get("panels", [])]
            texts = [[float(v) for v in box[:4]] for box in res.get("texts", [])]
            detections.append(
                RawPageDetection(
                    width=img.width,
                    height=img.height,
                    panels=panels,
                    texts=texts,
                )
            )
        return detections


class YoloDetector:
    """Fast YOLO panel detector (``deepghs/manga109_yolo`` or any custom ``.pt`` weights)."""

    _PANEL_NAMES = frozenset({"frame", "panel", "comic panel", "comic_panel"})
    _TEXT_NAMES = frozenset({"text", "balloon", "bubble", "speech_bubble"})

    def __init__(
        self,
        *,
        weights: str = "deepghs/manga109_yolo:v2023.12.07_s_yv8/model.pt",
        device: str = "auto",
        conf: float = 0.25,
        imgsz: int = 1280,
    ) -> None:
        from pathlib import Path

        import torch
        from ultralytics import YOLO

        if device == "auto":
            self._device = "0" if torch.cuda.is_available() else "cpu"
        else:
            self._device = device
        self._conf = conf
        self._imgsz = imgsz
        self.model_name = weights

        if Path(weights).exists():
            resolved = weights
        elif ":" in weights:
            from huggingface_hub import hf_hub_download

            repo_id, filename = weights.split(":", 1)
            resolved = hf_hub_download(repo_id=repo_id, filename=filename)
        else:
            resolved = weights

        self._model = YOLO(resolved)

    def detect_batch(self, images: list[Image.Image]) -> list[RawPageDetection]:
        if not images:
            return []
        rgb_images = [img.convert("RGB") for img in images]
        results = self._model.predict(
            rgb_images,
            imgsz=self._imgsz,
            conf=self._conf,
            device=self._device,
            verbose=False,
        )
        detections: list[RawPageDetection] = []
        for img, res in zip(images, results, strict=True):
            names = res.names or {}
            panels: list[list[float]] = []
            texts: list[list[float]] = []
            if res.boxes is not None:
                xyxy = res.boxes.xyxy.cpu().tolist()
                classes = res.boxes.cls.cpu().tolist()
                for coords, cls_id in zip(xyxy, classes, strict=True):
                    label = str(names.get(int(cls_id), "")).strip().lower()
                    box = [float(v) for v in coords[:4]]
                    if label in self._PANEL_NAMES:
                        panels.append(box)
                    elif label in self._TEXT_NAMES:
                        texts.append(box)
            detections.append(
                RawPageDetection(
                    width=img.width,
                    height=img.height,
                    panels=panels,
                    texts=texts,
                )
            )
        return detections


def create_detector(
    backend: str,
    *,
    device: str = "auto",
    model_id: str | None = None,
    fp16: bool = True,
) -> PanelDetector:
    cleaned = backend.strip().lower()
    if cleaned == "magi":
        return MagiDetector(
            model_id=model_id or "ragavsachdeva/magi",
            device=device,
            fp16=fp16,
        )
    if cleaned == "yolo":
        return YoloDetector(
            weights=model_id or "deepghs/manga109_yolo:v2023.12.07_s_yv8/model.pt",
            device=device,
        )
    raise ValueError(f"Unknown backend {backend!r}; expected 'magi' or 'yolo'.")
