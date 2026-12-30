"""Fake and bad release detection before import (mastarr.mediafiles.inspection, archives)."""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import pytest

from mastarr import settings
from mastarr.db import session_scope
from mastarr.downloadclients import tracking
from mastarr.mediafiles import archives, inspection, mediainfo
from mastarr.mediafiles import service as media
from mastarr.mediafiles.models import ImportMode, ImportRejectionReason, ImportResultType
from mastarr.movies.library import MovieLibrary
from mastarr.parser.movie.languages import Language
from mastarr.settings.sections import MediaManagementSettings

from .conftest import metadata, write_video
from .test_library_and_import import FakeItem, _download, add

# -- archives ----------------------------------------------------------------------------------------------------


def _vint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _rar5_block(kind: int, body: bytes, flags: int = 0, extra: bytes = b"", data: bytes = b"") -> bytes:
    fields = _vint(kind) + _vint(flags | (0x0001 if extra else 0) | (0x0002 if data else 0))
    if extra:
        fields += _vint(len(extra))
    if data:
        fields += _vint(len(data))
    header = fields + body + extra
    return b"\0\0\0\0" + _vint(len(header)) + header + data


def _rar5(names: list[str], encrypted_files: bool = False, encrypted_headers: bool = False) -> bytes:
    out = archives.RAR5_SIGNATURE
    if encrypted_headers:
        return out + _rar5_block(4, b"\0\0")
    out += _rar5_block(1, _vint(0))
    for name in names:
        raw = name.encode()
        body = _vint(0) + _vint(1000) + _vint(0) + _vint(0) + _vint(0) + _vint(len(raw)) + raw
        extra = (_vint(2) + _vint(0x01) + b"\0") if encrypted_files else b""
        out += _rar5_block(2, body, extra=extra, data=b"x" * 10)
    return out + _rar5_block(5, _vint(0))


def _rar4(names: list[str], encrypted: bool = False) -> bytes:
    out = archives.RAR4_SIGNATURE + struct.pack("<HBHH", 0, 0x73, 0, 13) + b"\0" * 6
    for name in names:
        raw = name.encode()
        flags = 0x8000 | (0x0004 if encrypted else 0)
        fields = struct.pack("<IIBIIBBHI", 5, 5, 2, 0, 0, 29, 0x30, len(raw), 0x20) + raw
        out += struct.pack("<HBHH", 0, 0x74, flags, 7 + len(fields)) + fields + b"y" * 5
    return out + struct.pack("<HBHH", 0, 0x7B, 0, 7)


def test_rar5_names_and_passwords(tmp_path: Path) -> None:
    plain = tmp_path / "a.rar"
    plain.write_bytes(_rar5(["Movie.2020.1080p.mkv", "Codec/Setup.exe"]))
    report = archives.inspect(str(plain))
    assert report is not None and report.names == ["Movie.2020.1080p.mkv", "Codec/Setup.exe"] and not report.encrypted
    locked = tmp_path / "b.rar"
    locked.write_bytes(_rar5(["Movie.mkv"], encrypted_files=True))
    assert archives.inspect(str(locked)).encrypted  # type: ignore[union-attr]
    hidden = tmp_path / "c.rar"
    hidden.write_bytes(_rar5([], encrypted_headers=True))
    report = archives.inspect(str(hidden))
    assert report is not None and report.encrypted and report.names == []


def test_rar4_names_and_passwords(tmp_path: Path) -> None:
    plain = tmp_path / "a.rar"
    plain.write_bytes(_rar4(["Movie.mkv", "readme.lnk"]))
    assert archives.inspect(str(plain)).names == ["Movie.mkv", "readme.lnk"]  # type: ignore[union-attr]
    locked = tmp_path / "b.rar"
    locked.write_bytes(_rar4(["Movie.mkv"], encrypted=True))
    assert archives.inspect(str(locked)).encrypted  # type: ignore[union-attr]


def test_zip_names_and_passwords(tmp_path: Path) -> None:
    path = tmp_path / "a.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Movie.mkv", b"x")
        z.writestr("Install.exe", b"y")
    report = archives.inspect(str(path))
    assert report is not None and report.names == ["Movie.mkv", "Install.exe"] and not report.encrypted
    # set the "encrypted" bit in the central directory, as a password-protected zip has it
    data = bytearray(path.read_bytes())
    at = data.index(b"PK\x01\x02")
    data[at + 8] |= 0x01
    path.write_bytes(bytes(data))
    assert archives.inspect(str(path)).encrypted  # type: ignore[union-attr]


def test_seven_zip_with_aes_is_password_protected(tmp_path: Path) -> None:
    header = b"\x17" + b"\x00" * 10 + archives.SEVEN_ZIP_AES + b"\x00" * 5
    data = archives.SEVEN_ZIP_SIGNATURE + b"\x00\x04" + b"\0" * 4 + struct.pack("<QQ", 0, len(header)) + b"\0" * 4 + header
    path = tmp_path / "a.7z"
    path.write_bytes(data)
    assert archives.inspect(str(path)).encrypted  # type: ignore[union-attr]


