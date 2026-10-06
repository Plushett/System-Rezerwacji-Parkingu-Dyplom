from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Session:
    intent_type: str
    collected_params: dict
    pending_param: str | None
    required_params: list
    created_at: datetime
    pending_confirmation: dict | None = field(default=None)