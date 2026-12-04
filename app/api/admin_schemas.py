"""Validated request bodies for the administration API."""

from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.inventory.formats import DEFAULT_PRODUCT_FORMAT


class NewProduct(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default='', max_length=1000)
    price: int = Field(ge=1, le=10_000_000, strict=True)
    format: str = DEFAULT_PRODUCT_FORMAT
    # product_type is not accepted from clients: new products always get the default type.


class ProductChanges(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str | None = Field(default=None, min_length=1, max_length=80)
    price: int | None = Field(default=None, ge=1, le=10_000_000, strict=True)
    active: bool | None = None
    format: str | None = None

    @model_validator(mode='after')
    def validate_changes(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, field) is None for field in self.model_fields_set
        ):
            raise ValueError('Provide at least one product field, with no null values')
        return self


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


class ExportInventoryRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    quantity: int | None = Field(default=None, ge=1, le=100_000, strict=True)
    remove: bool = Field(default=False, strict=True)


class DeleteInventoryKeysRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    keys: list[str] = Field(min_length=1, max_length=5000)


class BalanceAdjustment(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    action: Literal['credit', 'debit']
    amount: int = Field(ge=1, le=10_000_000, strict=True)
    note: str = Field(min_length=2, max_length=200)


class WarrantyRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    quantity: int = Field(strict=True, ge=1)


class NewAnnouncement(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    text: str = Field(default='', max_length=12000)
    bold_ranges: list[tuple[int, int]] = Field(default_factory=list, max_length=6000)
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
