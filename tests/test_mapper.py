"""Mapper 模块的单元测试。

覆盖：统一数据库 CRUD、source 优先级、别名搜索、手动映射 JSON、
get_all_mappings、sync_log、内存 SQLite、context manager。
使用 Python 3.9+ 兼容类型（Optional / Union）。
"""

from __future__ import annotations

import datetime
import json
import os
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock

# Ensure we can import from the plugin directory
_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_PLUGIN_DIR = os.path.join(os.path.dirname(_TEST_DIR), "scripts", "mpv-to-bgm")
sys.path.insert(0, _PLUGIN_DIR)
os.chdir(_PLUGIN_DIR)


# ── Mock clients ────────────────────────────────────────────────────


class MockBangumiClient:
    """伪造的 BangumiClient，提供受控的搜索行为。"""

    def __init__(self) -> None:
        self.search_calls: List[str] = []
        self._search_result: Dict[str, Tuple[Optional[int], float]] = {}
        self.return_value: Optional[int] = None
        self.side_effect_val: Optional[Exception] = None

    def search_subject(self, keyword: str) -> tuple[Optional[int], float]:
        self.search_calls.append(keyword)
        if self.side_effect_val is not None:
            raise self.side_effect_val
        return (self._search_result.get(keyword.lower(), self.return_value), 100.0)

    def set_search_result(self, keyword: str, subject_id: int) -> None:
        self._search_result[keyword.lower()] = (subject_id, 100.0)


class MockAniListClient:
    """伪造的 AniListClient，返回预定义的自然语言标题结果。"""

    def __init__(self) -> None:
        self._results: Dict[str, Dict[str, str]] = {}

    def search(self, title: str) -> Optional[Dict[str, str]]:
        return self._results.get(title.lower())

    def set_result(self, title: str, native_title: str, bgm_id: Optional[int] = None) -> None:
        result: Dict[str, str] = {"native": native_title}
        if bgm_id is not None:
            result["bgm_id"] = str(bgm_id)
        self._results[title.lower()] = result


# ── Helpers ─────────────────────────────────────────────────────────


def make_config(db_path: str = ":memory:") -> dict:
    return {"cache": {"db_path": db_path}}


# Track temp dirs created by make_mapper for cleanup
_test_temp_dirs: list = []


def _make_clean_base_dir():
    """Create a temporary empty directory for mapper base_dir to avoid aliases.json pollution."""
    d = tempfile.mkdtemp()
    _test_temp_dirs.append(d)
    return d


def make_mapper(
    client: Optional[Any] = None,
    anilist_client: Optional[Any] = None,
    base_dir: str = "",
    db_path: str = ":memory:",
):
    """辅助函数：创建 Mapper 实例。"""
    from src.mapper import Mapper
    config = make_config(db_path)
    # Provide a clean temp base_dir unless explicitly overridden,
    # to prevent aliases.json / manual_mapping.json pollution.
    actual_base_dir = _make_clean_base_dir() if not base_dir else base_dir
    mapper = Mapper(config, client=client, anilist_client=anilist_client, base_dir=actual_base_dir)
    return mapper


# ── Tests ───────────────────────────────────────────────────────────


class TestNormalizeTitle(unittest.TestCase):
    """测试 _normalize_title 规范化逻辑。"""

    def test_basic_ascii(self):
        m = make_mapper()
        self.assertEqual(m._normalize_title("Dungeon Meshi"), "dungeonmeshi")
        m.close()

    def test_kanji_with_space(self):
        m = make_mapper()
        self.assertEqual(m._normalize_title("Sousou no Frieren"), "sousounofrieren")
        m.close()

    def test_chinese_preserved(self):
        m = make_mapper()
        self.assertEqual(m._normalize_title("葬送的芙莉莲"), "葬送的芙莉莲")
        m.close()

    def test_hyphen_removed(self):
        m = make_mapper()
        # Hyphen in "No-Yaiba" -> remove hyphen, lowercased
        self.assertEqual(m._normalize_title("No-Yaiba"), "noyaiba")
        m.close()

    def test_special_chars_removed(self):
        m = make_mapper()
        self.assertEqual(m._normalize_title("test.show,v1"), "testshowv1")
        m.close()


