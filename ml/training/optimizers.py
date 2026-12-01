"""Optimizer choices for fine-tuning on an 8 GB GPU."""

from typing import Any, Iterable

import torch


def frozen_embedding_adamw(params: Iterable[torch.nn.Parameter], lr: float, **kwargs: Any) -> torch.optim.AdamW:
    """
    Full-precision AdamW with the token embedding (the largest 2-D weight) frozen.

    8-bit AdamW diverges to NaN on Qwen2.5-0.5B, and full AdamW over every weight
    does not fit in 8 GB. Freezing the embedding frees about 1.6 GB.
    """
    params = list(params)
    max((p for p in params if p.ndim == 2), key=lambda p: p.numel()).requires_grad_(False)
    return torch.optim.AdamW(params, lr=lr, foreach=False, **kwargs)
