"""AniListClient 单元测试。

使用 unittest.mock 模拟所有 HTTP 请求，不发起真实网络调用。
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

# Ensure the plugin directory is on sys.path so imports resolve.
_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_PLUGIN_DIR = os.path.join(os.path.dirname(_TEST_DIR), "scripts", "mpv-to-bgm")
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

os.chdir(_PLUGIN_DIR)


class TestAniListClientSearch(unittest.TestCase):
    """测试 AniListClient.search 方法的各种场景。"""

    def _make_client(self):
        from src.anilist_client import AniListClient

        return AniListClient()

    # ---- 1. 成功搜索 ----

    @patch("src.anilist_client.requests.post")
    def test_successful_search_returns_dict(self, mock_post):
        """成功搜索时应返回标题 dict。"""
        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.raise_for_status = MagicMock()
        resp_mock.json.return_value = {
            "data": {
                "media": {
                    "title": {
                        "romaji": "Steins;Gate",
                        "english": "Steins;Gate",
                        "native": "STEINS;GATE",
                    }
                }
            }
        }
        mock_post.return_value = resp_mock

        client = self._make_client()
        result = client.search("Steins;Gate")

        self.assertIsNotNone(result)
        self.assertEqual(result["romaji"], "Steins;Gate")
        self.assertEqual(result["english"], "Steins;Gate")
        self.assertEqual(result["native"], "STEINS;GATE")

    # ---- 2. 无结果 ----

    @patch("src.anilist_client.requests.post")
    def test_no_results_returns_none(self, mock_post):
        """API 无结果时应返回 None。"""
        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.raise_for_status = MagicMock()
        resp_mock.json.return_value = {"data": {"media": None}}
        mock_post.return_value = resp_mock

        client = self._make_client()
        result = client.search("nonexistent_anime_xyz")

        self.assertIsNone(result)

    # ---- 3. 网络错误 ----

    @patch("src.anilist_client.requests.post")
    def test_network_error_returns_none(self, mock_post):
        """网络异常时应记录 WARNING 日志并返回 None。"""
        import requests as req

        mock_post.side_effect = req.ConnectionError("connection refused")

        client = self._make_client()
        result = client.search("any_title")

        self.assertIsNone(result)

    # ---- 4a. API 错误 (HTTP 400) ----

    @patch("src.anilist_client.requests.post")
    def test_http_400_error_returns_none(self, mock_post):
        """HTTP 400 响应应返回 None。"""
        import requests as req

        err_resp = MagicMock()
        err_resp.status_code = 400
        err_resp.reason = "Bad Request"
        exc = req.HTTPError("400 Bad Request", response=err_resp)
        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.raise_for_status.side_effect = exc
        mock_post.return_value = mock_response

        client = self._make_client()
        result = client.search("bad_query")

        self.assertIsNone(result)

    # ---- 4b. API 错误 (HTTP 500) ----

    @patch("src.anilist_client.requests.post")
    def test_http_500_error_returns_none(self, mock_post):
        """HTTP 500 响应应返回 None。"""
        import requests as req

        err_resp = MagicMock()
        err_resp.status_code = 500
        err_resp.reason = "Internal Server Error"
        exc = req.HTTPError("500 Server Error", response=err_resp)

        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.raise_for_status.side_effect = exc
        mock_post.return_value = mock_response

        client = self._make_client()
        result = client.search("trigger_500")

        self.assertIsNone(result)

    # ---- 5. 返回字段完整 ----

    @patch("src.anilist_client.requests.post")
    def test_all_fields_present(self, mock_post):
        """验证返回的 dict 包含 romaji、english、native 三个字段。"""
        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.raise_for_status = MagicMock()
        resp_mock.json.return_value = {
            "data": {
                "media": {
                    "title": {
                        "romaji": "Kimetsu no Yaiba",
                        "english": "Demon Slayer: Kimetsu no Yaiba",
                        "native": "鬼滅の刃",
                    }
                }
            }
        }
        mock_post.return_value = resp_mock

        client = self._make_client()
        result = client.search("kimetsu")

        self.assertIn("romaji", result)
        self.assertIn("english", result)
        self.assertIn("native", result)
        self.assertEqual(result["romaji"], "Kimetsu no Yaiba")
        self.assertEqual(result["english"], "Demon Slayer: Kimetsu no Yaiba")
        self.assertEqual(result["native"], "鬼滅の刃")

    # ---- 6. 返回字段部分缺失 ----

    @patch("src.anilist_client.requests.post")
    def test_partial_fields_null(self, mock_post):
        """某些字段为 null 时，仍应返回 title dict（即使有空值）。"""
        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.raise_for_status = MagicMock()
        resp_mock.json.return_value = {
            "data": {
                "media": {
                    "title": {
                        "romaji": "Test Anime",
                        "english": None,
                        "native": "テストアニメ",
                    }
                }
            }
        }
        mock_post.return_value = resp_mock

        client = self._make_client()
        result = client.search("test")

        self.assertIsNotNone(result)
        self.assertEqual(result["romaji"], "Test Anime")
        self.assertIsNone(result["english"])
        self.assertEqual(result["native"], "テストアニメ")

    # ---- 7. User-Agent 设置 ----

    @patch("src.anilist_client.requests.post")
    def test_user_agent_header_set(self, mock_post):
        """验证请求头中设置了正确的 User-Agent。"""
        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.raise_for_status = MagicMock()
        resp_mock.json.return_value = {
            "data": {"media": {"title": {"romaji": "A", "english": None, "native": "A"}}}
        }
        mock_post.return_value = resp_mock

        client = self._make_client()
        client.search("any")

        mock_post.assert_called_once()
        headers = mock_post.call_args[1]["headers"]
        self.assertEqual(headers["User-Agent"], "mpv-bgm-sync/1.0")
        self.assertEqual(headers["Content-Type"], "application/json")

    # ---- GraphQL 查询验证 ----

    @patch("src.anilist_client.requests.post")
    def test_graphql_query_correct(self, mock_post):
        """验证发送的 GraphQL 查询语句正确。"""
        import re

        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.raise_for_status = MagicMock()
        resp_mock.json.return_value = {
            "data": {"media": {"title": {"romaji": "X", "english": None, "native": "X"}}}
        }
        mock_post.return_value = resp_mock

        client = self._make_client()
        client.search("Test Title")

        mock_post.assert_called_once()
        body = mock_post.call_args[1]["json"]
        query = body["query"]

        self.assertIn("Media(", query)
        self.assertIn("search:", query)
        self.assertIn("type: ANIME", query)
        self.assertIn("romaji", query)
        self.assertIn("english", query)
        self.assertIn("native", query)

        self.assertEqual(body["variables"]["search"], "Test Title")

    # ---- 额外：GraphQL errors 在 response 中 ----

    @patch("src.anilist_client.requests.post")
    def test_graphql_errors_in_response_return_none(self, mock_post):
        """API 返回 errors 数组时应返回 None。"""
        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.raise_for_status = MagicMock()
        resp_mock.json.return_value = {
            "errors": [{"message": "Validation error"}]
        }
        mock_post.return_value = resp_mock

        client = self._make_client()
        result = client.search("bad_query")

        self.assertIsNone(result)

    # ---- 额外：无效的 JSON 响应 ----

    @patch("src.anilist_client.requests.post")
    def test_invalid_json_response_returns_none(self, mock_post):
        """JSON 解析失败时应返回 None。"""
        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.raise_for_status = MagicMock()
        resp_mock.json.side_effect = ValueError("invalid json")
        mock_post.return_value = resp_mock

        client = self._make_client()
        result = client.search("any")

        self.assertIsNone(result)


class TestAniListClientGetAnimeInfo(unittest.TestCase):
    """测试 AniListClient.get_anime_info 方法。"""

    def _make_client(self):
        from src.anilist_client import AniListClient

        return AniListClient()

    @patch("src.anilist_client.requests.post")
    def test_success_by_mal_id(self, mock_post):
        """通过 MAL ID 获取成功时应返回包含 mal_id 的 dict。"""
        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.raise_for_status = MagicMock()
        resp_mock.json.return_value = {
            "data": {
                "media": {
                    "title": {
                        "romaji": "Attack on Titan",
                        "english": "Attack on Titan",
                        "native": "進撃の巨人",
                    },
                    "malId": 16498,
                }
            }
        }
        mock_post.return_value = resp_mock

        client = self._make_client()
        result = client.get_anime_info(16498)

        self.assertIsNotNone(result)
        self.assertEqual(result["romaji"], "Attack on Titan")
        self.assertEqual(result["native"], "進撃の巨人")
        self.assertEqual(result["mal_id"], 16498)

    @patch("src.anilist_client.requests.post")
    def test_not_found_returns_none(self, mock_post):
        """MAL ID 不存在时返回 None。"""
        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.raise_for_status = MagicMock()
        resp_mock.json.return_value = {"data": {"media": None}}
        mock_post.return_value = resp_mock

        client = self._make_client()
        result = client.get_anime_info(999999)

        self.assertIsNone(result)

    @patch("src.anilist_client.requests.post")
    def test_network_error_returns_none(self, mock_post):
        """网络错误时返回 None。"""
        import requests as req

        mock_post.side_effect = req.Timeout("timeout")

        client = self._make_client()
        result = client.get_anime_info(123)

        self.assertIsNone(result)


class TestAniListClientRateLimit(unittest.TestCase):
    """测试 AniListClient 的速率限制处理。"""

    def _make_client(self):
        from src.anilist_client import AniListClient

        return AniListClient()

    @patch("src.anilist_client.time.sleep")
    @patch("src.anilist_client.requests.post")
    def test_rate_limit_retry(self, mock_post, mock_sleep):
        """首次 429 后等待重试，第二次成功。"""
        # First call returns 429
        err_resp = MagicMock()
        err_resp.status_code = 429
        err_resp.reason = "Too Many Requests"
        import requests as req
        http_exc = req.HTTPError("429 Too Many Requests", response=err_resp)

        first_resp = MagicMock()
        first_resp.status_code = 429
        first_resp.raise_for_status.side_effect = http_exc

        # Second call succeeds
        second_resp = MagicMock()
        second_resp.status_code = 200
        second_resp.raise_for_status = MagicMock()
        second_resp.json.return_value = {
            "data": {
                "media": {
                    "title": {
                        "romaji": "Retry Worked",
                        "english": "Retry Worked",
                        "native": "リトライ成功",
                    }
                }
            }
        }

        mock_post.side_effect = [first_resp, second_resp]

        client = self._make_client()
        result = client.search("rate_limited")

        self.assertIsNotNone(result)
        self.assertEqual(result["romaji"], "Retry Worked")
        mock_sleep.assert_called_once_with(60)

    @patch("src.anilist_client.time.sleep")
    @patch("src.anilist_client.requests.post")
    def test_rate_limit_both_fail_return_none(self, mock_post, mock_sleep):
        """两次都 429 时返回 None。"""
        import requests as req

        err_resp = MagicMock()
        err_resp.status_code = 429
        http_exc = req.HTTPError("429 Too Many Requests", response=err_resp)

        bad_resp = MagicMock()
        bad_resp.status_code = 429
        bad_resp.raise_for_status.side_effect = http_exc

        mock_post.side_effect = [bad_resp, bad_resp]

        client = self._make_client()
        result = client.search("still_limited")

        self.assertIsNone(result)
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once_with(60)


if __name__ == "__main__":
    unittest.main()