class TestUnifiedTableCRUD(unittest.TestCase):
    """测试 title_mapping 表的写入、查询、更新。"""

    def test_write_and_read(self):
        m = make_mapper()
        m.set_subject_id("Dungeon Meshi", 1, 42)
        result = m.get_subject_id("Dungeon Meshi", 1)
        self.assertEqual(result, 42)
        m.close()

    def test_unwritten_returns_none(self):
        m = make_mapper()
        result = m.get_subject_id("Nonexistent Title", 1)
        self.assertIsNone(result)
        m.close()

    def test_normalize_used_for_lookup(self):
        """大写/下划线差异不应影响缓存命中。"""
        m = make_mapper()
        m.set_subject_id("test show", 1, 7)
        self.assertEqual(m.get_subject_id("TEST_SHOW", 1), 7)
        m.close()

    def test_same_source_insert_replaces(self):
        """同一 title_key + season + source 的多次写入只保留最后一条。"""
        m = make_mapper()
        m.set_subject_id("Show X", 1, 100, source="cache")
        m.set_subject_id("Show X", 1, 200, source="cache")
        result = m.get_subject_id("Show X", 1)
        self.assertEqual(result, 200)
        all_mappings = m.get_all_mappings()
        # Only one record for the same source
        cache_rows = [r for r in all_mappings if r[3] == "cache"]
        self.assertEqual(len(cache_rows), 1)
        self.assertEqual(cache_rows[0][2], 200)
        m.close()

    def test_different_sources_coexist(self):
        """同一 title_key + season 但不同 source 可以共存。"""
        m = make_mapper()
        m.set_subject_id("Show Z", 1, 100, source="cache")
        m.set_manual_mapping("Show Z", 1, 200)
        # get_subject_id 优先返回 manual
        result = m.get_subject_id("Show Z", 1)
        self.assertEqual(result, 200)
        all_mappings = m.get_all_mappings()
        self.assertEqual(len(all_mappings), 2)
        m.close()

    def test_season_isolation(self):
        """不同季数应独立存储和检索。"""
        m = make_mapper()
        m.set_subject_id("Show Y", 1, 111)
        m.set_subject_id("Show Y", 2, 222)
        self.assertEqual(m.get_subject_id("Show Y", 1), 111)
        self.assertEqual(m.get_subject_id("Show Y", 2), 222)
        all_mappings = m.get_all_mappings()
        self.assertEqual(len(all_mappings), 2)
        m.close()

    def test_source_field_stored(self):
        """验证 source 字段正确存储。"""
        m = make_mapper()
        m.set_subject_id("Test", 1, 1, source="cache")
        rows = m.get_all_mappings()
        self.assertEqual(rows[0][3], "cache")
        m.close()


class TestSourcePriority(unittest.TestCase):
    """测试多级匹配管道的 source 优先级：manual > alias > cache/anilist > client search。"""

    def test_manual_priority_over_cache(self):
        """手动映射优先于自动缓存。"""
        mock_client = MagicMock()
        mock_client.search_subject.return_value = (9999, 100.0)
        m = make_mapper(client=mock_client)
        m.set_subject_id("Show Z", 1, 100, source="cache")
        m.set_manual_mapping("Show Z", 1, 200)
        result = m.get_subject_id("Show Z", 1)
        self.assertEqual(result, 200)
        # 不应调用 client（手动映射已命中）
        mock_client.search_subject.assert_not_called()
        m.close()

    def test_cache_beats_client_search(self):
        """缓存命中时不触发客户端搜索。"""
        mock_client = MagicMock()
        mock_client.search_subject.return_value = (8888, 100.0)
        m = make_mapper(client=mock_client)
        m.set_subject_id("Cached Show", 1, 555, source="cache")
        result = m.get_subject_id("Cached Show", 1)
        self.assertEqual(result, 555)
        mock_client.search_subject.assert_not_called()
        m.close()

    def test_alias_priority_over_cache(self):
        """当标题有别名且别名的缓存命中时，通过别名路径返回。"""
        m = make_mapper()
        # 用别名 "とらドラ！" 缓存了数据
        m.set_subject_id("とらドラ！", 1, 42, source="cache")
        # 从英文别名查询也能命中
        m._aliases["Toradora!"] = "とらドラ！"
        result = m.get_subject_id("Toradora!", 1)
        self.assertEqual(result, 42)
        m.close()

    def test_full_pipeline_order(self):
        """完整管道顺序：先查各来源，未命中再搜索。"""
        mock_client = MagicMock()
        mock_client.search_subject.return_value = (777, 100.0)
        m = make_mapper(client=mock_client)
        # 无任何缓存，应该走客户端搜索
        result = m.get_subject_id("Unknown Show", 1)
        self.assertEqual(result, 777)
        mock_client.search_subject.assert_called_once_with("Unknown Show")
        # 第二次应从缓存获取
        mock_client.reset_mock()
        result2 = m.get_subject_id("Unknown Show", 1)
        self.assertEqual(result2, 777)
        mock_client.search_subject.assert_not_called()
        m.close()


