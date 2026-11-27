import json
import os
import re
from agent.crosscheck import cross_document_analysis
from agent.logic_checker import check_notification_logic
from pathlib import Path
from datetime import datetime

VERSION = "1.2.0"


def read_document(path: Path) -> str:
    suffix = path.suffix.lower()

    if suffix in (".md", ".txt"):
        return path.read_text(encoding="utf-8")

    if suffix == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages)

    raise ValueError("Поддерживаются только PDF, MD и TXT.")


def source_lines(document):
    return document.splitlines()


def find_line(lines, pattern, flags=re.IGNORECASE):
    for number, line in enumerate(lines, 1):
        if re.search(pattern, line, flags):
            return number, line.strip()
    return None, None


def make_finding(title, priority, category, kind, confidence,
                 line_number, quote, risk, recommendation):
    return {
        "title": title,
        "priority": priority,
        "category": category,
        "kind": kind,
        "confidence": confidence,
        "line": line_number,
        "source": "STATIC",
        "quote": quote,
        "risk": risk,
        "recommendation": recommendation,
    }



def extract_candidates(document):
    requirements = []
    algorithm_steps = []

    for number, line in enumerate(source_lines(document), 1):
        clean = line.strip()

        # Убираем маркеры списка Markdown.
        normalized = clean
        if normalized.startswith("* ") or normalized.startswith("- "):
            normalized = normalized[2:].strip()

        # Убираем жирное выделение Markdown.
        normalized = normalized.lstrip("*").strip()

        # Распознаём Ф-1, Ф-2, Ф-3 и другие требования.
        upper = normalized.upper()

        if re.match(r"^(?:Ф|F)\s*[-–—]\s*\d+", upper):
            requirements.append({
                "line": number,
                "text": clean
            })
            continue

        # Отдельно распознаём нумерованные шаги алгоритма.
        parts = clean.split(".", 1)
        if len(parts) == 2 and parts[0].strip().isdigit():
            text = parts[1].strip()
            keywords = (
                "проверить", "проверка", "вернуть", "заменить",
                "сохранить", "получить", "отправить", "передать",
                "обновить"
            )

            if any(word in text.lower() for word in keywords):
                algorithm_steps.append({
                    "line": number,
                    "text": clean
                })

    return requirements, algorithm_steps


