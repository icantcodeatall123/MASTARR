"""Fake and bad release detection before import (Mastarr's addition).

Radarr and Sonarr reject executables only when a download has nothing else to import, and never look inside archives
or at the video itself. Mastarr fails a download (blocklists it and searches again, tracking.py) when:

- it holds an executable or a shortcut anywhere, also inside an archive ("codec installers" next to a fake video);
- an archive in it is password-protected (archives.py reads the headers, nothing is extracted);
- the video is far shorter than the title (under 60% of its runtime: a trailer, a sample posing as the film, the wrong
  film), read from the video's media info;
- the video's audio is in none of the languages allowed (Settings > Media Management > Foreign titles' audio): yours (a
  movie profile's one language, else the setting's), and unless only dubs will do, the title's original language and
  every language spoken in it (a Russian-only dub of an English film fails, The Zone of Interest's German passes
  though TMDB calls it English); audio without a language tag passes.

The video checks need Settings > Media Management > Analyse video files (the media info); each check has its own
switch there.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any

from mastarr.core import disk
from mastarr.mediafiles import archives
from mastarr.mediafiles.mediainfo import MediaInfoModel
from mastarr.mediafiles.models import (
    ARCHIVE_EXTENSIONS,
    DANGEROUS_EXTENSIONS,
    EXECUTABLE_EXTENSIONS,
    ImportRejection,
    ImportRejectionReason,
    ImportSpecDecision,
)
from mastarr.parser.movie.languages import ISO639_BT_MAP, IsoLanguages, Language

RUNTIME_SHARE = 0.6  # a video under this share of the title's runtime isn't the title
MIN_EXPECTED_MINUTES = 15  # shorter titles (shorts, specials) vary too much to judge
UNSAFE_INSIDE_ARCHIVES = DANGEROUS_EXTENSIONS | EXECUTABLE_EXTENSIONS | {".msi", ".pif", ".jar", ".wsf", ".hta", ".cpl", ".js"}
UNTAGGED = {"", "und", "mis", "mul", "zxx", "qaa"}
# the codes a file may carry for the same language
SAME_LANGUAGE = {"cmn": "zho", "yue": "zho", "nob": "nor", "nno": "nor"}


def check_download(path: str) -> ImportRejection | None:
    """The reason a completed download is unsafe to import, or None: executables or shortcuts anywhere in it (inside
    its archives too), or a password-protected archive."""
    files = disk.get_files(path, True) if disk.folder_exists(path) else [path]
    for file in files:
        extension = os.path.splitext(file)[1].lower()
        if extension in DANGEROUS_EXTENSIONS:
            return ImportRejection(ImportRejectionReason.DangerousFile, f"Caution: Found potentially dangerous file with extension: {extension} ({os.path.basename(file)})")
        if extension in EXECUTABLE_EXTENSIONS:
            return ImportRejection(ImportRejectionReason.ExecutableFile, f"Caution: Found executable file with extension: '{extension}' ({os.path.basename(file)})")
    for file in files:
        if os.path.splitext(file)[1].lower() not in ARCHIVE_EXTENSIONS or not archives.is_first_volume(file):
            continue
        report = archives.inspect(file)
        if report is None:
            continue
        unsafe = next((n for n in report.names if os.path.splitext(n)[1].lower() in UNSAFE_INSIDE_ARCHIVES), None)
        if unsafe is not None:
            return ImportRejection(ImportRejectionReason.ExecutableFile, f"Caution: Found {os.path.basename(unsafe.replace(chr(92), '/'))} inside {os.path.basename(file)}")
        if report.encrypted:
            return ImportRejection(ImportRejectionReason.PasswordProtected, f"{os.path.basename(file)} is password-protected")
    return None


def _duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes // 60}h {minutes % 60}m" if minutes >= 60 else f"{minutes}m"


def runtime_decision(media_info: dict[str, Any] | None, expected_minutes: int) -> ImportSpecDecision:
    """Reject a video far shorter than the title."""
    info = MediaInfoModel.from_dict(media_info)
    if info is None or info.run_time <= 0 or expected_minutes < MIN_EXPECTED_MINUTES:
        return ImportSpecDecision.accept()
    expected = expected_minutes * 60
    if info.run_time < expected * RUNTIME_SHARE:
        return ImportSpecDecision.reject(
            ImportRejectionReason.RuntimeMismatch, f"Runtime {_duration(info.run_time)} is far short of the {_duration(expected)} expected: not the full release"
        )
    return ImportSpecDecision.accept()


_NOT_A_LANGUAGE = (Language.Any.id, Language.Original.id, Language.Unknown.id)


def accepted_audio(
    profile_language: Language | None, yours: Sequence[str], original: Language | None, spoken: Sequence[str] | None, foreign_audio: str
) -> list[Language | str]:
    """The languages a download's audio may be in, any one of them (none: anything goes). Yours are the profile's
    language when it names one, else `yours` (two-letter codes). "dubbed": only yours (without any, the original
    language). "original": yours, the original language and every language spoken in the title (TMDB's two-letter
    codes); anything while those aren't known, as TMDB's original language alone is often wrong."""
    mine: list[Language | str] = [profile_language] if profile_language is not None and profile_language.id not in _NOT_A_LANGUAGE else list(yours)
    origin: list[Language | str] = [original] if original is not None and original.id not in _NOT_A_LANGUAGE else []
    if foreign_audio == "dubbed":
        return mine or origin
    if not spoken:
        return []
    return [*mine, *origin, *spoken]


def _code(code: str) -> str:
    code = code.strip().lower().split("-")[0]
    if len(code) == 2:
        iso = IsoLanguages.find(code)
        code = iso.three_letter_code if iso is not None and iso.three_letter_code else code
    code = ISO639_BT_MAP.get(code, code)
    return SAME_LANGUAGE.get(code, code)


def _iso_code(language: Language | str) -> str | None:
    if isinstance(language, str):
        return _code(language) if language.strip() else None
    iso = IsoLanguages.get(language) or (IsoLanguages.get(Language.Portuguese) if language == Language.PortugueseBR else None)
    return _code(iso.three_letter_code) if iso is not None and iso.three_letter_code else None


def _name(code: str) -> str:
    found = IsoLanguages.find(code)
    return found.english_name if found is not None else code


def audio_decision(media_info: dict[str, Any] | None, languages: Sequence[Language | str]) -> ImportSpecDecision:
    """Reject a video whose tagged audio is in none of `languages` (Languages or two-letter codes)."""
    info = MediaInfoModel.from_dict(media_info)
    wanted = {code: (language.name if isinstance(language, Language) else _name(code)) for language in languages if (code := _iso_code(language))}
    if info is None or not wanted:
        return ImportSpecDecision.accept()
    tagged = [c for c in (_code(c) for c in info.audio_languages) if c not in UNTAGGED]
    if not tagged or any(code in wanted for code in tagged):
        return ImportSpecDecision.accept()
    names = list(dict.fromkeys(wanted.values()))
    expected = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"
    found = ", ".join(_name(code) for code in dict.fromkeys(tagged))
    return ImportSpecDecision.reject(ImportRejectionReason.WrongAudioLanguage, f"No {expected} audio (it has {found})")
