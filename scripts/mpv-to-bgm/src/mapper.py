"""映射与缓存模块。

提供标题到 Bangumi subject_id 的自动/手动映射、同步记录、以及 SQLite 持久化。
支持上下文管理器（with 语句），可与 BangumiClient / AniListClient 集成实现搜索回退。
统一使用 title_mapping 表 + source 字段管理所有来源的映射关系。
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import sqlite3
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

if TYPE_CHECKING:
    from src.bgm_client import BangumiClient  # noqa: F811


logger = logging.getLogger(__name__)


class Mapper:
    """标题-条目映射与同步记录的 SQLite 管理器。

    统一的 title_mapping 表通过 source 区分映射来源：
    manual（手动绑定）> alias（别名搜索）> cache（Bangumi 缓存）> anilist（AniList 转换）。
    """

    SCHEMA_SQL = """\
CREATE TABLE IF NOT EXISTS title_mapping (
    title_key   TEXT NOT NULL,
    season      INTEGER NOT NULL DEFAULT 1,
    subject_id  INTEGER NOT NULL,
    source      TEXT NOT NULL DEFAULT 'cache',
    created_at  TEXT NOT NULL,
    PRIMARY KEY (title_key, season, source)
);

CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER NOT NULL,
    episode_id INTEGER NOT NULL,
    synced_at TEXT NOT NULL,
    UNIQUE(subject_id, episode_id)
);
"""

    def __init__(
        self,
        config: dict,
        client: Optional[Any] = None,
        anilist_client: Optional[Any] = None,
        base_dir: str = "",
    ) -> None:
        """初始化数据库连接并创建表，加载 aliases.json 和 manual_mapping.json。

        Args:
            config: 完整配置字典，从中读取 ``config["cache"]["db_path"]``。
            client: 可选的 ``BangumiClient`` 实例，用于缓存未命中时自动搜索。
            anilist_client: 可选的 AniListClient 实例，用于跨平台搜索回退。
            base_dir: config.json 所在目录，用于查找 aliases.json 和 manual_mapping.json。
        """
        db_path = config.get("cache", {}).get("db_path", ":memory:")
        self._db_path = db_path
        self._client = client
        self._anilist_client = anilist_client
        if base_dir:
            self._base_dir = base_dir
        elif db_path and db_path != ":memory:":
            self._base_dir = os.path.dirname(os.path.abspath(db_path))
        else:
            self._base_dir = ""
        self._aliases: Dict[str, str] = {}

        logger.info("Opening mapper database at %s", db_path)

        try:
            self._conn = sqlite3.connect(db_path)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(self.SCHEMA_SQL)
            self._conn.commit()
            logger.debug("Database schema created/verified")
        except sqlite3.Error as exc:
            logger.error("Failed to initialise database: %s", exc)
            raise

        # 加载外部配置文件
        self._load_aliases()
        self._load_manual_mappings_from_json()

    # ------------------------------------------------------------------
    # Internal database queries
    # ------------------------------------------------------------------

    def _query_title_mapping(
        self, title_key: str, season: int, sources: Optional[List[str]] = None,
    ) -> Optional[Tuple[int]]:
        """Helper: query subject_id from title_mapping with optional source filter."""
        if sources is None:
            sql = "SELECT subject_id FROM title_mapping WHERE title_key = ? AND season = ?"
            cursor = self._conn.execute(sql, (title_key, season))
        else:
            placeholders = ", ".join("?" for _ in sources)
            sql = "SELECT subject_id FROM title_mapping WHERE title_key = ? AND season = ? AND source IN ({})".format(placeholders)
            cursor = self._conn.execute(sql, [title_key, season] + sources)
        return cursor.fetchone()

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------

    def _normalize_title(self, title: str) -> str:
        """将标题规范化为小写的缓存键。

        - 转小写
        - 去除所有空格
        - 去除常见标点符号（-, _, ., ',', '）
        - 保留中日韩文字符及字母数字
        """
        key = title.lower()
        key = re.sub(r"\s+", "", key)
        key = re.sub(r"[-_.,']+", "", key)
        return key

    # ------------------------------------------------------------------
    # Configuration file loading
    # ------------------------------------------------------------------

    def _load_aliases(self) -> None:
        """从 base_dir 下的 aliases.json 加载别名映射。"""
        aliases_path = os.path.join(self._base_dir, "aliases.json")
        if not os.path.isfile(aliases_path):
            logger.debug("No aliases.json found at %s", aliases_path)
            return
        try:
            with open(aliases_path, "r", encoding="utf-8") as f:
                self._aliases = json.load(f)
            logger.info(
                "Loaded %d alias entries from aliases.json",
                len(self._aliases),
            )
        except (json.JSONDecodeError, IOError) as exc:
            logger.warning("Failed to load aliases.json: %s", exc)

    def _load_manual_mappings_from_json(self) -> None:
        """从 base_dir 下的 manual_mapping.json 加载手动映射到 SQLite。"""
        mapping_path = os.path.join(self._base_dir, "manual_mapping.json")
        if not os.path.isfile(mapping_path):
            logger.debug("No manual_mapping.json found at %s", mapping_path)
            return
        try:
            with open(mapping_path, "r", encoding="utf-8") as f:
                data: Dict[str, Any] = json.load(f)
            inserted = 0
            for title_str, seasons in data.items():
                title_key = self._normalize_title(title_str)
                ts = datetime.datetime.now().isoformat()
                if isinstance(seasons, dict):
                    for season_str, subject_id in seasons.items():
                        season = int(season_str)
                        self._conn.execute(
                            "INSERT OR REPLACE INTO title_mapping "
                            "(title_key, season, subject_id, source, created_at) "
                            "VALUES (?, ?, ?, 'manual', ?)",
                            (title_key, season, subject_id, ts),
                        )
                        inserted += 1
                elif isinstance(seasons, list):
                    for entry in seasons:
                        season = entry.get("season", 1) if isinstance(entry, dict) else 1
                        subject_id = entry.get("subject_id", 0) if isinstance(entry, dict) else 0
                        self._conn.execute(
                            "INSERT OR REPLACE INTO title_mapping "
                            "(title_key, season, subject_id, source, created_at) "
                            "VALUES (?, ?, ?, 'manual', ?)",
                            (title_key, season, subject_id, ts),
                        )
                        inserted += 1
            self._conn.commit()
            logger.info(
                "Loaded %d manual mappings from manual_mapping.json",
                inserted,
            )
        except (json.JSONDecodeError, IOError) as exc:
            logger.warning("Failed to load manual_mapping.json: %s", exc)

    def _save_manual_mappings_to_json(self) -> None:
        """将 title_mapping 中 source=manual 的记录同步写回 manual_mapping.json。"""
        if not self._base_dir:
            return
        cursor = self._conn.execute(
            "SELECT title_key, season, subject_id FROM title_mapping "
            "WHERE source = 'manual'",
        )
        rows = cursor.fetchall()
        data: Dict[str, Any] = {}
        for title_key, season, subject_id in rows:
            # 恢复原始标题：如果 self._aliases 中有反向映射就尝试恢复
            original_title = self._restore_title(title_key)
            if original_title not in data:
                data[original_title] = {}
            data[original_title][str(season)] = subject_id
        out_path = os.path.join(self._base_dir, "manual_mapping.json")
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
            logger.debug("Saved %d manual mappings to %s", len(rows), out_path)
        except IOError as exc:
            logger.warning("Failed to save manual_mapping.json: %s", exc)

    def _restore_title(self, title_key: str) -> str:
        """根据 normalized title_key 尝试还原可读标题。

        优先检查是否来自别名映射的反向查找，否则返回 title_key 本身。
        """
        for alias, official in self._aliases.items():
            if self._normalize_title(official) == title_key:
                return alias
        return title_key

    # ------------------------------------------------------------------
    # Subject ID lookup / storage
    # ------------------------------------------------------------------

    def get_subject_id(self, title: str, season: int = 1) -> Optional[int]:
        """查找 subject_id。

        多级匹配管道：manual > alias > cache/anilist > client search > anilist search。
        每一步命中即返回，未命中继续下一步。

        Returns:
            subject_id 或 None（均未找到且无客户端时）。
        """
        title_key = self._normalize_title(title)

        # 1. 查手动映射 (source=manual)
        row = self._conn.execute(
            "SELECT subject_id FROM title_mapping "
            "WHERE title_key = ? AND season = ? AND source = 'manual'",
            (title_key, season),
        ).fetchone()
        if row is not None:
            sid = int(row[0])
            logger.info(
                "Cache hit (manual): %r season=%d -> subject_id=%d",
                title, season, sid,
            )
            return sid

        # 2. 查别名映射 — 用别名搜索
        if title in self._aliases:
            alias_title = self._aliases[title]
            alias_key = self._normalize_title(alias_title)
            # 先查缓存里有没有这个别名的结果
            row = self._conn.execute(
                "SELECT subject_id FROM title_mapping "
                "WHERE title_key = ? AND season = ?",
                (alias_key, season),
            ).fetchone()
            if row is not None:
                sid = int(row[0])
                logger.info(
                    "Cache hit (alias): %r -> %r season=%d -> subject_id=%d",
                    title, alias_title, season, sid,
                )
                return sid
            # 用别名搜索 Bangumi
            if self._client is not None:
                logger.info(
                    "Searching via alias: %r -> %r", title, alias_title,
                )
                try:
                    sid, conf = self._client.search_subject(alias_title)
                    if sid is not None:
                        logger.info("Alias search result: %r -> id=%s confidence=%.1f%%", alias_title, sid, conf)
                        self.set_subject_id(title, season, sid, source="alias")
                        return sid
                except Exception as exc:
                    logger.warning("Alias search failed: %s", exc)

        # 3. 查自动缓存 (source=cache 或 source=anilist)
        row = self._conn.execute(
            "SELECT subject_id FROM title_mapping "
            "WHERE title_key = ? AND season = ? "
            "AND source IN ('cache', 'anilist')",
            (title_key, season),
        ).fetchone()
        if row is not None:
            sid = int(row[0])
            source_type = row[1] if len(row) > 1 else "unknown"
            logger.info(
                "Cache hit (%s): %r season=%d -> subject_id=%d",
                source_type, title, season, sid,
            )
            return sid

        # 4. Bangumi 搜索
        if self._client is not None:
            logger.info(
                "Cache miss for %r season=%d; searching via Bangumi client",
                title, season,
            )
            try:
                sid, conf = self._client.search_subject(title)
                if sid is not None:
                    logger.info("Bangumi search result: %r -> id=%s confidence=%.1f%%", title, sid, conf)
                    self.set_subject_id(title, season, sid, source="cache")
                    return sid
            except Exception as exc:
                logger.warning("Client search failed: %s", exc)

        # 5. AniList 搜索
        if self._anilist_client is not None:
            logger.info(
                "Searching via AniList for %r season=%d", title, season,
            )
            try:
                result = self._anilist_client.search(title)
                if result and isinstance(result, dict) and result.get("native"):
                    native_title = result["native"]
                    if self._client is not None:
                        sid, conf = self._client.search_subject(native_title)
                        if sid is not None:
                            logger.info("AniList->Bangumi result: %r -> id=%s confidence=%.1f%%", native_title, sid, conf)
                            self.set_subject_id(title, season, sid, source="anilist")
                            return sid
            except Exception as exc:
                logger.warning("AniList search failed: %s", exc)

        logger.info("No result for %r season=%d", title, season)
        return None

    def set_subject_id(
        self,
        title: str,
        season: int,
        subject_id: int,
        source: str = "cache",
    ) -> None:
        """保存标题到 subject_id 的映射。使用 INSERT OR REPLACE 实现幂等。

        Args:
            title: 原始标题字符串。
            season: 季数。
            subject_id: Bangumi subject ID。
            source: 来源标识 ('manual'/'alias'/'cache'/'anilist')。
        """
        title_key = self._normalize_title(title)
        ts = datetime.datetime.now().isoformat()
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO title_mapping "
                "(title_key, season, subject_id, source, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (title_key, season, subject_id, source, ts),
            )
            self._conn.commit()
            logger.debug(
                "Stored mapping: %r -> subject_id=%d (source=%s)",
                title, subject_id, source,
            )
        except sqlite3.Error as exc:
            logger.error("Failed to store subject_id mapping: %s", exc)

    def set_manual_mapping(
        self, title: str, season: int, subject_id: int
    ) -> None:
        """设置手动映射：写入 SQLite(source=manual) + 更新 manual_mapping.json 文件。"""
        title_key = self._normalize_title(title)
        ts = datetime.datetime.now().isoformat()
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO title_mapping "
                "(title_key, season, subject_id, source, created_at) "
                "VALUES (?, ?, ?, 'manual', ?)",
                (title_key, season, subject_id, ts),
            )
            self._conn.commit()
        except sqlite3.Error as exc:
            logger.error("Failed to store manual mapping in DB: %s", exc)
            return
        # 同时更新 JSON 文件
        self._save_manual_mappings_to_json()
        logger.info(
            "Set manual mapping: %r -> subject_id=%d", title, subject_id,
        )

    def remove_manual_mapping(
        self, title: str, season: int = 1
    ) -> bool:
        """删除手动映射：从 SQLite 和 manual_mapping.json 中移除。

        Returns:
            True 如果存在并成功删除，False 如果不存在或未删除。
        """
        title_key = self._normalize_title(title)
        cursor = self._conn.execute(
            "DELETE FROM title_mapping "
            "WHERE title_key = ? AND season = ? AND source = 'manual'",
            (title_key, season),
        )
        deleted = cursor.rowcount > 0
        if deleted:
            self._conn.commit()
            self._save_manual_mappings_to_json()
            logger.info(
                "Removed manual mapping: %r season=%d", title, season,
            )
        else:
            logger.debug(
                "No manual mapping found for %r season=%d", title, season,
            )
        return deleted

    def get_all_mappings(self) -> List[Tuple[str, int, int, str]]:
        """返回所有 title_mapping 记录: [(title_key, season, subject_id, source), ...]。"""
        try:
            cursor = self._conn.execute(
                "SELECT title_key, season, subject_id, source FROM title_mapping",
            )
            rows = cursor.fetchall()
            logger.debug("get_all_mappings returned %d records", len(rows))
            return rows
        except sqlite3.Error as exc:
            logger.error("Failed to fetch all mappings: %s", exc)
            return []

    # ------------------------------------------------------------------
    # Sync history
    # ------------------------------------------------------------------

    def is_synced(self, subject_id: int, episode_id: int) -> bool:
        """检查该集是否已被标记过同步。"""
        rows = self._query_table(
            "sync_log", subject_id=subject_id, episode_id=episode_id,
        )
        found = len(rows) > 0
        if found:
            logger.debug(
                "is_synced(%d, %d) -> True", subject_id, episode_id,
            )
        else:
            logger.debug(
                "is_synced(%d, %d) -> False", subject_id, episode_id,
            )
        return found

    def record_sync(self, subject_id: int, episode_id: int) -> None:
        """记录一次同步（忽略唯一约束冲突）。"""
        ts = datetime.datetime.now().isoformat()
        try:
            self._conn.execute(
                "INSERT OR IGNORE INTO sync_log "
                "(subject_id, episode_id, synced_at) "
                "VALUES (?, ?, ?)",
                (subject_id, episode_id, ts),
            )
            self._conn.commit()
            logger.debug("Recorded sync: subject=%d episode=%d", subject_id, episode_id)
        except sqlite3.Error as exc:
            logger.error("Failed to record sync: %s", exc)

    def get_sync_history(self, limit: int = 50) -> List[Tuple[int, int, str]]:
        """获取最近的同步记录，返回 [(subject_id, episode_id, synced_at), ...]。"""
        try:
            cursor = self._conn.execute(
                "SELECT subject_id, episode_id, synced_at "
                "FROM sync_log ORDER BY id DESC LIMIT ?",
                (limit,),
            )
            rows = cursor.fetchall()
            logger.debug("Sync history: %d records returned", len(rows))
            return rows
        except sqlite3.Error as exc:
            logger.error("Failed to fetch sync history: %s", exc)
            return []

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """关闭数据库连接。"""
        if hasattr(self, "_conn") and self._conn:
            self._conn.close()
            self._conn = None
            logger.debug("Mapper database closed")

    def __enter__(self) -> "Mapper":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _query_table(
        self, table: str, **filters: Any,
    ) -> List[Tuple]:
        """通用查询辅助函数。"""
        if filters:
            conditions = []
            values: list = []
            for k, v in filters.items():
                conditions.append("{} = ?".format(k))
                values.append(v)
            sql = "SELECT * FROM {} WHERE {}".format(
                table, " AND ".join(conditions),
            )
            cursor = self._conn.execute(sql, values)
        else:
            cursor = self._conn.execute("SELECT * FROM {}".format(table))
        return cursor.fetchall()
