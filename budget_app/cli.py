"""Command-line interface for budget_app."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys
from typing import Callable, NoReturn, Sequence

from budget_app.decorators import handle_cli_errors, print_error
from budget_app.errors import ValidationError
from budget_app.models import (
    Transaction,
    parse_tags,
    validate_amount,
    validate_category_name,
    validate_date,
    validate_tx_type,
)
from budget_app.service import BudgetService

DEFAULT_DATA_DIR = Path("data")
DEFAULT_LIST_LIMIT = 20
DEFAULT_SUMMARY_TOP = 5


class BudgetArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that raises ValidationError instead of printing raw usage/exiting."""

    def error(self, message: str) -> NoReturn:
        raise ValidationError(
            f"명령어 인자가 올바르지 않습니다: {message}",
            hint="'--help' 옵션으로 사용 가능한 명령과 옵션을 확인하세요.",
            exit_code=2,
        )


def _configure_logging(verbose: bool) -> None:
    level = logging.INFO if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="[%(levelname)s] %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )


def _format_transaction(tx: Transaction) -> str:
    base = f"{tx.id} | {tx.date} | {tx.type:<7} | {tx.category} | {tx.amount} | {tx.memo}"
    if tx.tags:
        return f"{base} | tags={','.join(tx.tags)}"
    return base


def _prompt_validated(prompt_text: str, validator: Callable[[str], object]) -> object:
    """Prompt interactively until validator succeeds, showing error + hint on failure."""
    while True:
        raw = input(prompt_text)
        try:
            return validator(raw)
        except ValidationError as exc:
            print_error(exc.message, exc.hint)


def _prompt_optional_update(
    label: str,
    current_display: str,
    validator: Callable[[str], object] | None = None,
    allow_clear: bool = False,
) -> tuple[bool, object]:
    """Prompt for an optional field update. Returns (changed, new_value)."""
    suffix = " (유지=엔터, 비우기=-)" if allow_clear else " (유지=엔터)"
    while True:
        raw = input(f"{label} [{current_display}]{suffix}: ")
        if raw == "":
            return False, None
        if allow_clear and raw.strip() == "-":
            return True, ""
        if validator is None:
            return True, raw
        try:
            return True, validator(raw)
        except ValidationError as exc:
            print_error(exc.message, exc.hint)


def _handle_add(service: BudgetService, _args: argparse.Namespace) -> int:
    service.initialize()
    tx_date = str(_prompt_validated("날짜(YYYY-MM-DD): ", validate_date))
    tx_type = str(_prompt_validated("타입(income/expense): ", validate_tx_type))
    category = str(
        _prompt_validated("카테고리: ", service._require_registered_category)
    )
    amount = int(str(_prompt_validated("금액(양수): ", validate_amount)))
    memo = input("메모(선택): ")
    tags_raw = input("태그(쉼표로 구분, 없으면 엔터): ")

    tx = service.add_transaction(
        tx_date=tx_date,
        tx_type=tx_type,
        category=category,
        amount=amount,
        memo=memo,
        tags=tags_raw,
    )
    print(f"[저장 완료] id={tx.id}")
    return 0


def _handle_list(service: BudgetService, args: argparse.Namespace) -> int:
    transactions = service.list_transactions(limit=args.limit)
    if not transactions:
        print("등록된 거래 내역이 없습니다.")
        return 0
    for tx in transactions:
        print(_format_transaction(tx))
    return 0


def _handle_search(service: BudgetService, args: argparse.Namespace) -> int:
    transactions = service.search_transactions(
        date_from=args.date_from,
        date_to=args.date_to,
        category=args.category,
        tx_type=args.tx_type,
        query=args.query,
        tag=args.tag,
        limit=args.limit,
    )
    if not transactions:
        print("조건에 맞는 거래 내역이 없습니다.")
        return 0
    for tx in transactions:
        print(_format_transaction(tx))
    return 0


