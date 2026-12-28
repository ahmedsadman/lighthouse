from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

MIN_PASSWORD_LENGTH = 8


def _normalize_email(value: str) -> str:
    value = value.strip().lower()
    local, sep, domain = value.partition("@")
    if not sep or not local or "." not in domain or "@" in domain or " " in value:
        raise ValueError("invalid email address")
    return value


Email = Annotated[str, StringConstraints(max_length=254), AfterValidator(_normalize_email)]


class RegisterIn(BaseModel):
    email: Email
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=256)


class LoginIn(BaseModel):
    email: Email
    password: str = Field(max_length=256)


class StatusOut(BaseModel):
    status: str
