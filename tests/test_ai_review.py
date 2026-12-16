"""scripts/ai_review.py のユニットテスト。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from scripts import ai_review


class TestLoadProjectContext(unittest.TestCase):
    def test_loads_existing_docs_and_skips_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "docs").mkdir()
            (root / "docs" / "rules.md").write_text("ルール本文", encoding="utf-8")
            (root / "docs" / "db_course.md").write_text("コースDB設計", encoding="utf-8")

            context = ai_review.load_project_context(root)

            self.assertIn("### docs/rules.md", context)
            self.assertIn("ルール本文", context)
            self.assertIn("### docs/db_course.md", context)
            self.assertIn("コースDB設計", context)
            self.assertNotIn("docs/db_customer.md", context)

    def test_truncates_when_exceeding_max_chars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "docs").mkdir()
            (root / "docs" / "rules.md").write_text("A" * 200, encoding="utf-8")

            context = ai_review.load_project_context(root, max_chars=50)

            self.assertIn("文字数上限のため省略", context)
            self.assertLess(len(context), 100)


class TestGetPrDiff(unittest.TestCase):
    def test_rejects_empty_sha(self) -> None:
        with self.assertRaises(ValueError):
            ai_review.get_pr_diff("", "abc123")

    def test_truncates_large_diff(self) -> None:
        large_diff = "+" * 120
        completed = subprocess.CompletedProcess(
            args=["git", "diff"],
            returncode=0,
            stdout=large_diff,
            stderr="",
        )
        with mock.patch("scripts.ai_review.subprocess.run", return_value=completed) as run_mock:
            result = ai_review.get_pr_diff("base1", "head2", max_chars=50)

        run_mock.assert_called_once_with(
            ["git", "diff", "--no-color", "base1...head2"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertTrue(result.startswith("+" * 50))
        self.assertIn("切り詰めました", result)

    def test_propagates_git_error(self) -> None:
        with mock.patch(
            "scripts.ai_review.subprocess.run",
            side_effect=subprocess.CalledProcessError(128, ["git", "diff"]),
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                ai_review.get_pr_diff("base1", "head2")


class TestPromptAndFormatting(unittest.TestCase):
    def test_build_review_prompt_wraps_untrusted_pr_content(self) -> None:
        prompt = ai_review.build_review_prompt(
            pr_title="feat: 顧客一覧を追加",
            pr_body="",
            project_context="ルール",
            diff_text="+print('ok')",
        )
        self.assertIn("<project_docs>", prompt)
        self.assertIn("<pr_metadata>", prompt)
        self.assertIn("（本文なし）", prompt)
        self.assertIn("<pr_diff>", prompt)
        self.assertIn("+print('ok')", prompt)

    def test_format_review_comment_includes_marker_and_model(self) -> None:
        formatted = ai_review.format_review_comment("問題ありません。", "gemini-3.5-flash-lite")
        self.assertTrue(formatted.startswith(ai_review.COMMENT_MARKER))
        self.assertIn("問題ありません。", formatted)
        self.assertIn("`gemini-3.5-flash-lite`", formatted)
        self.assertIn("試験導入", formatted)

    def test_format_skipped_comment_marks_head_sha_and_drops_old_review(self) -> None:
        formatted = ai_review.format_skipped_comment(
            head_sha="abc1234",
            model="gemini-3.5-flash-lite",
            reason="503 high demand",
        )
        # マーカーがないと次回の正常レビュー時に上書きできず、コメントが乱立する
        self.assertTrue(formatted.startswith(ai_review.COMMENT_MARKER))
        self.assertEqual(formatted.count(ai_review.COMMENT_MARKER), 1)
        self.assertIn("`abc1234`", formatted)
        self.assertIn("AI レビューできませんでした", formatted)
        self.assertIn("503 high demand", formatted)
        self.assertIn("`gemini-3.5-flash-lite`", formatted)


class TestRequestGeminiReview(unittest.TestCase):
    def test_calls_interactions_create_with_expected_parameters(self) -> None:
        fake_client = mock.MagicMock()
        fake_client.interactions.create.return_value = SimpleNamespace(
            output_text="  レビュー結果です。  ",
            status="completed",
        )

        output = ai_review.request_gemini_review(
            prompt="テストプロンプト",
            api_key="dummy-key",
            client=fake_client,
        )

        self.assertEqual(output, "レビュー結果です。")
        self.assertGreaterEqual(ai_review.MAX_OUTPUT_TOKENS, 32_768)
        # model 引数を省略した場合に既定モデルで呼び出されることを確認する
        fake_client.interactions.create.assert_called_once_with(
            model=ai_review.DEFAULT_MODEL,
            system_instruction=ai_review.SYSTEM_INSTRUCTION,
            input="テストプロンプト",
            store=False,
            generation_config={
                "max_output_tokens": ai_review.MAX_OUTPUT_TOKENS,
                "thinking_level": ai_review.DEFAULT_THINKING_LEVEL,
            },
            timeout=ai_review.GEMINI_REQUEST_TIMEOUT_SECONDS,
        )

    def test_raises_when_output_text_is_empty(self) -> None:
        fake_client = mock.MagicMock()
        fake_client.interactions.create.return_value = SimpleNamespace(
            output_text="",
            status="failed",
        )

        with self.assertRaises(RuntimeError):
            ai_review.request_gemini_review(
                prompt="テストプロンプト",
                api_key="dummy-key",
                client=fake_client,
            )

    def test_retries_on_503_error_and_succeeds_on_second_attempt(self) -> None:
        class FakeServiceUnavailableError(Exception):
            status_code = 503

        fake_client = mock.MagicMock()
        fake_client.interactions.create.side_effect = [
            FakeServiceUnavailableError("Error code: 503 - high demand"),
            SimpleNamespace(output_text="再試行で成功しました。", status="completed"),
        ]
        waits: list[float] = []

        output = ai_review.request_gemini_review(
            prompt="テストプロンプト",
            api_key="dummy-key",
            client=fake_client,
            sleep_fn=waits.append,
        )

        self.assertEqual(output, "再試行で成功しました。")
        self.assertEqual(fake_client.interactions.create.call_count, 2)
        self.assertEqual(waits, [ai_review.RETRY_WAIT_SECONDS[0]])

    def test_retries_on_timeout_and_succeeds_on_second_attempt(self) -> None:
        class ReadTimeout(Exception):
            pass

        fake_client = mock.MagicMock()
        fake_client.interactions.create.side_effect = [
            ReadTimeout("timed out"),
            SimpleNamespace(output_text="2回目で成功しました。", status="completed"),
        ]
        waits: list[float] = []

        output = ai_review.request_gemini_review(
            prompt="テストプロンプト",
            api_key="dummy-key",
            client=fake_client,
            sleep_fn=waits.append,
        )

        self.assertEqual(output, "2回目で成功しました。")
        self.assertEqual(fake_client.interactions.create.call_count, 2)
        self.assertEqual(waits, list(ai_review.RETRY_WAIT_SECONDS))

    def test_raises_transient_unavailable_after_exhausting_503_retries(self) -> None:
        err = RuntimeError(
            "Error code: 503 - {'error': {'code': 'service_unavailable'}}"
        )
        fake_client = mock.MagicMock()
        fake_client.interactions.create.side_effect = [err, err]
        waits: list[float] = []

        with self.assertRaises(ai_review.TransientGeminiUnavailableError) as ctx:
            ai_review.request_gemini_review(
                prompt="テストプロンプト",
                api_key="dummy-key",
                client=fake_client,
                sleep_fn=waits.append,
            )

        self.assertIs(ctx.exception.__cause__, err)
        self.assertEqual(fake_client.interactions.create.call_count, 2)
        self.assertEqual(waits, list(ai_review.RETRY_WAIT_SECONDS))

    def test_does_not_retry_non_503_errors(self) -> None:
        class FakeQuotaError(Exception):
            status_code = 429

        for non_retryable in (
            FakeQuotaError("Error code: 429 - quota exceeded"),
            ValueError("bad request"),
        ):
            with self.subTest(error=type(non_retryable).__name__):
                fake_client = mock.MagicMock()
                fake_client.interactions.create.side_effect = non_retryable
                waits: list[float] = []

                with self.assertRaises(type(non_retryable)):
                    ai_review.request_gemini_review(
                        prompt="テストプロンプト",
                        api_key="dummy-key",
                        client=fake_client,
                        sleep_fn=waits.append,
                    )

                self.assertEqual(fake_client.interactions.create.call_count, 1)
                self.assertEqual(waits, [])

    def test_raises_original_error_when_non_retryable_follows_503(self) -> None:
        class FakeServiceUnavailableError(Exception):
            status_code = 503

        class FakeQuotaError(Exception):
            status_code = 429

        quota_err = FakeQuotaError("Error code: 429 - quota exceeded")
        fake_client = mock.MagicMock()
        fake_client.interactions.create.side_effect = [
            FakeServiceUnavailableError("Error code: 503 - high demand"),
            quota_err,
        ]
        waits: list[float] = []

        # 再試行中に 429 へ変わった場合も一時混雑として包まず、元の例外をそのまま伝える
        with self.assertRaises(FakeQuotaError) as ctx:
            ai_review.request_gemini_review(
                prompt="テストプロンプト",
                api_key="dummy-key",
                client=fake_client,
                sleep_fn=waits.append,
            )

        self.assertIs(ctx.exception, quota_err)
        self.assertNotIsInstance(ctx.exception, ai_review.TransientGeminiUnavailableError)
        self.assertEqual(fake_client.interactions.create.call_count, 2)
        self.assertEqual(waits, [ai_review.RETRY_WAIT_SECONDS[0]])

    def test_retries_on_api_timeout_and_chained_timeout_cause(self) -> None:
        class APITimeoutError(Exception):
            pass

        chained_err = RuntimeError("continuation interrupted")
        chained_err.__cause__ = TimeoutError("budget exceeded")

        for retryable_err in (
            APITimeoutError("request timed out"),
            chained_err,
        ):
            with self.subTest(error=type(retryable_err).__name__):
                fake_client = mock.MagicMock()
                fake_client.interactions.create.side_effect = [
                    retryable_err,
                    SimpleNamespace(output_text="再試行後に成功しました。", status="completed"),
                ]
                waits: list[float] = []

                output = ai_review.request_gemini_review(
                    prompt="テストプロンプト",
                    api_key="dummy-key",
                    client=fake_client,
                    sleep_fn=waits.append,
                )

                self.assertEqual(output, "再試行後に成功しました。")
                self.assertEqual(fake_client.interactions.create.call_count, 2)
                self.assertEqual(waits, list(ai_review.RETRY_WAIT_SECONDS))

    def test_create_gemini_client_disables_sdk_internal_retries(self) -> None:
        captured: dict[str, object] = {}

        class FakeHttpRetryOptions:
            def __init__(self, attempts: int) -> None:
                self.attempts = attempts

        class FakeHttpOptions:
            def __init__(self, timeout: int, retry_options: FakeHttpRetryOptions) -> None:
                self.timeout = timeout
                self.retry_options = retry_options

        class FakeClient:
            def __init__(self, api_key: str, http_options: FakeHttpOptions) -> None:
                captured["api_key"] = api_key
                captured["http_options"] = http_options

        fake_types = types.ModuleType("google.genai.types")
        fake_types.HttpOptions = FakeHttpOptions
        fake_types.HttpRetryOptions = FakeHttpRetryOptions

        fake_genai = types.ModuleType("google.genai")
        fake_genai.Client = FakeClient
        fake_genai.types = fake_types

        fake_google = types.ModuleType("google")
        fake_google.genai = fake_genai

        with mock.patch.dict(
            sys.modules,
            {
                "google": fake_google,
                "google.genai": fake_genai,
                "google.genai.types": fake_types,
            },
        ):
            client = ai_review._create_gemini_client("test-api-key")

        self.assertIsInstance(client, FakeClient)
        self.assertEqual(captured["api_key"], "test-api-key")
        http_options = captured["http_options"]
        self.assertIsInstance(http_options, FakeHttpOptions)
        self.assertEqual(
            http_options.timeout,
            ai_review.GEMINI_REQUEST_TIMEOUT_SECONDS * ai_review.MILLISECONDS_PER_SECOND,
        )
        self.assertEqual(http_options.retry_options.attempts, ai_review.SDK_RETRY_ATTEMPTS)
        self.assertEqual(ai_review.SDK_RETRY_ATTEMPTS, 1)


class TestUpsertPrComment(unittest.TestCase):
    def test_creates_new_comment_when_marker_missing(self) -> None:
        with mock.patch("scripts.ai_review._github_request") as req_mock:
            req_mock.side_effect = [
                [{"id": 10, "body": "通常のコメント"}],
                {"html_url": "https://github.com/org/repo/pull/5#issuecomment-11"},
            ]

            url = ai_review.upsert_pr_comment("org/repo", 5, "tok", "本文")

        self.assertEqual(url, "https://github.com/org/repo/pull/5#issuecomment-11")
        self.assertEqual(req_mock.call_args_list[1].args[0], "POST")
        self.assertTrue(req_mock.call_args_list[1].args[1].endswith("/issues/5/comments"))

    def test_updates_existing_comment_when_marker_found(self) -> None:
        with mock.patch("scripts.ai_review._github_request") as req_mock:
            req_mock.side_effect = [
                [{"id": 99, "body": f"{ai_review.COMMENT_MARKER}\n古いレビュー"}],
                {"html_url": "https://github.com/org/repo/pull/5#issuecomment-99"},
            ]

            url = ai_review.upsert_pr_comment("org/repo", 5, "tok", "新しい本文")

        self.assertEqual(url, "https://github.com/org/repo/pull/5#issuecomment-99")
        self.assertEqual(req_mock.call_args_list[1].args[0], "PATCH")
        self.assertTrue(req_mock.call_args_list[1].args[1].endswith("/issues/comments/99"))

    def test_github_request_raises_runtime_error_on_http_error(self) -> None:
        http_err = urllib.error.HTTPError(
            url="https://api.github.com/test",
            code=403,
            msg="Forbidden",
            hdrs=None,
            fp=io.BytesIO(json.dumps({"message": "Forbidden"}).encode("utf-8")),
        )
        with mock.patch("scripts.ai_review.urllib.request.urlopen", side_effect=http_err):
            with self.assertRaises(RuntimeError) as ctx:
                ai_review._github_request("GET", "https://api.github.com/test", "tok")
        self.assertIn("HTTP 403", str(ctx.exception))


class TestMainEntrypoint(unittest.TestCase):
    def test_skips_cleanly_when_api_key_is_unset(self) -> None:
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
            with mock.patch("scripts.ai_review.request_gemini_review") as review_mock:
                exit_code = ai_review.main()

        self.assertEqual(exit_code, 0)
        review_mock.assert_not_called()

    def test_skips_with_exit_zero_on_transient_gemini_unavailable(self) -> None:
        env = {
            "GEMINI_API_KEY": "dummy-key",
            "GITHUB_TOKEN": "tok",
            "GITHUB_REPOSITORY": "AIT-OOP2-2026/webapp-G18",
            "PR_NUMBER": "10",
            "BASE_SHA": "aaa",
            "HEAD_SHA": "bbb",
        }
        stdout_buf = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch("scripts.ai_review.get_pr_diff", return_value="+x = 1"):
                with mock.patch("scripts.ai_review.load_project_context", return_value="ルール"):
                    with mock.patch(
                        "scripts.ai_review.request_gemini_review",
                        side_effect=ai_review.TransientGeminiUnavailableError("503 high demand"),
                    ):
                        with mock.patch(
                            "scripts.ai_review.upsert_pr_comment",
                            return_value="https://github.com/org/repo/pull/10#issuecomment-1",
                        ) as comment_mock:
                            with mock.patch("sys.stdout", stdout_buf):
                                exit_code = ai_review.main()

        self.assertEqual(exit_code, 0)
        self.assertIn("::warning::503 high demand", stdout_buf.getvalue())
        self.assertIn("スキップしました", stdout_buf.getvalue())
        # 古いレビューが最新コミットの結果に見えないよう、スキップ表示で上書きされること
        comment_mock.assert_called_once()
        call_kwargs = comment_mock.call_args.kwargs
        self.assertEqual(call_kwargs["repo"], "AIT-OOP2-2026/webapp-G18")
        self.assertEqual(call_kwargs["pr_number"], 10)
        self.assertEqual(call_kwargs["token"], "tok")
        self.assertEqual(
            call_kwargs["body"],
            ai_review.format_skipped_comment(
                head_sha="bbb",
                model=ai_review.DEFAULT_MODEL,
                reason="503 high demand",
            ),
        )

    def test_propagates_non_transient_gemini_error(self) -> None:
        env = {
            "GEMINI_API_KEY": "dummy-key",
            "GITHUB_TOKEN": "tok",
            "GITHUB_REPOSITORY": "AIT-OOP2-2026/webapp-G18",
            "PR_NUMBER": "10",
            "BASE_SHA": "aaa",
            "HEAD_SHA": "bbb",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch("scripts.ai_review.get_pr_diff", return_value="+x = 1"):
                with mock.patch("scripts.ai_review.load_project_context", return_value="ルール"):
                    with mock.patch(
                        "scripts.ai_review.request_gemini_review",
                        side_effect=RuntimeError("Error code: 401 - invalid api key"),
                    ):
                        with self.assertRaises(RuntimeError):
                            ai_review.main()

    def test_fails_fast_when_required_github_env_missing(self) -> None:
        env = {"GEMINI_API_KEY": "dummy-key", "GITHUB_TOKEN": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaises(ValueError):
                ai_review.main()

    def test_skips_when_diff_is_empty(self) -> None:
        env = {
            "GEMINI_API_KEY": "dummy-key",
            "GITHUB_TOKEN": "tok",
            "GITHUB_REPOSITORY": "AIT-OOP2-2026/webapp-G18",
            "PR_NUMBER": "10",
            "BASE_SHA": "aaa",
            "HEAD_SHA": "bbb",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch("scripts.ai_review.get_pr_diff", return_value="   "):
                with mock.patch("scripts.ai_review.request_gemini_review") as review_mock:
                    exit_code = ai_review.main()

        self.assertEqual(exit_code, 0)
        review_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
