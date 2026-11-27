import re


def extract_range(text):
    """Извлекает числовой диапазон из текста."""
    pattern = r"(\d[\d\s,]*)\s*(?:до|[-–—])\s*(\d[\d\s,]*)"
    match = re.search(pattern, text, re.IGNORECASE)

    if not match:
        return None

    try:
        low = int(match.group(1).replace(" ", "").replace(",", ""))
        high = int(match.group(2).replace(" ", "").replace(",", ""))
        return low, high
    except ValueError:
        return None


def cross_document_analysis(document):
    """Сравнивает диапазон F-1 с диапазоном API amount."""
    lines = document.splitlines()

    business_range = None
    api_range = None
    api_line = None

    for number, line in enumerate(lines, 1):
        lower = line.lower()

        # Ищем Ф-1 независимо от Markdown-выделения.
        if re.search(r"ф[-–—]\s*1\b", lower):
            found = extract_range(line)
            if found:
                business_range = found

        # Ищем строку таблицы с параметром amount.
        if "amount" in lower and "|" in line:
            found = extract_range(line)
            if found:
                api_range = found
                api_line = number

    if business_range is None or api_range is None:
        return []

    if business_range == api_range:
        return []

    return [{
        "title": "Диапазон суммы в API не совпадает с бизнес-требованием F-1",
        "priority": "HIGH",
        "category": "TRACEABILITY",
        "kind": "Несоответствие бизнес-требования и API",
        "confidence": "HIGH",
        "line": api_line,
        "source": "CROSSCHECK",
        "quote": lines[api_line - 1].strip(),
        "risk": (
            "F-1 задаёт диапазон "
            + str(business_range[0]) + "–" + str(business_range[1])
            + ", а API задаёт "
            + str(api_range[0]) + "–" + str(api_range[1])
            + ". Клиент и сервер могут по-разному проверять сумму."
        ),
        "recommendation": (
            "Согласовать диапазон параметра amount с F-1 "
            "и привести бизнес-требование и API к единому значению."
        )
    }]
