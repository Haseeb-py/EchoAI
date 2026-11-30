from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class UserOut(BaseModel):
    id: str
    name: str
    email: EmailStr
    role: str
    status: str

    class Config:
        from_attributes = True


class UserAdminCreate(BaseModel):
    name: str
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    role: Literal["agent", "supervisor", "admin"] = "agent"
    status: Literal["active", "inactive", "locked"] = "active"


class UserAdminUpdate(BaseModel):
    name: str | None = None
    email: EmailStr | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
    role: Literal["agent", "supervisor", "admin"] | None = None
    status: Literal["active", "inactive", "locked"] | None = None


class PasswordResetResponse(BaseModel):
    recovery_code: str
    expires_in_minutes: int
