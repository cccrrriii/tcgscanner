"""Scanning with libsane directly (ctypes), handing on the lines as they come.

python-sane returns the image only when the scan is done. To show the scan
while the scanner head moves, the helper process (scanworker.py) reads the
data itself with the same calls `scanimage` makes: open, set the options,
start, read until the end, cancel, close.

Only 8 and 16 bit colour or grey images in a single pass are read here; for
anything else `Unsupported` is raised before scanning starts, and the helper
scans with python-sane instead.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from typing import BinaryIO, Callable

# SANE constants (sane/sane.h)
GOOD, EOF = 0, 5
TYPE_BOOL, TYPE_INT, TYPE_FIXED, TYPE_STRING = 0, 1, 2, 3
CONSTRAINT_NONE, CONSTRAINT_RANGE, CONSTRAINT_WORD_LIST, CONSTRAINT_STRING_LIST = 0, 1, 2, 3
CAP_SOFT_SELECT, CAP_INACTIVE = 1, 32
ACTION_GET, ACTION_SET = 0, 1
FRAME_GRAY, FRAME_RGB = 0, 1
FIXED_SHIFT = 16
CHUNK = 1 << 16

Word = ctypes.c_int32


class Range(ctypes.Structure):
    _fields_ = [("min", Word), ("max", Word), ("quant", Word)]


class Constraint(ctypes.Union):
    _fields_ = [("string_list", ctypes.POINTER(ctypes.c_char_p)),
                ("word_list", ctypes.POINTER(Word)),
                ("range", ctypes.POINTER(Range))]


class OptionDescriptor(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("title", ctypes.c_char_p),
                ("desc", ctypes.c_char_p), ("type", ctypes.c_int), ("unit", ctypes.c_int),
                ("size", Word), ("cap", Word), ("constraint_type", ctypes.c_int),
                ("constraint", Constraint)]


class Parameters(ctypes.Structure):
    _fields_ = [("format", ctypes.c_int), ("last_frame", Word), ("bytes_per_line", Word),
                ("pixels_per_line", Word), ("lines", Word), ("depth", Word)]


class SaneError(Exception):
    pass


class Unsupported(Exception):
    """The image format cannot be read here: scan with python-sane instead."""


def load() -> ctypes.CDLL:
    """libsane, as python-sane uses it. Raises OSError if it is not there."""
    name = ctypes.util.find_library("sane") or "libsane.so.1"
    lib = ctypes.CDLL(name)
    lib.sane_init.argtypes = [ctypes.POINTER(Word), ctypes.c_void_p]
    lib.sane_open.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
    lib.sane_close.argtypes = [ctypes.c_void_p]
    lib.sane_get_option_descriptor.argtypes = [ctypes.c_void_p, Word]
    lib.sane_get_option_descriptor.restype = ctypes.POINTER(OptionDescriptor)
    lib.sane_control_option.argtypes = [ctypes.c_void_p, Word, ctypes.c_int,
                                        ctypes.c_void_p, ctypes.POINTER(Word)]
    lib.sane_start.argtypes = [ctypes.c_void_p]
    lib.sane_get_parameters.argtypes = [ctypes.c_void_p, ctypes.POINTER(Parameters)]
    lib.sane_read.argtypes = [ctypes.c_void_p, ctypes.c_void_p, Word, ctypes.POINTER(Word)]
    lib.sane_cancel.argtypes = [ctypes.c_void_p]
    lib.sane_strstatus.argtypes = [ctypes.c_int]
    lib.sane_strstatus.restype = ctypes.c_char_p
    return lib


class Device:
    def __init__(self, lib: ctypes.CDLL, name: str):
        self.lib = lib
        self.handle = ctypes.c_void_p()
        self._check(lib.sane_open(name.encode(), ctypes.byref(self.handle)))

    def _check(self, status: int) -> None:
        if status != GOOD:
            raise SaneError((self.lib.sane_strstatus(status) or b"SANE error").decode())

    def _options(self) -> dict[str, tuple[int, OptionDescriptor]]:
        count = Word()
        self._check(self.lib.sane_control_option(self.handle, 0, ACTION_GET,
                                                 ctypes.byref(count), None))
        options = {}
        for index in range(1, count.value):
            pointer = self.lib.sane_get_option_descriptor(self.handle, index)
            if pointer and pointer.contents.name:
                # As python-sane names them: "br-x" is "br_x".
                options[pointer.contents.name.decode().replace("-", "_")] = (index, pointer.contents)
        return options

    def set(self, name: str, value) -> bool:
        """Set an option if the scanner has it and it can be set now: a string,
        or a number in the option's unit (dpi, mm). Returns whether it was set."""
        found = self._options().get(name)
        if not found:
            return False
        index, option = found
        if not option.cap & CAP_SOFT_SELECT or option.cap & CAP_INACTIVE:
            return False
        if option.type == TYPE_STRING:
            buffer = ctypes.create_string_buffer(str(value).encode(), max(option.size, 1))
            pointer = ctypes.cast(buffer, ctypes.c_void_p)
        elif option.type in (TYPE_INT, TYPE_FIXED, TYPE_BOOL):
            word = round(value * (1 << FIXED_SHIFT)) if option.type == TYPE_FIXED else int(value)
            buffer = Word(word)
            pointer = ctypes.cast(ctypes.byref(buffer), ctypes.c_void_p)
        else:
            return False
        info = Word()
        return self.lib.sane_control_option(self.handle, index, ACTION_SET, pointer,
                                            ctypes.byref(info)) == GOOD

    def string_choices(self, name: str) -> list[str]:
        found = self._options().get(name)
        if not found or found[1].constraint_type != CONSTRAINT_STRING_LIST:
            return []
        choices, items = [], found[1].constraint.string_list
        while items[len(choices)]:
            choices.append(items[len(choices)].decode())
        return choices

    def range_max(self, name: str) -> float | None:
        """The largest value of a range option, in its unit."""
        found = self._options().get(name)
        if not found or found[1].constraint_type != CONSTRAINT_RANGE:
            return None
        option = found[1]
        maximum = option.constraint.range.contents.max
        return maximum / (1 << FIXED_SHIFT) if option.type == TYPE_FIXED else maximum

    def scan(self, out: BinaryIO, started: Callable[[Parameters], None],
             progress: Callable[[int], None]) -> Parameters:
        """Scan into `out`, line after line as the scanner sends them.
        `started(parameters)` is called once the scanner has begun,
        `progress(bytes)` after every chunk."""
        self._check(self.lib.sane_start(self.handle))
        parameters = Parameters()
        self._check(self.lib.sane_get_parameters(self.handle, ctypes.byref(parameters)))
        if (parameters.format not in (FRAME_GRAY, FRAME_RGB) or not parameters.last_frame
                or parameters.depth not in (8, 16)):
            raise Unsupported(f"frame format {parameters.format}, depth {parameters.depth}")
        started(parameters)
        buffer = (ctypes.c_ubyte * CHUNK)()
        length, total = Word(), 0
        while True:
            status = self.lib.sane_read(self.handle, buffer, CHUNK, ctypes.byref(length))
            if status == EOF:
                break
            self._check(status)
            if length.value:
                out.write(bytes(buffer[:length.value]))
                out.flush()  # the app reads the file while it grows
                total += length.value
                progress(total)
        out.flush()
        return parameters

    def close(self) -> None:
        if self.handle:
            self.lib.sane_cancel(self.handle)  # SANE requires this after every image
            self.lib.sane_close(self.handle)
            self.handle = ctypes.c_void_p()
