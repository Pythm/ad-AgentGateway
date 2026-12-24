"""Configuration of the agent gateway.

    @Pythm / https://github.com/Pythm
"""
from __future__ import annotations

from typing import Any, List
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

# `options:` the app understands. Anything else is logged as a WARNING.
KNOWN_OPTIONS = frozenset({'dry_run'})


class AgentGatewayConfig(BaseModel):
    """ Validated view of the arguments in apps.yaml. Unknown keys (`module`, `class`, `log`, ...) are ignored. """
    model_config = ConfigDict(extra='ignore')

    url: str
    api_key: str | None = Field(default=None, repr=False)
    model: str = Field(min_length=1)
    timeout_minutes: float = Field(default=15, ge=1, le=18)     # callers can give up at 20 minutes
    max_concurrent: int = Field(default=2, ge=1, le=4)          # each call holds one of AppDaemon's worker threads
    max_requests_per_day: int = Field(default=50, ge=1)
    notify_app: str | None = None
    notify_receiver: List[str] = Field(default_factory=list)
    HASS_namespace: str = 'default'
    options: List[str] = Field(default_factory=list)

    @field_validator('notify_receiver', 'options', mode='before')
    @classmethod
    def _as_list(cls, value: Any) -> Any:
        if value is None:
            return []
        return [value] if isinstance(value, str) else value

    @field_validator('url')
    @classmethod
    def _check_url(cls, value: str) -> str:
        value = value.strip().rstrip('/')
        parts = urlsplit(value)
        parts.port      # raises ValueError for a port that is not a number
        if parts.scheme not in ('http', 'https') or not parts.hostname:
            raise ValueError("must start with http:// or https:// and a host")
        if parts.username is not None or parts.query or parts.fragment:
            raise ValueError("must not have a user name, a query or a fragment")
        if not parts.path.endswith('/v1'):
            raise ValueError("must end with /v1")
        return value

    @field_validator('api_key')
    @classmethod
    def _check_api_key(cls, value: str | None) -> str | None:
        value = (value or '').strip()
        if not value:
            return None
        if not all('!' <= character <= '~' for character in value):
            raise ValueError("must not have spaces, line breaks or special characters")
        return value

    @property
    def dry_run(self) -> bool:
        return 'dry_run' in self.options


def describe_errors(error: ValidationError) -> str:
    """ The keys with an error and what is wrong. Never the values: one of them can be the API key. """
    return '; '.join(
        f"{'.'.join(str(part) for part in e['loc'])}: {e['msg'].removeprefix('Value error, ')}"
        for e in error.errors(include_input=False, include_url=False)
    )