def _handle_summary(service: BudgetService, args: argparse.Namespace) -> int:
    summary = service.summarize_month(month=args.month, top_n=args.top)
    if not summary.has_data:
        print(f"데이터 없음 ({summary.month})")
        if summary.budget_amount is not None:
            print(f"예산: {summary.budget_amount}원 (사용률 0.0%)")
        return 0

    print(f"총 수입: {summary.total_income}원")
    print(f"총 지출: {summary.total_expense}원")
    print(f"잔액: {summary.balance}원")
    if summary.budget_amount is not None and summary.usage_rate is not None:
        print(f"예산: {summary.budget_amount}원 (사용률 {summary.usage_rate:.1f}%)")
        if summary.over_budget_amount is not None:
            print(f"[경고] 예산을 {summary.over_budget_amount}원 초과했습니다!")

    print()
    print(f"지출 TOP {args.top}")
    if not summary.top_expenses:
        print("지출 내역이 없습니다.")
    else:
        for idx, item in enumerate(summary.top_expenses, start=1):
            print(f"{idx}) {item.category} {item.amount}원")
    return 0


def _handle_budget_set(service: BudgetService, args: argparse.Namespace) -> int:
    budget = service.set_budget(month=args.month, amount=args.amount)
    print(f"[저장 완료] {budget.month} 예산 {budget.amount}원")
    return 0


def _handle_budget_show(service: BudgetService, args: argparse.Namespace) -> int:
    budget = service.get_budget(month=args.month)
    if budget is None:
        print(f"설정된 예산이 없습니다 ({args.month}).")
        return 0
    print(f"{budget.month} 예산: {budget.amount}원")
    return 0


def _handle_category_add(service: BudgetService, args: argparse.Namespace) -> int:
    service.initialize()
    name = (
        args.name
        if args.name is not None
        else str(_prompt_validated("카테고리명: ", validate_category_name))
    )
    category = service.add_category(name)
    print(f"[저장 완료] category={category.name}")
    return 0


def _handle_category_list(service: BudgetService, _args: argparse.Namespace) -> int:
    categories = service.list_categories()
    if not categories:
        print("등록된 카테고리가 없습니다.")
        return 0
    for cat in categories:
        print(f"- {cat.name}")
    return 0


def _handle_category_remove(service: BudgetService, args: argparse.Namespace) -> int:
    service.initialize()
    name = (
        args.name
        if args.name is not None
        else str(_prompt_validated("삭제할 카테고리명: ", validate_category_name))
    )
    category = service.remove_category(name)
    print(f"[삭제 완료] category={category.name}")
    return 0


def _handle_update(service: BudgetService, args: argparse.Namespace) -> int:
    existing = service.get_transaction(args.tx_id)
    print(f"현재 내역: {_format_transaction(existing)}")

    changed_date, new_date = _prompt_optional_update(
        "날짜(YYYY-MM-DD)", existing.date, validate_date
    )
    changed_type, new_type = _prompt_optional_update(
        "타입(income/expense)", existing.type, validate_tx_type
    )
    changed_category, new_category = _prompt_optional_update(
        "카테고리", existing.category, service._require_registered_category
    )
    changed_amount, new_amount = _prompt_optional_update(
        "금액(양수)", str(existing.amount), validate_amount
    )
    changed_memo, new_memo = _prompt_optional_update(
        "메모", existing.memo or "(없음)", allow_clear=True
    )
    changed_tags, new_tags = _prompt_optional_update(
        "태그(쉼표 구분)",
        ",".join(existing.tags) if existing.tags else "(없음)",
        validator=parse_tags,
        allow_clear=True,
    )

    updated = service.update_transaction(
        tx_id=existing.id,
        tx_date=str(new_date) if changed_date else None,
        tx_type=str(new_type) if changed_type else None,
        category=str(new_category) if changed_category else None,
        amount=int(str(new_amount)) if changed_amount else None,
        memo=str(new_memo) if changed_memo else None,
        tags=([] if new_tags == "" else list(new_tags)) if changed_tags else None,  # type: ignore[arg-type]
    )
    print(f"[수정 완료] id={updated.id}")
    return 0


