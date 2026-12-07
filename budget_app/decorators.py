"""Cross-cutting decorators for error handling, logging, and timing."""

from __future__ import annotations

from functools import wraps
import logging
import sys
import time
from typing import Callable, ParamSpec, TypeVar

from budget_app.errors import BudgetAppError

P = ParamSpec("P")
R = TypeVar("R")

logger = logging.getLogger("budget_app")


def print_error(message: str, hint: str | None = None) -> None:
    """Print user-friendly error message and optional hint without traceback."""
    print(f"[오류] {message}", file=sys.stderr)
    if hint:
        print(f"[힌트] {hint}", file=sys.stderr)


def handle_cli_errors(func: Callable[P, int]) -> Callable[P, int]:
    """Catch domain and system errors in CLI entry points and map to non-zero exit codes."""

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> int:
        try:
            return func(*args, **kwargs)
        except BudgetAppError as exc:
            logger.debug("Handled BudgetAppError: %s", exc.message)
            print_error(exc.message, exc.hint)
            return exc.exit_code
        except KeyboardInterrupt:
            print_error("사용자에 의해 작업이 취소되었습니다.", "명령을 다시 실행하세요.")
            return 130
        except EOFError:
            print_error("입력이 중단되었습니다.", "필요한 값을 모두 입력해 주세요.")
            return 1
        except OSError as exc:
            print_error(
                f"파일 입출력 중 오류가 발생했습니다: {exc.strerror or exc}",
                "저장 경로(--data-dir)와 파일 접근 권한을 확인하세요.",
            )
            return 1
        except Exception as exc:  # noqa: BLE001 - final guard to suppress raw tracebacks
            logger.debug("Unexpected exception: %r", exc)
            print_error(
                f"예기치 않은 오류가 발생했습니다: {exc}",
                "--help 옵션으로 올바른 사용법을 확인하세요.",
            )
            return 1

    return wrapper


def log_and_time(operation: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Log operation execution and elapsed duration in milliseconds."""

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        @wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            start = time.perf_counter()
            logger.info("START %s", operation)
            try:
                result = func(*args, **kwargs)
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                logger.info("FAIL %s (%.2fms): %s", operation, elapsed_ms, exc)
                raise
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            logger.info("DONE %s (%.2fms)", operation, elapsed_ms)
            return result

        return wrapper

    return decorator
