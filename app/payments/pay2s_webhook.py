"""Pay2S dashboard transaction webhooks (not Collection Link IPN or OAuth hooks)."""

import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

HOOK_PATH = '/api/webhooks/pay2s'
TOPUP_REFERENCE_PATTERN = re.compile(
    r'(?<![A-Z0-9])BOT[A-Z0-9]{10}(?![A-Z0-9])',
    re.IGNORECASE | re.ASCII,
)


class Pay2STransaction(BaseModel):
    model_config = ConfigDict(extra='ignore')

    id: Annotated[str, Field(min_length=1, max_length=128)]
    gateway: Annotated[str, Field(min_length=1, max_length=100)]
    transactionNumber: Annotated[str, Field(min_length=1, max_length=200)]
    accountNumber: Annotated[str, Field(min_length=1, max_length=100)]
    content: Annotated[str, Field(max_length=4000)]
    transferType: Annotated[str, Field(min_length=1, max_length=16)]
    transferAmount: Annotated[int, Field(ge=1, le=9_000_000_000_000_000_000, strict=True)]
    checksum: Annotated[str | None, Field(max_length=256)] = None
    paymentCode: Annotated[str | None, Field(max_length=200)] = None

    @field_validator('id', mode='before')
    @classmethod
    def normalize_id(cls, value):
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise ValueError('Transaction ID must be a string or integer')
        return str(value)

    @field_validator('gateway', 'transferType')
    @classmethod
    def uppercase(cls, value: str) -> str:
        value = value.strip().upper()
        if not value:
            raise ValueError('Value must not be blank')
        return value

    @field_validator('id', 'transactionNumber', 'accountNumber')
    @classmethod
    def nonblank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Value must not be blank')
        return value

    def topup_reference(self) -> tuple[str | None, str | None]:
        def is_code(value: str) -> bool:
            suffix = value[3:]
            return any(char.isalpha() for char in suffix) and any(char.isdigit() for char in suffix)

        references = {
            value.upper()
            for value in TOPUP_REFERENCE_PATTERN.findall(self.content)
            if is_code(value)
        }
        if self.paymentCode:
            match = TOPUP_REFERENCE_PATTERN.fullmatch(self.paymentCode.strip())
            if match and is_code(match.group(0)):
                references.add(match.group(0).upper())
        if len(references) > 1:
            return None, 'ambiguous_reference'
        if not references:
            return None, 'missing_reference'
        return next(iter(references)), None


class Pay2SBatch(BaseModel):
    model_config = ConfigDict(extra='ignore')
    transactions: Annotated[list[Pay2STransaction], Field(min_length=1, max_length=100)]


def parse_payload(payload: object) -> Pay2SBatch:
    # Current technical docs use transactions[]. Older dashboard samples
    # send one transaction object directly; support both documented shapes.
    if isinstance(payload, dict) and 'transactions' not in payload and 'id' in payload:
        return Pay2SBatch.model_validate({'transactions': [payload]})
    return Pay2SBatch.model_validate(payload)
