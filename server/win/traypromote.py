"""Show a tray icon on the taskbar (next to the arrow) with NO window at all.

On Windows build 26300 the registry value IsPromoted and ITrayNotify are ignored; only the switch in
Settings > Taskbar > Other system tray icons works. That switch is a "setting item" served by
SettingsHandlers_DesktopTaskbar.dll, so we load that DLL in our own process and flip the same item
Settings would (ISettingItem::SetValue("Value", true)). Nothing opens on screen.

    promote(icon_key)   icon_key = subkey name under HKCU\\Control Panel\\NotifyIconSettings
    python traypromote.py <exe-path-part>   promote every icon of that program"""
import ctypes
import time
import uuid

P = ctypes.c_void_p
_combase = ctypes.WinDLL("combase")
_combase.WindowsGetStringRawBuffer.restype = ctypes.c_wchar_p
_combase.RoGetActivationFactory.argtypes = [P, P, ctypes.POINTER(P)]
_combase.WindowsCreateString.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(P)]
LIST_ID = "SystemSettings_DesktopTaskbar_SystemTrayAppList"
ITEM_PREFIX = "SystemSettings_DesktopTaskbar_SystemTrayAppListItem"
IID_VECTOR_SETTINGITEM = "ca56de18-3714-5673-982e-3ea0322179bc"  # IVector<ISettingItem>
IID_PROPERTYVALUE = "4bd682dd-7554-40e9-9a9b-82654ede7e62"
IID_PROPERTYVALUESTATICS = "629bdbc8-d932-4ff4-96b9-8d96c5c1e858"
# ISettingItem (IID 40C037CC-D8BF-489E-8697-D66BAA3221BF) slots after IInspectable
GET_ID, IS_UPDATING, GET_VALUE, SET_VALUE = 6, 12, 13, 14


def _hs(s):
    h = P()
    _combase.WindowsCreateString(ctypes.c_wchar_p(s), len(s), ctypes.byref(h))
    return h


def _str(h):
    n = ctypes.c_uint32()
    return _combase.WindowsGetStringRawBuffer(h, ctypes.byref(n))


def _call(obj, slot, argtypes, *args):
    vt = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(P))[0], ctypes.POINTER(P))
    return ctypes.WINFUNCTYPE(ctypes.c_long, P, *argtypes)(vt[slot])(obj, *args)


def _qi(obj, iid):
    g = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(iid).bytes_le)
    out = P()
    return out if _call(obj, 0, [P, ctypes.POINTER(P)], ctypes.addressof(g), ctypes.byref(out)) == 0 else None


def _box_bool(value):
    g = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(IID_PROPERTYVALUESTATICS).bytes_le)
    f = P()
    hr = _combase.RoGetActivationFactory(_hs("Windows.Foundation.PropertyValue"), ctypes.addressof(g), ctypes.byref(f))
    if hr:
        raise OSError(f"PropertyValue factory {hr & 0xffffffff:#x}")
    out = P()
    _call(f, 17, [ctypes.c_bool, ctypes.POINTER(P)], bool(value), ctypes.byref(out))  # CreateBoolean
    return out


def _unbox_bool(obj):
    pv = _qi(obj, IID_PROPERTYVALUE)
    b = ctypes.c_bool()
    _call(pv, 18, [ctypes.POINTER(ctypes.c_bool)], ctypes.byref(b))  # GetBoolean
    return b.value


def _items():
    try:
        _combase.RoInitialize(1)
    except OSError:
        pass
    dll = ctypes.WinDLL(r"C:\Windows\System32\SettingsHandlers_DesktopTaskbar.dll")
    dll.GetSetting.argtypes = [P, ctypes.POINTER(P)]
    lst = P()
    hr = dll.GetSetting(_hs(LIST_ID), ctypes.byref(lst))
    if hr:
        raise OSError(f"GetSetting {hr & 0xffffffff:#x}")
    for _ in range(25):
        b = ctypes.c_bool()
        _call(lst, IS_UPDATING, [ctypes.POINTER(ctypes.c_bool)], ctypes.byref(b))
        if not b.value:
            break
        time.sleep(0.2)
    v = P()
    _call(lst, GET_VALUE, [P, ctypes.POINTER(P)], _hs("Value"), ctypes.byref(v))
    vec = _qi(v, IID_VECTOR_SETTINGITEM)
    n = ctypes.c_uint32()
    _call(vec, 7, [ctypes.POINTER(ctypes.c_uint32)], ctypes.byref(n))
    for i in range(n.value):
        it = P()
        _call(vec, 6, [ctypes.c_uint32, ctypes.POINTER(P)], i, ctypes.byref(it))
        h = P()
        _call(it, GET_ID, [ctypes.POINTER(P)], ctypes.byref(h))
        yield _str(h), it


def promote(icon_key, on=True):
    """Flip the Settings switch for one icon. Returns the new state, or None if Windows has no such icon."""
    want = ITEM_PREFIX + str(icon_key)
    for sid, it in _items():
        if sid != want:
            continue
        cur = P()
        _call(it, GET_VALUE, [P, ctypes.POINTER(P)], _hs("Value"), ctypes.byref(cur))
        if _unbox_bool(cur) != on:
            hr = _call(it, SET_VALUE, [P, P], _hs("Value"), _box_bool(on))
            if hr:
                raise OSError(f"SetValue {hr & 0xffffffff:#x}")
        cur = P()
        _call(it, GET_VALUE, [P, ctypes.POINTER(P)], _hs("Value"), ctypes.byref(cur))
        return _unbox_bool(cur)
    return None


def keys_for(exe_part):
    import winreg
    root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\NotifyIconSettings")
    i = 0
    while True:
        try:
            name = winreg.EnumKey(root, i)
        except OSError:
            return
        i += 1
        try:
            with winreg.OpenKey(root, name) as k:
                path = winreg.QueryValueEx(k, "ExecutablePath")[0]
        except OSError:
            continue
        if exe_part.lower() in path.lower():
            yield name


if __name__ == "__main__":
    import sys
    for key in keys_for(sys.argv[1] if len(sys.argv) > 1 else "ClaudeWhere"):
        print(key, promote(key))
