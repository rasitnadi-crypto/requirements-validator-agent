import unittest
import subprocess
import sys
import tempfile
from unittest.mock import patch
from pathlib import Path

from agent.crosscheck import cross_document_analysis

from agent.validator import (
    extract_candidates,
    offline_analysis,
    deduplicate_findings,
    get_verdict,
    read_document,
    call_gemini,
)


PROJECT = Path(__file__).resolve().parents[1]


class TestValidator(unittest.TestCase):
    def test_deduplication_preserves_both_sources(self):
        static_finding = {
            "title": "Проверка API",
            "priority": "MEDIUM",
            "category": "API",
            "source": "STATIC",
            "quote": "GET /settings",
        }

        ai_finding = {
            "title": "Риск API",
            "priority": "HIGH",
            "category": "API",
            "source": "AI",
            "quote": "GET /settings",
        }

        result = deduplicate_findings([static_finding, ai_finding])

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["source"], "STATIC + AI")
        self.assertEqual(result[0]["priority"], "HIGH")

    def test_deduplication_preserves_sources_when_static_has_higher_priority(self):
        static_finding = {
            "title": "Проверка API",
            "priority": "CRITICAL",
            "category": "API",
            "source": "STATIC",
            "quote": "GET /settings",
        }

        ai_finding = {
            "title": "Риск API",
            "priority": "MEDIUM",
            "category": "API",
            "source": "AI",
            "quote": "GET /settings",
        }

        result = deduplicate_findings([static_finding, ai_finding])

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["source"], "STATIC + AI")
        self.assertEqual(result[0]["priority"], "CRITICAL")

    def test_extract_requirements_and_steps(self):
        document = (PROJECT / "requirements.md").read_text(encoding="utf-8")
        requirements, steps = extract_candidates(document)

        self.assertEqual(len(requirements), 4)
        self.assertEqual(len(steps), 5)
    def test_extract_english_and_russian_requirement_markers(self):
        document = """
        Ф-1. Пользователь может установить лимит.
        F-1. User can set a spending limit.
        F-2. Client receives a notification.
        """

        requirements, steps = extract_candidates(document)

        self.assertEqual(len(requirements), 3)
    def test_offline_analysis_finds_api_problem(self):
        document = (PROJECT / "requirements.md").read_text(encoding="utf-8")
        findings = offline_analysis(document)

        titles = [item["title"] for item in findings]

        self.assertIn("GET используется для изменения настроек", titles)
        self.assertGreaterEqual(len(findings), 1)

    def test_deduplication_keeps_higher_priority(self):
        findings = [
            {
                "title": "Проблема API",
                "priority": "LOW",
                "category": "API",
                "quote": "Изменение настройки",
            },
            {
                "title": "Проблема API",
                "priority": "HIGH",
                "category": "API",
                "quote": "Изменение настройки",
            },
        ]

        result = deduplicate_findings(findings)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["priority"], "HIGH")

    def test_deduplication_normalizes_whitespace(self):
        findings = [
            {
                "title": "Проблема",
                "priority": "MEDIUM",
                "category": "API",
                "quote": "Изменение настройки API",
            },
            {
                "title": "Проблема",
                "priority": "HIGH",
                "category": "API",
                "quote": "Изменение   настройки API",
            },
        ]

        result = deduplicate_findings(findings)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["priority"], "HIGH")

        self.assertEqual(get_verdict([]), "GO")    
    def test_verdict_go(self):
        self.assertEqual(get_verdict([]), "GO")
    def test_verdict_no_requirements(self):
        self.assertEqual(get_verdict([], 0), "NO-GO")

    def test_verdict_with_conditions(self):
        findings = [
            {"priority": "MEDIUM", "confidence": "HIGH"}
        ]

        self.assertEqual(
            get_verdict(findings),
            "GO WITH CONDITIONS"
        )

    def test_verdict_no_go(self):
        findings = [
            {"priority": "HIGH", "confidence": "HIGH"}
        ]

        self.assertEqual(get_verdict(findings), "NO-GO")

    def test_high_with_medium_confidence_does_not_block(self):
        findings = [
            {"priority": "HIGH", "confidence": "MEDIUM"}
        ]

        self.assertEqual(
            get_verdict(findings),
            "GO WITH CONDITIONS"
        )

    def test_unsupported_file_format(self):
        path = PROJECT / "unsupported_test.docx"

        try:
            path.write_text("test", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_document(path)
        finally:
            if path.exists():
                path.unlink()


    def test_crosscheck_detects_range_mismatch(self):
        document = """
        **Ф-1.** Порог от 1 000 до 1 000 000 тенге.
        | amount | integer | Да | 2 000–1 000 000 | Порог |
        """

        findings = cross_document_analysis(document)

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["priority"], "HIGH")
        self.assertEqual(findings[0]["category"], "TRACEABILITY")

    def test_crosscheck_accepts_matching_ranges(self):
        document = """
        **Ф-1.** Порог от 1 000 до 1 000 000 тенге.
        | amount | integer | Да | 1 000–1 000 000 | Порог |
        """

        findings = cross_document_analysis(document)

        self.assertEqual(len(findings), 0)



    def test_logic_checker_detects_missing_enabled_condition(self):
        from agent.logic_checker import check_notification_logic

        document = """
        * **Ф-1.** По умолчанию уведомление выключено.
        * **Ф-3.** При достижении порога клиент получает push.
        """

        findings = check_notification_logic(document)

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["category"], "LOGIC")
        self.assertEqual(findings[0]["priority"], "MEDIUM")

    def test_logic_checker_accepts_explicit_enabled_condition(self):
        from agent.logic_checker import check_notification_logic

        document = """
        * **Ф-1.** По умолчанию уведомление выключено.
        * **Ф-3.** Push отправляется только при включенном уведомлении.
        """

        findings = check_notification_logic(document)

        self.assertEqual(len(findings), 0)


    @patch("google.genai.Client")
    def test_call_gemini_marks_findings_as_ai(self, mock_client):
        mock_client.return_value.models.generate_content.return_value.text = (
            '[{"title":"Проверка уведомления",'
            '"priority":"HIGH",'
            '"category":"FUNCTIONAL",'
            '"kind":"Неполнота",'
            '"confidence":"HIGH",'
            '"quote":"Клиент получает уведомление",'
            '"risk":"Возможна неоднозначность",'
            '"recommendation":"Уточнить условие"}]'
        )

        document = "Ф-1. Клиент получает уведомление при достижении порога."

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}):
            findings, status = call_gemini(document)

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["source"], "AI")
        self.assertEqual(findings[0]["line"], 1)
        self.assertIn("Gemini-анализ выполнен", status)


    @patch("google.genai.Client")
    def test_call_gemini_accepts_empty_array(self, mock_client):
        mock_client.return_value.models.generate_content.return_value.text = "[]"

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}):
            findings, status = call_gemini("Ф-1. Клиент получает уведомление.")

        self.assertEqual(findings, [])
        self.assertEqual(status, "Gemini-анализ выполнен.")

    @patch("google.genai.Client")
    def test_call_gemini_handles_invalid_json(self, mock_client):
        mock_client.return_value.models.generate_content.return_value.text = "это не JSON"

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}):
            findings, status = call_gemini("Ф-1. Клиент получает уведомление.")

        self.assertEqual(findings, [])
        self.assertIn("AI недоступен", status)

    @patch("google.genai.Client")
    def test_call_gemini_rejects_invented_quote(self, mock_client):
        mock_client.return_value.models.generate_content.return_value.text = (
            '[{"title":"Выдуманное замечание",'
            '"priority":"HIGH",'
            '"category":"API",'
            '"confidence":"HIGH",'
            '"quote":"Несуществующее требование",'
            '"risk":"Риск",'
            '"recommendation":"Исправить"}]'
        )

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}):
            findings, status = call_gemini("Ф-1. Клиент получает уведомление.")

        self.assertEqual(findings, [])
        self.assertEqual(status, "Gemini-анализ выполнен.")


    def test_main_handles_missing_input_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            missing_file = Path(temp_dir) / "missing.md"
            output_file = Path(temp_dir) / "report.md"

            result = subprocess.run(
                [
                    sys.executable,
                    str(PROJECT / "main.py"),
                    str(missing_file),
                    str(output_file),
                    "--offline"
                ],
                cwd=str(PROJECT),
                capture_output=True,
                text=True
            )

            self.assertEqual(result.returncode, 1)
            self.assertIn("не найден", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

if __name__ == "__main__":
    unittest.main()