def test_only_the_first_volume_is_read() -> None:
    assert archives.is_first_volume("x.part1.rar") and archives.is_first_volume("x.part01.rar") and archives.is_first_volume("x.rar")
    assert not archives.is_first_volume("x.part2.rar") and not archives.is_first_volume("x.r00")


def test_not_an_archive(tmp_path: Path) -> None:
    path = tmp_path / "fake.rar"
    path.write_bytes(b"hello")
    assert archives.inspect(str(path)) is None


# -- the download checks -------------------------------------------------------------------------------------------


def test_check_download(tmp_path: Path) -> None:
    folder = tmp_path / "Movie.2020.1080p"
    write_video(folder / "Movie.2020.1080p.mkv")
    assert inspection.check_download(str(folder)) is None
    (folder / "Codec.Setup.exe").write_bytes(b"MZ")
    rejection = inspection.check_download(str(folder))
    assert rejection is not None and rejection.reason == ImportRejectionReason.ExecutableFile
    (folder / "Codec.Setup.exe").unlink()
    (folder / "Movie.2020.1080p.rar").write_bytes(_rar5(["Movie.mkv", "Watch HD.lnk"]))
    rejection = inspection.check_download(str(folder))
    assert rejection is not None and rejection.message == "Caution: Found Watch HD.lnk inside Movie.2020.1080p.rar"
    (folder / "Movie.2020.1080p.rar").write_bytes(_rar5(["Movie.mkv"], encrypted_files=True))
    rejection = inspection.check_download(str(folder))
    assert rejection is not None and (rejection.reason, rejection.message) == (ImportRejectionReason.PasswordProtected, "Movie.2020.1080p.rar is password-protected")


def _info(**values: object) -> dict[str, object]:
    return mediainfo.MediaInfoModel(**values).to_dict()  # type: ignore[arg-type]


def test_runtime_decision() -> None:
    assert inspection.runtime_decision(_info(run_time=130 * 60), 136).accepted
    decision = inspection.runtime_decision(_info(run_time=2 * 60), 136)
    assert not decision.accepted and decision.reason == ImportRejectionReason.RuntimeMismatch
    assert decision.message == "Runtime 2m is far short of the 2h 16m expected: not the full release"
    assert inspection.runtime_decision(None, 136).accepted  # no media info: can't tell
    assert inspection.runtime_decision(_info(run_time=60), 8).accepted  # a short film


def test_audio_decision() -> None:
    english = [Language.English]
    assert inspection.audio_decision(_info(audio_languages=["eng", "rus"]), english).accepted
    assert inspection.audio_decision(_info(audio_languages=["und"]), english).accepted
    assert inspection.audio_decision(_info(audio_languages=[]), english).accepted
    decision = inspection.audio_decision(_info(audio_languages=["rus", "ukr"]), english)
    assert not decision.accepted and decision.message == "No English audio (it has Russian, Ukrainian)"
    assert inspection.audio_decision(_info(audio_languages=["ger"]), [Language.German]).accepted  # bibliographic code
    assert inspection.audio_decision(_info(audio_languages=["cmn"]), [Language.Chinese]).accepted
    assert inspection.audio_decision(_info(audio_languages=["kor"]), ["en", "ko"]).accepted  # two-letter codes
    assert inspection.audio_decision(_info(audio_languages=["rus"]), []).accepted  # nothing to hold it to
    decision = inspection.audio_decision(_info(audio_languages=["hin"]), ["en", Language.Italian, "it", "fr"])
    assert decision.message == "No English, Italian or French audio (it has Hindi)"


def test_accepted_audio() -> None:
    # only dubs will do: yours (a profile's one language first), else the original language
    assert inspection.accepted_audio(Language.French, ["en"], Language.English, ["en"], "dubbed") == [Language.French]
    assert inspection.accepted_audio(Language.Original, ["en"], Language.Korean, ["ko"], "dubbed") == ["en"]
    assert inspection.accepted_audio(None, [], Language.Korean, None, "dubbed") == [Language.Korean]
    # the original is fine: yours, the original and every language spoken in it; anything while those aren't known
    assert inspection.accepted_audio(Language.Original, ["en"], Language.English, ["de", "pl"], "original") == ["en", Language.English, "de", "pl"]
    assert inspection.accepted_audio(Language.Any, ["en"], Language.Italian, None, "original") == []
    assert inspection.accepted_audio(None, ["en"], Language.Swedish, [], "original") == []


