"""Custom exception hierarchy with user-facing error messages and hints."""


class BudgetAppError(Exception):
    """Base exception for expected application errors."""

    def __init__(self, message: str, hint: str | None = None, exit_code: int = 1) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.exit_code = exit_code


class ValidationError(BudgetAppError):
    """Raised when user input or file content violates schema or format rules."""


class NotFoundError(BudgetAppError):
    """Raised when a requested entity (e.g., transaction ID) does not exist."""


class ConflictError(BudgetAppError):
    """Raised when an operation violates a domain constraint (e.g., deleting a used category)."""


class StorageError(BudgetAppError):
    """Raised when reading or writing persistence files fails."""