def offline_analysis(document):
    lines = source_lines(document)
    findings = []

    def add(pattern, title, priority, category, kind, confidence,
            risk, recommendation, flags=re.IGNORECASE):
        number, quote = find_line(lines, pattern, flags)
        if number:
            findings.append(make_finding(
                title, priority, category, kind, confidence,
                number, quote, risk, recommendation
            ))

    # API: GET не должен менять состояние ресурса.
    add(
        r"\|\s*\*\*REST type\*\*\s*\|\s*GET",
        "GET используется для изменения настроек",
        "HIGH", "API", "Дефект проектирования", "HIGH",
        "GET предназначен для безопасного чтения. Изменение состояния через GET "
        "может приводить к нежелательным повторным запросам и проблемам кеширования.",
        "Использовать PUT/PATCH для изменения настройки или POST согласно API-контракту."
    )

    # Смешение чтения и сохранения в описании операции.
    add(
        r"Сохранение порога.*чтение порога|чтение порога.*сохранение порога",
        "Описание API смешивает чтение и сохранение",
        "HIGH", "API", "Несогласованность документации", "HIGH",
        "Разработчик может неверно понять назначение endpoint и реализовать не ту операцию.",
        "Разделить операции чтения и сохранения либо привести описание к фактическому назначению метода."
    )

    # ERROR в примере успешного HTTP-ответа.
    error_line, error_quote = find_line(
        lines, r'"result"\s*:\s*"ERROR"'
    )
    if error_line:
        context = "\n".join(lines[max(0, error_line - 8):error_line])
        if re.search(r"200|Successful|успеш", context, re.IGNORECASE):
            findings.append(make_finding(
                "Пример HTTP 200 содержит бизнес-ошибку",
                "HIGH", "API", "Неоднозначность контракта", "MEDIUM",
                error_line, error_quote,
                "Клиент может ориентироваться на HTTP-статус и ошибочно трактовать результат как успешный.",
                "Уточнить, возвращается ли ERROR с HTTP 200 или ошибка должна иметь отдельный HTTP-статус. Зафиксировать единый контракт."
            ))

    # Неоднозначность 200/201.
    add(
        r"200.*201|201.*200|200\.\s*Successful\s*[—-]\s*Created",
        "Неоднозначность между HTTP 200 и HTTP 201",
        "MEDIUM", "API", "Неоднозначность", "HIGH",
        "Неясно, какой статус должен возвращать сервер при сохранении или обновлении настройки.",
        "Определить единое правило использования 200, 201 или 204 и привести примеры в соответствие."
    )

    # Content-Type и отсутствие тела.
    content_line, content_quote = find_line(
        lines, r"Content-Type.*application/json"
    )
    if content_line:
        surrounding = "\n".join(lines[max(0, content_line - 5):content_line + 12])
        if re.search(r"query|тело запроса|body|не используется|не передаётся",
                     surrounding, re.IGNORECASE):
            findings.append(make_finding(
                "Неясно, используется ли JSON-тело запроса",
                "MEDIUM", "API", "Недостаток информации", "MEDIUM",
                content_line, content_quote,
                "Клиент и сервер могут по-разному понимать формат и расположение параметров запроса.",
                "Явно указать, что параметры передаются в query, а тело отсутствует, либо описать JSON-тело."
            ))

    # Возвраты и пересчёт расходов.
    add(
        r"Возврат уменьшает расходы месяца исходной покупки",
        "Не полностью определена логика возврата покупки",
        "HIGH", "BUSINESS", "Недостаток информации", "HIGH",
        "Неясно, как пересчитывается закрытый месяц, учитывается частичный возврат и влияет ли возврат на уже отправленное уведомление.",
        "Описать сценарии полного и частичного возврата, пересчёт закрытого месяца и поведение после отправки push."
    )

    # Идемпотентность: одно правило, без дублирования.
    idempotency_line, idempotency_quote = find_line(
        lines, r"повторная доставка.*событи"
    )
    if idempotency_line:
        findings.append(make_finding(
            "Не определён механизм идемпотентности событий",
            "HIGH", "INTEGRATION", "Недостаток технической спецификации", "HIGH",
            idempotency_line, idempotency_quote,
            "Без идентификатора события и механизма дедупликации повторная доставка может повторно увеличить расходы.",
            "Определить уникальный event ID, хранение обработанных событий, дедупликацию и атомарность обновления расходов."
        ))

    # Production URL.
    add(
        r"Prod\s*:\s*[—–-]",
        "Производственный URL не указан",
        "LOW", "API", "Требует экспертного подтверждения", "LOW",
        "По документу нельзя определить production endpoint для интеграции.",
        "Указать production URL или явно обозначить, что он будет предоставлен на следующем этапе."
    )

    # Незавершённый чек-лист: ищем именно строки-шаблоны.
    checklist_line, checklist_quote = find_line(
        lines,
        r"(☐|□|\[\s*\])|да\s*/\s*нет|yes\s*/\s*no"
    )
    if checklist_line:
        findings.append(make_finding(
            "Чек-лист ревью содержит незаполненные пункты",
            "LOW", "DOCUMENTATION", "Требует экспертного подтверждения", "LOW",
            checklist_line, checklist_quote,
            "Нельзя подтвердить, какие проверки документа были выполнены.",
            "Заполнить статусы чек-листа или обозначить его как шаблон, который будет заполнен позднее."
        ))

    # Согласование: проверяем строки с пустыми полями, а не только заголовок.
    approval_line, approval_quote = find_line(
        lines,
        r"\|\s*(\|\s*){2,}$|^\s*\|\s*[-—]\s*\|\s*[-—]\s*\|\s*[-—]\s*\|"
    )
    if approval_line:
        findings.append(make_finding(
            "В таблице согласования обнаружены незаполненные поля",
            "LOW", "GOVERNANCE", "Требует экспертного подтверждения", "LOW",
            approval_line, approval_quote,
            "Не зафиксированы ответственные лица или результаты согласования.",
            "Заполнить сведения о согласующих либо указать текущий статус согласования."
        ))

    # 403/404 — не объявляем противоречием.
    foreign_line, foreign_quote = find_line(
        lines, r"для чужой карты возвращается 404"
    )
    if foreign_line:
        findings.append(make_finding(
            "Требуется подтвердить политику 403/404 для чужой карты",
            "LOW", "SECURITY", "Требует экспертного подтверждения", "LOW",
            foreign_line, foreign_quote,
            "Необходимо убедиться, что выбранное поведение соответствует политике безопасности API.",
            "Явно зафиксировать решение: скрывать существование чужой карты через 404 или возвращать 403."
        ))

    # Удаление дубликатов по нормализованному смысловому ключу.
    unique = []
    seen = set()
    for item in findings:
        key = (
            re.sub(r"[^a-zа-я0-9]", "", item["title"].lower()),
            item["line"],
            item["quote"].lower()
        )
        if key not in seen:
            seen.add(key)
            unique.append(item)

    return unique


