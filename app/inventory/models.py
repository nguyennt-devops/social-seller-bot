from dataclasses import dataclass, fields


class InventoryError(ValueError):
    """Invalid inventory data, with no credentials included in the error."""


@dataclass(frozen=True)
class InventoryAccount:
    username: str = ''
    password: str = ''
    two_fa: str = ''
    email: str = ''
    email_password: str = ''
    refresh_token: str = ''
    client_id: str = ''
    email_recovery: str = ''
    recovery_password: str | None = ''
    cookie: str | None = None

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if field.name in ('recovery_password', 'cookie') and value is None:
                continue
            if (
                not isinstance(value, str)
                or len(value) > 4000
                or any(column in value for column in ('\x00', '\n', '\r'))
            ):
                raise InventoryError(
                    'Mỗi trường tối đa 4.000 ký tự, không chứa ký tự xuống dòng hoặc NUL.'
                )
        object.__setattr__(self, 'username', self.username.strip())
        object.__setattr__(self, 'email', self.email.strip())
        if not self.username and not self.email:
            raise InventoryError('Cần có username hoặc email để nhận diện tài khoản.')

    def values(self) -> tuple[str | None, ...]:
        return tuple(getattr(self, field.name) for field in fields(self))


INVENTORY_FIELDS = tuple(field.name for field in fields(InventoryAccount))
