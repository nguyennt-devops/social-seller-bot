"""Validated request bodies for the administration API."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.inventory.formats import DEFAULT_PRODUCT_FORMAT


class NewProduct(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default='', max_length=1000)
    price: int = Field(ge=1, le=10_000_000, strict=True)
    format: str = DEFAULT_PRODUCT_FORMAT
    product_type: str = Field(default='default', min_length=1, max_length=80)


class ProductChanges(BaseModel):
    model_config = ConfigDict(extra='forbid')
    price: int = Field(ge=1, le=10_000_000, strict=True)
    active: bool
    format: str
    product_type: str = Field(min_length=1, max_length=80)


class TopupDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    approve: bool = Field(strict=True)


class IssueResolution(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    action: Literal['credit', 'dismiss']
    reference: str = Field(default='', max_length=64)
    note: str = Field(min_length=3, max_length=500)


class PaymentSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    usdt_vnd_rate: int = Field(ge=1000, le=1_000_000, strict=True)
    usdt_bep20_wallet: str = Field(default='', max_length=64)
    usdt_bep20_enabled: bool = Field(strict=True)


class BankSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    bank_name: str = Field(max_length=100)
    bank_account: str = Field(max_length=40, pattern=r'^[A-Za-z0-9]*$')
    bank_owner: str = Field(max_length=100)
    pay2s_gateway: str = Field(max_length=30, pattern=r'^[A-Za-z0-9]*$')
    bank_topups_enabled: bool = Field(strict=True)


class NewAnnouncement(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    text: str = Field(default='', max_length=12000)
    image_data_url: str | None = Field(default=None, max_length=12 * 1024 * 1024)

    @field_validator('text')
    @classmethod
    def valid_text(cls, value: str) -> str:
        try:
            value.encode('utf-8')
        except UnicodeEncodeError as error:
            raise ValueError('Invalid Unicode text') from error
        if any(ord(character) < 32 and character not in '\n\r\t' for character in value):
            raise ValueError('Unsupported control character')
        return value
