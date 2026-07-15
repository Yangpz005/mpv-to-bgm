"""Bangumi API 客户端。

提供与 Bangumi (bgm.tv) API 的完整交互能力，包括搜索条目、获取章节信息、
标记观看状态等。支持 OAuth Bearer Token 认证和自动刷新。
"""

from __future__ import annotations

import logging
import time

from difflib import SequenceMatcher

import requests

from src.config import load_config, save_config

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.bgm.tv/v0/"
TOKEN_URL = "https://bgm.tv/oauth/access_token"
DEFAULT_UA = "mpv-bgm-sync/1.0"
REQUEST_TIMEOUT = 15  # seconds

# Bangumi 应用凭据（创建应用后固定不变）
CLIENT_ID = "bgm65976a5335ec1e92e"
CLIENT_SECRET = "32a7f6b505e5798a2c429cdde7d21706"


class BangumiClient:
    """Bangumi TV REST API 客户端。

    通过 ``config`` 字典中的 ``bangumi`` 子字典获取 access_token 和 refresh_token。
    所有公共方法在需要认证前会自动确保 token 有效。
    """

    def __init__(self, config: dict):
        self.client_id: str = CLIENT_ID
        self.client_secret: str = CLIENT_SECRET
        self.access_token: str = config.get("bangumi", {}).get("access_token", "")
        self.refresh_token: str = config.get("bangumi", {}).get("refresh_token", "")
        # 支持自定义 API 地址（镜像/反代）
        self.base_url: str = config.get("bangumi", {}).get("api_base_url", "") or DEFAULT_BASE_URL
        if not self.base_url.endswith("/"):
            self.base_url += "/"
        # Keep a reference so we can persist changes back to disk.
        self._config = config

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _similarity(a: str, b: str) -> float:
        """计算两个字符串的相似度 (0-100)。"""
        return SequenceMatcher(None, a.lower(), b.lower()).ratio() * 100

    def _get_headers(self) -> dict:
        """返回包含 Authorization 和 User-Agent 的请求头。"""
        headers = {
            "User-Agent": DEFAULT_UA,
            "Accept": "application/json",
        }
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        return headers

    def _request(
        self,
        method: str,
        url: str,
        max_retries: int = 3,
        **kwargs,
    ) -> requests.Response:
        """带重试的 HTTP 请求。

        * 每次实际请求前等待至少 1 秒以遵守速率限制。
        * 网络错误最多重试 ``max_retries`` 次，间隔指数递增 (1 s, 2 s, 4 s)。
        * 所有请求均设置超时（默认 15 秒），防止无限挂起。

        Returns:
            Response 对象（调用方需检查 status_code）。

        Raises:
            requests.RequestException: 超过最大重试次数后仍失败时抛出。
        """
        backoff = 1.0
        last_exc: Exception | None = None

        for attempt in range(max_retries + 1):
            if attempt > 0:
                logger.info(
                    "Retrying %s %s after %.0fs (attempt %d/%d)",
                    method,
                    url,
                    backoff,
                    attempt,
                    max_retries,
                )
                time.sleep(backoff)
                backoff *= 2

            # Rate-limit delay before every request
            time.sleep(1.0)

            logger.debug("%s %s", method.upper(), url)
            try:
                resp = requests.request(
                    method, url, headers=self._get_headers(), timeout=REQUEST_TIMEOUT, **kwargs,
                )
                # 401 表示 token 过期，尝试刷新后重试一次
                if resp.status_code == 401 and not getattr(self, "_retried_401", False):
                    logger.info("Got 401, refreshing token and retrying...")
                    self._retried_401 = True
                    if self.refresh_access_token():
                        continue  # 重试本次请求
                if hasattr(self, "_retried_401"):
                    self._retried_401 = False
                return resp
            except requests.RequestException as exc:
                last_exc = exc
                logger.warning("Request failed: %s", exc)

        raise last_exc  # type: ignore[misc]

    # ------------------------------------------------------------------
    # Token management
    # ------------------------------------------------------------------

    def refresh_access_token(self) -> bool:
        """使用 refresh_token 换取新的 access_token / refresh_token。

        Returns:
            成功为 True，否则 False。
        """
        if not self.refresh_token:
            logger.error("No refresh_token available")
            return False

        try:
            resp = requests.post(
                TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "refresh_token": self.refresh_token,
                },
                headers={"User-Agent": DEFAULT_UA},
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()

            self.access_token = data.get("access_token", "")
            new_refresh = data.get("refresh_token")
            if new_refresh:
                self.refresh_token = new_refresh

            # Persist to config file
            self._config["bangumi"]["access_token"] = self.access_token
            self._config["bangumi"]["refresh_token"] = self.refresh_token
            save_config(self._config)

            logger.info("Successfully refreshed access_token")
            return True

        except requests.RequestException as exc:
            logger.error("Token refresh failed: %s", exc)
            return False
        except (ValueError, KeyError) as exc:
            logger.error("Invalid token refresh response: %s", exc)
            return False

    def ensure_token_valid(self) -> bool:
        """确保 access_token 有效。

        如果当前没有 token 则尝试刷新；刷新也失败则返回 False。
        """
        if not self.access_token:
            logger.info("No access_token, attempting refresh")
            return self.refresh_access_token()
        return True

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def search_subject(self, keyword: str) -> tuple[int | None, float]:
        """搜索动画条目。

        Args:
            keyword: 搜索关键词。

        Returns:
            (subject_id, confidence): subject_id 和匹配置信度(0-100)。
            未找到返回 (None, 0.0)。
        """
        if not self.ensure_token_valid():
            return (None, 0.0)

        url = f"{self.base_url}search/subjects"
        payload = {"keyword": keyword, "filter": {"type": [2]}}

        try:
            resp = self._request("POST", url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logger.error("Search failed: %s", exc)
            return (None, 0.0)

        items = data.get("data", [])
        if not items:
            logger.warning("No search results for keyword: %r", keyword)
            return (None, 0.0)

        lower_keyword = keyword.strip().lower()

        # 1. Exact match → immediate return with confidence=100
        for item in items:
            name = item.get("name") or ""
            name_cn = item.get("name_cn") or ""
            if name.lower() == lower_keyword or name_cn.lower() == lower_keyword:
                logger.info(
                    "Exact match found: %s (id=%s)",
                    item.get("name"), item.get("id"),
                )
                return (item.get("id"), 100.0)

        # 2. Compute similarities across all results
        best_id: int | None = None
        best_confidence = 0.0
        best_name: str = ""

        for item in items:
            name = item.get("name") or ""
            name_cn = item.get("name_cn") or ""
            score = max(self._similarity(keyword, name), self._similarity(keyword, name_cn))
            logger.debug(
                "Similarity for %r vs %r/%r: %.1f",
                keyword, name, name_cn, score,
            )
            if score > best_confidence:
                best_confidence = score
                best_id = item.get("id")
                best_name = name

        # 3. Apply thresholds on best match
        if best_confidence >= 90:
            logger.info(
                "High-confidence match (%.1f%%): %s (id=%s)",
                best_confidence, best_name, best_id,
            )
            return (best_id, round(best_confidence, 1))

        if best_confidence >= 70:
            logger.warning(
                "Medium-confidence match (%.1f%%); consider adjusting keyword: %s (id=%s)",
                best_confidence, best_name, best_id,
            )
            return (best_id, round(best_confidence, 1))

        logger.warning(
            "Lowest similarity too low (%.1f%%) for keyword %r; no suitable match",
            best_confidence, keyword,
        )
        return (None, 0.0)

    def get_episodes(self, subject_id: int, ep_type: int = 0) -> list:
        """获取条目所有章节。

        Args:
            subject_id: 条目 ID。
            ep_type: 0=本篇, 1=特别篇(OVA/SP)。

        Returns:
            episode 列表。
        """
        if not self.ensure_token_valid():
            return []

        url = f"{self.base_url}episodes"
        params = {"subject_id": subject_id, "type": ep_type, "limit": 100, "offset": 0}

        try:
            resp = self._request("GET", url, params=params)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logger.error("Failed to get episodes for subject %s: %s", subject_id, exc)
            return []

        episodes = data.get("data", [])
        logger.info("Fetched %d episodes (type=%d) for subject %s", len(episodes), ep_type, subject_id)
        return episodes

    def get_episode_id(
        self,
        subject_id: int,
        ep_number: str,
        season: int = 1,
    ) -> int | None:
        """根据集数找到对应的 episode_id。

        Args:
            subject_id: 条目 ID。
            ep_number: 集数标识，如 "12"、"12.5"、"OVA" 等。
            season: 季数（目前未用于查询，保留参数）。

        Returns:
            匹配的 episode_id，未找到返回 None。
        """
        # Decide which episode types to search
        special_markers = {"ova", "special", "sp", "op", "ed", "ncop", "nced", "pv"}
        ep_lower = ep_number.lower().strip()

        ids_to_try: list[int] = [0]  # always try main episodes first
        if ep_lower in special_markers:
            ids_to_try.append(1)

        for target_type in ids_to_try:
            episodes = self.get_episodes(subject_id, ep_type=target_type)
            if not episodes:
                continue

            # Try to match
            eid = self._match_episode(episodes, ep_number)
            if eid is not None:
                return eid

        return None

    def _match_episode(self, episodes: list, ep_number: str) -> int | None:
        """在 episode 列表中按集数字符串匹配单个 episode_id。"""
        target = ep_number.strip()
        target_lower = target.lower()

        # Try exact matches first
        for ep in episodes:
            ep_field = str(ep.get("ep", ""))
            ep_sort = ep.get("sort")
            name = (ep.get("name") or "").lower()
            name_cn = (ep.get("name_cn") or "").lower()

            if ep_field == target or (ep_sort is not None and str(ep_sort) == target):
                return ep.get("id")

            # Partial: target is a substring of episode name
            if target_lower in name or target_lower in name_cn:
                return ep.get("id")

        # Try numeric comparison (handles float-like "12.5")
        try:
            target_num = float(target)
        except ValueError:
            return None

        for ep in episodes:
            ep_ep = ep.get("ep")
            if ep_ep is None:
                continue
            try:
                ep_num = float(str(ep_ep))
            except (ValueError, TypeError):
                continue
            if abs(ep_num - target_num) < 1e-6:
                return ep.get("id")

        return None

    def _ensure_subject_collected(self, subject_id: int) -> bool:
        """确保条目已在收藏中（type=3 在看），如果不存在则创建。"""
        url = f"{self.base_url}users/-/collections/{subject_id}"
        body = {"type": 3}  # 3 = 在看 (watching)
        try:
            resp = self._request("POST", url, json=body)
            resp.raise_for_status()
            return True
        except requests.RequestException as exc:
            # 如果已存在可能会返回成功或冲突，都视为OK
            if hasattr(exc, 'response') and exc.response is not None:
                status = exc.response.status_code
                if status in (204, 409):  # 已存在或冲突，继续
                    return True
            logger.warning("Failed to ensure subject collected: %s", exc)
            return False

    def mark_episode_watched(self, subject_id: int, episode_id: int) -> bool:
        """标记剧集为看过。

        先将条目加入收藏（如未收藏），再标记章节为看过。

        Args:
            subject_id: 条目 ID。
            episode_id: 章节 ID。

        Returns:
            成功为 True，否则 False。
        """
        if not self.ensure_token_valid():
            return False

        # 先确保条目在收藏中
        self._ensure_subject_collected(subject_id)

        url = f"{self.base_url}users/-/collections/{subject_id}/episodes"
        body = {"episode_id": [episode_id], "type": 2}  # 2 = 看过

        try:
            resp = self._request("PATCH", url, json=body)
            resp.raise_for_status()
            logger.info("Marked episode %d of subject %s as watched", episode_id, subject_id)
            return True
        except (requests.RequestException, ValueError) as exc:
            logger.error("Failed to mark episode watched: %s", exc)
            return False
