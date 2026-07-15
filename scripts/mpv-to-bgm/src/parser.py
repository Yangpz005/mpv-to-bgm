"""Video filename parser — extract title, episode, and season from anime filenames.

Handles real-world anime filename patterns including:
- S01E01 combined format
- [01] bracket episode numbers (VCB-Studio style)
- - 01 dash format
- 第12话 Chinese format
- Special types: OVA, OAD, Special
- Ignore keywords: NCED01, NCOP01, Menu, CM, IV, etc.
"""

from __future__ import annotations

import os
import re
from typing import Optional


DEFAULT_IGNORE_KEYWORDS = [
    "NCED", "NCOP", "PV", "Menu", "Recap", "CM", "IV",
    "总集篇", "SP",
]

# --- Ignore keyword check -------------------------------------------------

def _has_ignore_keyword(text: str, keywords: list) -> bool:
    """
    Check if any *keyword* appears as a tag in *text*.

    For NCED/NCOP: allows trailing digits (NCED01, NCOP02).
    For other ASCII keywords: boundary-aware, no trailing digits (SP won't match Special).
    For non-ASCII keywords: simple substring match.
    """
    for kw in keywords:
        if len(kw) < 2:
            continue

        if re.match(r'^[a-zA-Z0-9]+$', kw):
            kw_upper = kw.upper()
            if kw_upper in ('NCED', 'NCOP', 'CM', 'IV', 'MENU'):
                # These can have trailing digits: NCED01, CM02, etc.
                pattern = rf'(?i)(?<![a-zA-Z]){re.escape(kw)}\d*(?![a-zA-Z])'
            else:
                # Word-boundary, no trailing digits (SP ≠ Special)
                pattern = rf'(?i)(?<![a-zA-Z0-9]){re.escape(kw)}(?![a-zA-Z0-9])'

            if re.search(pattern, text):
                return True
        else:
            # Non-ASCII keyword — simple substring match
            if kw in text:
                return True
    return False


# --- Episode extraction patterns (ordered by priority) ---------------------

# S01E01 / S2E3 combined format
_SE_EP_PATTERN = re.compile(
    r'[Ss](\d+)\s*[Ee](\d+)'
)

# 第12话 / 第12話 / 第12集
_CJK_EP_PATTERNS = [
    re.compile(r'第(\d+(?:\.\d+)?)话'),
    re.compile(r'第(\d+(?:\.\d+)?)話'),
    re.compile(r'第(\d+(?:\.\d+)?)集'),
]

# EP01 / Ep01 / EP.01
_EP_PREFIX_PATTERN = re.compile(
    r'(?<![a-zA-Z])E[Pp]\.?\s*(\d+(?:\.\d+)?)\b'
)

# #01
_HASH_EP_PATTERN = re.compile(r'#(\d+(?:\.\d+)?)')

# OVA, OAD, Special (standalone special types)
_SPECIAL_TYPE_PATTERN = re.compile(r'\b(OVA|OAD|Special)\b', re.IGNORECASE)

# - 01 / - 12 / - 02 (dash + number, NOT at end of string)
_DASH_EP_PATTERN = re.compile(
    r'[-–—]\s*(\d+(?:\.\d+)?)\s*(?=[\[\s\-–—]|$)'
)

# [01] bracket episode — AFTER subtitle-group brackets are stripped
_BRACKET_EP_PATTERN = re.compile(r'\[(\d{1,3})\]')

# Standalone 2-3 digit number fallback
_STANDALONE_NUM_PATTERN = re.compile(r'(?<!\d)(\d{2,3})(?!\d)')

# --- Season detection (for filenames without S##E##) ----------------------

_SEASON_PATTERNS = [
    # S01, S2 (standalone, not part of S##E##)
    re.compile(r'\b[Ss](\d+)\b'),
    # Season 1, Season II
    re.compile(r'\bSeason\s+(?:II{1,3}|III|IV|V|\d+)\b', re.IGNORECASE),
    # 2nd Season, 3rd Season
    re.compile(r'\b(\d+)(?:st|nd|rd|th)\s+Season\b', re.IGNORECASE),
    # 第1季
    re.compile(r'第(\d+)季'),
    # 第二季 (CJK numerals)
    re.compile(r'第([一二三四五六七八九十]+)季'),
]

_CJK_NUMERALS = {
    '一': 1, '二': 2, '三': 3, '四': 4, '五': 5,
    '六': 6, '七': 7, '八': 8, '九': 9, '十': 10,
}

# --- Title cleanup ---------------------------------------------------------

_JUNK_TAGS_PATTERN = re.compile(
    r'(?i)\b(?:'
    r'\d+p|4K|2160p|1920x\d+|1280x\d+'       # resolution
    r'|x264|x265|HEVC[-\w]*|AVC|H\.?264|H\.?265'  # codecs
    r'|AAC|FLAC|OPUS|DTS|AC3|TrueHD'           # audio
    r'|BD|BDRip|BluRay|WEB[-.]?DL|WebRip|CR|CATCHPLAY'  # source
    r'|Ma10p|10bit|8bit'                        # processing
    r'|ASSx\d|SRTx\d|CHT|CHS|SC[_]?TC'         # subtitles
    r')\b'
)

# Remove "END" keyword (marks final episode)
_END_PATTERN = re.compile(r'(?i)\s+END\s*[.:;]*\s*')

