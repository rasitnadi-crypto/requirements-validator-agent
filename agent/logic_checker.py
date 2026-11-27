import re


def check_notification_logic(document):
    """
    Проверяет логическую согласованность требований
    к включению и отправке push-уведомлений.
    """
    findings = []
    lines = document.splitlines()

    f1_line = None
    f3_line = None
    api_enabled_line = None

    for number, line in enumerate(lines, 1):
        lower = line.lower()

        if re.search(r"ф[-–—]\s*1\b", lower):
            f1_line = number

        if re.search(r"ф[-–—]\s*3\b", lower):
            f3_line = number

        if "enabled" in lower and "|" in line:
            api_enabled_line = number

    if f1_line and f3_line:
        f1_text = lines[f1_line - 1].lower()
        f3_text = lines[f3_line - 1].lower()

        if "по умолчанию" in f1_text and "выключено" in f1_text:
            if "включ" not in f3_text:
                findings.append({
                    "title": "Не определено условие отправки push при выключенных уведомлениях",
                    "priority": "MEDIUM",
                    "category": "LOGIC",
                    "kind": "Неполнота бизнес-логики",
                    "confidence": "HIGH",
                    "line": f3_line,
                    "source": "LOGIC_CHECK",
                    "quote": lines[f3_line - 1].strip(),
                    "risk": (
                        "Ф-1 устанавливает выключенное состояние "
                        "уведомлений по умолчанию, но Ф-3 не уточняет, "
                        "проверяется ли переключатель перед отправкой push."
                    ),
                    "recommendation": (
                        "Уточнить, что push отправляется только при "
                        "enabled = 1. При enabled = 0 отправка не выполняется."
                    )
                })

    return findings
