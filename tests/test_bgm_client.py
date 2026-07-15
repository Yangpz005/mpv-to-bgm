"""BangumiClient 单元测试。

使用 unittest.mock 模拟所有 HTTP 请求，不发起真实网络调用。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, call, patch

# Ensure the plugin directory is on sys.path so imports resolve.
_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_PLUGIN_DIR = os.path.join(os.path.dirname(_TEST_DIR), "scripts", "mpv-to-bgm")
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

os.chdir(_PLUGIN_DIR)


class TestBangumiClientRequest(unittest.TestCase):
    """测试 _request 方法的重试逻辑和速率限制等待。"""

    def _make_client(self):
        config = {
            "bangumi": {
                "client_id": "test-id",
                "client_secret": "test-secret",
                "access_token": "test-token",
                "refresh_token": "test-refresh",
            },
            "sync": {"threshold": 0.9, "ignore_keywords": []},
            "cache": {"db_path": "/tmp/cache.db"},
            "log_level": "DEBUG",
        }
        from src.bgm_client import BangumiClient

        return BangumiClient(config)

    @patch("src.bgm_client.requests.request")
    def test_no_retry_on_success(self, mock_request):
        """首次请求成功不应重试。"""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_request.return_value = mock_resp

        client = self._make_client()
        client._request("GET", "https://example.com/api")

        mock_request.assert_called_once()

    @patch("src.bgm_client.time.sleep")
    def test_retries_on_network_error(self, mock_sleep):
        """网络错误应触发指数退避重试。"""
        import requests as req

        exc = req.RequestException("connection refused")

        with patch("src.bgm_client.requests.request", side_effect=exc):
            client = self._make_client()
            with self.assertRaises(req.RequestException):
                client._request("GET", "https://example.com/api", max_retries=3)

        # 4 total attempts = initial + 3 retries
        # Each attempt has a rate-limit sleep(1); retries also have backoff sleep.
        # Attempt 0: 1 sleep; Attempts 1-3: 2 sleeps each = 1 + 6 = 7 total
        self.assertEqual(7, mock_sleep.call_count)

    @patch("src.bgm_client.requests.request")
    def test_respects_max_retries_zero(self, mock_request):
        """max_retries=0 时不重试。"""
        mock_request.side_effect = Exception("fail")

        client = self._make_client()
        with self.assertRaises(Exception):
            client._request("GET", "https://example.com/api", max_retries=0)

        mock_request.assert_called_once()


class TestBangumiClientSearchSubject(unittest.TestCase):
    """测试 search_subject 的搜索和选择逻辑。"""

    def _make_client_and_config(self):
        config = {
            "bangumi": {
                "client_id": "cid",
                "client_secret": "csec",
                "access_token": "atok",
                "refresh_token": "rtok",
            },
            "sync": {"threshold": 0.9, "ignore_keywords": []},
            "cache": {"db_path": "/tmp/cache.db"},
            "log_level": "INFO",
        }
        from src.bgm_client import BangumiClient

        return BangumiClient(config), config

    @patch("src.bgm_client.requests.request")
    def test_exact_name_match(self, mock_request):
        """名称精确匹配时应返回对应条目，confidence=100。"""
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [
                {"id": 111, "name": "Steins;Gate", "name_cn": "命运石之门"},
                {"id": 222, "name": "Steins;Gate 0", "name_cn": "命运石之门 0"},
            ]
        }
        mock_request.return_value = mock_resp

        client, _ = self._make_client_and_config()
        sid, conf = client.search_subject("Steins;Gate")
        self.assertEqual(sid, 111)
        self.assertEqual(conf, 100.0)

    @patch("src.bgm_client.requests.request")
    def test_exact_name_cn_match(self, mock_request):
        """中文名精确匹配也应命中，confidence=100。"""
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [
                {"id": 111, "name": "Steins;Gate", "name_cn": "命运石之门"},
                {"id": 222, "name": "Steins;Gate 0", "name_cn": "命运石之门 0"},
            ]
        }
        mock_request.return_value = mock_resp

        client, _ = self._make_client_and_config()
        sid, conf = client.search_subject("命运石之门")
        self.assertEqual(sid, 111)
        self.assertEqual(conf, 100.0)

    @patch("src.bgm_client.requests.request")
    def test_high_similarity_auto_select(self, mock_request):
        """高相似度(>=90%%)时自动选择，confidence为实际值。"""
        # "Steins Gate"(无分号) 与 "Steins;Gate" 的相似度很高
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [
                {"id": 111, "name": "Steins;Gate", "name_cn": "命运石之门"},
                {"id": 222, "name": "Steins;Gate 0", "name_cn": "命运石之门 0"},
            ]
        }
        mock_request.return_value = mock_resp

        client, _ = self._make_client_and_config()
        sid, conf = client.search_subject("Steins Gate")
        self.assertIsNotNone(sid)
        self.assertGreaterEqual(conf, 90.0)
        self.assertLessEqual(conf, 100.0)

    @patch("src.bgm_client.requests.request")
    def test_medium_similarity_selects_with_warning(self, mock_request):
        """中等相似度(70-90%%)时选择最高分但记录 WARNING。"""
        # "Stines Gate"(少n且无分号) 与 "Steins;Gate" 相似度中等
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [
                {"id": 111, "name": "Steins;Gate", "name_cn": "命运石之门"},
                {"id": 222, "name": "Steins;Gate 0", "name_cn": "命运石之门 0"},
            ]
        }
        mock_request.return_value = mock_resp

        client, _ = self._make_client_and_config()
        sid, conf = client.search_subject("Stines Gate")
        self.assertIsNotNone(sid)
        self.assertGreaterEqual(conf, 70.0)
        self.assertLess(conf, 90.0)

    @patch("src.bgm_client.requests.request")
    def test_low_similarity_returns_none(self, mock_request):
        """低相似度(<70%%)视为失败，返回 (None, 0.0)。"""
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [
                {"id": 111, "name": "Steins;Gate", "name_cn": "命运石之门"},
                {"id": 222, "name": "Steins;Gate 0", "name_cn": "命运石之门 0"},
            ]
        }
        mock_request.return_value = mock_resp

        client, _ = self._make_client_and_config()
        sid, conf = client.search_subject("Test Anime")
        self.assertIsNone(sid)
        self.assertEqual(conf, 0.0)

    @patch("src.bgm_client.requests.request")
    def test_empty_results_return_none(self, mock_request):
        """无搜索结果时返回 (None, 0.0)。"""
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}
        mock_request.return_value = mock_resp

        client, _ = self._make_client_and_config()
        sid, conf = client.search_subject("zzzz_not_exist")
        self.assertIsNone(sid)
        self.assertEqual(conf, 0.0)

    @patch("src.bgm_client.requests.request")
    def test_request_error_returns_none(self, mock_request):
        """请求失败时返回 (None, 0.0)。"""
        import requests as req

        mock_request.side_effect = req.ConnectionError("network error")

        client, _ = self._make_client_and_config()
        sid, conf = client.search_subject("any")
        self.assertIsNone(sid)
        self.assertEqual(conf, 0.0)

    def test_similarity_function(self):
        """验证 _similarity 函数的基本行为。"""
        from src.bgm_client import BangumiClient

        bc, _ = self._make_client_and_config()

        # 完全相同
        self.assertAlmostEqual(bc._similarity("hello", "hello"), 100.0)

        # 大小写不敏感
        self.assertAlmostEqual(bc._similarity("Hello", "hello"), 100.0)

        # 完全不相似
        self.assertLess(bc._similarity("abc", "xyz"), 10.0)


class TestBangumiClientGetEpisodeId(unittest.TestCase):
    """测试 get_episode_id 的集数匹配逻辑。"""

    SAMPLE_EPISODES = [
        {"id": 1001, "ep": 1, "sort": 1, "name": "Opening", "name_cn": "开场白"},
        {"id": 1002, "ep": 2, "sort": 2, "name": "The Day Begins", "name_cn": "日子开始"},
        {"id": 1003, "ep": 3, "sort": 3, "name": "First Encounter", "name_cn": "初次相遇"},
        {"id": 1004, "ep": 12, "sort": 12, "name": "Final Battle", "name_cn": "最终决战"},
        {"id": 1005, "ep": 12.5, "sort": 12.5, "name": "Extra", "name_cn": "番外篇"},
        {"id": 1006, "ep": 13, "sort": 13, "name": "Epilogue", "name_cn": "尾声"},
    ]

    SAMPLE_OVA_EPISODES = [
        {"id": 2001, "ep": 1, "sort": 1, "name": "OVA Episode", "name_cn": "OVA"},
        {"id": 2002, "ep": 2, "sort": 2, "name": "Special OVA", "name_cn": "特别OVA"},
    ]

    def _make_client_with_episodes(self, ep_data):
        from src.bgm_client import BangumiClient

        config = {
            "bangumi": {
                "client_id": "cid",
                "client_secret": "csec",
                "access_token": "atok",
                "refresh_token": "rtok",
            },
            "sync": {"threshold": 0.9, "ignore_keywords": []},
            "cache": {"db_path": "/tmp/cache.db"},
            "log_level": "INFO",
        }
        client = BangumiClient(config)
        # Inject episodes directly (bypasses HTTP)
        client._current_episodes_type0 = ep_data
        return client

    def _mock_get_episodes(self, client, episodes):
        """Helper to make get_episodes return fixed data."""
        type_called = []

        def fake_get_episodes(subject_id, ep_type=0):
            type_called.append(ep_type)
            if ep_type == 0:
                return getattr(client, "_current_episodes_type0", [])
            else:
                return getattr(client, "_current_episodes_type1", [])

        client.get_episodes = fake_get_episodes
        return type_called

    def test_match_by_ep_number(self):
        """通过 ep 字段数字匹配。"""
        client = self._make_client_with_episodes(self.SAMPLE_EPISODES)
        type_called = self._mock_get_episodes(client, self.SAMPLE_EPISODES)

        result = client.get_episode_id(999, "3")
        self.assertEqual(result, 1003)
        # Should try type=0 first
        self.assertIn(0, type_called)

    def test_match_by_float_ep(self):
        """小数集数如 12.5 也能正确匹配。"""
        client = self._make_client_with_episodes(self.SAMPLE_EPISODES)
        type_called = self._mock_get_episodes(client, self.SAMPLE_EPISODES)

        result = client.get_episode_id(999, "12.5")
        self.assertEqual(result, 1005)

    def test_match_by_sort_field(self):
        """通过 sort 字段匹配。"""
        client = self._make_client_with_episodes(self.SAMPLE_EPISODES)
        self._mock_get_episodes(client, self.SAMPLE_EPISODES)

        result = client.get_episode_id(999, "1")
        self.assertEqual(result, 1001)

    def test_match_by_name_contains(self):
        """通过 episode name 包含关键词匹配。"""
        client = self._make_client_with_episodes(self.SAMPLE_EPISODES)
        self._mock_get_episodes(client, self.SAMPLE_EPISODES)

        result = client.get_episode_id(999, "Final")
        self.assertEqual(result, 1004)

    def test_special_marker_tries_type_1(self):
        """标记为 OVA/SP 时额外搜索 type=1。"""
        client = self._make_client_with_episodes(self.SAMPLE_EPISODES)
        client._current_episodes_type1 = self.SAMPLE_OVA_EPISODES
        type_called = self._mock_get_episodes(client, self.SAMPLE_EPISODES)

        result = client.get_episode_id(999, "OVA")
        self.assertEqual(result, 2001)
        self.assertIn(0, type_called)
        self.assertIn(1, type_called)

    def test_no_match_returns_none(self):
        """找不到匹配时返回 None。"""
        client = self._make_client_with_episodes(self.SAMPLE_EPISODES)
        self._mock_get_episodes(client, self.SAMPLE_EPISODES)

        self.assertIsNone(client.get_episode_id(999, "nonexistent"))


class TestBangumiClientMarkEpisodeWatched(unittest.TestCase):
    """测试 mark_episode_watched 的成功/失败处理。"""

    def _make_client(self):
        from src.bgm_client import BangumiClient

        config = {
            "bangumi": {
                "client_id": "cid",
                "client_secret": "csec",
                "access_token": "atok",
                "refresh_token": "rtok",
            },
            "sync": {"threshold": 0.9, "ignore_keywords": []},
            "cache": {"db_path": "/tmp/cache.db"},
            "log_level": "INFO",
        }
        return BangumiClient(config)

    @patch("src.bgm_client.requests.request")
    def test_success(self, mock_request):
        """200 响应返回 True。"""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_request.return_value = mock_resp

        client = self._make_client()
        result = client.mark_episode_watched(123, 456)
        self.assertTrue(result)

        # Verify PATCH request with correct body (last call, after _ensure_subject_collected)
        calls = mock_request.call_args_list
        patch_call = calls[-1]
        args, kwargs = patch_call
        self.assertEqual(kwargs["json"], {"episode_id": [456], "type": 2})

    @patch("src.bgm_client.requests.request")
    def test_server_error_returns_false(self, mock_request):
        """服务端错误返回 False。"""
        import requests as req

        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = req.HTTPError("500 Server Error")
        mock_request.return_value = mock_response

        client = self._make_client()
        result = client.mark_episode_watched(123, 456)
        self.assertFalse(result)

    @patch("src.bgm_client.requests.request")
    def test_connection_error_returns_false(self, mock_request):
        """网络错误返回 False。"""
        import requests as req

        mock_request.side_effect = req.ConnectionError("no network")

        client = self._make_client()
        result = client.mark_episode_watched(123, 456)
        self.assertFalse(result)

    @patch("src.bgm_client.BangumiClient.ensure_token_valid", return_value=False)
    def test_no_token_returns_false(self, mock_token):
        """token 无效时直接返回 False。"""
        client = self._make_client()
        result = client.mark_episode_watched(123, 456)
        self.assertFalse(result)
        mock_token.assert_called_once()


class TestEnsureTokenValid(unittest.TestCase):
    """测试 ensure_token_valid 的令牌刷新逻辑。"""

    def _make_client(self):
        from src.bgm_client import BangumiClient

        config = {
            "bangumi": {
                "client_id": "cid",
                "client_secret": "csec",
                "access_token": "",
                "refresh_token": "rtok",
            },
            "sync": {"threshold": 0.9, "ignore_keywords": []},
            "cache": {"db_path": "/tmp/cache.db"},
            "log_level": "INFO",
        }
        return BangumiClient(config), config

    @patch("src.bgm_client.BangumiClient.refresh_access_token")
    def test_refresh_when_no_token(self, mock_refresh):
        """没有 access_token 时应尝试刷新。"""
        mock_refresh.return_value = True
        client, _ = self._make_client()
        result = client.ensure_token_valid()
        self.assertTrue(result)
        mock_refresh.assert_called_once()

    @patch("src.bgm_client.BangumiClient.refresh_access_token")
    def test_skips_refresh_when_token_exists(self, mock_refresh):
        """已有 token 时不应刷新。"""
        client, _ = self._make_client()
        client.access_token = "existing"
        result = client.ensure_token_valid()
        self.assertTrue(result)
        mock_refresh.assert_not_called()

    @patch("src.bgm_client.BangumiClient.refresh_access_token")
    def test_returns_false_if_refresh_fails(self, mock_refresh):
        """刷新失败时返回 False。"""
        mock_refresh.return_value = False
        client, _ = self._make_client()
        result = client.ensure_token_valid()
        self.assertFalse(result)


class TestRefreshAccessToken(unittest.TestCase):
    """测试 refresh_access_token 的令牌刷新和配置保存。"""

    def _make_client(self):
        from src.bgm_client import BangumiClient

        config = {
            "bangumi": {
                "client_id": "my-client-id",
                "client_secret": "my-secret",
                "access_token": "old-token",
                "refresh_token": "old-refresh",
            },
            "sync": {"threshold": 0.9, "ignore_keywords": []},
            "cache": {"db_path": "/tmp/cache.db"},
            "log_level": "INFO",
        }
        return BangumiClient(config), config

    @patch("src.bgm_client.requests.post")
    def test_successful_refresh_saves_config(self, mock_post):
        """刷新成功时应更新内部状态并写入配置文件。"""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "access_token": "new-access-token",
            "refresh_token": "new-refresh-token",
        }
        mock_response.raise_for_status.return_value = None
        mock_post.return_value = mock_response

        client, config = self._make_client()

        with patch("src.bgm_client.save_config") as mock_save:
            result = client.refresh_access_token()

        self.assertTrue(result)
        self.assertEqual(client.access_token, "new-access-token")
        self.assertEqual(client.refresh_token, "new-refresh-token")

        # Verify save_config was called with updated config
        mock_save.assert_called_once()
        saved_config = mock_save.call_args[0][0]
        self.assertEqual(saved_config["bangumi"]["access_token"], "new-access-token")
        self.assertEqual(saved_config["bangumi"]["refresh_token"], "new-refresh-token")

    @patch("src.bgm_client.requests.post")
    def test_no_refresh_token_returns_false(self, mock_post):
        """没有 refresh_token 时直接返回 False，不发出请求。"""
        client, _ = self._make_client()
        client.refresh_token = ""
        result = client.refresh_access_token()
        self.assertFalse(result)
        mock_post.assert_not_called()

    @patch("src.bgm_client.requests.post")
    def test_network_error_returns_false(self, mock_post):
        """网络错误时返回 False。"""
        import requests as req

        mock_post.side_effect = req.ConnectionError("timeout")

        client, _ = self._make_client()
        result = client.refresh_access_token()
        self.assertFalse(result)

    @patch("src.bgm_client.requests.post")
    def test_refresh_token_without_new_refresh_token(self, mock_post):
        """API 可能只返回 access_token 而不返回 refresh_token。"""
        mock_response = MagicMock()
        mock_response.json.return_value = {"access_token": "brand-new-token"}
        mock_response.raise_for_status.return_value = None
        mock_post.return_value = mock_response

        client, config = self._make_client()

        with patch("src.bgm_client.save_config") as mock_save:
            result = client.refresh_access_token()

        self.assertTrue(result)
        self.assertEqual(client.access_token, "brand-new-token")
        # Old refresh_token should be preserved when none returned
        self.assertEqual(client.refresh_token, "old-refresh")
        mock_save.assert_called_once()


class TestGetHeaders(unittest.TestCase):
    """测试 _get_headers 方法。"""

    def _make_client(self, access_token="my-token"):
        from src.bgm_client import BangumiClient

        config = {
            "bangumi": {
                "client_id": "cid",
                "client_secret": "csec",
                "access_token": access_token,
                "refresh_token": "rtok",
            },
            "sync": {"threshold": 0.9, "ignore_keywords": []},
            "cache": {"db_path": "/tmp/cache.db"},
            "log_level": "INFO",
        }
        return BangumiClient(config)

    def test_includes_bearer_token(self):
        headers = self._make_client()._get_headers()
        self.assertEqual(headers["Authorization"], "Bearer my-token")
        self.assertEqual(headers["User-Agent"], "mpv-bgm-sync/1.0")

    def test_no_auth_header_when_no_token(self):
        headers = self._make_client(access_token="")._get_headers()
        self.assertNotIn("Authorization", headers)


if __name__ == "__main__":
    unittest.main()