# Remove "Ver." suffix (e.g., "NCED Ver.")
_VER_PATTERN = re.compile(r'\s+Ver\.?\s*')


# ===========================================================================
# Main parser
# ===========================================================================

def parse_filename(filepath: str, ignore_keywords: Optional[list] = None) -> Optional[tuple]:
    """
    Parse a video filename and return (title, episode, season).

    Returns None when the filename matches an ignored keyword
    (NCED, NCOP, Menu, CM, Recap, SP, etc.).

    Args:
        filepath:         Full path or bare filename.
        ignore_keywords:  Keywords to filter out; defaults to DEFAULT_IGNORE_KEYWORDS.

    Returns:
        (title: str, episode: str, season: int) or None
    """
    if ignore_keywords is None:
        ignore_keywords = list(DEFAULT_IGNORE_KEYWORDS)

    # --- Step 1: Strip path and extension --------------------------------
    name = os.path.basename(filepath)
    base, _ = os.path.splitext(name)

    # --- Step 2: Check ignore keywords (on raw filename) -----------------
    if _has_ignore_keyword(base, ignore_keywords):
        return None

    text = base

    # --- Step 3: Extract [01] bracket episode BEFORE removing brackets ---
    # Only match [digits] (pure number in brackets, NOT [VCB-Studio] etc.)
    episode = None
    m = _BRACKET_EP_PATTERN.search(text)
    if m:
        episode = m.group(1)
        text = text[:m.start()] + text[m.end():]

    # --- Step 4: Remove remaining subtitle-group brackets [xxx] / 【xxx】 --
    text = re.sub(r'[\[【].*?[\]】]', ' ', text)

    # --- Step 5: Extract episode (continue if not found from brackets) -----
    season = 1
    found_sxxexx = False

    # Priority 1: S##E## combined format
    if episode is None:
        m = _SE_EP_PATTERN.search(text)
        if m:
            season = int(m.group(1))
            episode = m.group(2)
            text = text[:m.start()] + text[m.end():]
            found_sxxexx = True

    # Priority 2: Chinese 第X话/集
    if episode is None:
        for pat in _CJK_EP_PATTERNS:
            m = pat.search(text)
            if m:
                episode = m.group(1)
                text = text[:m.start()] + text[m.end():]
                break

    # Priority 3: EP01 format
    if episode is None:
        m = _EP_PREFIX_PATTERN.search(text)
        if m:
            episode = m.group(1)
            text = text[:m.start()] + text[m.end():]

    # Priority 4: #01 format
    if episode is None:
        m = _HASH_EP_PATTERN.search(text)
        if m:
            episode = m.group(1)
            text = text[:m.start()] + text[m.end():]

    # Priority 5: OVA / OAD / Special
    if episode is None:
        m = _SPECIAL_TYPE_PATTERN.search(text)
        if m:
            ep_val = m.group(1)
            episode = ep_val.upper() if ep_val.upper() in ('OVA', 'OAD') else ep_val
            text = text[:m.start()] + text[m.end():]

    # Priority 6: Dash + number (e.g., "Title - 12")
    #   Also detects "season" from the digit before the dash: "Title 2 - 01" or "Title S2 - 01"
    if episode is None:
        m = _DASH_EP_PATTERN.search(text)
        if m:
            episode = m.group(1)
            # Check for season number before the dash: "S2 - 01" or "Title 2 - 01"
            pre_match = text[:m.start()]
            season_m = re.search(r'(?:[Ss](\d+)|(?<!\d)(\d))\s*$', pre_match)
            if season_m:
                s_num = int(season_m.group(1) or season_m.group(2))
                if 1 <= s_num <= 9:
                    season = s_num
                    pre_match = pre_match[:season_m.start()]
            text = pre_match + text[m.end():]

    # Priority 7: Standalone 2-digit number fallback
    if episode is None:
        m = _STANDALONE_NUM_PATTERN.search(text)
        if m:
            episode = m.group(1)
            text = text[:m.start()] + text[m.end():]

    # --- Step 6: Detect season (if not from S##E## or dash) --------------
    if not found_sxxexx:
        for pat in _SEASON_PATTERNS:
            m = pat.search(text)
            if m:
                raw = m.group(0).strip()
                if 'Season' in raw or 'season' in raw.lower():
                    digits = re.search(r'\d+', raw)
                    if digits:
                        season = int(digits.group())
                elif raw.upper().startswith('S'):
                    season = int(m.group(1))
                elif '季' in raw:
                    num_str = m.group(1)
                    if len(num_str) == 1 and num_str in _CJK_NUMERALS:
                        season = _CJK_NUMERALS[num_str]
                    else:
                        season = int(num_str)
                else:
                    season = int(m.group(1))
                text = text[:m.start()] + text[m.end():]
                break

    # --- Step 6: Clean title --------------------------------------------
    # Remove END keyword
    text = _END_PATTERN.sub(' ', text)

    # Remove Ver. suffix
    text = _VER_PATTERN.sub(' ', text)

    # Remove junk tags (resolution, codec, source, etc.)
    text = _JUNK_TAGS_PATTERN.sub(' ', text)

    # Normalize spaces
    text = re.sub(r'[\s　]+', ' ', text).strip()

    # Strip trailing dashes and underscores (but keep ! and other punctuation)
    text = text.strip('-_ ')

    return (text, episode, season)
