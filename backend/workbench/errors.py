class DomainError(Exception):
    def __init__(self, code: str, message: str, status: int = 422, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


class NotFound(DomainError):
    def __init__(self, resource: str):
        super().__init__("not_found", f"找不到{resource}", 404)


class Conflict(DomainError):
    def __init__(self, message: str, details: dict | None = None):
        super().__init__("conflict", message, 409, details)


class LeaseLost(Exception):
    """A stale worker must not publish or change lifecycle state."""


class BudgetExhausted(Exception):
    pass
