from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from selfheal_api.cli import main as cli_main
from selfheal_api.modelgen import (
    emit_pydantic,
    emit_zod,
    infer_object_schema,
    load_payload_samples,
)


def test_infer_scalars_and_optional() -> None:
    samples: list[dict[str, Any]] = [
        {"id": 1, "name": "a", "active": True, "score": 1.5},
        {"id": 2, "name": "b", "active": False},
        {"id": 3, "name": None, "extra": "x"},
    ]
    root = infer_object_schema(samples)
    src = emit_pydantic("Order", root)
    assert "class Order(BaseModel):" in src
    assert "id: int" in src
    assert "name: str | None = None" in src
    assert "active: bool" in src
    assert "score: float | None = None" in src
    assert "extra: str | None = None" in src


def test_infer_nested_object_and_list() -> None:
    samples = [
        {
            "order_id": 1,
            "customer": {"email": "a@b.c", "vip": True},
            "items": [{"sku": "x", "qty": 2}, {"sku": "y", "qty": 1}],
        },
        {
            "order_id": 2,
            "customer": {"email": "d@e.f"},
            "items": [],
        },
    ]
    root = infer_object_schema(samples)
    src = emit_pydantic("Order", root)
    assert "class NestedModel1(BaseModel):" in src
    assert "email: str" in src
    assert "vip: bool | None = None" in src
    assert "class NestedModel2(BaseModel):" in src
    assert "sku: str" in src
    assert "qty: int" in src
    assert "items: list[NestedModel2]" in src
    # customer.vip missing in sample 2 -> optional (covered above)
    # items empty list in sample 2 still fine


def test_infer_list_of_scalars_and_empty() -> None:
    samples = [{"tags": ["a", "b"], "nums": [1, 2.5], "nothing": []}]
    root = infer_object_schema(samples)
    src = emit_pydantic("M", root)
    assert "tags: list[str]" in src
    assert "nums: list[int | float]" in src or "nums: list[float | int]" in src
    assert "nothing: list[Any]" in src


def test_zod_emit() -> None:
    samples = [{"id": 1, "name": "x", "ok": True, "when": "2026-01-01T00:00:00Z"}]
    root = infer_object_schema(samples)
    zsrc = emit_zod("Order", root)
    assert 'import { z } from "zod"' in zsrc
    assert "export const OrderSchema = z.object" in zsrc
    assert "z.number().int()" in zsrc
    assert "z.boolean()" in zsrc
    assert "z.string().datetime()" in zsrc
    assert "export type Order" in zsrc


def test_load_samples_file_and_dir(tmp_path: Path) -> None:
    f = tmp_path / "sample.json"
    f.write_text(json.dumps({"a": 1}))
    assert load_payload_samples(f) == [{"a": 1}]

    d = tmp_path / "corpus"
    d.mkdir()
    (d / "one.json").write_text(json.dumps([{"a": 1}, {"a": 2}]))
    (d / "two.json").write_text(json.dumps({"a": 3, "b": "x"}))
    samples = load_payload_samples(d)
    assert len(samples) == 3


def test_cli_models_init_pydantic(tmp_path: Path, capsys: Any) -> None:
    payload = tmp_path / "order.json"
    payload.write_text(json.dumps({"id": 7, "total": 9.99, "paid": False}))
    out = tmp_path / "models.py"
    rc = cli_main(
        [
            "models",
            "init",
            "--payload",
            str(payload),
            "--name",
            "Order",
            "--out",
            str(out),
        ]
    )
    assert rc == 0
    src = out.read_text()
    assert "class Order(BaseModel):" in src
    assert "id: int" in src


def test_cli_models_init_zod_stdout(tmp_path: Path, capsys: Any) -> None:
    payload = tmp_path / "order.json"
    payload.write_text(json.dumps({"id": 7}))
    rc = cli_main(
        ["models", "init", "--payload", str(payload), "--name", "Order", "--format", "zod"]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "OrderSchema" in out
    assert "zod" in out


def test_cli_models_init_missing_payload(tmp_path: Path, capsys: Any) -> None:
    rc = cli_main(
        ["models", "init", "--payload", str(tmp_path / "nope.json"), "--name", "X"]
    )
    assert rc == 2
    assert "error" in capsys.readouterr().err
