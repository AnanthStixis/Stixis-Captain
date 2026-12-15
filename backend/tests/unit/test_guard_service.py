"""The guard service in deploy/guard speaks the contract HttpGuardClient expects."""

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

SERVER = Path(__file__).parents[3] / "deploy" / "guard" / "server.py"


class Fake:
    def injection(self, text: str) -> float:
        if text == "long":
            raise ValueError("text too long for the guard model")
        return 0.9


def test_classify_contract_and_refusal_of_text_it_cannot_score() -> None:
    spec = importlib.util.spec_from_file_location("guard_server", SERVER)
    assert spec and spec.loader
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    client = TestClient(server.create_app(Fake()))

    r = client.post("/v1/classify", json={"text": "hello"})
    assert r.status_code == 200
    assert r.json() == {"injection": 0.9, "unsafe": 0.0, "model": server.NAME}
    assert client.post("/v1/classify", json={"text": "long"}).status_code == 413
