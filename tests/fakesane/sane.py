"""Stand-in for python-sane, used by tests/test_scanner.py."""

import builtins
import os

import numpy as np


class _sane:  # mimics the `sane._sane` C module
    class error(Exception):
        pass


_state = {"init": 0, "open": False}
LOG = os.environ.get("FAKESANE_LOG")


def _log(text):
    if LOG:
        with builtins.open(LOG, "a") as f:
            f.write(text + "\n")


def init():
    _state["init"] += 1
    _log("init")
    return (17039360, 1, 4, 0)


def exit():
    _log("exit")


def get_devices():
    return [("pixma:FAKE", "CANON", "CanoScan LiDE 400", "flatbed scanner")]


class _Opt:
    constraint = (0, 216)


class _Device:
    def __init__(self):
        self.opt = {"br_x": _Opt(), "br_y": _Opt()}

    def start(self):
        _log("start")

    def arr_snap(self):
        data = np.zeros((40, 30, 3), np.uint8)
        data[..., 0] = 200  # red
        return data

    def cancel(self):
        _log("cancel")

    def close(self):
        _log("close")


def open(name):
    if name != "pixma:FAKE":
        raise _sane.error("Invalid argument")
    _log("open")
    return _Device()
