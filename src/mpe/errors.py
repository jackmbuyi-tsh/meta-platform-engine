"""Errors carry a list of details, like Salesforce: one save can fail for several reasons at once."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ErrorDetail:
    code: str
    message: str
    fields: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict:
        return {"errorCode": self.code, "message": self.message, "fields": list(self.fields)}


class PlatformError(Exception):
    status_code = 400

    def __init__(self, errors: list[ErrorDetail] | ErrorDetail) -> None:
        self.errors = [errors] if isinstance(errors, ErrorDetail) else list(errors)
        super().__init__("; ".join(f"{e.code}: {e.message}" for e in self.errors))

    @classmethod
    def one(cls, code: str, message: str, *fields: str) -> "PlatformError":
        return cls(ErrorDetail(code, message, tuple(fields)))


class MetadataError(PlatformError):
    pass


class RecordError(PlatformError):
    pass


class NotFoundError(PlatformError):
    status_code = 404
