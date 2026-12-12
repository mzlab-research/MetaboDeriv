# -*- coding: utf-8 -*-
"""向量后端：阿里云百炼 Embedding API 封装。

模仿 sentence_transformers.SentenceTransformer 的 `encode()` 接口，
这样 `embedding_utils.embed_texts()` 可以无差别调用。
"""

from __future__ import annotations

import os
from typing import Any, List, Sequence

import numpy as np

DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
_KEY_ENVS = ("DASHSCOPE_API_KEY", "ALIYUN_API_KEY", "BAILIAN_API_KEY")

# DashScope Embedding 单次最多 10 行（text-embedding-v3/v4）
MAX_BATCH = 10


class ApiEmbeddingBackend:
    """阿里云百炼 text-embedding-v3/v4。"""

    def __init__(self, model: str = "text-embedding-v4", api_key: str = "", dimension: int | None = None):
        self.model = model
        self.api_key = api_key or self._find_key()
        self.dimension = dimension
        if not self.api_key:
            raise RuntimeError(
                "缺少阿里云 API Key。请设置环境变量 DASHSCOPE_API_KEY。\n"
                'PowerShell: $env:DASHSCOPE_API_KEY="sk-..."'
            )

    @staticmethod
    def _find_key() -> str:
        for name in _KEY_ENVS:
            v = os.environ.get(name)
            if v:
                return v
        return ""

    def encode(
        self,
        sentences: Sequence[str],
        batch_size: int = 8,
        convert_to_numpy: bool = True,
        normalize_embeddings: bool = True,
        show_progress_bar: bool = False,
        **kwargs: Any,
    ) -> np.ndarray:
        from openai import OpenAI

        client = OpenAI(api_key=self.api_key, base_url=DASHSCOPE_BASE_URL)
        texts: List[str] = ["" if s is None else str(s) for s in sentences]

        vectors: List[List[float]] = []
        step = min(batch_size or MAX_BATCH, MAX_BATCH)
        for start in range(0, len(texts), step):
            chunk = texts[start : start + step]
            params: dict = {"model": self.model, "input": chunk, "encoding_format": "float"}
            if self.dimension:
                params["dimensions"] = self.dimension
            resp = client.embeddings.create(**params)
            vectors.extend([d.embedding for d in resp.data])

        arr = np.asarray(vectors, dtype=np.float32)
        if normalize_embeddings and arr.size:
            norms = np.linalg.norm(arr, axis=1, keepdims=True)
            norms = np.where(norms == 0, 1.0, norms)
            arr = arr / norms
        return arr if convert_to_numpy else arr.tolist()