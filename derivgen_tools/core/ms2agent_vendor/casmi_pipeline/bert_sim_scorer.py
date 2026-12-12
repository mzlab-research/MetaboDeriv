# -*- coding: utf-8 -*-
"""BERT-Sim 推理封装（MS2Agent 的 Matcher 核心组件）。

论文里的作用：
    判断「质谱检索签名」和「结构检索签名」是否来自同一个化合物。
    Matcher 最终分数 = α·余弦(embedding) + (1-α)·P(BERT-Sim)
    消融实验显示 BERT-Sim 把 Recall@1 从 0.012 拉到 0.590，是最关键的模块。

网络结构（对照仓库 src/bert_sim/model.py 的 ClassificationModel）：
    BertModel([CLS] 768d) → FCLayer: Dropout(推理时跳过) → Tanh → Linear(768→2) → Sigmoid
    输出两个概率 [label_1, label_0]，取 index 0（= "1"，即匹配）作为一致性概率。

用法：
    scorer = BertSimScorer("models/bert_sim")
    p = scorer.score(ms_summary_text, structure_summary_text)   # 0~1
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

import torch
import torch.nn as nn


class _FCLayer(nn.Module):
    """复刻仓库 src/bert_sim/model.py 里的 FCLayer（推理态）。"""

    def __init__(self, input_dim: int, output_dim: int):
        super().__init__()
        self.linear = nn.Linear(input_dim, output_dim)
        self.tanh = nn.Tanh()
        self.sigmoid = nn.Sigmoid()

    def forward(self, x):  # noqa: D102
        x = self.tanh(x)
        x = self.linear(x)
        return self.sigmoid(x)


def _strip_header(text: str, analysis_type: str, record_id: str) -> str:
    """复刻仓库 src/bert_sim/predict.py 的 read_jsonl()：

    训练时把签名文本的前两行（analysis_type / record_id）删掉再喂给模型，
    所以推理时必须做同样处理，否则分布对不上、分数没有区分度。
    """
    head = f"analysis_type: {analysis_type}\nrecord_id: {record_id}\n"
    return text.replace(head, "")


class BertSimScorer:
    """加载 BERT-Sim 并对外提供 score() / score_batch()。"""

    def __init__(self, model_dir: str | Path, device: str | None = None, max_length: int = 512):
        from transformers import BertModel, BertTokenizer

        self.model_dir = Path(model_dir)
        weight = self.model_dir / "model.safetensors"
        if not weight.exists():
            raise FileNotFoundError(f"未找到 BERT-Sim 权重: {weight}")

        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.max_length = max_length

        self.tokenizer = BertTokenizer.from_pretrained(str(self.model_dir))

        self.encoder = BertModel.from_pretrained(
            str(self.model_dir), add_pooling_layer=False
        ).to(self.device)

        hidden = self.encoder.config.hidden_size
        self.fc = _FCLayer(hidden, 2).to(self.device)

        self._load_head(weight)
        self.encoder.eval()
        self.fc.eval()

    def _load_head(self, weight_path: Path) -> None:
        """把 fc.* 权重装进 self.fc（BertModel 里没有这个头）。"""
        from safetensors.torch import load_file

        state = load_file(str(weight_path))
        head = {k[len("fc.") :]: v for k, v in state.items() if k.startswith("fc.")}
        if not head:
            raise RuntimeError("权重里没有 fc.* 分类头，无法复现 BERT-Sim 打分")
        missing, unexpected = self.fc.load_state_dict(head, strict=False)
        if missing:
            raise RuntimeError(f"分类头权重缺失: {missing}")

    def _encode_pair(self, text_a: str, text_b: str) -> dict:
        """复刻 utils.trans_data() 的拼接方式。

        原实现：分别 tokenize，各自去掉末尾 [SEP]，再拼 [CLS]a[SEP] + [CLS]b[SEP]，
        token_type_ids 全部为 1，attention_mask 真实 token 为 1。
        """
        ids_a = self.tokenizer(text_a, add_special_tokens=True)["input_ids"]
        ids_b = self.tokenizer(text_b, add_special_tokens=True)["input_ids"]

        # 超长时轮流从较长一侧裁剪（对应 utils.trans_data 的 while 循环）
        max_len = self.max_length - 2
        while len(ids_a) + len(ids_b) > max_len:
            if len(ids_a) > len(ids_b):
                ids_a.pop(-2) if len(ids_a) > 2 else ids_a.pop()
            else:
                ids_b.pop(-2) if len(ids_b) > 2 else ids_b.pop()

        input_ids = ids_a + ids_b
        attention_mask = [1] * len(input_ids)
        token_type_ids = [1] * len(input_ids)
        return {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "token_type_ids": token_type_ids,
        }

    @torch.no_grad()
    def score_batch(
        self,
        ms_texts: Sequence[str],
        structure_texts: Sequence[str],
        record_ids: Sequence[str] | None = None,
    ) -> list[float]:
        """成对打分。两个序列等长，返回每个 pair 的匹配概率。"""
        if len(ms_texts) != len(structure_texts):
            raise ValueError("ms_texts 与 structure_texts 长度必须一致")

        n = len(ms_texts)
        rids = list(record_ids) if record_ids else [""] * n

        scores: list[float] = []
        batch = 8
        for start in range(0, n, batch):
            rows = []
            for i in range(start, min(start + batch, n)):
                ta = _strip_header(ms_texts[i], "ms_retrieval_signature", rids[i])
                tb = _strip_header(structure_texts[i], "structure_retrieval_signature", rids[i])
                rows.append(self._encode_pair(ta, tb))

            pad_id = self.tokenizer.pad_token_id or 0
            width = max(len(r["input_ids"]) for r in rows)
            input_ids, attn, ttype = [], [], []
            for r in rows:
                pad = width - len(r["input_ids"])
                input_ids.append(r["input_ids"] + [pad_id] * pad)
                attn.append(r["attention_mask"] + [0] * pad)
                ttype.append(r["token_type_ids"] + [0] * pad)

            enc = {
                "input_ids": torch.tensor(input_ids, device=self.device),
                "attention_mask": torch.tensor(attn, device=self.device),
                "token_type_ids": torch.tensor(ttype, device=self.device),
            }

            seq = self.encoder(**enc).last_hidden_state
            cls = seq[:, 0]
            probs = self.fc(cls)
            scores.extend(probs[:, 0].cpu().tolist())

        return scores

    def score(self, ms_text: str, structure_text: str, record_id: str = "") -> float:
        """单对打分。"""
        return self.score_batch([ms_text], [structure_text], [record_id])[0]

    def score_one_to_many(
        self,
        ms_text: str,
        structure_texts: Sequence[str],
        record_id: str = "",
    ) -> list[float]:
        """一个质谱对多个候选——Matcher 的实际用法。"""
        return self.score_batch(
            [ms_text] * len(structure_texts),
            list(structure_texts),
            [record_id] * len(structure_texts),
        )