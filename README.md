# Codyssey-B2-1 — 콘솔 가계부 (`budget_app`)

Python 3.10+ 표준 라이브러리만 사용해 구현한 파일 기반 콘솔 가계부 애플리케이션입니다.

## 설계 정책 (확정 사양)
- **저장 포맷**: `JSONL` (UTF-8, 줄 단위 JSON)
- **초기 카테고리 정책**: 저장 파일이 없거나 비어 있으면 기본 카테고리(`food`, `transport`, `rent`, `utilities`, `shopping`, `salary`, `etc`) 자동 생성
- **거래 수정(`update`) 방식**: `--id` 지정 후 필드별 대화형 수정(엔터 입력 시 기존 값 유지, 메모/태그는 `-` 입력 시 비우기)
- **사용 중인 카테고리 삭제 정책**: 해당 카테고리를 참조하는 거래가 있으면 삭제 차단
- **파일 수정 안정성**: `update`, `delete`, `category remove`, `budget set`, `export` 시 임시 파일 기록 후 `os.replace`로 원자적 교체

## 프로젝트 구조
- `budget_app/models.py`: `Transaction`, `Category`, `Budget`, `MonthlySummary`, `ImportResult` 데이터클래스 및 입력 검증
- `budget_app/errors.py`: 사용자 친화적 오류 메시지/힌트를 담는 예외 계층 (`BudgetAppError` 등)
- `budget_app/decorators.py`: 공통 예외 처리(`@handle_cli_errors`), 실행 로그 및 소요 시간 측정(`@log_and_time`) 데코레이터
- `budget_app/repository.py`: `transactions.jsonl`, `categories.jsonl`, `budgets.jsonl` 입출력, `yield` 제너레이터 스트리밍, 원자적 재작성
- `budget_app/service.py`: 도메인 검증, 제너레이터 필터 파이프라인, 월별 집계, CSV 가져오기/내보내기
- `budget_app/cli.py`, `budget_app/__main__.py`: `argparse` 기반 CLI 및 대화형 입출력

## 실행 방법
```shell
python -m budget_app --help
```

기본 데이터 저장 폴더는 `./data`이며, `--data-dir <경로>` 옵션으로 변경할 수 있습니다. 실행 로그와 소요 시간을 확인하려면 `--verbose` 옵션을 함께 전달하세요.

## 저장 파일 위치 및 형식
기본 경로(`./data`) 아래 3개의 JSONL 파일로 분리 저장됩니다.

1. `./data/transactions.jsonl`
   ```json
   {"id": "TX-000001", "type": "expense", "date": "2024-01-15", "amount": 15000, "category": "food", "memo": "점심", "tags": ["meal"]}
   ```
2. `./data/categories.jsonl`
   ```json
   {"name": "food"}
   ```
3. `./data/budgets.jsonl`
   ```json
   {"month": "2024-01", "amount": 500000}
   ```

## 주요 명령 예시
```shell
# 거래 추가 (대화형)
python -m budget_app add

# 거래 목록 조회 (최신순, 기본 20건)
python -m budget_app list --limit 10

# 조건 검색 (최신순, 제너레이터 스트리밍)
python -m budget_app search --from 2024-01-01 --to 2024-01-31 --category food --type expense --q 점심 --tag meal

# 거래 수정 (대화형) / 삭제
python -m budget_app update --id TX-000001
python -m budget_app delete --id TX-000001

# 카테고리 관리
python -m budget_app category list
python -m budget_app category add --name cafe
python -m budget_app category remove --name cafe

# 예산 설정 및 월별 요약
python -m budget_app budget set --month 2024-01 --amount 500000
python -m budget_app summary --month 2024-01 --top 3

# CSV 내보내기 / 가져오기
python -m budget_app export --out export.csv --month 2024-01
python -m budget_app export --out range.csv --from 2024-01-01 --to 2024-01-31
python -m budget_app import --from import.csv
```

## import / export CSV 스키마
- **공통 규칙**: UTF-8 인코딩, 첫 줄 헤더 포함

| column | required | 설명 |
| --- | --- | --- |
| date | Y | `YYYY-MM-DD` |
| type | Y | `income` 또는 `expense` |
| category | Y | 등록된 카테고리 |
| amount | Y | 양의 정수 |
| memo | N | 문자열 |
| tags | N | 쉼표(`,`) 구분 문자열 |

- `import` 시 일부 행에 형식 오류나 미등록 카테고리가 포함되어 있으면 유효한 행은 등록하고 오류가 있는 행은 건너뛴 뒤(`imported=N, skipped=M`), 행 번호별 사유를 출력합니다.

## 테스트 실행
```shell
python -m unittest discover -s tests -v
```
