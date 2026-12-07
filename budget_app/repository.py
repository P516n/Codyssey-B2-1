"""JSONL file repositories with generator streaming and atomic rewrites."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Iterable, Iterator

from budget_app.errors import ConflictError, NotFoundError, StorageError
from budget_app.models import Budget, Category, Transaction

DEFAULT_CATEGORIES: tuple[str, ...] = (
    "food",
    "transport",
    "rent",
    "utilities",
    "shopping",
    "salary",
    "etc",
)

_TX_ID_RE = re.compile(r"^TX-(\d+)$")


def _ensure_parent_dir(path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StorageError(
            f"데이터 디렉터리를 생성할 수 없습니다: {path.parent}",
            hint="경로 권한 및 디스크 상태를 확인하세요.",
        ) from exc


def _touch_if_missing(path: Path) -> bool:
    """Create an empty UTF-8 file if missing. Returns True if newly created."""
    _ensure_parent_dir(path)
    if path.exists():
        return False
    try:
        path.write_text("", encoding="utf-8")
    except OSError as exc:
        raise StorageError(
            f"저장 파일을 생성할 수 없습니다: {path}",
            hint="저장 경로(--data-dir)의 쓰기 권한을 확인하세요.",
        ) from exc
    return True


def _iter_jsonl(path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    """Stream parsed JSON objects line-by-line from a JSONL file."""
    if not path.exists():
        return
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line_no, raw_line in enumerate(handle, start=1):
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    data = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise StorageError(
                        f"{path.name} {line_no}행의 JSON 형식이 손상되었습니다.",
                        hint=f"{path} 파일의 {line_no}행을 점검하거나 복구하세요.",
                    ) from exc
                if not isinstance(data, dict):
                    raise StorageError(
                        f"{path.name} {line_no}행이 JSON 객체 형식이 아닙니다.",
                        hint=f"{path} 파일의 {line_no}행을 점검하세요.",
                    )
                yield line_no, data
    except OSError as exc:
        raise StorageError(
            f"파일을 읽을 수 없습니다: {path}",
            hint="파일 존재 여부 및 읽기 권한을 확인하세요.",
        ) from exc


def _append_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    """Append JSON records to a JSONL file."""
    _ensure_parent_dir(path)
    try:
        with path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
    except OSError as exc:
        raise StorageError(
            f"파일에 데이터를 추가할 수 없습니다: {path}",
            hint="디스크 공간과 파일 쓰기 권한을 확인하세요.",
        ) from exc


def _atomic_write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    """Write records to a temporary file in the same directory and atomically replace target."""
    _ensure_parent_dir(path)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.stem}_",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            for record in records:
                tmp_file.write(json.dumps(record, ensure_ascii=False) + "\n")
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, path)
    except OSError as exc:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise StorageError(
            f"파일을 안전하게 갱신하지 못했습니다: {path}",
            hint="파일이 다른 프로그램에서 열려 있지 않은지 확인하세요.",
        ) from exc


class JsonlTransactionRepository:
    """Repository managing transactions.jsonl with streaming reads and atomic updates."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def ensure_initialized(self) -> bool:
        return _touch_if_missing(self.path)

    def iter_all(self) -> Iterator[Transaction]:
        """Yield Transaction objects one-by-one without loading the whole file."""
        for _, data in _iter_jsonl(self.path):
            yield Transaction.from_dict(data)

    def next_id(self) -> str:
        """Compute the next sequential TX-XXXXXX ID by streaming existing IDs."""
        max_seq = 0
        for tx in self.iter_all():
            match = _TX_ID_RE.match(tx.id)
            if match:
                max_seq = max(max_seq, int(match.group(1)))
        return f"TX-{max_seq + 1:06d}"

    def append(self, tx: Transaction) -> None:
        self.ensure_initialized()
        _append_jsonl(self.path, [tx.to_dict()])

    def append_many(self, transactions: Iterable[Transaction]) -> None:
        self.ensure_initialized()
        _append_jsonl(self.path, (tx.to_dict() for tx in transactions))

    def rewrite_all(self, transactions: Iterable[Transaction]) -> None:
        _atomic_write_jsonl(self.path, (tx.to_dict() for tx in transactions))


class JsonlCategoryRepository:
    """Repository managing categories.jsonl with automatic default seeding."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def ensure_initialized(self) -> bool:
        """Ensure categories.jsonl exists and seed default categories if empty."""
        created = _touch_if_missing(self.path)
        existing = self.list_all()
        if not existing:
            _atomic_write_jsonl(
                self.path,
                (Category(name=name).to_dict() for name in DEFAULT_CATEGORIES),
            )
            return True
        return created

    def iter_all(self) -> Iterator[Category]:
        for _, data in _iter_jsonl(self.path):
            yield Category.from_dict(data)

    def list_all(self) -> list[Category]:
        return list(self.iter_all())

    def exists(self, name: str) -> bool:
        return any(cat.name == name for cat in self.iter_all())

    def add(self, name: str) -> Category:
        self.ensure_initialized()
        if self.exists(name):
            raise ConflictError(
                f"이미 존재하는 카테고리입니다: {name}",
                hint="'category list'로 등록된 카테고리 목록을 확인하세요.",
            )
        category = Category(name=name)
        _append_jsonl(self.path, [category.to_dict()])
        return category

    def remove(self, name: str) -> Category:
        categories = self.list_all()
        remaining = [cat for cat in categories if cat.name != name]
        if len(remaining) == len(categories):
            raise NotFoundError(
                f"등록되지 않은 카테고리입니다: {name}",
                hint="'category list'로 삭제 가능한 카테고리를 확인하세요.",
            )
        _atomic_write_jsonl(self.path, (cat.to_dict() for cat in remaining))
        return Category(name=name)


class JsonlBudgetRepository:
    """Repository managing budgets.jsonl."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def ensure_initialized(self) -> bool:
        return _touch_if_missing(self.path)

    def iter_all(self) -> Iterator[Budget]:
        for _, data in _iter_jsonl(self.path):
            yield Budget.from_dict(data)

    def get(self, month: str) -> Budget | None:
        for budget in self.iter_all():
            if budget.month == month:
                return budget
        return None

    def set(self, budget: Budget) -> Budget:
        self.ensure_initialized()
        budgets = [b for b in self.iter_all() if b.month != budget.month]
        budgets.append(budget)
        budgets.sort(key=lambda b: b.month)
        _atomic_write_jsonl(self.path, (b.to_dict() for b in budgets))
        return budget
