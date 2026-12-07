"""Domain dataclasses and input validation helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import re
from typing import Any, Literal

from budget_app.errors import ValidationError

TransactionType = Literal["income", "expense"]

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


def validate_date(raw: str) -> str:
    """Validate YYYY-MM-DD date string and return the normalized value."""
    value = raw.strip()
    if not _DATE_RE.match(value):
        raise ValidationError(
            "날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).",
            hint="예: 2024-01-15",
        )
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError(
            f"존재하지 않는 날짜입니다: {value}",
            hint="유효한 달력 날짜를 YYYY-MM-DD 형식으로 입력하세요 (예: 2024-01-15).",
        ) from exc
    return value


def validate_month(raw: str) -> str:
    """Validate YYYY-MM month string and return the normalized value."""
    value = raw.strip()
    if not _MONTH_RE.match(value):
        raise ValidationError(
            "월 형식이 올바르지 않습니다 (YYYY-MM).",
            hint="예: 2024-01",
        )
    year_str, month_str = value.split("-")
    year, month = int(year_str), int(month_str)
    if not (1 <= month <= 12) or year < 1:
        raise ValidationError(
            f"올바르지 않은 월입니다: {value}",
            hint="월은 01~12 사이여야 합니다 (예: 2024-01).",
        )
    return value


def validate_tx_type(raw: str) -> TransactionType:
    """Validate transaction type ('income' or 'expense')."""
    value = raw.strip().lower()
    if value == "income":
        return "income"
    if value == "expense":
        return "expense"
    raise ValidationError(
        f"허용되지 않은 타입입니다: {raw!r}",
        hint="'income' 또는 'expense' 중 하나를 입력하세요.",
    )


def validate_amount(raw: str | int) -> int:
    """Validate that amount is a positive integer."""
    if isinstance(raw, bool):
        raise ValidationError(
            "금액은 양의 정수여야 합니다.",
            hint="예: 15000",
        )
    if isinstance(raw, int):
        value = raw
    else:
        text = raw.strip()
        if not text or not re.fullmatch(r"[+-]?\d+", text):
            raise ValidationError(
                f"금액은 정수로 입력해야 합니다: {raw!r}",
                hint="쉼표나 소수점 없이 양의 정수를 입력하세요 (예: 15000).",
            )
        value = int(text)

    if value <= 0:
        raise ValidationError(
            f"금액은 0보다 큰 양수여야 합니다: {value}",
            hint="1 이상의 정수를 입력하세요 (예: 15000).",
        )
    return value


def validate_category_name(raw: str) -> str:
    """Validate and normalize a category name."""
    value = raw.strip()
    if not value:
        raise ValidationError(
            "카테고리명은 비어 있을 수 없습니다.",
            hint="공백이 아닌 카테고리 이름을 입력하세요 (예: food).",
        )
    if "," in value:
        raise ValidationError(
            "카테고리명에 쉼표(,)를 포함할 수 없습니다.",
            hint="쉼표 없는 이름을 입력하세요 (예: food).",
        )
    return value


def validate_positive_int(raw: int, field_name: str) -> int:
    """Validate a positive integer option such as --limit or --top."""
    if raw <= 0:
        raise ValidationError(
            f"{field_name} 값은 1 이상이어야 합니다: {raw}",
            hint="1 이상의 정수를 지정하세요.",
        )
    return raw


def parse_tags(raw: str | list[str] | None) -> list[str]:
    """Normalize tags from a comma-separated string or list."""
    if raw is None:
        return []
    items = raw.split(",") if isinstance(raw, str) else raw
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        cleaned = str(item).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


@dataclass(slots=True)
class Transaction:
    """Represents a single income or expense entry."""

    id: str
    type: TransactionType
    date: str
    amount: int
    category: str
    memo: str = ""
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize transaction to a JSON-compatible dictionary."""
        return {
            "id": self.id,
            "type": self.type,
            "date": self.date,
            "amount": self.amount,
            "category": self.category,
            "memo": self.memo,
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Transaction:
        """Deserialize and validate a transaction from a dictionary."""
        required_keys = ("id", "type", "date", "amount", "category")
        missing = [k for k in required_keys if k not in data]
        if missing:
            raise ValidationError(
                f"거래 레코드에 필수 필드가 없습니다: {', '.join(missing)}",
                hint="저장 파일(transactions.jsonl)의 데이터 형식을 확인하세요.",
            )
        return cls(
            id=str(data["id"]).strip(),
            type=validate_tx_type(str(data["type"])),
            date=validate_date(str(data["date"])),
            amount=validate_amount(data["amount"]),
            category=validate_category_name(str(data["category"])),
            memo=str(data.get("memo") or ""),
            tags=parse_tags(data.get("tags")),
        )


@dataclass(frozen=True, slots=True)
class Category:
    """Represents a registered transaction category."""

    name: str

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Category:
        if "name" not in data:
            raise ValidationError(
                "카테고리 레코드에 'name' 필드가 없습니다.",
                hint="categories.jsonl 파일 형식을 확인하세요.",
            )
        return cls(name=validate_category_name(str(data["name"])))


@dataclass(frozen=True, slots=True)
class Budget:
    """Represents a monthly spending budget."""

    month: str
    amount: int

    def to_dict(self) -> dict[str, Any]:
        return {"month": self.month, "amount": self.amount}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Budget:
        if "month" not in data or "amount" not in data:
            raise ValidationError(
                "예산 레코드에 'month' 또는 'amount' 필드가 없습니다.",
                hint="budgets.jsonl 파일 형식을 확인하세요.",
            )
        return cls(
            month=validate_month(str(data["month"])),
            amount=validate_amount(data["amount"]),
        )


@dataclass(frozen=True, slots=True)
class CategoryTotal:
    """Aggregated expense total for a category."""

    category: str
    amount: int


@dataclass(frozen=True, slots=True)
class MonthlySummary:
    """Aggregated monthly report including optional budget status."""

    month: str
    has_data: bool
    total_income: int
    total_expense: int
    balance: int
    top_expenses: list[CategoryTotal]
    budget_amount: int | None
    usage_rate: float | None
    over_budget_amount: int | None


@dataclass(frozen=True, slots=True)
class ImportResult:
    """Result summary of a CSV import operation."""

    imported: int
    skipped: int
    errors: list[str]
