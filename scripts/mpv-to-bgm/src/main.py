"""mpv-to-bangumi entry point.

Usage:
    python -m src.main --file-path "path/to/video.mkv" [--duration 1440] [--position 1300] [--config path/to/config.json]
    python -m src              (reads arguments from sys.argv)
"""

import argparse
import logging
import logging.handlers
import os
import sys

# 确保 subprocess 输出使用 UTF-8（修复 Windows mpv 子进程乱码）
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# 确保直接运行 python src/main.py 时也能找到 src 包
if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logger = logging.getLogger("main")


def setup_logging(level_name: str, log_file: str = "") -> None:
    """Configure root logger — always logs to console, optionally to file."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] %(levelname)s %(name)s - %(message)s")

    root = logging.getLogger()
    root.setLevel(level)

    # Console handler (always)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)

    # File handler (optional) — 自动轮转，单文件 1MB，保留 3 个备份
    if log_file:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(log_file)), exist_ok=True)
            fh = logging.handlers.RotatingFileHandler(
                log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8",
            )
            fh.setFormatter(fmt)
            root.addHandler(fh)
        except OSError as exc:
            root.warning("Cannot open log file %s: %s", log_file, exc)


def _resolve_base_dir(config_path):
    """Resolve base_dir from config path or fallback to cwd."""
    if config_path:
        return os.path.dirname(os.path.abspath(config_path))
    return os.getcwd()


def _build_mapper(config, config_path):
    """Create BangumiClient + AniListClient + Mapper with shared base_dir."""
    from src.bgm_client import BangumiClient
    from src.anilist_client import AniListClient
    from src.mapper import Mapper

    client = BangumiClient(config)
    client.ensure_token_valid()

    try:
        anilist_client = AniListClient()
    except Exception:
        anilist_client = None

    base_dir = _resolve_base_dir(config_path)
    return client, anilist_client, base_dir


def _handle_mapping_commands(args, config):
    """Handle --list-maps, --map, --unmap before normal sync processing."""
    client, anilist_client, base_dir = _build_mapper(config, args.config)

    from src.mapper import Mapper

    with Mapper(config, client, anilist_client=anilist_client, base_dir=base_dir) as mapper:
        if args.list_maps:
            rows = mapper.get_all_mappings()
            if not rows:
                print("No mappings found.")
            else:
                print(f"{'title':<40} {'season':<6} {'subject_id':<12} {'source'}")
                print("-" * 70)
                for title_key, season, subject_id, source in rows:
                    print(f"{title_key:<40} {season:<6} {subject_id:<12} {source}")
            return True

        if args.map:
            title, sid_str = args.map
            subject_id = int(sid_str)
            mapper.set_manual_mapping(title, 1, subject_id)
            print(f"Mapped {title!r} -> subject_id={subject_id} (source=manual)")
            return True

        if args.unmap:
            title = args.unmap
            removed = mapper.remove_manual_mapping(title, 1)
            if removed:
                print(f"Removed manual mapping for {title!r}.")
            else:
                print(f"No manual mapping found for {title!r}.")
            return True

    return False


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Sync mpv playback progress with Bangumi (bgm.tv)."
    )
    parser.add_argument("--file-path", help="Path to the video file.")
    parser.add_argument(
        "--duration", type=float, default=None, help="Total duration of the video in seconds."
    )
    parser.add_argument(
        "--position", type=float, default=None, help="Current playback position in seconds."
    )
    parser.add_argument(
        "--config", type=str, default=None, help="Path to the configuration JSON file."
    )
    parser.add_argument(
        "--dry-run", action="store_true", default=False,
        help="Only parse and search, do not mark as watched."
    )
    # Mapping commands (no --file-path needed)
    parser.add_argument("--map", nargs=2, metavar=("TITLE", "SUBJECT_ID"),
                        help="Manually bind a title to a Bangumi subject ID")
    parser.add_argument("--unmap", metavar="TITLE",
                        help="Remove a manual mapping for a title")
    parser.add_argument("--list-maps", action="store_true",
                        help="List all title mappings")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    # --- Load configuration and set up logging ---
    try:
        from src.config import load_config

        config = load_config(args.config)
        if args.config:
            logger.info("Loaded config from %s", args.config)

        setup_logging(config.get("log_level", "INFO"), config.get("log_file", ""))
    except Exception as exc:
        logger.error("Failed to load configuration: %s", exc)
        sys.exit(1)

    # --- Handle mapping commands (before filename parsing) ---
    if args.list_maps or args.map or args.unmap:
        _handle_mapping_commands(args, config)
        return

    # --- Normal sync: --file-path is required ---
    if not args.file_path:
        logger.error("--file-path is required for sync mode.")
        sys.exit(1)

    # --- Playback-progression check ---
    threshold = config.get("sync", {}).get("threshold", 0.9)
    if args.duration is not None and args.position is not None and args.duration > 0:
        ratio = args.position / args.duration
        if ratio < threshold:
            logger.info(
                "Playback progress %.0f%% is below threshold %.0f%%; skipping sync.",
                ratio * 100,
                threshold * 100,
            )
            sys.exit(0)
        logger.info(
            "Playback progress %.0f%% meets threshold %.0f%% (duration=%g s, position=%g s).",
            ratio * 100,
            threshold * 100,
            args.duration,
            args.position,
        )

    # --- Filename parsing ---
    try:
        from src.parser import parse_filename

        ignore_keywords = config.get("sync", {}).get("ignore_keywords", [])
        parsed = parse_filename(args.file_path, ignore_keywords if ignore_keywords else None)
        if parsed is None:
            logger.info(
                "Filename does not match expected pattern or hit an ignored keyword; skipping."
            )
            sys.exit(0)

        title, episode, season = parsed
        logger.info(
            "Parsed filename: title=%r, episode=%r, season=%d", title, episode, season
        )
    except Exception as exc:
        logger.error("Failed to parse filename: %s", exc)
        sys.exit(1)

    # --- Subject matching via Mapper ---
    try:
        from src.mapper import Mapper

        client, anilist_client, base_dir = _build_mapper(config, args.config)

        with Mapper(config, client, anilist_client=anilist_client, base_dir=base_dir) as mapper:
            subject_id = mapper.get_subject_id(title, season)
            if subject_id is None:
                logger.error(
                    "Could not find a Bangumi subject for %r (season=%d).\n"
                    "Try: python src/main.py --map \"%s\" <subject_id>",
                    title, season, title,
                )
                sys.exit(1)

            logger.info("Matched subject: id=%d (%r)", subject_id, title)

            # --- Episode matching ---
            episode_id = client.get_episode_id(subject_id, episode, season)
            if episode_id is None:
                logger.error(
                    "Could not find episode %r for subject id=%d.", episode, subject_id
                )
                sys.exit(1)

            logger.info("Matched episode: id=%d", episode_id)

            # --- Dedup check ---
            if mapper.is_synced(subject_id, episode_id):
                logger.info(
                    "Subject %d / episode %d already synced; skipping.",
                    subject_id,
                    episode_id,
                )
                sys.exit(0)

            # --- Dry-run: stop here ---
            if args.dry_run:
                logger.info(
                    "[DRY-RUN] Would mark: %s 第%s集 (subject:%d, episode:%d)",
                    title,
                    episode,
                    subject_id,
                    episode_id,
                )
                return

            # --- Mark watched ---
            if not client.mark_episode_watched(subject_id, episode_id):
                logger.error("Failed to mark episode as watched.")
                sys.exit(1)

            # --- Record sync ---
            mapper.record_sync(subject_id, episode_id)

            logger.info(
                "已标记: %s 第%s集 (subject:%d, episode:%d)",
                title,
                episode,
                subject_id,
                episode_id,
            )

    except Exception as exc:
        logger.error("Sync failed: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
