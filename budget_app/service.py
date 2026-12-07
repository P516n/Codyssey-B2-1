"""Business service layer orchestrating validation, streaming queries, and persistence."""

from __future__ import annotations

import csv
import heapq
import os
from pathlib import Path
import tempfile
from typing import Iterator

from budget_app.decorators import log_and_time
from budget_app.errors import ConflictError, NotFoundError, StorageError, ValidationError
from budget_app.models import (
    Budget,
    Category,
    CategoryTotal,
    ImportResult,
    MonthlySummary,
    Transaction,
    TransactionType,
    parse_tags,
    validate_amount,
    validate_category_name,
    validate_date,
    validate_month,
    validate_positive_int,
    validate_tx_type,
)
from budget_app.repository import (
    JsonlBudgetRepository,
    JsonlCategoryRepository,
    JsonlTransactionRepository,
)

CSV_COLUMNS: tuple[str, ...] = ("date", "type", "category", "amount", "memo", "tags")
CSV_REQUIRED_COLUMNS: tuple[str, ...] = ("date", "type", "category", "amount")


class BudgetService:
    """Coordinates domain rules across transactions, categories, and monthly budgets."""

    def __init__(
        self,
        tx_repo: JsonlTransactionRepository,
        category_repo: JsonlCategoryRepository,
        budget_repo: JsonlBudgetRepository,
    ) -> None:
        self.tx_repo = tx_repo
        self.category_repo = category_repo
        self.budget_repo = budget_repo

    @classmethod
    def from_data_dir(cls, data_dir: Path) -> BudgetService:
        """Create a BudgetService backed by JSONL files inside data_dir."""
        return cls(
            tx_repo=JsonlTransactionRepository(data_dir / "transactions.jsonl"),
            category_repo=JsonlCategoryRepository(data_dir / "categories.jsonl"),
            budget_repo=JsonlBudgetRepository(data_dir / "budgets.jsonl"),
        )

    def initialize(self) -> bool:
        """Initialize all storage files and return True if categories were seeded/created."""
        tx_created = self.tx_repo.ensure_initialized()
        cat_created = self.category_repo.ensure_initialized()
        budget_created = self.budget_repo.ensure_initialized()
        return tx_created or cat_created or budget_created

    def _require_registered_category(self, category_name: str) -> str:
        normalized = validate_category_name(category_name)
        if not self.category_repo.exists(normalized):
            available = ", ".join(c.name for c in self.category_repo.list_all())
            raise ValidationError(
                f"등록되지 않은 카테고리입니다: {normalized}",
                hint=f"사용 가능한 카테고리: {available or '(없음)'} ('category add'로 등록 가능)",
            )
        return normalized

    @log_and_time("add_transaction")
    def add_transaction(
        self,
        tx_date: str,
        tx_type: str,
        category: str,
        amount: str | int,
        memo: str = "",
        tags: str | list[str] | None = None,
    ) -> Transaction:
        self.initialize()
        valid_date = validate_date(tx_date)
        valid_type = validate_tx_type(tx_type)
        valid_category = self._require_registered_category(category)
        valid_amount = validate_amount(amount)
        valid_tags = parse_tags(tags)

        tx = Transaction(
            id=self.tx_repo.next_id(),
            type=valid_type,
            date=valid_date,
            amount=valid_amount,
            category=valid_category,
            memo=memo.strip(),
            tags=valid_tags,
        )
        self.tx_repo.append(tx)
        return tx

    @log_and_time("list_transactions")
    def list_transactions(self, limit: int = 20) -> list[Transaction]:
        self.initialize()
        valid_limit = validate_positive_int(limit, "--limit")
        return heapq.nlargest(
            valid_limit,
            self.tx_repo.iter_all(),
            key=lambda tx: (tx.date, tx.id),
        )

    def stream_filtered_transactions(
        self,
        date_from: str | None = None,
        date_to: str | None = None,
        category: str | None = None,
        tx_type: str | None = None,
        query: str | None = None,
        tag: str | None = None,
    ) -> Iterator[Transaction]:
        """Yield transactions matching all specified filter criteria."""
        norm_from = validate_date(date_from) if date_from is not None else None
        norm_to = validate_date(date_to) if date_to is not None else None
        if norm_from and norm_to and norm_from > norm_to:
            raise ValidationError(
                f"시작일({norm_from})이 종료일({norm_to})보다 늦습니다.",
                hint="--from 날짜를 --to 날짜 이하로 지정하세요.",
            )

        norm_type: TransactionType | None = (
            validate_tx_type(tx_type) if tx_type is not None else None
        )
        norm_category = validate_category_name(category) if category is not None else None
        norm_query = query.strip().lower() if query is not None and query.strip() else None
        norm_tag = tag.strip() if tag is not None and tag.strip() else None

        for tx in self.tx_repo.iter_all():
            if norm_from and tx.date < norm_from:
                continue
            if norm_to and tx.date > norm_to:
                continue
            if norm_category and tx.category != norm_category:
                continue
            if norm_type and tx.type != norm_type:
                continue
            if norm_query and norm_query not in tx.memo.lower():
                continue
            if norm_tag and norm_tag not in tx.tags:
                continue
            yield tx

    @log_and_time("search_transactions")
    def search_transactions(
        self,
        date_from: str | None = None,
        date_to: str | None = None,
        category: str | None = None,
        tx_type: str | None = None,
        query: str | None = None,
        tag: str | None = None,
        limit: int | None = None,
    ) -> list[Transaction]:
        self.initialize()
        stream = self.stream_filtered_transactions(
            date_from=date_from,
            date_to=date_to,
            category=category,
            tx_type=tx_type,
            query=query,
            tag=tag,
        )
        if limit is not None:
            valid_limit = validate_positive_int(limit, "--limit")
            return heapq.nlargest(valid_limit, stream, key=lambda tx: (tx.date, tx.id))
        return sorted(stream, key=lambda tx: (tx.date, tx.id), reverse=True)

    def get_transaction(self, tx_id: str) -> Transaction:
        self.initialize()
        target_id = tx_id.strip()
        if not target_id:
            raise ValidationError(
                "거래 ID를 입력해야 합니다.",
                hint="예: --id TX-000001",
            )
        for tx in self.tx_repo.iter_all():
            if tx.id == target_id:
                return tx
        raise NotFoundError(
            f"존재하지 않는 거래 ID입니다: {target_id}",
            hint="'list' 명령으로 등록된 거래 ID를 확인하세요.",
        )

    @log_and_time("update_transaction")
    def update_transaction(
        self,
        tx_id: str,
        tx_date: str | None = None,
        tx_type: str | None = None,
        category: str | None = None,
        amount: str | int | None = None,
        memo: str | None = None,
        tags: str | list[str] | None = None,
    ) -> Transaction:
        self.initialize()
        existing = self.get_transaction(tx_id)

        updated = Transaction(
            id=existing.id,
            type=validate_tx_type(tx_type) if tx_type is not None else existing.type,
            date=validate_date(tx_date) if tx_date is not None else existing.date,
            amount=validate_amount(amount) if amount is not None else existing.amount,
            category=(
                self._require_registered_category(category)
                if category is not None
                else existing.category
            ),
            memo=memo.strip() if memo is not None else existing.memo,
            tags=parse_tags(tags) if tags is not None else list(existing.tags),
        )

        all_txs = [
            updated if tx.id == existing.id else tx for tx in self.tx_repo.iter_all()
        ]
        self.tx_repo.rewrite_all(all_txs)
        return updated

    @log_and_time("delete_transaction")
    def delete_transaction(self, tx_id: str) -> Transaction:
        self.initialize()
        target = self.get_transaction(tx_id)
        remaining = [tx for tx in self.tx_repo.iter_all() if tx.id != target.id]
        self.tx_repo.rewrite_all(remaining)
        return target

    @log_and_time("summarize_month")
    def summarize_month(self, month: str, top_n: int = 5) -> MonthlySummary:
        self.initialize()
        valid_month = validate_month(month)
        valid_top = validate_positive_int(top_n, "--top")
        prefix = f"{valid_month}-"

        total_income = 0
        total_expense = 0
        expense_by_category: dict[str, int] = {}
        count = 0

        for tx in self.tx_repo.iter_all():
            if not tx.date.startswith(prefix):
                continue
            count += 1
            if tx.type == "income":
                total_income += tx.amount
            else:
                total_expense += tx.amount
                expense_by_category[tx.category] = (
                    expense_by_category.get(tx.category, 0) + tx.amount
                )

        sorted_categories = sorted(
            expense_by_category.items(),
            key=lambda item: (-item[1], item[0]),
        )[:valid_top]
        top_expenses = [
            CategoryTotal(category=cat, amount=amt) for cat, amt in sorted_categories
        ]

        budget = self.budget_repo.get(valid_month)
        budget_amount = budget.amount if budget is not None else None
        usage_rate: float | None = None
        over_budget_amount: int | None = None
        if budget_amount is not None:
            usage_rate = (total_expense / budget_amount) * 100.0
            if total_expense > budget_amount:
                over_budget_amount = total_expense - budget_amount

        return MonthlySummary(
            month=valid_month,
            has_data=count > 0,
            total_income=total_income,
            total_expense=total_expense,
            balance=total_income - total_expense,
            top_expenses=top_expenses,
            budget_amount=budget_amount,
            usage_rate=usage_rate,
            over_budget_amount=over_budget_amount,
        )

    @log_and_time("set_budget")
    def set_budget(self, month: str, amount: str | int) -> Budget:
        self.initialize()
        budget = Budget(
            month=validate_month(month),
            amount=validate_amount(amount),
        )
        return self.budget_repo.set(budget)

    def get_budget(self, month: str) -> Budget | None:
        self.initialize()
        return self.budget_repo.get(validate_month(month))

    def list_categories(self) -> list[Category]:
        self.initialize()
        return self.category_repo.list_all()

    @log_and_time("add_category")
    def add_category(self, name: str) -> Category:
        self.initialize()
        return self.category_repo.add(validate_category_name(name))

    @log_and_time("remove_category")
    def remove_category(self, name: str) -> Category:
        self.initialize()
        valid_name = validate_category_name(name)
        if not self.category_repo.exists(valid_name):
            raise NotFoundError(
                f"존재하지 않는 카테고리입니다: {valid_name}",
                hint="'category list'로 등록된 카테고리를 확인하세요.",
            )
        for tx in self.tx_repo.iter_all():
            if tx.category == valid_name:
                raise ConflictError(
                    f"사용 중인 카테고리는 삭제할 수 없습니다: {valid_name}",
                    hint=f"'search --category {valid_name}'로 해당 거래를 확인한 뒤 수정하거나 삭제하세요.",
                )
        return self.category_repo.remove(valid_name)

    @log_and_time("export_csv")
    def export_csv(
        self,
        out_path: Path,
        month: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> int:
        self.initialize()
        if month is None and date_from is None and date_to is None:
            raise ValidationError(
                "export 조건이 필요합니다 (--month 또는 --from/--to).",
                hint="예: export --out export.csv --month 2024-01",
            )
        if month is not None and (date_from is not None or date_to is not None):
            raise ValidationError(
                "--month와 --from/--to는 동시에 사용할 수 없습니다.",
                hint="--month 또는 --from/--to 중 하나만 지정하세요.",
            )

        valid_month = validate_month(month) if month is not None else None
        if valid_month is not None:
            prefix = f"{valid_month}-"
            matched = (
                tx for tx in self.tx_repo.iter_all() if tx.date.startswith(prefix)
            )
        else:
            matched = self.stream_filtered_transactions(
                date_from=date_from,
                date_to=date_to,
            )

        rows = sorted(matched, key=lambda tx: (tx.date, tx.id), reverse=True)

        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(
                f"출력 디렉터리를 생성할 수 없습니다: {out_path.parent}",
                hint="출력 파일 경로(--out)와 쓰기 권한을 확인하세요.",
            ) from exc

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="",
                dir=out_path.parent,
                prefix=f".{out_path.stem}_",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                writer = csv.writer(tmp_file)
                writer.writerow(CSV_COLUMNS)
                for tx in rows:
                    writer.writerow(
                        [
                            tx.date,
                            tx.type,
                            tx.category,
                            tx.amount,
                            tx.memo,
                            ",".join(tx.tags),
                        ]
                    )
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, out_path)
        except OSError as exc:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise StorageError(
                f"CSV 파일을 저장하지 못했습니다: {out_path}",
                hint="파일 경로가 올바른지, 다른 프로그램에서 열려 있지 않은지 확인하세요.",
            ) from exc

        return len(rows)

    @log_and_time("import_csv")
    def import_csv(self, csv_path: Path) -> ImportResult:
        self.initialize()
        if not csv_path.exists() or not csv_path.is_file():
            raise ValidationError(
                f"가져올 CSV 파일을 찾을 수 없습니다: {csv_path}",
                hint="올바른 CSV 파일 경로를 --from 옵션으로 지정하세요.",
            )

        registered_categories = {cat.name for cat in self.category_repo.list_all()}
        next_id_str = self.tx_repo.next_id()
        next_seq = int(next_id_str.split("-")[1])

        valid_txs: list[Transaction] = []
        errors: list[str] = []

        try:
            with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                if not reader.fieldnames:
                    raise ValidationError(
                        "CSV 파일에 헤더가 없습니다.",
                        hint=f"필수 헤더 컬럼: {', '.join(CSV_REQUIRED_COLUMNS)}",
                    )
                normalized_fields = [name.strip() for name in reader.fieldnames]
                missing_cols = [
                    col for col in CSV_REQUIRED_COLUMNS if col not in normalized_fields
                ]
                if missing_cols:
                    raise ValidationError(
                        f"CSV 필수 컬럼이 누락되었습니다: {', '.join(missing_cols)}",
                        hint=f"필수 컬럼({', '.join(CSV_REQUIRED_COLUMNS)})을 포함한 UTF-8 CSV를 사용하세요.",
                    )

                for row_num, raw_row in enumerate(reader, start=2):
                    if None in raw_row:
                        errors.append(
                            f"{row_num}행: 헤더 컬럼 수보다 많은 필드가 포함되어 있습니다."
                        )
                        continue
                    row = {
                        k.strip(): (v.strip() if isinstance(v, str) else "")
                        for k, v in raw_row.items()
                        if k is not None
                    }
                    if not any(row.values()):
                        continue
                    try:
                        tx_date = validate_date(row.get("date", ""))
                        tx_type = validate_tx_type(row.get("type", ""))
                        category = validate_category_name(row.get("category", ""))
                        if category not in registered_categories:
                            raise ValidationError(
                                f"등록되지 않은 카테고리입니다: {category}",
                                hint="'category add'로 카테고리를 먼저 등록하세요.",
                            )
                        amount = validate_amount(row.get("amount", ""))
                        memo = row.get("memo", "")
                        tags = parse_tags(row.get("tags", ""))
                    except ValidationError as exc:
                        errors.append(f"{row_num}행: {exc.message}")
                        continue

                    valid_txs.append(
                        Transaction(
                            id=f"TX-{next_seq:06d}",
                            type=tx_type,
                            date=tx_date,
                            amount=amount,
                            category=category,
                            memo=memo,
                            tags=tags,
                        )
                    )
                    next_seq += 1
        except UnicodeDecodeError as exc:
            raise ValidationError(
                f"CSV 파일 인코딩이 UTF-8이 아닙니다: {csv_path}",
                hint="파일을 UTF-8 인코딩으로 저장한 뒤 다시 시도하세요.",
            ) from exc
        except csv.Error as exc:
            raise ValidationError(
                f"CSV 파싱 중 오류가 발생했습니다: {exc}",
                hint="CSV 따옴표 및 쉼표 형식을 확인하세요.",
            ) from exc
        except OSError as exc:
            raise StorageError(
                f"CSV 파일을 읽을 수 없습니다: {csv_path}",
                hint="파일 읽기 권한을 확인하세요.",
            ) from exc

        if valid_txs:
            self.tx_repo.append_many(valid_txs)

        return ImportResult(
            imported=len(valid_txs),
            skipped=len(errors),
            errors=errors,
        )
