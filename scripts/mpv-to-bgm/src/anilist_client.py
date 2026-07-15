"""AniList API 客户端。

通过 AniList GraphQL API 搜索动画，获取标题的罗马音/英文/日文原名。
主要用于将罗马音标题转换为日文名，再用于 Bangumi 搜索。
AniList API 无需认证，速率限制 90 次/分钟。
"""

from __future__ import annotations

import logging
import time
from typing import Optional

import requests

logger = logging.getLogger(__name__)

ANILIST_API_URL = "https://graphql.anilist.co"
REQUEST_TIMEOUT = 15


SEARCH_QUERY = """\
query ($search: String) {
    Media(search: $search, type: ANIME, sort: SEARCH_MATCH) {
        title {
            romaji
            english
            native
        }
    }
}
"""


class AniListClient:
    """AniList GraphQL API 客户端。"""

    def search(self, title: str) -> Optional[dict]:
        """搜索动画，返回标题信息。

        Args:
            title: 搜索关键词（支持罗马音、英文、日文）

        Returns:
            {"romaji": "...", "english": "...", "native": "..."} 或 None
        """
        try:
            resp = requests.post(
                ANILIST_API_URL,
                json={"query": SEARCH_QUERY, "variables": {"search": title}},
                headers={
                    "User-Agent": "mpv-bgm-sync/1.0",
                    "Content-Type": "application/json",
                },
                timeout=REQUEST_TIMEOUT,
            )

            # Handle rate limit (429) with a single retry
            if resp.status_code == 429:
                logger.warning("AniList rate limited (429), waiting 60s and retrying...")
                time.sleep(60)
                resp = requests.post(
                    ANILIST_API_URL,
                    json={"query": SEARCH_QUERY, "variables": {"search": title}},
                    headers={
                        "User-Agent": "mpv-bgm-sync/1.0",
                        "Content-Type": "application/json",
                    },
                    timeout=REQUEST_TIMEOUT,
                )

            resp.raise_for_status()
        except requests.RequestException as exc:
            logger.warning("AniList search request failed: %s", exc)
            return None

        try:
            data = resp.json()
        except (ValueError, KeyError) as exc:
            logger.warning("Invalid AniList JSON response: %s", exc)
            return None

        # Check for GraphQL errors in response
        errors = data.get("errors")
        if errors:
            logger.warning("AniList API returned errors: %s", errors)
            return None

        media = data.get("data", {}).get("media")
        if not media:
            return None

        title_obj = media.get("title")
        if title_obj:
            return title_obj
        return None

    def get_anime_info(self, mal_id: int) -> Optional[dict]:
        """通过 MAL ID 获取动画信息（可选，未来扩展用）。

        Args:
            mal_id: MyAnimeList 条目 ID

        Returns:
            {"romaji": "...", "english": "...", "native": "...", "mal_id": int} 或 None
        """
        query = """\
query ($malId: Int) {
    Media(malId: $malId, type: ANIME) {
        title {
            romaji
            english
            native
        }
        malId
    }
}
"""
        try:
            resp = requests.post(
                ANILIST_API_URL,
                json={"query": query, "variables": {"malId": mal_id}},
                headers={
                    "User-Agent": "mpv-bgm-sync/1.0",
                    "Content-Type": "application/json",
                },
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            logger.warning("AniList malId lookup failed: %s", exc)
            return None

        try:
            data = resp.json()
        except (ValueError, KeyError) as exc:
            logger.warning("Invalid AniList JSON response: %s", exc)
            return None

        errors = data.get("errors")
        if errors:
            logger.warning("AniList API returned errors: %s", errors)
            return None

        media = data.get("data", {}).get("media")
        if not media:
            return None

        title_obj = media.get("title")
        if title_obj:
            result = dict(title_obj)
            result["mal_id"] = media.get("malId")
            return result
        return None
