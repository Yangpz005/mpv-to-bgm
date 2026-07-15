"""配置管理模块。

提供默认配置、配置文件加载/保存、路径解析等功能。
"""

from __future__ import annotations

import json
import os
import copy
import platform


def get_default_config() -> dict:
    """返回默认配置字典。"""
    return {
        "bangumi": {
            "access_token": "",
            "refresh_token": "",
            "api_base_url": "",
        },
        "sync": {
            "threshold": 0.9,
            "ignore_keywords": ["NCED", "NCOP", "PV", "Menu", "总集篇", "SP"],
        },
        "cache": {
            "db_path": "",
        },
        "log_level": "INFO",
        "log_file": "",
    }


def deep_merge(base: dict, override: dict) -> dict:
    """将 override 递归合并到 base 的副本中，缺失的 key 保留 base 的值。"""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def get_config_dir() -> str:
    """返回配置目录路径（不存在则创建）。

    Windows: %APPDATA%/mpv_bgm_sync/
    其他平台: ~/.config/mpv_bgm_sync/
    """
    system = platform.system()
    if system == "Windows":
        base = os.environ.get("APPDATA")
        if not base:
            base = os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
        config_dir = os.path.join(base, "mpv_bgm_sync")
    else:
        config_dir = os.path.join(os.path.expanduser("~"), ".config", "mpv_bgm_sync")

    os.makedirs(config_dir, exist_ok=True)
    return config_dir


def get_config_path(path: str | None = None) -> str:
    """返回配置文件路径。

    Args:
        path: 显式指定的配置文件路径；如果为 ``None`` 则按优先级自动查找。

    优先顺序：显式路径 > 当前目录下的 config.json > 配置目录下的 config.json。
    如果都不存在（且无显式路径）则返回配置目录中的路径，便于后续保存。
    """
    if path is not None:
        return path

    local_config = os.path.join(os.getcwd(), "config.json")
    if os.path.isfile(local_config):
        return local_config

    config_dir = get_config_dir()
    project_config = os.path.join(config_dir, "config.json")
    if os.path.isfile(project_config):
        return project_config

    # 不存在时返回项目配置目录中的路径，便于后续保存
    return os.path.join(config_dir, "config.json")


def load_config(config_path: str | None = None) -> dict:
    """加载并返回配置字典。

    Args:
        config_path: 显式指定的配置文件路径；如果为 ``None`` 则按默认优先级查找。

    找不到配置文件时返回默认配置。
    如果找到了配置文件，会与默认配置做 deep merge，确保缺失的键有默认值。
    同时处理 cache.db_path 为空时的自动设置。
    """
    default = get_default_config()
    path = get_config_path(config_path)

    if not os.path.isfile(path):
        # 没有配置文件，返回默认配置并自动设置 db_path 和 log_file
        config = copy.deepcopy(default)
        config_dir = get_config_dir()
        if not config["cache"]["db_path"]:
            config["cache"]["db_path"] = os.path.join(config_dir, "cache.db")
        if not config["log_file"]:
            config["log_file"] = os.path.join(config_dir, "mpv_bgm_sync.log")
        return config

    with open(path, "r", encoding="utf-8") as f:
        user_config = json.load(f)

    # deep merge：用户配置覆盖默认配置，缺失的键保留默认值
    config = deep_merge(default, user_config)

    # 配置文件所在目录，用于解析相对路径
    config_file_dir = os.path.dirname(os.path.abspath(path))

    def _resolve_path(value: str, default_name: str) -> str:
        """解析路径：空值用 APPDATA 默认，相对路径基于 config.json 目录。"""
        if not value:
            return os.path.join(get_config_dir(), default_name)
        if not os.path.isabs(value):
            return os.path.join(config_file_dir, value)
        return value

    config["cache"]["db_path"] = _resolve_path(config["cache"]["db_path"], "cache.db")
    config["log_file"] = _resolve_path(config["log_file"], "mpv_bgm_sync.log")

    return config


def save_config(config: dict) -> None:
    """保存配置到文件。

    先确定保存路径：如果当前目录存在 config.json 则保存到那里，
    否则保存到配置目录下的 config.json。
    """
    local_config = os.path.join(os.getcwd(), "config.json")
    if os.path.isfile(local_config):
        path = local_config
    else:
        config_dir = get_config_dir()
        path = os.path.join(config_dir, "config.json")

    with open(path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=4)
