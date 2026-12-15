"""Local embeddings without a model download.

`HashedEmbedder` is a real 384-dimensional vector space: character trigrams
(with word boundaries) are hashed into dimensions with signed weights and the
vector is L2-normalised. Near-duplicates and shared vocabulary score high;
unrelated text scores near zero. When ONNX MiniLM is installed, `OnnxEmbedder`
replaces it with the transformer's vectors — same interface, better recall.
"""

from __future__ import annotations

import array
import hashlib
import math
import re
import unicodedata
from typing import Protocol

DIM = 384
_TOKEN = re.compile(r"[\w]+", re.UNICODE)


def _trigrams(token: str):
    padded = f"^{token}$"
    if len(padded) <= 3:
        yield padded
        return
    for i in range(len(padded) - 2):
        yield padded[i : i + 3]


def hashed_embedding(text: str, dim: int = DIM) -> list[float]:
    vec = [0.0] * dim
    normalised = unicodedata.normalize("NFKC", text or "").lower()
    for token in _TOKEN.findall(normalised):
        for gram in _trigrams(token):
            digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "little")
            index = value % dim
            sign = 1.0 if (value >> 63) & 1 else -1.0
            vec[index] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        return vec
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=False))


def pack(vector: list[float]) -> bytes:
    return array.array("f", vector).tobytes()


def unpack(blob: bytes) -> list[float]:
    arr = array.array("f")
    arr.frombytes(blob)
    return list(arr)


class Embedder(Protocol):
    dim: int

    def embed(self, text: str) -> list[float]: ...


class HashedEmbedder:
    dim = DIM

    def embed(self, text: str) -> list[float]:
        return hashed_embedding(text, self.dim)


class OnnxEmbedder:
    """all-MiniLM-L6-v2 through onnxruntime + tokenizers, loaded lazily."""

    dim = DIM

    def __init__(self, model_path: str, tokenizer_path: str) -> None:
        self.model_path = model_path
        self.tokenizer_path = tokenizer_path
        self._session = None
        self._tokenizer = None

    @staticmethod
    def available(model_path: str) -> bool:
        if not model_path:
            return False
        try:
            import onnxruntime  # noqa: F401
            import tokenizers  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self):  # pragma: no cover - model path
        if self._session is not None:
            return
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self._np = np
        self._tokenizer = Tokenizer.from_file(self.tokenizer_path)
        self._session = ort.InferenceSession(self.model_path, providers=["CPUExecutionProvider"])

    def embed(self, text: str) -> list[float]:  # pragma: no cover - model path
        self._load()
        encoded = self._tokenizer.encode(text)  # type: ignore[attr-defined]
        ids = self._np.array([encoded.ids], dtype=self._np.int64)
        mask = self._np.array([encoded.attention_mask], dtype=self._np.int64)
        types = self._np.zeros_like(ids)
        outputs = self._session.run(None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": types})  # type: ignore[attr-defined]
        vec = outputs[0][0]
        norm = float(self._np.linalg.norm(vec))
        return (vec / norm).tolist() if norm else vec.tolist()


def make_embedder(model_path: str = "", tokenizer_path: str = "") -> Embedder:
    if OnnxEmbedder.available(model_path):
        return OnnxEmbedder(model_path, tokenizer_path)
    return HashedEmbedder()
