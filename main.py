import argparse
import sys
from pathlib import Path
from agent.validator import run_validation


def main():
    p = argparse.ArgumentParser(
        description="Статическая проверка документа требований"
    )
    p.add_argument("input", help="Путь к документу требований (.md/.txt/.pdf)")
    p.add_argument("output", help="Путь к итоговому отчёту (.md)")
    p.add_argument(
        "--offline",
        action="store_true",
        help="Локальный эвристический прогон без LLM"
    )

    args = p.parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)

    if not input_path.exists():
        print(
            f"Ошибка: входной файл '{input_path}' не найден.",
            file=sys.stderr
        )
        sys.exit(1)

    if not input_path.is_file():
        print(
            f"Ошибка: '{input_path}' не является файлом.",
            file=sys.stderr
        )
        sys.exit(1)

    try:
        run_validation(input_path, output_path, offline=args.offline)
    except (OSError, ValueError) as exc:
        print(f"Ошибка обработки документа: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
