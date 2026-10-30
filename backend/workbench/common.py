import hashlib
import json
import time
from uuid import uuid4

from pydantic import BaseModel, ConfigDict


def new_id() -> str:
    return str(uuid4())


def now() -> float:
    return time.time()


def fingerprint(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
