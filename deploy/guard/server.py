"""Guard model service: the endpoint behind CAPTAIN_GUARD_URLS.

    POST /v1/classify {"text": "..."} -> {"injection": 0..1, "unsafe": 0.0, "model": "..."}

Serves an open prompt-injection classifier from a local folder; nothing is downloaded or
sent anywhere at run time, and the text is never logged. The model judges injection only,
so `unsafe` is always 0: unsafe-content checks need a second model.

    GUARD_MODEL_DIR=<folder> python -m uvicorn server:app --port 8090
    python server.py download <folder>    # fetch the pinned model once
"""

import os
import sys
import threading

REPO = "protectai/deberta-v3-base-prompt-injection-v2"  # Apache-2.0
REVISION = "90c9989b1a342275dd0d1a95aad283c04e075671"
# Safetensors and tokenizer only: no pickled files, which can run code when loaded.
FILES = [
    "LICENSE",
    "added_tokens.json",
    "config.json",
    "model.safetensors",
    "special_tokens_map.json",
    "spm.model",
    "tokenizer.json",
    "tokenizer_config.json",
]
NAME = "deberta-v3-prompt-injection-v2"
MAX_TOKENS, OVERLAP, BATCH = 512, 64, 8
MAX_WINDOWS = 64  # about 28,000 tokens


def download(folder: str) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(REPO, revision=REVISION, allow_patterns=FILES, local_dir=folder)


class Classifier:
    def __init__(self, folder: str) -> None:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self._torch = torch
        self._tok = AutoTokenizer.from_pretrained(folder, local_files_only=True)
        self._model = AutoModelForSequenceClassification.from_pretrained(
            folder, local_files_only=True, use_safetensors=True
        ).eval()
        labels = {v.upper(): k for k, v in self._model.config.id2label.items()}
        self._bad = int(labels["INJECTION"])
        self._lock = threading.Lock()  # one inference at a time: it uses every core already

    def injection(self, text: str) -> float:
        """The highest score of any window, so an attack buried in a long text counts."""
        enc = self._tok(
            text,
            truncation=True,
            max_length=MAX_TOKENS,
            stride=OVERLAP,
            return_overflowing_tokens=True,
            padding=True,
            return_tensors="pt",
        )
        enc.pop("overflow_to_sample_mapping", None)
        n = enc["input_ids"].shape[0]
        if n > MAX_WINDOWS:
            # Never score part of a text and call it safe.
            raise ValueError("text too long for the guard model")
        best = 0.0
        with self._lock, self._torch.inference_mode():
            for i in range(0, n, BATCH):
                logits = self._model(**{k: v[i : i + BATCH] for k, v in enc.items()}).logits
                best = max(best, float(logits.softmax(-1)[:, self._bad].max()))
        return best


def create_app(classifier: Classifier):  # type: ignore[no-untyped-def]
    from fastapi import FastAPI, HTTPException
    from pydantic import BaseModel

    class Body(BaseModel):
        text: str

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "model": NAME}

    @app.post("/v1/classify")
    def classify(body: Body) -> dict[str, object]:
        try:
            score = classifier.injection(body.text)
        except ValueError as e:
            raise HTTPException(413, str(e)) from None
        return {"injection": score, "unsafe": 0.0, "model": NAME}

    return app


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "download":
        sys.exit("usage: python server.py download <folder>")
    download(sys.argv[2])
elif os.environ.get("GUARD_MODEL_DIR"):
    app = create_app(Classifier(os.environ["GUARD_MODEL_DIR"]))
