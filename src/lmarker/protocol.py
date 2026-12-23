"""Print job encoder for Lmark printers (app "lmarker" v1.5.3, package com.limake.limake).

Pure functions only. No Bluetooth code here. See docs/PROTOCOL.md for the
byte layout and for the parts that the hardware has not confirmed yet.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

STATUS_REQUEST = b"\x01#"  # app "getDeviceStatus" command

# LAB = stickers, TUB = tube, STU = heat-shrink tube.
# Valid sizes per media type: size name -> ASCII char that the app sends.
MEDIA_SIZES = {
    "LAB": {"6": "6", "9": "9", "12": "1"},  # 12 mm sends "1"
    "TUB": {"3.0": "3", "4.0": "4", "5.0": "5", "6.0": "6"},
    "STU": {"3.0": "3", "4.0": "4", "5.0": "5", "6.0": "6"},
}
CUT_MODES = {"half": "C", "line": "L", "none": "N"}
STYLES = {"underline": "L", "normal": "N", "box": "F"}
DOTS_PER_MM = 12
DEFAULT_CUT_OFFSET = {"280": 400, "320": 384}  # LK-300B is the "320/300B" type

_CJK = re.compile(r"[一-龥-]")
SERIAL_MARK = "①"  # circled 1: placeholder for the serial number


class ProtocolError(ValueError):
    pass


@dataclass
class Settings:
    """Settings shared by all labels in one job."""

    device: Literal["280", "320"] = "320"
    media: Literal["LAB", "TUB", "STU"] = "TUB"  # app default for the 300B
    size: str = "3.0"  # LAB: 6, 9, 12 (mm). TUB/STU: 3.0 .. 6.0
    copies: int = 1  # whole-job print count (header byte 4)
    cut: Literal["half", "line", "none"] = "line"  # app default
    density: int = 5  # 1..15
    word_space: int = 0  # 0..20
    align: Literal["left", "center"] = "center"
    cut_offset: int | None = None  # dots, header bytes 9-10. Default per device
    length_adjust: float = 0.0  # percent, -20..20 ("bushSetting" in the app)
    up_down: float = 0.0  # "printUpDownSetting" in the app
    zoom: Literal[100, 50] = 100
    strict_text: bool = True  # refuse characters that the vendor app refuses


@dataclass
class Label:
    line1: str
    line2: str = ""
    repeat: int = 1  # copies of this label (1..9999)
    length_mm: int = 0  # 0 = automatic length
    text_size: int = 3  # 1..6
    style: Literal["normal", "underline", "box"] = "normal"
    orientation: Literal["horizontal", "vertical"] = "horizontal"
    # Serial number: put SERIAL_MARK in the text.
    serial: Literal["none", "num", "num3", "a", "A"] = "none"
    serial_start: int = 1
    serial_end: int = 1


_SERIAL_BYTE = {"num": 18, "num3": 20, "A": 22, "a": 24}


# The vendor app accepts only these characters (regex "Expression_tagContent"):
# ASCII 0x20..0x7E without the backtick, Chinese characters U+4E00..U+9FA5, the symbol
# range U+E001..U+E059, and the serial mark. A character outside this set (for example a
# full-width plus, U+FF0B) made the printer hang on "正在打印中..." (printing) in a test.
_ASCII_OK = frozenset(chr(c) for c in range(0x20, 0x7F)) - {"`"}


def _describe(ch: str) -> str:
    return f"U+{ord(ch):04X} {ch!r}"


def _check_char(ch: str) -> None:
    """Raise ProtocolError when the vendor app would refuse the character."""
    if ch in _ASCII_OK:
        return
    if "\u4e00" <= ch <= "\u9fa5":
        try:
            ch.encode("gb2312")
        except UnicodeEncodeError:
            raise ProtocolError(
                f"{_describe(ch)} is not in GB2312. The printer font probably has only GB2312, so it "
                "prints a wrong character. Use the simplified form of the character"
            ) from None
        return
    hint = ""
    if "\uff01" <= ch <= "\uff5e":
        hint = f" Use the half-width form {chr(ord(ch) - 0xFEE0)!r}."
    elif ch == "\u3000":
        hint = " Use a normal space."
    raise ProtocolError(
        f"{_describe(ch)}: the vendor app does not allow this character, and it can hang the printer."
        f"{hint} Allowed: ASCII letters, digits and symbols (no backtick), and Chinese characters "
        "that are in GB2312. Option --unsafe-text sends it anyway"
    )


def encode_text(text: str, serial: str = "none", strict: bool = True) -> bytes:
    """Encode label text: ASCII as is, Chinese as GBK, serial mark as a control byte.

    With `strict` the function refuses characters that the vendor app refuses.
    """
    out = bytearray()
    for ch in text:
        if strict and ch != SERIAL_MARK and ch not in ("\u2191", "\u2193"):
            _check_char(ch)
        if ch == SERIAL_MARK:
            if serial == "none":
                raise ProtocolError("serial mark used but serial type is 'none'")
            out.append(_SERIAL_BYTE[serial])
        elif ch in ("↑", "↓"):
            raise ProtocolError("superscript/subscript marks are not supported yet")
        elif ord(ch) < 0x80:
            out.append(ord(ch))
        else:
            try:
                out += ch.encode("gbk")
            except UnicodeEncodeError as e:
                raise ProtocolError(f"cannot encode {ch!r}") from e
    return bytes(out)


def _serial_str(kind: str, n: int) -> bytes:
    if kind == "none":
        s = ""
    elif kind == "num":
        s = str(n)
    elif kind == "num3":
        s = str(n).rjust(3, "0")
    else:  # a / A: the app sends the character with that code
        s = chr(n)
    b = s.encode("ascii")
    if len(b) > 3:
        raise ProtocolError("serial value is too long (3 characters maximum)")
    return b + b"\x00" * (3 - len(b))


def _repeat_str(n: int) -> bytes:
    if not 1 <= n <= 9999:
        raise ProtocolError("repeat must be 1..9999")
    return f"{n:04d}".encode()


def _validate(s: Settings) -> None:
    if s.media not in MEDIA_SIZES or s.size not in MEDIA_SIZES[s.media]:
        raise ProtocolError(f"bad size {s.size!r} for media {s.media}")
    if not 1 <= s.density <= 15:
        raise ProtocolError("density must be 1..15")
    if not 0 <= s.word_space <= 20:
        raise ProtocolError("word_space must be 0..20")
    if not 1 <= s.copies <= 255:
        raise ProtocolError("copies must be 1..255")
    if not -20 <= s.length_adjust <= 20:
        raise ProtocolError("length adjust must be -20..20 (percent)")
    if not -3.0 <= s.up_down <= 3.0:
        raise ProtocolError("up/down must be -3.0..3.0")
    if s.cut_offset is not None and not 0 <= s.cut_offset <= 0xFFFF:
        raise ProtocolError("cut offset must be 0..65535 dots")


def _size_code(s: Settings) -> int:
    return ord(MEDIA_SIZES[s.media][s.size])


def encode_job(labels: list[Label], settings: Settings | None = None) -> bytes:
    """Build the full byte string for one print job."""
    s = settings or Settings()
    _validate(s)
    if not labels:
        raise ProtocolError("no labels")
    out = bytearray()
    out += b"\x02A\x00\x00"  # length is patched at the end
    out.append(s.copies)
    out.append(ord(CUT_MODES[s.cut]))
    out.append(s.density + 7 if s.density >= 10 else s.density)
    out.append(s.word_space)
    out.append(1 if s.align == "left" else 0)
    lr = s.cut_offset if s.cut_offset is not None else DEFAULT_CUT_OFFSET[s.device]
    out += lr.to_bytes(2, "big")
    out.append(int(s.length_adjust + 20.0) & 0xFF)
    out.append(int(s.up_down * 10.0 + 30.0) & 0xFF)

    for lb in labels:
        out += _encode_label(lb, s)
    out.append(ord("E"))

    out[2:4] = len(out).to_bytes(2, "big")
    return bytes(out)


# The vendor app refuses jobs above 10000 bytes. Hardware tests: 16387 bytes worked,
# 16445 bytes and more made the printer hang. The record data seems to be limited to
# 16384 bytes. The default stays below the largest job that worked. See docs/PROTOCOL.md.
APP_MAX_JOB_BYTES = 10000
DEFAULT_MAX_JOB_BYTES = 16000
_JOB_OVERHEAD = 14  # 13 header bytes + the final 'E'


def split_jobs(
    labels: list[Label], settings: Settings | None = None, max_bytes: int = DEFAULT_MAX_JOB_BYTES
) -> list[bytes]:
    """Build one or more jobs. No job is longer than `max_bytes` (0 = no limit).

    Labels stay in order. Each job has its own lead on the tube.
    """
    s = settings or Settings()
    if max_bytes <= 0:
        return [encode_job(labels, s)]
    _validate(s)
    groups: list[list[Label]] = []
    size = _JOB_OVERHEAD
    for lb in labels:
        n = len(_encode_label(lb, s))
        if _JOB_OVERHEAD + n > max_bytes:
            raise ProtocolError(f"label {lb.line1!r} alone is larger than {max_bytes} bytes")
        if not groups or size + n > max_bytes:
            groups.append([])
            size = _JOB_OVERHEAD
        groups[-1].append(lb)
        size += n
    return [encode_job(g, s) for g in groups]


def _encode_label(lb: Label, s: Settings) -> bytes:
    if not 1 <= lb.text_size <= 6:
        raise ProtocolError("text_size must be 1..6")
    if not 0 <= lb.length_mm <= 255:
        raise ProtocolError("length_mm must be 0..255")
    if lb.style not in STYLES or lb.orientation not in ("horizontal", "vertical"):
        raise ProtocolError("bad style or orientation")
    has_order = lb.serial != "none"
    if has_order and SERIAL_MARK not in lb.line1 + lb.line2:
        raise ProtocolError(f"serial set but {SERIAL_MARK!r} is not in the text")

    try:
        b1 = encode_text(lb.line1, lb.serial, s.strict_text)
        b2 = encode_text(lb.line2, lb.serial, s.strict_text)
    except ProtocolError as e:
        raise ProtocolError(f"label {lb.line1!r}: {e}") from None
    two = len(b2) > 0
    n_chinese = len(_CJK.findall(lb.line1)) + len(_CJK.findall(lb.line2))
    auto_len = lb.length_mm == 0
    length_str = b"Au" if auto_len else str(lb.length_mm).encode()
    length_str = length_str.ljust(4, b"\x00")
    str_len = len(b1) + (len(b2) + 1 if two else 0)
    vertical = lb.orientation == "vertical"
    rep = _repeat_str(lb.repeat)

    o = bytearray()
    o.append(0)  # hasSupSub (not supported)
    o.append(1 if has_order else 0)
    o.append(1 if lb.serial == "num" else 0)
    o.append(1 if lb.serial == "num3" else 0)
    o.append(1 if lb.serial == "A" else 0)
    o.append(1 if lb.serial == "a" else 0)
    o.append(1 if two else 0)
    o += b"\x00\x00\x00"  # hasSupSub, hasSup, hasSub
    o.append(1 if auto_len else 0)
    o.append(0)
    o.append(n_chinese & 0xFF)
    o.append(ord(STYLES[lb.style]))
    o += s.media.encode()
    o.append(0)
    o += length_str
    o.append(_size_code(s))
    o += b"\x00\x00"
    o += rep
    o.append(0)
    o += lb.repeat.to_bytes(2, "big")
    o += (lb.length_mm * DOTS_PER_MM).to_bytes(2, "big")  # length in dots (12 dots/mm)
    o += b"\x00\x00\x00"
    o.append(str_len & 0xFF)
    o.append(ord("1" if vertical else "0"))
    o.append(ord("3" if vertical else "4"))
    o.append(lb.text_size)
    o.append(0 if s.zoom == 100 else 1)
    o += rep
    o.append(0)
    o += _serial_str(lb.serial, lb.serial_start if has_order else 0)
    o.append(0)
    o += _serial_str(lb.serial, lb.serial_end if has_order else 0)
    o.append(0)
    o += b1
    if two:
        o.append(0x1A)
        o += b2
    return bytes(o)