def call_gemini(document):
    try:
        from dotenv import load_dotenv
        from google import genai
        from google.genai import types

        load_dotenv()
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            return [], "GEMINI_API_KEY не найден; выполнен офлайн-анализ."

        model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=120000)
        )

        prompt = """
Ты — эксперт по анализу требований ПО.
Проверь документ на неоднозначность, неполноту, противоречия,
проверяемость, реализуемость, API и интеграционные риски.

Верни только JSON-массив. Для каждого замечания используй поля:
title, priority, category, kind, confidence, quote, risk, recommendation.
priority: CRITICAL/HIGH/MEDIUM/LOW.
confidence: HIGH/MEDIUM/LOW.
quote должна быть дословной цитатой из документа.
Не придумывай отсутствующие факты. Не дублируй одно замечание.
Документ:
""" + document

        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1
            )
        )

        data = json.loads(response.text or "[]")
        if not isinstance(data, list):
            return [], "Gemini вернул неожиданный формат."

        verified = []
        for item in data:
            if not isinstance(item, dict):
                continue
            quote = str(item.get("quote", "")).strip()

            def normalize_quote(value):
                return re.sub(r"\\s+", " ", value).strip().lower()

            normalized_quote = normalize_quote(quote)

            if not normalized_quote:
                continue

            line_number = None

            for i, line in enumerate(source_lines(document), 1):
                if normalized_quote in normalize_quote(line):
                    line_number = i
                    break

            if line_number is None:
                normalized_document = normalize_quote(document)
                if normalized_quote not in normalized_document:
                    continue

                normalized_lines = [
                    normalize_quote(line)
                    for line in source_lines(document)
                ]

                for i, line in enumerate(normalized_lines, 1):
                    if normalized_quote in line:
                        line_number = i
                        break

            if line_number is None:
                continue

            priority = str(item.get("priority", "MEDIUM")).upper()
            if priority not in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
                priority = "MEDIUM"

            confidence = str(item.get("confidence", "MEDIUM")).upper()
            if confidence not in ("HIGH", "MEDIUM", "LOW"):
                confidence = "MEDIUM"

            finding = make_finding(
                str(item.get("title", "Замечание AI")),
                priority,
                str(item.get("category", "GENERAL")),
                str(item.get("kind", "Потенциальный риск")),
                confidence,
                line_number,
                quote,
                str(item.get("risk", "Требуется экспертная проверка.")),
                str(item.get("recommendation", "Уточнить требование."))
            )
            finding["source"] = "AI"
            verified.append(finding)

        return verified, "Gemini-анализ выполнен."
    except Exception as exc:
        return [], "AI недоступен; использован офлайн-анализ (" + str(exc)[:180] + ")"


def deduplicate_findings(findings):
    result = []
    positions = {}

    priority_rank = {
        "LOW": 1,
        "MEDIUM": 2,
        "HIGH": 3,
        "CRITICAL": 4
    }

    for item in findings:
        quote = re.sub(
            r"\s+", " ", item.get("quote", "").strip().lower()
        )
        title = re.sub(
            r"\s+", " ", item.get("title", "").strip().lower()
        )

        key = (
            item.get("category", ""),
            quote if quote else title
        )

        if key not in positions:
            positions[key] = len(result)
            result.append(item)
            continue

        index = positions[key]
        old_item = result[index]

        sources = set(
            str(old_item.get("source", "STATIC")).split(" + ")
            + str(item.get("source", "STATIC")).split(" + ")
        )

        old_priority = priority_rank.get(old_item.get("priority"), 0)
        new_priority = priority_rank.get(item.get("priority"), 0)

        if new_priority > old_priority:
            result[index] = item

        source_order = ("STATIC", "CROSSCHECK", "LOGIC_CHECK", "AI")
        ordered_sources = [s for s in source_order if s in sources]
        ordered_sources.extend(sorted(s for s in sources if s not in source_order))
        result[index]["source"] = " + ".join(ordered_sources)

    return result


