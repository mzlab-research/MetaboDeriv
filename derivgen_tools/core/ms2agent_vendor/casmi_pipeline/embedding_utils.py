from typing import Any, Dict, List, Sequence
import os
import numpy as np


_EMBED_CACHE: Dict[tuple, Any] = {}


def load_sentence_transformer(model_name: str):
    """加载向量模型。

    支持三种形式：
        1. 本地目录（如 ./models/Qwen3-Embedding-0.6B）
        2. HF 名字（如 Qwen/Qwen3-Embedding-0.6B）—— 走 hf-mirror 镜像
        3. "api:<model>" 前缀（如 api:text-embedding-v4）—— 走阿里云百炼 Embedding API
    """
    key = ("st", model_name)
    if key in _EMBED_CACHE:
        return _EMBED_CACHE[key]

    if model_name.startswith("api:"):
        from casmi_pipeline.embedding_backend import ApiEmbeddingBackend

        backend = ApiEmbeddingBackend(model_name[4:])
        _EMBED_CACHE[key] = backend
        return backend

    # 国内网络默认走镜像（用户没显式设置时）
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

    from sentence_transformers import SentenceTransformer

    backend = SentenceTransformer(model_name)
    _EMBED_CACHE[key] = backend
    return backend


def save_embeddings(path, matrix: Any) -> None:
    import numpy as np

    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, matrix)


def load_embeddings(path) -> Any:
    import numpy as np
    data = np.load(path, allow_pickle=False)
    return data


def cosine_similarity_matrix(embeddings: Any) -> Any:
    import numpy as np

    return np.matmul(embeddings, embeddings.T)


def rank_neighbors(
    record_ids: Sequence[str],
    similarity_matrix: Any,
    top_k: int,
) -> List[Dict[str, Any]]:
    import numpy as np

    neighbors: List[Dict[str, Any]] = []
    for idx, record_id in enumerate(record_ids):
        row = similarity_matrix[idx].copy()
        row[idx] = -1.0
        top_indices = np.argsort(-row)[:top_k]
        neighbors.append(
            {
                "record_id": record_id,
                "neighbors": [
                    {"record_id": record_ids[j], "score": float(row[j])}
                    for j in top_indices
                ],
            }
        )
    return neighbors


def embed_texts(
    embedding_model: str,
    ms_texts: Sequence[str],
    structure_texts: Sequence[str],
    combined_texts: Sequence[str],
    batch_size: int,
) -> Dict[str, Any]:
    model = load_sentence_transformer(embedding_model)
    ms_embeddings = model.encode(
        list(ms_texts),
        batch_size=batch_size,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=True,
    )
    structure_embeddings = model.encode(
        list(structure_texts),
        batch_size=batch_size,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=True,
    )
    if len(combined_texts) > 0:
        combined_embeddings = model.encode(
            list(combined_texts),
            batch_size=batch_size,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=True,
        )
    else:
        combined_embeddings = np.zeros((1, 1))

    return {
        "ms_embeddings": ms_embeddings,
        "structure_embeddings": structure_embeddings,
        "combined_embeddings": combined_embeddings,
    }

