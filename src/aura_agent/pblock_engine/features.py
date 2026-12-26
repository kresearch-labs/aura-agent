"""features.py — how a text becomes the judge's input.

One definition, used by the trainer and by the judge at run time: a head can
only be asked with exactly the input it was trained on.
"""
from __future__ import annotations

import numpy as np


def structural_row(situation: str, framing: str, st: dict | None) -> list[float]:
    """Features a template declares: counts -> [chars/100, words/20];
    keywords -> one 0/1 per keyword."""
    st = st or {}
    low = (situation + " " + framing).lower()
    v: list[float] = []
    if st.get("counts", True):
        v.append(min(len(situation), 2000) / 100.0)
        v.append(min(len(situation.split()), 400) / 20.0)
    v.extend(1.0 if str(k).lower() in low else 0.0 for k in st.get("keywords") or [])
    return v


def head_input(emb, situation: str, st: dict | None, norm: dict | None) -> np.ndarray:
    """[embedding | normalised structural features], as in training."""
    e = np.asarray(emb, dtype=np.float32).ravel()
    s = np.asarray(structural_row(situation, "", st), dtype=np.float32)
    if norm and s.size:
        s = (s - np.asarray(norm["mu"], dtype=np.float32)) / np.asarray(norm["sd"], dtype=np.float32)
    return np.concatenate([e, s])