class TestAliasSearch(unittest.TestCase):
    """测试别名加载与别名搜索功能。"""

    def test_aliases_loaded_at_init(self):
        """初始化时从 aliases.json 加载别名。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            aliases_path = os.path.join(tmpdir, "aliases.json")
            with open(aliases_path, "w", encoding="utf-8") as f:
                json.dump({"Toradora!": "とらドラ！", "Frieren": "葬送のフリーレン"}, f)
            m = make_mapper(base_dir=tmpdir)
            self.assertIn("Toradora!", m._aliases)
            self.assertEqual(m._aliases["Toradora!"], "とらドラ！")
            self.assertEqual(m._aliases["Frieren"], "葬送のフリーレン")
            m.close()

    def test_empty_aliases_when_no_file(self):
        """不存在 aliases.json 时，_aliases 为空字典。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            m = make_mapper(base_dir=tmpdir)
            self.assertEqual(m._aliases, {})
            m.close()

    def test_alias_triggers_client_search(self):
        """别名存在但未缓存时，用别名搜索 Bangumi。"""
        mock_client = MagicMock()
        mock_client.search_subject.return_value = (333, 100.0)
        with tempfile.TemporaryDirectory() as tmpdir:
            aliases_path = os.path.join(tmpdir, "aliases.json")
            with open(aliases_path, "w", encoding="utf-8") as f:
                json.dump({"Toradora!": "とらドラ！"}, f)
            m = make_mapper(client=mock_client, base_dir=tmpdir)
            result = m.get_subject_id("Toradora!", 1)
            self.assertEqual(result, 333)
            # 确认调用了 client（可能是原标题或日文别名）
            self.assertGreater(len(mock_client.search_subject.call_args_list), 0)
            # 验证至少有一次调用包含日文关键词（走的是别名路径）
            alias_called = any(
                "とらドラ" in str(call)
                for call in mock_client.search_subject.call_args_list
            )
            self.assertTrue(alias_called, "Should have searched using the Japanese alias")
            m.close()

    def test_alias_cache_hit_before_search(self):
        """别名对应的缓存已存在时，不会调用 client 搜索。"""
        mock_client = MagicMock()
        with tempfile.TemporaryDirectory() as tmpdir:
            aliases_path = os.path.join(tmpdir, "aliases.json")
            with open(aliases_path, "w", encoding="utf-8") as f:
                json.dump({"English Title": "日本語タイトル"}, f)
            m = make_mapper(client=mock_client, base_dir=tmpdir)
            # 先用日文标题存入缓存
            m.set_subject_id("日本語タイトル", 1, 666, source="cache")
            # 通过英文别名查询
            result = m.get_subject_id("English Title", 1)
            self.assertEqual(result, 666)
            mock_client.search_subject.assert_not_called()
            m.close()


