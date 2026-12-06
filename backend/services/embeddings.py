"""Encodage CPU local. Le repli lexical partage le même vocabulaire dans chaque comparaison."""

import os
from functools import lru_cache

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from backend.config import DATA

MODEL = "intfloat/multilingual-e5-small"
CACHE_TAG = b"E5SMALL1:"


def pack(vector):
    tag = CACHE_TAG if encoder() is not None else b"TFIDF:"
    return tag + vector.astype("float32").tobytes()


@lru_cache(maxsize=1)
def encoder():
    if os.environ.get("SEEK_TFIDF", os.environ.get("JOBFORGE_TFIDF")) == "1":
        return None
    try:
        from sentence_transformers import SentenceTransformer

        options = dict(device="cpu", cache_folder=str(DATA / "cache" / "models"))
        try:
            return SentenceTransformer(MODEL, local_files_only=True, **options)
        except (OSError, ValueError):
            return SentenceTransformer(MODEL, **options)
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


def similarities(query, passages):
    model = encoder()
    if model is not None:
        vectors = model.encode(
            ["query: " + query] + ["passage: " + p for p in passages],
            normalize_embeddings=True,
            show_progress_bar=False,
        )
    else:
        matrix = TfidfVectorizer(
            analyzer="char_wb",
            ngram_range=(2, 4),
            max_features=4096,
            strip_accents="unicode",
            dtype=np.float32,
        ).fit_transform([query or " "] + passages)
        vectors = matrix.toarray()
    return vectors[1:] @ vectors[0], vectors[1:]
