"""DynamoStore transaction retry semantics (needs botocore; runs in CI)."""

from __future__ import annotations

from typing import Any

import pytest

botocore = pytest.importorskip("botocore")
pytest.importorskip("boto3")

from botocore.exceptions import ClientError  # noqa: E402

from hshub.dynamo import DynamoStore  # noqa: E402


def cancelled(*codes: str) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": "TransactionCanceledException", "Message": "x"},
            "CancellationReasons": [{"Code": c} for c in codes],
        },
        "TransactWriteItems",
    )


class FakeClient:
    def __init__(self, errors: list[ClientError]) -> None:
        self.errors, self.calls = errors, 0

    def transact_write_items(self, **_: Any) -> None:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)


def test_conflict_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("hshub.dynamo.time.sleep", lambda _s: None)
    c = FakeClient([cancelled("None", "TransactionConflict"), cancelled("TransactionConflict")])
    assert DynamoStore("t", c)._tx([{}]) is True
    assert c.calls == 3


def test_condition_failure_returns_false() -> None:
    c = FakeClient([cancelled("ConditionalCheckFailed", "None")])
    assert DynamoStore("t", c)._tx([{}]) is False and c.calls == 1


def test_persistent_conflict_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("hshub.dynamo.time.sleep", lambda _s: None)
    c = FakeClient([cancelled("TransactionConflict")] * 10)
    with pytest.raises(ClientError):
        DynamoStore("t", c)._tx([{}])
    assert c.calls == 4