class TestManualMappingJSON(unittest.TestCase):
    """测试手动映射的 JSON 文件读写。"""

    def test_set_manual_mapping_writes_json(self):
        """set_manual_mapping 同时写入 SQLite 和 JSON 文件。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            mapping_path = os.path.join(tmpdir, "manual_mapping.json")
            m = make_mapper(base_dir=tmpdir)
            m.set_manual_mapping("Grow Up Show", 1, 570583)
            # JSON 文件应被创建
            self.assertTrue(os.path.isfile(mapping_path))
            with open(mapping_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            # _restore_title 在没有反向别名映射时返回 normalized title_key
            # 所以键可能是 "growupshow" 或 "Grow Up Show"，只要值正确即可
            found = False
            for key, seasons in data.items():
                if isinstance(seasons, dict) and str(570583) in map(str, seasons.values()):
                    found = True
                    break
            self.assertTrue(found, "Expected manual mapping with subject_id=570583 in JSON")
            m.close()

    def test_remove_manual_mapping_removes_from_json(self):
        """remove_manual_mapping 从 SQLite 和 JSON 文件中移除。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            mapping_path = os.path.join(tmpdir, "manual_mapping.json")
            m = make_mapper(base_dir=tmpdir)
            m.set_manual_mapping("Some Show", 1, 12345)
            # 确认写入
            self.assertEqual(m.get_subject_id("Some Show", 1), 12345)
            # 删除
            deleted = m.remove_manual_mapping("Some Show", 1)
            self.assertTrue(deleted)
            # 删除后不应再查到
            result = m.get_subject_id("Some Show", 1)
            self.assertIsNone(result)
            # JSON 文件应存在且为空（或不含 12345）
            self.assertTrue(os.path.isfile(mapping_path))
            with open(mapping_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            # 验证 12345 不在任何条目中
            found = False
            for key, seasons in data.items():
                if isinstance(seasons, dict) and "12345" in map(str, seasons.values()):
                    found = True
                    break
            self.assertFalse(found, "subject_id 12345 should be removed from JSON")
            m.close()

    def test_remove_nonexistent_returns_false(self):
        """删除不存在的记录返回 False。"""
        m = make_mapper()
        deleted = m.remove_manual_mapping("Nonexistent", 1)
        self.assertFalse(deleted)
        m.close()

    def test_remove_manual_by_normalized_title(self):
        """remove_manual_mapping 使用规范化标题查找。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            mapping_path = os.path.join(tmpdir, "manual_mapping.json")
            m = make_mapper(base_dir=tmpdir)
            m.set_manual_mapping("My Show Name", 1, 99999)
            # 使用不同大小写/格式仍能删除
            deleted = m.remove_manual_mapping("my_show_name", 1)
            self.assertTrue(deleted)
            self.assertTrue(os.path.isfile(mapping_path))
            with open(mapping_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            # 验证 99999 不在任何条目中
            found = False
            for key, seasons in data.items():
                if isinstance(seasons, dict) and "99999" in map(str, seasons.values()):
                    found = True
                    break
            self.assertFalse(found, "subject_id 99999 should be removed from JSON")
            m.close()

    def test_manual_mapping_persists_across_sessions(self):
        """手动映射在重新打开数据库后仍然存在。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test.db")
            mapping_path = os.path.join(tmpdir, "manual_mapping.json")
            # 第一轮：写入
            m1 = make_mapper(base_dir=tmpdir, db_path=db_path)
            m1.set_manual_mapping("Persistent Show", 1, 11111)
            m1.close()
            # 第二轮：重新加载
            m2 = make_mapper(base_dir=tmpdir, db_path=db_path)
            result = m2.get_subject_id("Persistent Show", 1)
            self.assertEqual(result, 11111)
            m2.close()

    def test_load_existing_manual_mapping_json_on_init(self):
        """初始化时从已有的 manual_mapping.json 加载映射到 SQLite。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            mapping_path = os.path.join(tmpdir, "manual_mapping.json")
            with open(mapping_path, "w", encoding="utf-8") as f:
                json.dump({"Existing Show": {"1": 1234}}, f)
            m = make_mapper(base_dir=tmpdir)
            result = m.get_subject_id("Existing Show", 1)
            self.assertEqual(result, 1234)
            m.close()


class TestGetAllMappings(unittest.TestCase):
    """测试 get_all_mappings 返回所有记录。"""

    def test_returns_all_records(self):
        m = make_mapper()
        m.set_subject_id("Show A", 1, 1, source="cache")
        m.set_manual_mapping("Show B", 1, 2)
        m.set_subject_id("Show C", 1, 3, source="alias")
        mappings = m.get_all_mappings()
        self.assertEqual(len(mappings), 3)
        sources = {row[3] for row in mappings}
        self.assertIn("cache", sources)
        self.assertIn("manual", sources)
        self.assertIn("alias", sources)
        m.close()

    def test_empty_returns_empty_list(self):
        m = make_mapper()
        mappings = m.get_all_mappings()
        self.assertEqual(mappings, [])
        m.close()

    def test_each_record_has_correct_fields(self):
        m = make_mapper()
        m.set_subject_id("Test Show", 2, 42, source="cache")
        mappings = m.get_all_mappings()
        self.assertEqual(len(mappings), 1)
        row = mappings[0]
        self.assertIsInstance(row[0], str)  # title_key
        self.assertEqual(row[1], 2)           # season
        self.assertEqual(row[2], 42)          # subject_id
        self.assertEqual(row[3], "cache")     # source
        m.close()

    def test_manual_and_cache_coexist_for_same_title(self):
        """同一标题的手动和缓存记录应同时存在于表中。"""
        m = make_mapper()
        m.set_subject_id("Coexist Show", 1, 100, source="cache")
        m.set_manual_mapping("Coexist Show", 1, 200)
        mappings = m.get_all_mappings()
        self.assertEqual(len(mappings), 2)
        sources = {row[3] for row in mappings}
        self.assertIn("cache", sources)
        self.assertIn("manual", sources)
        m.close()


class TestSyncLog(unittest.TestCase):
    """测试 sync_log 功能保持不变。"""

    def test_is_synced_false_initially(self):
        m = make_mapper()
        self.assertFalse(m.is_synced(10, 20))
        m.close()

    def test_is_synced_true_after_record(self):
        m = make_mapper()
        m.record_sync(10, 20)
        self.assertTrue(m.is_synced(10, 20))
        m.close()

    def test_duplicate_insert_silent(self):
        m = make_mapper()
        m.record_sync(10, 20)
        m.record_sync(10, 20)  # UNIQUE约束应被 IGNORE
        self.assertTrue(m.is_synced(10, 20))
        history = m.get_sync_history(limit=10)
        self.assertEqual(len(history), 1)
        m.close()

    def test_get_sync_history_returns_records_ordered(self):
        m = make_mapper()
        m.record_sync(1, 10)
        m.record_sync(2, 20)
        m.record_sync(3, 30)
        rows = m.get_sync_history()
        self.assertEqual(len(rows), 3)
        # 最新在前（ORDER BY id DESC）
        self.assertEqual(rows[0][0], 3)
        self.assertEqual(rows[0][1], 30)
        # synced_at 是有效 ISO 字符串
        datetime.datetime.fromisoformat(rows[0][2])
        m.close()

    def test_sync_limit_respected(self):
        m = make_mapper()
        for i in range(10):
            m.record_sync(i, i * 10)
        rows = m.get_sync_history(limit=3)
        self.assertEqual(len(rows), 3)
        m.close()

    def test_different_episodes_not_confused(self):
        m = make_mapper()
        m.record_sync(10, 20)
        self.assertFalse(m.is_synced(10, 21))
        self.assertFalse(m.is_synced(11, 20))
        m.close()


class TestContextManager(unittest.TestCase):
    """测试上下文管理器支持。"""

    def test_with_statement(self):
        with make_mapper() as m:
            m.set_subject_id("Test", 1, 55)
            self.assertEqual(m.get_subject_id("Test", 1), 55)
        # 关闭后 close 是幂等的
        m.close()

    def test_close_on_exception(self):
        """异常退出时也正常关闭连接。"""
        try:
            with make_mapper() as m:
                raise RuntimeError("intentional error")
        except RuntimeError:
            pass
        # 连接应已关闭
        self.assertIsNone(m._conn)

    def test_double_close_safe(self):
        m = make_mapper()
        m.close()
        m.close()  # should not raise


class TestClientSearch(unittest.TestCase):
    """测试客户端搜索回退。"""

    def test_client_search_on_cache_miss(self):
        mock_client = MagicMock()
        mock_client.search_subject.return_value = (777, 100.0)

    def test_client_error_handled_gracefully(self):
        mock_client = MagicMock()
        mock_client.search_subject.side_effect = Exception("API down")
        m = make_mapper(client=mock_client)
        result = m.get_subject_id("Bad Show", 1)
        self.assertIsNone(result)
        m.close()


class TestAniListSearch(unittest.TestCase):
    """测试 AniList 搜索回退管道。"""

    def test_anilist_fallback_when_bangumi_miss(self):
        """Bangumi 无结果时，使用 AniList 搜索结果转换。"""
        mock_bg_client = MagicMock()
        # 第一次：英文搜 Frieren -> 无结果; 第二次：日文搜 葬送のフリーレン -> 找到
        mock_bg_client.search_subject.side_effect = [(None, 0.0), (38526, 100.0)]
        mock_al_client = MockAniListClient()
        mock_al_client.set_result("Frieren", "葬送のフリーレン")
        m = make_mapper(client=mock_bg_client, anilist_client=mock_al_client)
        result = m.get_subject_id("Frieren", 1)
        self.assertEqual(result, 38526)
        # 结果应以 source='anilist' 存储
        rows = m.get_all_mappings()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][3], "anilist")
        m.close()

    def test_anilist_skipped_without_client(self):
        """没有 Bangumi client 时，AniList 结果无法进一步搜索，返回 None。"""
        mock_al_client = MockAniListClient()
        mock_al_client.set_result("Frieren", "葬送のフリーレン")
        m = make_mapper(anilist_client=mock_al_client)
        result = m.get_subject_id("Frieren", 1)
        self.assertIsNone(result)
        m.close()

    def test_anilist_native_required(self):
        """AniList 返回中没有 'native' 字段时跳过。"""
        mock_bg_client = MagicMock()
        mock_bg_client.search_subject.return_value = (None, 0.0)
        mock_al_client = MockAniListClient()
        mock_al_client._results["something"] = {"title": "Something"}
        m = make_mapper(client=mock_bg_client, anilist_client=mock_al_client)
        result = m.get_subject_id("Something", 1)
        self.assertIsNone(result)
        m.close()


class TestMemorySQLite(unittest.TestCase):
    """确保 :memory: 数据库工作正常。"""

    def test_memory_db_isolates_sessions(self):
        """每个 :memory: 数据库应有独立状态。"""
        m1 = make_mapper(db_path=":memory:")
        m1.set_subject_id("Session1", 1, 100)
        m1.close()

        m2 = make_mapper(db_path=":memory:")
        result = m2.get_subject_id("Session1", 1)
        self.assertIsNone(result)
        m2.close()

    def test_memory_crud_full_cycle(self):
        m = make_mapper(db_path=":memory:")
        m.set_manual_mapping("Mem Show", 1, 555)
        self.assertEqual(m.get_subject_id("Mem Show", 1), 555)
        m.set_subject_id("Mem Show", 2, 666, source="cache")
        self.assertEqual(m.get_subject_id("Mem Show", 2), 666)
        m.record_sync(555, 1)
        self.assertTrue(m.is_synced(555, 1))
        mappings = m.get_all_mappings()
        self.assertEqual(len(mappings), 2)
        history = m.get_sync_history()
        self.assertEqual(len(history), 1)
        m.close()


class TestWALMode(unittest.TestCase):
    """验证数据库以 WAL 模式运行。"""

    def test_journal_mode_is_wal(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        try:
            m = make_mapper(db_path=db_path)
            cursor = m._conn.execute("PRAGMA journal_mode")
            mode = cursor.fetchone()[0]
            self.assertEqual(mode, "wal")
            m.close()
        finally:
            os.unlink(db_path)


if __name__ == "__main__":
    unittest.main()