def get_verdict(findings, requirements_count=None):

    if requirements_count == 0:
        return "NO-GO"

    high_confidence_blockers = [
        f for f in findings
        if f["priority"] in ("CRITICAL", "HIGH")
        and f.get("confidence") == "HIGH"
    ]

    critical = [
        f for f in findings
        if f["priority"] == "CRITICAL"
        and f.get("confidence") != "LOW"
    ]

    if critical or high_confidence_blockers:
        return "NO-GO"

    if findings:
        return "GO WITH CONDITIONS"

    return "GO"


def render_report(output_path, input_path, findings, requirements, steps,
                  mode, ai_status):
    counts = {
        level: sum(1 for f in findings if f["priority"] == level)
        for level in ("CRITICAL", "HIGH", "MEDIUM", "LOW")
    }

    verdict = get_verdict(findings, len(requirements))
    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")

    if mode == "HYBRID":
        model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    else:
        model_name = "Не использовалась (OFFLINE)"

    output = [
        "# REQUIREMENTS VALIDATOR AGENT — ОТЧЁТ",
        "",
        "## 1. Паспорт проверки",
        "",
        "- Документ: `" + input_path.name + "`",
        "- Версия агента: " + VERSION,
        "- Дата: " + now,
        "- Режим: " + mode,
        "- Модель: " + model_name,
        "- Функциональных требований извлечено: " + str(len(requirements)),
        "- Шагов алгоритма выделено отдельно: " + str(len(steps)),
        "- Найдено уникальных замечаний: " + str(len(findings)),
        "- AI: " + ai_status,
        "",
        "## Итоговое решение: " + verdict,
        "",
        "> Автоматический вердикт является рекомендацией. Окончательное решение принимает эксперт.",
        "",
        "## 2. Сводка по приоритетам",
        "",
        "- Critical: " + str(counts["CRITICAL"]),
        "- High: " + str(counts["HIGH"]),
        "- Medium: " + str(counts["MEDIUM"]),
        "- Low: " + str(counts["LOW"]),
        "",
        "## 3. Трассировка извлечённых требований",
        "",
        "| ID в отчёте | ID в документе | Краткая формулировка | Цитата из документа |",
        "|---|---|---|---|"
    ]

    for index, item in enumerate(requirements, 1):
        original = item["text"].strip()
        match = re.search(r"(?:Ф|F)\s*[-–—]\s*(\d+)", original, re.IGNORECASE)
        source_id = ("Ф-" + match.group(1)) if match else "Не указан"
        short_text = re.sub(
            r"^\s*[*\-•]?\s*(?:\*\*)?\s*(?:Ф|F)\s*[-–—]\s*\d+\s*\.?\s*(?:\*\*)?\s*",
            "",
            original,
            flags=re.IGNORECASE
        ).strip()
        safe_text = short_text.replace("|", r"\|")
        safe_quote = original.replace("|", r"\|").replace("`", "'")
        output.append(
            "| R-" + str(index).zfill(3) +
            " | " + source_id +
            " | " + safe_text +
            " | `" + safe_quote + "` |"
        )

    output.extend([
        "",
        "## 4. Критерии качества требований",
        "",
        "При формировании правил анализа использованы в качестве методических ориентиров "
        "ISO/IEC/IEEE 29148:2018 (пункты 5.2.5 и 5.2.6) и IEEE Std 830-1998 (пункт 4.3).",
        "",
        "Рассматриваемые характеристики качественных требований и спецификации:",
        "",
        "- Однозначность и согласованность формулировок.",
        "- Полнота описания условий, ограничений и результатов.",
        "- Проверяемость и возможность сформировать критерии приёмки.",
        "- Прослеживаемость требований.",
        "- Отсутствие противоречий между отдельными требованиями и разделами документа.",
        "",
        "Автоматически проверяются только характеристики и ситуации, для которых "
        "реализованы соответствующие статические, логические и AI-правила. "
        "Этот анализ не является полной проверкой соответствия стандартам.",
        "",
        "## 5. Найденные проблемы",
        ""
    ])

    if not findings:
        output.append("Замечаний не обнаружено.")
        output.append("Это не гарантирует полноту и корректность требований.")
    else:
        for index, item in enumerate(findings, 1):
            output.extend([
                "### F-" + str(index).zfill(3) + " — " + item["title"],
                "",
                "- Приоритет: **" + item["priority"] + "**",
                "- Категория: " + item["category"],
                "- Тип: " + item["kind"],
                "- Уверенность: " + item["confidence"],
                "- Строка: " + str(item["line"] or "не определена"),
                "- Источник: " + item["source"],
                "- Цитата: `" + item["quote"].replace("`", "'") + "`",
                "- Риск: " + item["risk"],
                "- Рекомендация: " + item["recommendation"],
                ""
            ])

    output.extend([
        "## 6. Извлечённые функциональные требования",
        ""
    ])

    if requirements:
        for index, item in enumerate(requirements, 1):
            output.append(
                str(index) + ". Строка " + str(item["line"]) + ": " + item["text"]
            )
    else:
        output.append("Функциональные требования по шаблону Ф-N не обнаружены.")

    output.extend([
        "",
        "## 7. Шаги алгоритма и сценарии обработки",
        ""
    ])

    if steps:
        for index, item in enumerate(steps, 1):
            output.append(
                str(index) + ". Строка " + str(item["line"]) + ": " + item["text"]
            )
    else:
        output.append("Отдельные шаги алгоритма не обнаружены.")

    critical_findings = [
        item for item in findings
        if item["priority"] in ("CRITICAL", "HIGH")
    ]

    output.extend([
        "",
        "## 8. Критичные дефекты и приоритет исправления",
        ""
    ])

    if critical_findings:
        output.append("До передачи документа в разработку рекомендуется устранить следующие замечания:")
        output.append("")
        for item in critical_findings:
            output.append(
                "- **" + item["priority"] + "** — " + item["title"] +
                ". Строка: " + str(item["line"] or "не определена") +
                ". Рекомендация: " + item["recommendation"]
            )
    else:
        output.append("Замечаний с приоритетом CRITICAL или HIGH не обнаружено.")

    output.extend([
        "",
        "## 9. Итоговая рекомендация",
        ""
    ])

    if verdict == "NO-GO":
        output.append(
            "Не рекомендуется начинать полноценную разработку и тестирование "
            "по текущей версии документа. Сначала необходимо устранить критичные "
            "замечания, уточнить противоречивые и неполные требования, затем провести повторную проверку."
        )
    elif verdict == "GO WITH CONDITIONS":
        output.append(
            "Начало разработки возможно после рассмотрения замечаний и согласования "
            "условий, указанных в отчёте."
        )
    else:
        output.append(
            "По результатам автоматической проверки блокирующие замечания не обнаружены. "
            "Перед началом работ документ всё равно должен быть рассмотрен ответственным экспертом."
        )

    output.extend([
        "",
        "## 10. Ограничения анализа",
        "",
        "- Статические проверки обнаруживают только предусмотренные правилами паттерны.",
        "- AI-замечания включаются только при точном совпадении цитаты с исходным документом.",
        "- Уверенность отражает оценку анализатора, а не доказанную истинность замечания.",
        "- Отсутствие замечаний не гарантирует полноту или корректность требований.",
        "- Указание стандартов не означает полной автоматической проверки соответствия им.",
        "- Финальное решение требует проверки специалистом.",
        ""
    ])

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_text("\n".join(output), encoding="utf-8")

def run_validation(input_path: Path, output_path: Path, offline=False):
    document = read_document(input_path)

    requirements, steps = extract_candidates(document)
    findings = offline_analysis(document)
    findings.extend(cross_document_analysis(document))
    findings.extend(check_notification_logic(document))

    mode = "OFFLINE"
    ai_status = "Gemini не запускался."

    if not offline:
        ai_findings, ai_status = call_gemini(document)
        if ai_findings:
            findings.extend(ai_findings)
            mode = "HYBRID"

    findings = deduplicate_findings(findings)

    render_report(
        output_path,
        input_path,
        findings,
        requirements,
        steps,
        mode,
        ai_status
    )


    verdict = get_verdict(findings, len(requirements))
    print("Отчёт записан:", output_path)
    print("Версия агента:", VERSION)
    print("Найдено уникальных замечаний:", len(findings))
    print("Извлечено функциональных требований:", len(requirements))
    print("Выделено шагов алгоритма:", len(steps))
    print("Решение:", verdict)
