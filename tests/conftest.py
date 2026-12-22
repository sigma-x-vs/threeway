import json
from types import SimpleNamespace

import pytest

from threeway.dataset import build
from threeway.erp import Erp


@pytest.fixture(scope="session")
def data(tmp_path_factory):
    folder = tmp_path_factory.mktemp("data")
    build(folder)
    return folder


@pytest.fixture(scope="session")
def cases(data):
    return json.loads((data / "cases.json").read_text(encoding="utf-8"))


@pytest.fixture
def erp(data):
    return Erp.load(data / "erp.json")


@pytest.fixture
def pick(cases):
    return lambda scenario, layout="A": next(c for c in cases if c["scenario"] == scenario and c["layout"] == layout)


class FakeModel:
    """Plays back prepared replies in place of a real model."""

    name = "fake"

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def chat(self, **kwargs):
        self.seen.append(json.loads(json.dumps(kwargs)))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            return SimpleNamespace(content=reply, tool_calls=None)
        calls = [
            SimpleNamespace(id=f"c{i}", function=SimpleNamespace(name=n, arguments=json.dumps(a)))
            for i, (n, a) in enumerate(reply)
        ]
        return SimpleNamespace(content=None, tool_calls=calls)


@pytest.fixture
def fake():
    return FakeModel