def _handle_delete(service: BudgetService, args: argparse.Namespace) -> int:
    deleted = service.delete_transaction(args.tx_id)
    print(f"[삭제 완료] id={deleted.id}")
    return 0


def _handle_export(service: BudgetService, args: argparse.Namespace) -> int:
    count = service.export_csv(
        out_path=Path(args.out),
        month=args.month,
        date_from=args.date_from,
        date_to=args.date_to,
    )
    print(f"[완료] {args.out} ({count} records)")
    return 0


def _handle_import(service: BudgetService, args: argparse.Namespace) -> int:
    result = service.import_csv(Path(args.source_path))
    for err in result.errors:
        print(f"[건너뜀] {err}", file=sys.stderr)
    print(f"[완료] imported={result.imported}, skipped={result.skipped}")
    return 0


def build_parser() -> BudgetArgumentParser:
    """Build the CLI argument parser with subcommands and shared options."""
    shared_parser = BudgetArgumentParser(add_help=False)
    shared_parser.add_argument(
        "--data-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help=f"데이터 저장 디렉터리 경로 (기본값: {DEFAULT_DATA_DIR})",
    )
    shared_parser.add_argument(
        "--verbose",
        action="store_true",
        default=argparse.SUPPRESS,
        help="실행 로그 및 소요 시간 출력",
    )

    parser = BudgetArgumentParser(
        prog="python -m budget_app",
        description="JSONL 기반 콘솔 가계부 애플리케이션",
        parents=[shared_parser],
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
        parser_class=BudgetArgumentParser,
        title="commands",
    )

    add_p = subparsers.add_parser(
        "add",
        parents=[shared_parser],
        help="거래 내역을 대화형으로 추가합니다.",
    )
    add_p.set_defaults(handler=_handle_add)

    list_p = subparsers.add_parser(
        "list",
        parents=[shared_parser],
        help="최신순 거래 목록을 조회합니다.",
    )
    list_p.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIST_LIMIT,
        help=f"조회할 최대 건수 (기본값: {DEFAULT_LIST_LIMIT})",
    )
    list_p.set_defaults(handler=_handle_list)

    search_p = subparsers.add_parser(
        "search",
        parents=[shared_parser],
        help="조건에 맞는 거래를 최신순으로 검색합니다.",
    )
    search_p.add_argument("--from", dest="date_from", help="시작 날짜 (YYYY-MM-DD)")
    search_p.add_argument("--to", dest="date_to", help="종료 날짜 (YYYY-MM-DD)")
    search_p.add_argument("--category", help="카테고리 필터")
    search_p.add_argument("--type", dest="tx_type", help="거래 타입 (income/expense)")
    search_p.add_argument("--q", dest="query", help="메모 키워드 검색")
    search_p.add_argument("--tag", help="태그 필터")
    search_p.add_argument("--limit", type=int, default=None, help="최대 출력 건수")
    search_p.set_defaults(handler=_handle_search)

    summary_p = subparsers.add_parser(
        "summary",
        parents=[shared_parser],
        help="월별 수입/지출/예산 요약을 출력합니다.",
    )
    summary_p.add_argument("--month", required=True, help="조회 월 (YYYY-MM)")
    summary_p.add_argument(
        "--top",
        type=int,
        default=DEFAULT_SUMMARY_TOP,
        help=f"지출 TOP N 개수 (기본값: {DEFAULT_SUMMARY_TOP})",
    )
    summary_p.set_defaults(handler=_handle_summary)

    budget_p = subparsers.add_parser(
        "budget",
        parents=[shared_parser],
        help="월 예산을 설정하거나 조회합니다.",
    )
    budget_sub = budget_p.add_subparsers(
        dest="budget_command",
        required=True,
        parser_class=BudgetArgumentParser,
    )
    budget_set = budget_sub.add_parser(
        "set", parents=[shared_parser], help="월 예산을 설정합니다."
    )
    budget_set.add_argument("--month", required=True, help="대상 월 (YYYY-MM)")
    budget_set.add_argument("--amount", required=True, help="예산 금액 (양의 정수)")
    budget_set.set_defaults(handler=_handle_budget_set)

    budget_show = budget_sub.add_parser(
        "show", parents=[shared_parser], help="월 예산을 조회합니다."
    )
    budget_show.add_argument("--month", required=True, help="조회 월 (YYYY-MM)")
    budget_show.set_defaults(handler=_handle_budget_show)

    cat_p = subparsers.add_parser(
        "category",
        parents=[shared_parser],
        help="카테고리를 추가/조회/삭제합니다.",
    )
    cat_sub = cat_p.add_subparsers(
        dest="category_command",
        required=True,
        parser_class=BudgetArgumentParser,
    )
    cat_add = cat_sub.add_parser(
        "add", parents=[shared_parser], help="카테고리를 추가합니다."
    )
    cat_add.add_argument("--name", help="추가할 카테고리명 (미입력 시 대화형 입력)")
    cat_add.set_defaults(handler=_handle_category_add)

    cat_list = cat_sub.add_parser(
        "list", parents=[shared_parser], help="카테고리 목록을 조회합니다."
    )
    cat_list.set_defaults(handler=_handle_category_list)

    cat_remove = cat_sub.add_parser(
        "remove", parents=[shared_parser], help="카테고리를 삭제합니다."
    )
    cat_remove.add_argument("--name", help="삭제할 카테고리명 (미입력 시 대화형 입력)")
    cat_remove.set_defaults(handler=_handle_category_remove)

    update_p = subparsers.add_parser(
        "update",
        parents=[shared_parser],
        help="거래 내역을 대화형으로 수정합니다.",
    )
    update_p.add_argument("--id", dest="tx_id", required=True, help="수정할 거래 ID")
    update_p.set_defaults(handler=_handle_update)

    delete_p = subparsers.add_parser(
        "delete",
        parents=[shared_parser],
        help="거래 내역을 삭제합니다.",
    )
    delete_p.add_argument("--id", dest="tx_id", required=True, help="삭제할 거래 ID")
    delete_p.set_defaults(handler=_handle_delete)

    export_p = subparsers.add_parser(
        "export",
        parents=[shared_parser],
        help="조건에 맞는 거래 내역을 UTF-8 CSV로 내보냅니다.",
    )
    export_p.add_argument("--out", required=True, help="출력 CSV 파일 경로")
    export_p.add_argument("--month", help="내보낼 월 (YYYY-MM)")
    export_p.add_argument("--from", dest="date_from", help="시작 날짜 (YYYY-MM-DD)")
    export_p.add_argument("--to", dest="date_to", help="종료 날짜 (YYYY-MM-DD)")
    export_p.set_defaults(handler=_handle_export)

    import_p = subparsers.add_parser(
        "import",
        parents=[shared_parser],
        help="UTF-8 CSV 파일에서 거래 내역을 일괄 가져옵니다.",
    )
    import_p.add_argument(
        "--from", dest="source_path", required=True, help="가져올 CSV 파일 경로"
    )
    import_p.set_defaults(handler=_handle_import)

    return parser


@handle_cli_errors
def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning an OS exit code."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    _configure_logging(bool(getattr(args, "verbose", False)))
    data_dir = Path(getattr(args, "data_dir", DEFAULT_DATA_DIR))
    service = BudgetService.from_data_dir(data_dir)
    handler: Callable[[BudgetService, argparse.Namespace], int] = args.handler
    return handler(service, args)
