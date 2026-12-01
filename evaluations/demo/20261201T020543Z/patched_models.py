from typing import Any
from pydantic import model_validator
"""Consumer-side Pydantic models for the Acme billing API."""

from pydantic import BaseModel


class Invoice(BaseModel):
    id: str
    customer_email: str
    amount_cents: int
    currency: str
    paid: bool
    @model_validator(mode='before')
    @classmethod
    def _selfheal_normalize_drift(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        normalized: dict[str, Any] = dict(data)
        if 'amount_cents' in normalized and isinstance(normalized['amount_cents'], (str, float)) and not isinstance(normalized['amount_cents'], bool):
            try:
                normalized['amount_cents'] = int(normalized['amount_cents']) if isinstance(normalized['amount_cents'], str) and normalized['amount_cents'].strip().lstrip('+-').isdigit() else int(float(normalized['amount_cents']))
            except (ValueError, TypeError):
                pass
        return normalized
