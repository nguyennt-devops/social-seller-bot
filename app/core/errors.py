class ShopError(ValueError):
    """An expected error safe to show to a customer."""

    def __init__(self, message: str, code: str = 'shop_error', status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code
