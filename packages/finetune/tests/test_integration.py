"""Integration with Cogerra's model layer: the server config binding works."""

from __future__ import annotations

import pytest

pytest.importorskip("cogerra")

from cogerra import models  # noqa: E402
from cogerra_finetune import ModelServer  # noqa: E402
from test_serving import fake_command  # noqa: E402


def test_served_model_binding_works_in_cogerra_models(tmp_path):
    with ModelServer(
        "fake", runtime="custom", command=fake_command("LOG-SHIP"),
        log_path=tmp_path / "srv.log", timeout=10,
    ) as server:
        binding = server.config("routing-tuned")
        assert binding == {"models": {"routing-tuned": server.binding()}}
        model = models.make("routing-tuned", config=binding)
        reply = model.complete([{"role": "user", "content": "Where is my order?"}])
        text = getattr(reply, "text", reply)
        assert text == "LOG-SHIP"
