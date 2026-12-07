"""GhostDesk ghost cursor for macOS: Claude's own orange cursor, drawn in a click-through window
ordered just above the window Claude works in (so the user's windows on top still cover it).
Reads events.jsonl written by macbg.py: move / click / type / hide. Never takes focus, never moves
the real mouse. Stays where Claude left it until a "hide" event."""
import io
import json
import math
import os
import sys
import time

import AppKit
import objc
import Quartz
from PyObjCTools import AppHelper

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "win"))
import cursor_art  # noqa: E402  (pure PIL drawing, shared with Windows)
from macbg import EV_FILE, GHOST_ALIVE  # noqa: E402

IDLE_HIDE = float("inf")  # the cursor never fades: it stays where Claude left it
CARET_W = 2.5
CARET_LINGER = 3.0
HEIGHT = 22   # about the size of the system arrow
PAD = 8


def nsimage(pil):
    buf = io.BytesIO()
    pil.save(buf, "PNG")
    data = AppKit.NSData.dataWithBytes_length_(buf.getvalue(), len(buf.getvalue()))
    return AppKit.NSImage.alloc().initWithData_(data)


def screen_h():
    return AppKit.NSScreen.screens()[0].frame().size.height


class Ghost(AppKit.NSObject):
    def init(self):
        self = objc.super(Ghost, self).init()
        img, self.hot = cursor_art.render(HEIGHT)
        self.size = (img.width + PAD, img.height + PAD)
        self.frames = [nsimage(cursor_art.render(HEIGHT, press=p / 4)[0]) for p in range(5)]
        rect = AppKit.NSMakeRect(0, 0, *self.size)
        w = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, AppKit.NSWindowStyleMaskBorderless, AppKit.NSBackingStoreBuffered, False)
        w.setOpaque_(False)
        w.setBackgroundColor_(AppKit.NSColor.clearColor())
        w.setIgnoresMouseEvents_(True)
        w.setHasShadow_(False)
        w.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | AppKit.NSWindowCollectionBehaviorTransient)
        self.view = AppKit.NSImageView.alloc().initWithFrame_(rect)
        self.view.setImage_(self.frames[0])
        w.setContentView_(self.view)
        self.win = w
        # Claude's own text caret: a thin orange bar drawn over the app's caret while Claude types
        cw = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            AppKit.NSMakeRect(0, 0, CARET_W, 16), AppKit.NSWindowStyleMaskBorderless, AppKit.NSBackingStoreBuffered, False)
        cw.setOpaque_(False)
        cw.setBackgroundColor_(AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(0.847, 0.353, 0.188, 1.0))
        cw.setIgnoresMouseEvents_(True)
        cw.setHasShadow_(False)
        cw.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                                  | AppKit.NSWindowCollectionBehaviorTransient)
        self.caret_win = cw
        self.caret = None         # (x, top, h, time) in screen points
        self.pos = None
        self.anim = None          # (start, end, t0, dur)
        self.press_t = 0.0
        self.target = None
        self.last_event = 0.0
        self.offset = os.path.getsize(EV_FILE) if os.path.exists(EV_FILE) else 0
        AppKit.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1 / 60, self, "tick:", None, True)
        return self

    def read_events(self):
        try:
            with open(EV_FILE, "rb") as f:
                f.seek(0, 2)
                if f.tell() < self.offset:
                    self.offset = 0
                f.seek(self.offset)
                lines = f.read().splitlines()
                self.offset = f.tell()
        except OSError:
            return
        for raw in lines:
            try:
                e = json.loads(raw)
            except ValueError:
                continue
            self.last_event = time.time()
            if e.get("hwnd"):
                self.target = int(e["hwnd"])
            k = e.get("kind")
            if k == "move":
                end = (e["x"], e["y"])
                self.anim = (self.pos or end, end, time.time(), max(0.05, e.get("dur", 0.4)))
            elif k == "click":
                self.press_t = time.time()
            elif k == "caret":
                self.caret = (e["x"], e["y"], e["h"], time.time())
            elif k == "hide":
                self.last_event = 0
                self.pos = None

    def tick_(self, _):
        try:
            os.utime(GHOST_ALIVE, None) if os.path.exists(GHOST_ALIVE) else open(GHOST_ALIVE, "w").close()
        except OSError:
            pass
        self.read_events()
        if self.anim:
            (x0, y0), (x1, y1), t0, d = self.anim
            k = min(1.0, (time.time() - t0) / d)
            k = 0.5 - 0.5 * math.cos(math.pi * k)
            self.pos = (x0 + (x1 - x0) * k, y0 + (y1 - y0) * k)
            if k >= 1:
                self.anim = None
        if self.pos is None or time.time() - self.last_event > IDLE_HIDE:
            if self.win.isVisible():
                self.win.orderOut_(None)
            if self.caret_win.isVisible():
                self.caret_win.orderOut_(None)
            return
        self.draw_caret()
        p = min(1.0, max(0.0, 1 - abs(time.time() - self.press_t - 0.09) / 0.09))
        self.view.setImage_(self.frames[int(round(p * 4))])
        x, y = self.pos
        # AX / CG coordinates are top-left based; Cocoa is bottom-left
        self.win.setFrameOrigin_((x - self.hot[0], screen_h() - y - (self.size[1] - self.hot[1]) + PAD))
        if self.target:
            self.win.orderWindow_relativeTo_(AppKit.NSWindowAbove, self.target)
        elif not self.win.isVisible():
            self.win.orderFront_(None)

    def draw_caret(self):
        c = self.caret
        age = time.time() - c[3] if c else 99
        # solid while letters arrive, then blinks like a normal caret for a little while
        if age > CARET_LINGER or (age > 0.5 and int((age - 0.5) / 0.53) % 2 == 1):
            if self.caret_win.isVisible():
                self.caret_win.orderOut_(None)
            return
        x, top, h = c[0], c[1], c[2]
        self.caret_win.setFrame_display_(((x - CARET_W / 2, screen_h() - top - h), (CARET_W, h)), True)
        if self.target:
            self.caret_win.orderWindow_relativeTo_(AppKit.NSWindowAbove, self.target)
        else:
            self.caret_win.orderFront_(None)


def main():
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)  # no Dock icon, no focus
    os.makedirs(os.path.dirname(GHOST_ALIVE), exist_ok=True)
    g = Ghost.alloc().init()  # noqa: F841
    AppHelper.runEventLoop()


if __name__ == "__main__":
    main()
