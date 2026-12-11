from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from hshub.store import MemoryStore

FIXTURES = Path(__file__).parent / "fixtures"
TABLE = "hshub-test"


@pytest.fixture
def redstar_events() -> list[dict[str, Any]]:
    """24 real webhook payloads (3 corps, 13 runs) captured from a corp channel."""
    data: list[dict[str, Any]] = json.loads((FIXTURES / "redstar_events.json").read_text("utf-8"))
    return data


def _dynamo_store() -> Iterator[Any]:
    moto = pytest.importorskip("moto")
    import boto3

    from hshub.dynamo import DynamoStore

    with moto.mock_aws():
        client = boto3.client("dynamodb", region_name="us-west-2")
        attrs = ["PK", "SK", "GSI1PK", "GSI1SK", "GSI2PK", "GSI2SK"]
        client.create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": a, "AttributeType": "S"} for a in attrs],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": f"GSI{n}",
                    "Projection": {"ProjectionType": "ALL"},
                    "KeySchema": [
                        {"AttributeName": f"GSI{n}PK", "KeyType": "HASH"},
                        {"AttributeName": f"GSI{n}SK", "KeyType": "RANGE"},
                    ],
                }
                for n in (1, 2)
            ],
        )
        yield DynamoStore(TABLE, client)


@pytest.fixture(params=["memory", "dynamo"])
def store(request: pytest.FixtureRequest) -> Iterator[Any]:
    """Every contract test runs against both implementations (dynamo needs moto)."""
    if request.param == "memory":
        yield MemoryStore()
    else:
        yield from _dynamo_store()
