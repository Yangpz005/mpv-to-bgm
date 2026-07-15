"""端到端集成测试 — 覆盖 main() 完整流水线。

Mock 所有 HTTP 请求和 SQLite，验证从命令行参数到标记看过的完整流程。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from io import StringIO
from unittest.mock import MagicMock, patch

import requests

# Ensure the plugin directory is on sys.path
_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_PLUGIN_DIR = os.path.join(os.path.dirname(_TEST_DIR), "scripts", "mpv-to-bgm")
sys.path.insert(0, _PLUGIN_DIR)
os.chdir(_PLUGIN_DIR)


def _make_config(tmp_dir: str) -> str:
    """Create a temporary config.json and return its path."""
    config = {
        "bangumi": {
            "access_token": "test_token",
            "refresh_token": "test_refresh",
            "api_base_url": "",
        },
        "sync": {
            "threshold": 0.9,
            "ignore_keywords": ["NCED", "NCOP", "PV", "Menu", "总集篇", "SP"],
        },
        "cache": {
            "db_path": os.path.join(tmp_dir, "test_cache.db"),
        },
        "log_level": "WARNING",
        "log_file": "",
    }
    path = os.path.join(tmp_dir, "config.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(config, f)
    return path


# ---------- Mock Bangumi API responses ----------

MOCK_SEARCH_RESPONSE = {
    "data": [
        {"id": 12345, "name": "Test Anime", "name_cn": "测试动画"},
    ]
}

MOCK_EPISODES_RESPONSE = {
    "data": [
        {"id": 100, "type": 0, "ep": 1, "sort": 1, "name": "Episode 1"},
        {"id": 101, "type": 0, "ep": 2, "sort": 2, "name": "Episode 2"},
        {"id": 102, "type": 0, "ep": 3, "sort": 3, "name": "Episode 3"},
    ]
}


def _mock_request(method, url, **kwargs):
    """Route mock HTTP requests based on URL."""
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status = MagicMock()

    if "search/subjects" in url:
        resp.json.return_value = MOCK_SEARCH_RESPONSE
    elif "episodes" in url and "collections" not in url:
        resp.json.return_value = MOCK_EPISODES_RESPONSE
    elif "collections" in url and method.upper() == "POST":
        # _ensure_subject_collected
        resp.status_code = 204
    elif "collections" in url and method.upper() == "PATCH":
        # mark_episode_watched
        resp.status_code = 204
    elif "oauth" in url:
        resp.json.return_value = {
            "access_token": "new_token",
            "refresh_token": "new_refresh",
        }
    else:
        resp.json.return_value = {}

    return resp


class TestIntegration(unittest.TestCase):
    """端到端集成测试。"""

    def setUp(self):
        self._tmp_dir = tempfile.mkdtemp()
        self._config_path = _make_config(self._tmp_dir)
        # Reset logging handlers between tests
        import logging
        root = logging.getLogger()
        for h in root.handlers[:]:
            root.removeHandler(h)

    def tearDown(self):
        import shutil
        shutil.rmtree(self._tmp_dir, ignore_errors=True)
        # Clean up logging handlers
        import logging
        root = logging.getLogger()
        for h in root.handlers[:]:
            root.removeHandler(h)

    @patch("src.bgm_client.requests.request", side_effect=_mock_request)
    def test_happy_path_full_sync(self, mock_req):
        """完整流水线：解析 → 搜索 → 匹配 → 标记 → 记录。"""
        from src.main import main

        # 成功路径 main() 正常返回，不调用 sys.exit
        main([
            "--file-path", "[SubGroup] Test Anime - 01 [1080p].mkv",
            "--duration", "1440",
            "--position", "1300",
            "--config", self._config_path,
        ])

        # Verify API was called: search + episodes + ensure_collected + mark_watched
        urls_called = [call.args[1] for call in mock_req.call_args_list]
        self.assertTrue(any("search/subjects" in u for u in urls_called), "Search API not called")
        self.assertTrue(any("episodes" in u and "collections" not in u for u in urls_called), "Episodes API not called")
        self.assertTrue(any("collections" in u for u in urls_called), "Collections API not called")

    @patch("src.bgm_client.requests.request", side_effect=_mock_request)
    def test_below_threshold_skips(self, mock_req):
        """播放进度低于阈值 → 跳过同步，不调 API。"""
        from src.main import main

        with self.assertRaises(SystemExit) as ctx:
            main([
                "--file-path", "[SubGroup] Test Anime - 01.mkv",
                "--duration", "1440",
                "--position", "100",  # 100/1440 ≈ 7%, below 90%
                "--config", self._config_path,
            ])

        self.assertEqual(ctx.exception.code, 0)
        # No API calls should be made
        mock_req.assert_not_called()

    @patch("src.bgm_client.requests.request", side_effect=_mock_request)
    def test_ignored_keyword_skips(self, mock_req):
        """文件名命中忽略关键词 → 跳过。"""
        from src.main import main

        with self.assertRaises(SystemExit) as ctx:
            main([
                "--file-path", "[SubGroup] Test Anime NCED01 [1080p].mkv",
                "--duration", "100",
                "--position", "95",
                "--config", self._config_path,
            ])

        self.assertEqual(ctx.exception.code, 0)
        mock_req.assert_not_called()

    @patch("src.bgm_client.requests.request", side_effect=_mock_request)
    def test_dedup_skips_second_run(self, mock_req):
        """第二次同步同一集 → 去重跳过。"""
        from src.main import main

        # First run: should succeed
        main([
            "--file-path", "[SubGroup] Test Anime - 01 [1080p].mkv",
            "--config", self._config_path,
        ])

        first_call_count = mock_req.call_count

        # Second run: should skip due to dedup
        with self.assertRaises(SystemExit) as ctx:
            main([
                "--file-path", "[SubGroup] Test Anime - 01 [1080p].mkv",
                "--config", self._config_path,
            ])
        self.assertEqual(ctx.exception.code, 0)

        # Second run should make fewer API calls (skips mark_watched)
        self.assertLess(mock_req.call_count - first_call_count, first_call_count)

    @patch("src.bgm_client.requests.request")
    def test_search_returns_no_results(self, mock_req):
        """搜索无结果 → 报错退出。"""
        def mock_no_results(method, url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status = MagicMock()
            if "search/subjects" in url:
                resp.json.return_value = {"data": []}
            else:
                resp.json.return_value = {}
            return resp

        mock_req.side_effect = mock_no_results

        from src.main import main

        with self.assertRaises(SystemExit) as ctx:
            main([
                "--file-path", "[SubGroup] Unknown Anime - 01.mkv",
                "--config", self._config_path,
            ])

        self.assertEqual(ctx.exception.code, 1)

    @patch("src.bgm_client.requests.request")
    def test_mark_watched_fails(self, mock_req):
        """标记失败 → 报错退出。"""
        def mock_mark_fail(method, url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status = MagicMock()
            if "search/subjects" in url:
                resp.json.return_value = MOCK_SEARCH_RESPONSE
            elif "episodes" in url and "collections" not in url:
                resp.json.return_value = MOCK_EPISODES_RESPONSE
            elif "collections" in url and method.upper() == "POST":
                resp.status_code = 204
            elif "collections" in url and method.upper() == "PATCH":
                # Simulate failure
                resp.status_code = 500
                resp.raise_for_status.side_effect = Exception("500 Server Error")
            else:
                resp.json.return_value = {}
            return resp

        mock_req.side_effect = mock_mark_fail

        from src.main import main

        with self.assertRaises(SystemExit) as ctx:
            main([
                "--file-path", "[SubGroup] Test Anime - 01 [1080p].mkv",
                "--config", self._config_path,
            ])

        self.assertEqual(ctx.exception.code, 1)

    @patch("src.bgm_client.requests.request", side_effect=_mock_request)
    def test_no_duration_position_still_works(self, mock_req):
        """不传 duration/position 也能正常同步（跳过进度检查）。"""
        from src.main import main

        # 成功路径正常返回
        main([
            "--file-path", "[SubGroup] Test Anime - 02 [1080p].mkv",
            "--config", self._config_path,
        ])

    @patch("src.bgm_client.requests.request", side_effect=_mock_request)
    def test_s01e01_format(self, mock_req):
        """S01E01 格式文件名能正确解析并同步。"""
        from src.main import main

        # 成功路径正常返回
        main([
            "--file-path", "[Nix-Raws] Test Anime S01E03 [1080p].mkv",
            "--config", self._config_path,
        ])

    @patch("src.bgm_client.requests.request", side_effect=_mock_request)
    def test_dry_run_skips_mark(self, mock_req):
        """dry-run 模式：解析和搜索正常执行，但不标记看过。"""
        from src.main import main

        main([
            "--file-path", "[SubGroup] Test Anime - 01 [1080p].mkv",
            "--config", self._config_path,
            "--dry-run",
        ])

        # Verify search was called but collections PATCH was NOT called
        urls_called = [call.args[1] for call in mock_req.call_args_list]
        self.assertTrue(any("search/subjects" in u for u in urls_called))
        patch_calls = [
            call for call in mock_req.call_args_list
            if call.args[0].upper() == "PATCH" and "collections" in call.args[1]
        ]
        self.assertEqual(len(patch_calls), 0, "dry-run should not call mark_watched PATCH")

    def test_dry_run_with_mapping(self):
        """先 --map 绑定，再 --dry-run 验证用了手动映射（不走 API 搜索）。"""
        # Create isolated temp directory for this test's data
        map_tmp_dir = tempfile.mkdtemp()
        try:
            cache_db = os.path.join(map_tmp_dir, "mapping_cache.db")
            config = {
                "bangumi": {"access_token": "test_token", "refresh_token": "test_refresh", "api_base_url": ""},
                "sync": {"threshold": 0.9, "ignore_keywords": ["NCED"]},
                "cache": {"db_path": cache_db},
                "log_level": "WARNING",
                "log_file": "",
            }
            cfg_path = os.path.join(map_tmp_dir, "cfg.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(config, f)

            from src.main import main

            # Step 1: --map binds title to subject_id 99999
            def _no_op(*a, **k):
                r = MagicMock(spec=requests.Response)
                r.status_code = 200
                r.raise_for_status = MagicMock()
                return r

            with patch("src.bgm_client.requests.request", side_effect=_no_op), \
                 patch("src.anilist_client.requests.post", side_effect=_no_op):
                main(["--map", "MyMappedAnime", "99999", "--config", cfg_path])

            # Verify DB state
            conn = sqlite3.connect(cache_db)
            rows = conn.execute("SELECT * FROM title_mapping").fetchall()
            conn.close()
            assert len(rows) > 0, "No mappings in DB"
            assert rows[0][2] == 99999, f"Wrong subject_id: {rows[0][2]}"

            # Step 2: --dry-run should find it via cache/manual mapping
            def _mock_bgm_ep(method, url, **kwargs):
                resp = MagicMock(spec=requests.Response)
                resp.status_code = 200
                resp.raise_for_status = MagicMock()
                if "search/subjects" in url:
                    resp.json.return_value = {"data": []}
                elif "episodes" in url and "collections" not in url:
                    resp.json.return_value = {
                        "data": [{"id": 100, "type": 0, "ep": 1, "sort": 1, "name": "Ep1"}]
                    }
                else:
                    resp.json.return_value = {}
                return resp

            with patch("src.bgm_client.requests.request", side_effect=_mock_bgm_ep), \
                 patch("src.anilist_client.requests.post", side_effect=_no_op):
                main([
                    "--file-path", "[SubGroup] MyMappedAnime - 01.mkv",
                    "--config", cfg_path,
                    "--dry-run",
                ])
        finally:
            shutil.rmtree(map_tmp_dir, ignore_errors=True)

    @patch("src.bgm_client.requests.request", side_effect=_mock_request)
    def test_list_maps(self, mock_req):
        """--list-maps 输出标题映射表格。"""
        cache_db = os.path.join(self._tmp_dir, "listmaps_cache.db")
        config = {
            "bangumi": {"access_token": "test_token", "refresh_token": "test_refresh", "api_base_url": ""},
            "sync": {"threshold": 0.9, "ignore_keywords": []},
            "cache": {"db_path": cache_db},
            "log_level": "WARNING",
            "log_file": "",
        }
        config_path = os.path.join(self._tmp_dir, "config_listmaps.json")
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f)

        from src.main import main

        # Create a mapping first
        try:
            main(["--map", "SomeShow", "12345", "--config", config_path])
        except SystemExit:
            pass

        # Now list maps and capture output
        buf = StringIO()
        with patch("sys.stdout", buf):
            main(["--list-maps", "--config", config_path])

        output = buf.getvalue()
        # title_key is normalized (lowercase), so check case-insensitively
        self.assertIn("someshow", output.lower())
        self.assertIn("12345", output)

    def test_anilist_fallback(self):
        """Bangumi 搜索失败时调用 AniList 回退。

        Uses an isolated temp directory and mocks both client layers
        to verify the full AniList->Bangumi lookup pipeline.
        """
        af_tmp_dir = tempfile.mkdtemp()
        try:
            cache_db = os.path.join(af_tmp_dir, "af_cache.db")
            config = {
                "bangumi": {"access_token": "test_token", "refresh_token": "test_refresh", "api_base_url": ""},
                "sync": {"threshold": 0.9, "ignore_keywords": []},
                "cache": {"db_path": cache_db},
                "log_level": "WARNING",
                "log_file": "",
            }
            cfg_path = os.path.join(af_tmp_dir, "af_cfg.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(config, f)

            # Track BGM search calls to verify fallback happened
            bgm_search_count = [0]

            def mock_bgm_response(method, url, **kwargs):
                resp = MagicMock()
                resp.status_code = 200
                resp.raise_for_status = MagicMock()
                if "search/subjects" in url:
                    bgm_search_count[0] += 1
                    if bgm_search_count[0] == 1:
                        # First search ("Frieren") -> empty (triggers AniList)
                        resp.json.return_value = {"data": []}
                    else:
                        # Second search (native title from AniList) -> success with matching name
                        resp.json.return_value = {
                            "data": [
                                {"id": 12345, "name": "葬送のフリーレン", "name_cn": "葬送的弗雷恩"},
                            ]
                        }
                elif "episodes" in url and "collections" not in url:
                    resp.json.return_value = MOCK_EPISODES_RESPONSE
                elif "collections" in url and method.upper() == "POST":
                    resp.status_code = 204
                elif "collections" in url and method.upper() == "PATCH":
                    resp.status_code = 204
                else:
                    resp.json.return_value = {}
                return resp

            # Track AniList calls
            anilist_called = [False]

            def mock_anilist_success(*args, **kwargs):
                anilist_called[0] = True
                resp = MagicMock(spec=requests.Response)
                resp.status_code = 200
                resp.raise_for_status = MagicMock()
                resp.json.return_value = {
                    "data": {
                        "media": {
                            "title": {
                                "romaji": "Frieren",
                                "english": "Frieren",
                                "native": "葬送のフリーレン",
                            }
                        }
                    }
                }
                return resp

            from src.main import main

            with patch("src.bgm_client.requests.request", side_effect=mock_bgm_response), \
                 patch("src.anilist_client.requests.post", side_effect=mock_anilist_success):
                main([
                    "--file-path", "[SubGroup] Frieren - 01 [1080p].mkv",
                    "--config", cfg_path,
                ])

            # Verify AniList was called (fallback happened)
            self.assertTrue(anilist_called[0])
            # BGM should have been searched twice
            self.assertEqual(bgm_search_count[0], 2)
        finally:
            shutil.rmtree(af_tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