def test_foreign_films_audio() -> None:
    def audio(*codes: str) -> dict[str, object]:
        return _info(audio_languages=list(codes))

    zone = inspection.accepted_audio(Language.Original, ["en"], Language.English, ["de", "pl", "yi", "en"], "original")  # TMDB: English
    assert inspection.audio_decision(audio("ger"), zone).accepted
    paradiso = inspection.accepted_audio(Language.Original, ["en"], Language.Italian, ["it"], "original")
    assert inspection.audio_decision(audio("ita"), paradiso).accepted and inspection.audio_decision(audio("eng"), paradiso).accepted
    assert not inspection.audio_decision(audio("rus"), paradiso).accepted  # some other dub
    dubbed = inspection.accepted_audio(Language.Original, ["en"], Language.Korean, ["ko", "en"], "dubbed")
    assert inspection.audio_decision(audio("kor"), dubbed).message == "No English audio (it has Korean)"
    assert inspection.audio_decision(audio("kor", "eng"), dubbed).accepted


# -- in an import -------------------------------------------------------------------------------------------------


def test_an_executable_next_to_the_video_fails_the_download(tmp_path: Path, library_root: Path) -> None:
    metadata()
    movie_id = add(library_root)
    folder = _download(tmp_path)
    (folder / "Install.Codec.exe").write_bytes(b"MZ")
    with session_scope() as s:
        results = media.process_path(s, str(folder), ImportMode.AUTO, MovieLibrary(s).get(movie_id), FakeItem(folder.name, folder))
    assert [r.result for r in results] == [ImportResultType.Rejected]
    assert results[0].decision.rejections[0].reason in tracking.FAKE_RELEASE_REASONS
    # a manual import (no download) is the person's call
    with session_scope() as s:
        results = media.process_path(s, str(folder), ImportMode.COPY, MovieLibrary(s).get(movie_id))
    assert [r.result for r in results] == [ImportResultType.Imported]


def test_switched_off(tmp_path: Path, library_root: Path) -> None:
    metadata()
    movie_id = add(library_root)
    folder = _download(tmp_path)
    (folder / "Install.Codec.exe").write_bytes(b"MZ")
    with session_scope() as s:
        settings.save(s, MediaManagementSettings(reject_unsafe_downloads=False))
    with session_scope() as s:
        results = media.process_path(s, str(folder), ImportMode.AUTO, MovieLibrary(s).get(movie_id), FakeItem(folder.name, folder))
    assert [r.result for r in results] == [ImportResultType.Imported]


def test_a_short_video_or_the_wrong_audio_is_rejected(tmp_path: Path, library_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    metadata(spoken_languages=["en", "ja"])
    movie_id = add(library_root)
    folder = _download(tmp_path)
    monkeypatch.setattr(mediainfo, "read", lambda path: _info(run_time=3 * 60, audio_languages=["eng"]))
    with session_scope() as s:
        results = media.process_path(s, str(folder), ImportMode.AUTO, MovieLibrary(s).get(movie_id), FakeItem(folder.name, folder))
    assert [r.decision.rejections[0].reason for r in results] == [ImportRejectionReason.RuntimeMismatch]
    monkeypatch.setattr(mediainfo, "read", lambda path: _info(run_time=135 * 60, audio_languages=["rus"]))
    with session_scope() as s:
        results = media.process_path(s, str(folder), ImportMode.AUTO, MovieLibrary(s).get(movie_id), FakeItem(folder.name, folder))
    assert [r.decision.rejections[0].reason for r in results] == [ImportRejectionReason.WrongAudioLanguage]
    monkeypatch.setattr(mediainfo, "read", lambda path: _info(run_time=135 * 60, audio_languages=["jpn"]))  # spoken in it
    with session_scope() as s:
        settings.save(s, MediaManagementSettings(foreign_audio="dubbed"))
    with session_scope() as s:
        results = media.process_path(s, str(folder), ImportMode.AUTO, MovieLibrary(s).get(movie_id), FakeItem(folder.name, folder))
    assert [r.decision.rejections[0].message for r in results] == ["No English audio (it has Japanese)"]
    with session_scope() as s:
        settings.save(s, MediaManagementSettings(foreign_audio="original"))
    with session_scope() as s:
        results = media.process_path(s, str(folder), ImportMode.AUTO, MovieLibrary(s).get(movie_id), FakeItem(folder.name, folder))
    assert [r.result for r in results] == [ImportResultType.Imported]


def test_only_an_all_fake_download_fails() -> None:
    from mastarr.mediafiles.models import ImportDecision, ImportRejection, ImportResult

    def rejected(*reasons: ImportRejectionReason) -> ImportResult:
        return ImportResult(ImportDecision(None, [ImportRejection(r, r.name) for r in reasons]), [r.name for r in reasons])

    sample = rejected(ImportRejectionReason.Sample)
    short = rejected(ImportRejectionReason.NotQualityUpgrade, ImportRejectionReason.RuntimeMismatch)
    not_upgrade = rejected(ImportRejectionReason.NotQualityUpgrade)
    assert tracking._fake_release([sample]) == "Sample"
    assert tracking._fake_release([short, sample]) == "RuntimeMismatch"  # whatever else it says, it's short
    assert tracking._fake_release([not_upgrade, sample]) is None  # a real file that isn't an upgrade, and its sample
    assert tracking._fake_release([]) is None
