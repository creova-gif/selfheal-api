"""Eval fixture models for the labeled detection corpus (EXP-17/T18).

These mirror realistic third-party webhook payloads. The corpus in
``evaluations/detection_corpus.jsonl`` references them by name via
``EVAL_MODEL_REGISTRY``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class OrderEvent(BaseModel):
    model_config = ConfigDict(extra='ignore')

    id: str
    amount: int
    currency: str
    customer_email: str
    paid: bool
    status: Literal["pending", "paid", "refunded"]


class ShipmentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tracking_id: str
    carrier: str
    status: Literal["label_created", "in_transit", "out_for_delivery", "delivered"]
    eta: str | None = None
    weight_kg: float


EVAL_MODEL_REGISTRY: dict[str, type[BaseModel]] = {
    "OrderEvent": OrderEvent,
    "ShipmentUpdate": ShipmentUpdate,
}
