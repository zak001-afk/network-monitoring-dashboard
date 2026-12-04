"""Input validation for data coming from the API."""
import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from .checks import valid_host

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    host: str = Field(min_length=1, max_length=253)
    check_type: Literal["ping", "tcp"] = "ping"
    port: Optional[int] = Field(default=None, ge=1, le=65535)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value or _CONTROL_CHARS.search(value):
            raise ValueError("name must not be empty or contain control characters")
        return value

    @field_validator("host")
    @classmethod
    def _check_host(cls, value: str) -> str:
        value = value.strip()
        if not valid_host(value):
            raise ValueError("host must be an IP address or a valid host name")
        return value

    @model_validator(mode="after")
    def _port_rules(self):
        if self.check_type == "tcp" and self.port is None:
            raise ValueError("port is required for tcp checks")
        if self.check_type == "ping":
            self.port = None
        return self


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ThresholdsIn(BaseModel):
    """Per-device warning limits. A value of null means "use the global default"."""
    latency_warn_ms: Optional[float] = Field(default=None, gt=0, le=60000)
    loss_warn_pct: Optional[float] = Field(default=None, ge=0, le=100)
