"""Build .venv\\Scripts\\ClaudeWhere.exe: a copy of pythonw.exe that carries its own name and icon.

Windows names a tray icon after the program file that owns it (FileDescription in the version
resource), so under plain pythonw.exe the button showed up as "Python" in Settings. The copy sits
in the venv's Scripts folder, so .venv\\pyvenv.cfg makes it use the venv's packages; the Python
DLLs are copied next to it so it starts without the base folder on PATH.

Run again after a Python update:  .venv\\Scripts\\python.exe make_exe.py"""
import os
import shutil
import struct
import sys

import win32api

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(os.path.realpath(sys._base_executable))
SCRIPTS = os.path.dirname(os.path.abspath(sys.executable))  # the venv's Scripts folder
EXE = os.path.join(SCRIPTS, "ClaudeWhere.exe")
NAME = "Показать, где Claude"
COMPANY = "Claude"
RT_ICON, RT_GROUP_ICON, RT_VERSION = 3, 14, 16
LANG_EN, LANG_RU = 1033, 1049


def _pad(b):
    return b + b"\0" * (-len(b) % 4)


def _block(key, value=b"", children=b"", text=False):
    """One VS_VERSIONINFO node: wLength, wValueLength, wType, key, value, children."""
    k = _pad(struct.pack("<HHH", 0, 0, 0) + (key + "\0").encode("utf-16-le"))
    vlen = len(value) // 2 if text else len(value)
    body = k + _pad(value) + children
    return struct.pack("<HHH", len(body), vlen, 1 if text else 0) + body[6:]


def _string(key, val):
    return _pad(_block(key, (val + "\0").encode("utf-16-le"), text=True))


def version_resource(ver=(1, 0, 0, 0)):
    ms, ls = (ver[0] << 16) | ver[1], (ver[2] << 16) | ver[3]
    fixed = struct.pack("<13I", 0xFEEF04BD, 0x00010000, ms, ls, ms, ls, 0x3F, 0, 0x40004, 1, 0, 0, 0)
    vs = ".".join(map(str, ver))
    table = b"".join(_string(k, v) for k, v in [
        ("CompanyName", COMPANY), ("FileDescription", NAME), ("FileVersion", vs),
        ("InternalName", "ClaudeWhere"), ("OriginalFilename", "ClaudeWhere.exe"),
        ("ProductName", NAME), ("ProductVersion", vs)])
    sfi = _block("StringFileInfo", children=_pad(_block("041904B0", children=table)))
    vfi = _block("VarFileInfo", children=_pad(_block("Translation", struct.pack("<HH", LANG_RU, 1200))))
    return _block("VS_VERSION_INFO", fixed, _pad(sfi) + _pad(vfi))


def read_ico(path):
    data = open(path, "rb").read()
    _, _, count = struct.unpack_from("<HHH", data, 0)
    entries = []
    for i in range(count):
        w, h, colors, _, planes, bpp, size, off = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
        entries.append(((w, h, colors, planes, bpp, size), data[off:off + size]))
    return entries


def build():
    import glob
    for src in glob.glob(os.path.join(BASE, "python3*.dll")) + glob.glob(os.path.join(BASE, "vcruntime140*.dll")):
        f = os.path.basename(src)
        if True:
            shutil.copy2(src, os.path.join(SCRIPTS, f))
    shutil.copy2(os.path.join(BASE, "pythonw.exe"), EXE)

    old = win32api.LoadLibraryEx(EXE, 0, 2)
    old_icons = list(win32api.EnumResourceNames(old, RT_ICON))
    win32api.FreeLibrary(old)

    icons = read_ico(os.path.join(HERE, "icons", "idle.ico"))
    h = win32api.BeginUpdateResource(EXE, False)
    for n in old_icons:  # drop the Python snake
        win32api.UpdateResource(h, RT_ICON, n, None, LANG_EN)
    win32api.UpdateResource(h, RT_GROUP_ICON, 1, None, LANG_EN)
    win32api.UpdateResource(h, RT_VERSION, 1, None, LANG_EN)
    group = struct.pack("<HHH", 0, 1, len(icons))
    for i, ((w, hh, colors, planes, bpp, size), blob) in enumerate(icons, 1):
        win32api.UpdateResource(h, RT_ICON, i, blob, LANG_RU)
        group += struct.pack("<BBBBHHIH", w, hh, colors, 0, planes, bpp, size, i)
    win32api.UpdateResource(h, RT_GROUP_ICON, 1, group, LANG_RU)
    win32api.UpdateResource(h, RT_VERSION, 1, version_resource(), LANG_RU)
    win32api.EndUpdateResource(h, False)
    return EXE


if __name__ == "__main__":
    print(build())
