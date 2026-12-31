"""Isolated CPU inference. Only the install step may download model files."""

import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
FILES = {
    "onnx/model_quint8_avx2.onnx": "b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21",
    "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
}
CACHE = Path(os.getenv("MODEL_DIR", ".model-cache"))


def assets(download=False):
    for name, expected in FILES.items():
        path = CACHE / Path(name).name
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            continue
        if not download:
            raise ValueError("Model unavailable or failed verification")
        import requests

        url = f"https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/{REVISION}/{name}"
        try:
            response = requests.get(url, timeout=(5, 30))
            response.raise_for_status()
        except requests.RequestException as exc:
            # Signed CDN redirects may include credentials. Never echo their URLs.
            status = exc.response.status_code if exc.response is not None else "network"
            raise RuntimeError(f"MiniLM asset unavailable ({name}, {status})") from None
        if hashlib.sha256(response.content).hexdigest() != expected:
            raise ValueError("Model checksum mismatch")
        CACHE.mkdir(parents=True, exist_ok=True)
        # A cancelled installation must never leave a partially written asset.
        with NamedTemporaryFile(dir=CACHE, delete=False) as handle:
            tmp = Path(handle.name)
            try:
                handle.write(response.content)
                handle.close()
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)


def infer(interests, documents, pairs, features=False):
    assets()
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(CACHE / "tokenizer.json"))
    tokenizer.enable_padding()
    tokenizer.enable_truncation(max_length=192)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    model = ort.InferenceSession(
        str(CACHE / "model_quint8_avx2.onnx"),
        options,
        providers=["CPUExecutionProvider"],
    )

    def encode(texts):
        ids = tokenizer.encode_batch(texts)
        inputs = {
            name: np.asarray([getattr(t, attr) for t in ids], dtype=np.int64)
            for name, attr in [
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            ]
        }
        tokens = model.run(None, inputs)[0]
        pooled = (tokens * inputs["attention_mask"][:, :, None]).sum(axis=1)
        return pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)

    # Even a profile with hundreds of phrases must fit a small runner.
    topics = np.concatenate(
        [encode(interests[i : i + 16]) for i in range(0, len(interests), 16)]
    )
    # Dynamic quantization uses the activation ranges of a batch. Keep
    # documents independent so cache misses and crawl order cannot shift scores.
    if features:
        rows = []
        for doc in documents:
            vectors = encode(doc)
            mean = vectors.mean(axis=0)
            mean = mean / max(float(np.linalg.norm(mean)), 1e-12)
            rows.append(mean.tolist() + [float((vectors @ topics.T).max())])
        return rows, []
    scores = [float((encode(doc) @ topics.T).max()) for doc in documents]
    similar = []
    for i, pair in enumerate(pairs):
        a, b = encode(pair)
        if a @ b >= 0.9:
            similar.append(i)
    return scores, similar


if __name__ == "__main__":
    if sys.argv[1:] == ["install"]:
        assets(download=True)
    else:
        print(json.dumps(infer(**json.load(sys.stdin)), allow_nan=False))
