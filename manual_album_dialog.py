"""Native 'Set Album (Manual)' dialog for DiscPlay (WinForms, its own STA thread).

The old Tcl/Tk dialog is deliberately NOT used: Tcl/Tk panics (tcl86t.dll, 0x80000003) when it runs on a
non-main thread inside the pythonw/WinForms/WebView2 process.

The dialog lives on a dedicated STA thread running Application.Run(form), so it never blocks
the tray / WebView2 UI thread, and audio capture plus the visualizer keep running while it is
open. Network lookups run on worker threads; their results are marshalled back to the dialog
thread with form.BeginInvoke.
"""
from __future__ import annotations

import threading
import traceback
from typing import Any, Callable

import album_lookup

TITLE = "DiscPlay — Set Album (Manual)"
HINT = "Catalog # (e.g. VICL-423), Discogs URL/ID, or Artist + Album"

_lock = threading.Lock()
_state: dict[str, Any] = {"form": None, "thread": None, "starting": False, "focus": False}


def _alive(form: Any) -> bool:
    try:
        return form is not None and not form.IsDisposed and form.IsHandleCreated
    except Exception:
        return False


def _post(form: Any, fn: Callable[[], None], log: Callable[[str], None] | None = None) -> bool:
    """Run fn on the dialog's own thread. Safe to call from any thread; never raises."""
    try:
        if not _alive(form):
            return False
        from System import Action

        form.BeginInvoke(Action(fn))
        return True
    except Exception:
        if log is not None:
            log("manual album dialog: marshal failed: " + traceback.format_exc())
        return False


def _bring_to_front(form: Any) -> None:
    try:
        from System.Windows.Forms import FormWindowState

        if form.WindowState == FormWindowState.Minimized:
            form.WindowState = FormWindowState.Normal
        form.Show()
        form.BringToFront()
        form.Activate()
    except Exception:
        pass


def open_dialog(api: Any, log: Callable[[str], None]) -> None:
    """Open the dialog on its own STA thread (or bring it to the front if already open)."""
    with _lock:
        form = _state["form"]
        if _alive(form):
            _post(form, lambda: _bring_to_front(form), log)
            return
        if _state["starting"]:
            _state["focus"] = True
            return
        _state["starting"] = True
        _state["focus"] = False
    try:
        import clr  # pythonnet, already loaded by pywebview

        clr.AddReference("System.Windows.Forms")
        clr.AddReference("System.Drawing")
        from System.Threading import ApartmentState, Thread, ThreadStart

        t = Thread(ThreadStart(lambda: _run(api, log)))
        t.SetApartmentState(ApartmentState.STA)
        t.IsBackground = True
        t.Name = "discplay-manual-album"
        with _lock:
            _state["thread"] = t
        t.Start()
    except Exception:
        with _lock:
            _state["starting"] = False
        log("manual album dialog: could not start: " + traceback.format_exc())


def _run(api: Any, log: Callable[[str], None]) -> None:
    form = None
    try:
        from System.Windows.Forms import Application

        form = _build(api, log)
        with _lock:
            _state["form"] = form
            _state["starting"] = False
            want_focus = _state["focus"]
            _state["focus"] = False
        if want_focus:
            form.Shown += lambda _s, _e: _bring_to_front(form)
        Application.Run(form)
    except Exception:
        log("manual album dialog failed: " + traceback.format_exc())
    finally:
        with _lock:
            if _state["form"] is form or form is None:
                _state["form"] = None
            _state["starting"] = False
        try:
            if form is not None and not form.IsDisposed:
                form.Dispose()
        except Exception:
            pass




# ---------------------------------------------------------------- shared look (WinForms dark, DPI aware)
def _rgb(h: str) -> Any:
    from System.Drawing import Color

    h = h.lstrip("#")
    return Color.FromArgb(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


PALETTE = {
    "bg": "#12151C",        # window background
    "surface": "#1B202B",   # inputs, elevated surfaces
    "footer": "#171B24",    # footer strip
    "line": "#2B3344",      # 1px hairlines
    "border": "#364156",    # control / secondary button borders
    "fg": "#F1F5F9",        # primary text
    "muted": "#94A3B8",     # secondary / help text
    "accent": "#38BDF8",    # primary button
    "accent_hi": "#56CCF9",
    "accent_dn": "#2AA9E0",
    "on_accent": "#09111A",
    "btn": "#232938",       # secondary button
    "btn_hi": "#2D3548",
    "btn_dn": "#1C2130",
    "btn_off": "#191D26",   # disabled button fill
    "btn_off_fg": "#64748B",
    "sel": "#23344A",       # list selection
    "err": "#FF8A80",
    "ok": "#7DD3A8",
}


def _font(size: float, semibold: bool = False) -> Any:
    from System.Drawing import Font, FontStyle

    names = ("Segoe UI Variable Text Semibold", "Segoe UI Semibold") if semibold else ("Segoe UI Variable Text", "Segoe UI")
    for n in names:
        try:
            f = Font(n, float(size), FontStyle.Regular)
            if f.Name == n:
                return f
        except Exception:
            pass
    return Font("Segoe UI", float(size), FontStyle.Bold if semibold else FontStyle.Regular)


def _dpi_scale(form: Any) -> float:
    """Real DPI scale of the monitor the form is on (the process is per-monitor DPI aware).

    NOTE: on .NET Framework 4.x, Form.DeviceDpi always reports 96, so it is only trusted when it
    is above 96. Otherwise ask Windows (GetDpiForWindow) and GDI+ (Graphics.DpiX).
    """
    dpi = 0
    try:
        dpi = int(form.DeviceDpi)
    except Exception:
        dpi = 0
    if dpi <= 96:
        try:
            import ctypes

            hwnd = int(form.Handle.ToInt64())
            d = int(ctypes.windll.user32.GetDpiForWindow(hwnd))
            if d > 0:
                dpi = d
        except Exception:
            pass
    if dpi <= 96:
        try:
            g = form.CreateGraphics()
            try:
                dpi = int(round(float(g.DpiX)))
            finally:
                g.Dispose()
        except Exception:
            pass
    if dpi <= 0:
        dpi = 96
    return max(1.0, dpi / 96.0)


def _apply_dark_chrome(form: Any) -> None:
    """Native Windows 11 dark title bar (attribute 20, fallback 19 for older builds)."""

    def on_created(_s: Any = None, _e: Any = None) -> None:
        try:
            import ctypes

            hwnd = int(form.Handle.ToInt64())
            on = ctypes.c_int(1)
            hr = ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
            if hr != 0:
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(on), ctypes.sizeof(on))
        except Exception:
            pass

    form.HandleCreated += on_created
    try:
        if form.IsHandleCreated:
            on_created()
    except Exception:
        pass


def _dark_theme_control(ctrl: Any, theme: str = "DarkMode_Explorer") -> None:
    """Dark scrollbars / glyphs for native controls (Win10 1809+)."""

    def apply(_s: Any = None, _e: Any = None) -> None:
        try:
            import ctypes

            ctypes.windll.uxtheme.SetWindowTheme(int(ctrl.Handle.ToInt64()), theme, None)
        except Exception:
            pass

    ctrl.HandleCreated += apply


def _style_button(b: Any, text: str, kind: str, font: Any, px: Callable[[float], int]) -> None:
    """kind: 'primary' (accent) or 'secondary'. Disabled buttons are owner-painted so they stay legible."""
    from System.Drawing import Color, Pen, SolidBrush
    from System.Windows.Forms import Cursors, FlatStyle, TextFormatFlags, TextRenderer

    P = {k: _rgb(v) for k, v in PALETTE.items()}
    primary = kind == "primary"
    b.Text = text
    b.Font = font
    b.FlatStyle = FlatStyle.Flat
    b.UseVisualStyleBackColor = False
    b.Cursor = Cursors.Hand
    b.TabStop = True
    if primary:
        b.BackColor = P["accent"]
        b.ForeColor = P["on_accent"]
        b.FlatAppearance.BorderSize = 0
        b.FlatAppearance.MouseOverBackColor = P["accent_hi"]
        b.FlatAppearance.MouseDownBackColor = P["accent_dn"]
    else:
        b.BackColor = P["btn"]
        b.ForeColor = P["fg"]
        b.FlatAppearance.BorderSize = 1
        b.FlatAppearance.BorderColor = P["border"]
        b.FlatAppearance.MouseOverBackColor = P["btn_hi"]
        b.FlatAppearance.MouseDownBackColor = P["btn_dn"]

    def paint(sender: Any, e: Any) -> None:
        if sender.Enabled:
            return
        g = e.Graphics
        w, h = sender.Width, sender.Height
        g.Clear(P["btn_off"])
        pen = Pen(P["line"], 1)
        try:
            g.DrawRectangle(pen, 0, 0, w - 1, h - 1)
        finally:
            pen.Dispose()
        flags = TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine
        TextRenderer.DrawText(g, sender.Text, sender.Font, sender.ClientRectangle, P["btn_off_fg"], flags)

    b.Paint += paint
    b.EnabledChanged += lambda s, _e: s.Invalidate()


def _style_input_frame(frame: Any) -> None:
    """1px border panel around a borderless input; accent ring while the input has focus."""
    P = {k: _rgb(v) for k, v in PALETTE.items()}
    frame.BackColor = P["border"]
    frame.Padding = frame.Padding  # keep

    def set_focus(on: bool) -> None:
        frame.BackColor = P["accent"] if on else P["border"]

    return set_focus


def _hline(parent: Any, x: int, y: int, w: int, color: Any, anchor: Any = None) -> Any:
    from System.Drawing import Point, Size
    from System.Windows.Forms import Panel

    ln = Panel()
    ln.BackColor = color
    ln.Location = Point(x, y)
    ln.Size = Size(w, 1)
    if anchor is not None:
        ln.Anchor = anchor
    parent.Controls.Add(ln)
    return ln


def _frame_painter(frame: Any, px: Callable[[float], int]) -> Callable[[bool], None]:
    """Fill an input frame with the surface colour and draw a crisp 1px border (accent while focused).

    Returns set_focus(on). Painting the border avoids a thick ring when a native single-line
    edit (whose height is fixed by its font) does not fill the frame.
    """
    from System.Drawing import Pen

    P = {k: _rgb(v) for k, v in PALETTE.items()}
    state = {"focus": False}
    frame.BackColor = P["surface"]

    def on_paint(sender: Any, e: Any) -> None:
        w = max(1, px(1))
        pen = Pen(P["accent"] if state["focus"] else P["border"], float(w))
        try:
            off = w / 2.0
            e.Graphics.DrawRectangle(pen, off, off, sender.Width - w, sender.Height - w)
        finally:
            pen.Dispose()

    def set_focus(on: bool) -> None:
        state["focus"] = bool(on)
        frame.Invalidate()

    frame.Paint += on_paint
    return set_focus


def _set_margins(ctrl: Any, left: int, right: int = 0) -> None:
    """Inner text padding for TextBox / NumericUpDown edits (EM_SETMARGINS)."""
    try:
        import ctypes

        h = int(ctrl.Handle.ToInt64())
        ctypes.windll.user32.SendMessageW(h, 0x00D3, 0x1 | 0x2, (int(right) << 16) | int(left))
    except Exception:
        pass


def _dark_app_mode() -> None:
    """Ask uxtheme for dark native glyphs (combo arrows, spin buttons, check boxes). Win10 1809+."""
    global _DARK_MODE_DONE
    if _DARK_MODE_DONE:
        return
    _DARK_MODE_DONE = True
    try:
        import ctypes

        ux = ctypes.WinDLL("uxtheme")
        set_mode = ux[135]  # SetPreferredAppMode(ForceDark = 2)
        set_mode.argtypes = [ctypes.c_int]
        set_mode.restype = ctypes.c_int
        set_mode(2)
        flush = ux[136]  # FlushMenuThemes
        flush()
    except Exception:
        pass


_DARK_MODE_DONE = False


def _build(api: Any, log: Callable[[str], None]) -> Any:
    import ctypes

    from System.Drawing import Color, ContentAlignment, Point, Size, SolidBrush
    from System.Windows.Forms import (
        AnchorStyles,
        AutoScaleMode,
        BorderStyle,
        Button,
        DrawMode,
        Form,
        FormBorderStyle,
        FormStartPosition,
        Label,
        ListBox,
        Padding,
        Panel,
        TextBox,
        TextFormatFlags,
        TextRenderer,
    )

    P = {k: _rgb(v) for k, v in PALETTE.items()}
    ALL = AnchorStyles.Top | AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right
    TOP_LR = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right
    BOTTOM_LR = AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right

    form = Form()
    form.AutoScaleMode = getattr(AutoScaleMode, "None")  # we scale every pixel ourselves via px()
    form.Text = TITLE
    form.ShowIcon = False
    form.BackColor = P["bg"]
    form.ForeColor = P["fg"]
    f_body = _font(10.0)
    form.Font = f_body
    form.StartPosition = FormStartPosition.CenterScreen
    form.TopMost = True
    form.ShowInTaskbar = True
    form.FormBorderStyle = FormBorderStyle.Sizable
    form.MaximizeBox = True
    form.MinimizeBox = False
    form.KeyPreview = True
    _apply_dark_chrome(form)
    _dark_app_mode()
    _ = form.Handle
    s = _dpi_scale(form)

    def px(n: float) -> int:
        return int(round(n * s))

    f_hint = _font(9.75)
    f_input = _font(11.0)
    f_btn = _font(9.75)
    f_btn_p = _font(9.75, semibold=True)
    f_item = _font(10.5)
    f_item_sub = _font(8.75)
    f_status = _font(9.0)

    PAD = px(24)
    W, H = px(660), px(500)
    form.ClientSize = Size(W, H)
    form.MinimumSize = Size(px(520) + (form.Width - form.ClientSize.Width), px(380) + (form.Height - form.ClientSize.Height))

    # ---- header label
    hint = Label()
    hint.Text = HINT
    hint.Font = f_hint
    hint.ForeColor = P["muted"]
    hint.AutoSize = False
    hint.UseMnemonic = False
    hint.TextAlign = ContentAlignment.MiddleLeft
    hint.Location = Point(PAD, px(16))
    hint.Size = Size(W - 2 * PAD, px(26))
    hint.Anchor = TOP_LR
    form.Controls.Add(hint)

    # ---- search row: framed text box + primary Search
    ROW_H = px(36)
    SEARCH_W = px(100)
    GAP = px(10)
    row_y = px(48)

    entry = TextBox()
    entry.Font = f_input
    entry.BorderStyle = getattr(BorderStyle, "None")
    entry.BackColor = P["surface"]
    entry.ForeColor = P["fg"]

    efr = Panel()
    efr_focus = _frame_painter(efr, px)
    efr.Location = Point(PAD, row_y)
    efr.Size = Size(W - 2 * PAD - SEARCH_W - GAP, ROW_H)
    efr.Anchor = TOP_LR
    pad1 = max(1, px(1))
    entry.Location = Point(px(10), max(pad1, (ROW_H - entry.Height) // 2))
    entry.Width = efr.Width - px(10) - px(8)
    entry.Anchor = TOP_LR
    efr.Controls.Add(entry)
    form.Controls.Add(efr)
    entry.GotFocus += lambda _s, _e: efr_focus(True)
    entry.LostFocus += lambda _s, _e: efr_focus(False)

    def mk_button(text: str, kind: str = "secondary") -> Any:
        b = Button()
        _style_button(b, text, kind, f_btn_p if kind == "primary" else f_btn, px)
        return b

    search_btn = mk_button("Search", "primary")
    search_btn.Location = Point(W - PAD - SEARCH_W, row_y)
    search_btn.Size = Size(SEARCH_W, ROW_H)
    search_btn.Anchor = AnchorStyles.Top | AnchorStyles.Right
    form.Controls.Add(search_btn)

    # ---- results list (owner drawn: title line + artist/year details line)
    FOOTER_H = px(64)
    STATUS_H = px(24)
    list_y = row_y + ROW_H + px(16)
    bottom_reserved = px(8) + STATUS_H + px(8) + FOOTER_H

    lfr = Panel()
    _frame_painter(lfr, px)
    lfr.Location = Point(PAD, list_y)
    lfr.Size = Size(W - 2 * PAD, H - list_y - bottom_reserved)
    lfr.Anchor = ALL
    lfr.Padding = Padding(pad1)
    form.Controls.Add(lfr)

    lst = ListBox()
    lst.Font = f_item
    lst.BackColor = P["surface"]
    lst.ForeColor = P["fg"]
    lst.BorderStyle = getattr(BorderStyle, "None")
    lst.IntegralHeight = False
    lst.DrawMode = DrawMode.OwnerDrawFixed
    lst.ItemHeight = px(50)
    lst.Dock = getattr(__import__("System.Windows.Forms", fromlist=["DockStyle"]).DockStyle, "Fill")
    lfr.Controls.Add(lst)
    _dark_theme_control(lst)

    st: dict[str, Any] = {"results": [], "busy": False, "seq": 0}

    def draw_item(sender: Any, e: Any) -> None:
        from System.Drawing import Pen
        from System.Windows.Forms import DrawItemState

        if e.Index < 0:
            return
        g = e.Graphics
        r = e.Bounds
        selected = e.Index == sender.SelectedIndex
        bg = SolidBrush(P["sel"] if selected else P["surface"])
        try:
            g.FillRectangle(bg, r)
        finally:
            bg.Dispose()
        if selected:
            bar = SolidBrush(P["accent"])
            try:
                g.FillRectangle(bar, r.X, r.Y + px(6), px(3), r.Height - px(12))
            finally:
                bar.Dispose()
        c = st["results"][e.Index] if e.Index < len(st["results"]) else {}
        title = " — ".join(b for b in (c.get("artist"), c.get("album")) if b) or str(sender.Items[e.Index])
        bits = [b for b in (c.get("year"), c.get("catno"), c.get("format"), c.get("source_label")) if b]
        sub = "  ·  ".join(str(b) for b in bits)
        x = r.X + px(14)
        w = r.Width - px(14) - px(12)
        flags = TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix
        if sub:
            top_h = int(r.Height * 0.56)
            TextRenderer.DrawText(g, title, f_item, type(r)(x, r.Y + px(3), w, top_h), P["fg"], flags)
            TextRenderer.DrawText(g, sub, f_item_sub, type(r)(x, r.Y + top_h - px(1), w, r.Height - top_h - px(3)), P["muted"], flags)
        else:
            TextRenderer.DrawText(g, title, f_item, type(r)(x, r.Y, w, r.Height), P["fg"], flags)
        if e.Index < sender.Items.Count - 1:
            pen = Pen(P["line"], 1)
            try:
                g.DrawLine(pen, x, r.Bottom - 1, r.Right - px(8), r.Bottom - 1)
            finally:
                pen.Dispose()

    lst.DrawItem += draw_item

    def paint_empty(_s: Any, e: Any) -> None:
        if lst.Items.Count:
            return
        msg = "Searching…" if st["busy"] else "Search results will appear here."
        TextRenderer.DrawText(
            e.Graphics, msg, f_body, lst.ClientRectangle, P["muted"],
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine,
        )

    lst.Paint += paint_empty

    empty_hint = Label()
    empty_hint.Text = "Search results will appear here."
    empty_hint.Font = f_body
    empty_hint.ForeColor = P["muted"]
    empty_hint.BackColor = P["surface"]
    empty_hint.AutoSize = False
    empty_hint.UseMnemonic = False
    empty_hint.TextAlign = ContentAlignment.MiddleCenter
    empty_hint.Dock = lst.Dock
    empty_hint.Visible = True
    lfr.Controls.Add(empty_hint)
    empty_hint.BringToFront()

    def sync_empty() -> None:
        try:
            empty_hint.Visible = lst.Items.Count == 0
            if empty_hint.Visible:
                empty_hint.Text = "Searching…" if st["busy"] else "Search results will appear here."
                empty_hint.BringToFront()
        except Exception:
            pass

    # ---- status line under the list
    status = Label()
    status.Text = ""
    status.ForeColor = P["muted"]
    status.Font = f_status
    status.AutoSize = False
    status.AutoEllipsis = True
    status.UseMnemonic = False
    status.TextAlign = ContentAlignment.MiddleLeft
    status.Location = Point(PAD, H - FOOTER_H - px(8) - STATUS_H)
    status.Size = Size(W - 2 * PAD, STATUS_H)
    status.Anchor = BOTTOM_LR
    form.Controls.Add(status)

    # ---- footer strip
    footer = Panel()
    footer.BackColor = P["footer"]
    footer.Location = Point(0, H - FOOTER_H)
    footer.Size = Size(W, FOOTER_H)
    footer.Anchor = BOTTOM_LR
    form.Controls.Add(footer)
    _hline(footer, 0, 0, W, P["line"], TOP_LR)

    BTN_H = px(36)
    btn_y = (FOOTER_H - BTN_H) // 2 + px(1)

    load_btn = mk_button("Load", "primary")
    load_btn.Size = Size(px(104), BTN_H)
    load_btn.Location = Point(PAD, btn_y)
    load_btn.Anchor = AnchorStyles.Bottom | AnchorStyles.Left
    footer.Controls.Add(load_btn)

    clear_btn = mk_button("Clear Manual")
    clear_btn.Size = Size(px(136), BTN_H)
    clear_btn.Location = Point(PAD + px(104) + px(10), btn_y)
    clear_btn.Anchor = AnchorStyles.Bottom | AnchorStyles.Left
    footer.Controls.Add(clear_btn)

    close_btn = mk_button("Close")
    close_btn.Size = Size(px(104), BTN_H)
    close_btn.Location = Point(W - PAD - px(104), btn_y)
    close_btn.Anchor = AnchorStyles.Bottom | AnchorStyles.Right
    footer.Controls.Add(close_btn)

    def set_status(text: str, color: Any = None) -> None:
        status.Text = text
        status.ForeColor = color if color is not None else P["muted"]
        lst.Invalidate()

    def refresh_manual() -> None:
        try:
            active = bool(api.manual_album_active())
        except Exception:
            active = False
        clear_btn.Enabled = active

    def set_busy(busy: bool) -> None:
        st["busy"] = busy
        search_btn.Enabled = not busy
        load_btn.Enabled = not busy
        lst.Invalidate()

    def show_results(results: list[dict[str, Any]]) -> None:
        st["results"] = list(results)
        lst.BeginUpdate()
        try:
            lst.Items.Clear()
            for c in results:
                lst.Items.Add(str(c.get("label") or ""))
        finally:
            lst.EndUpdate()
        if results:
            lst.SelectedIndex = 0
        sync_empty()

    def do_search(_s: Any = None, _e: Any = None) -> None:
        if st["busy"]:
            return
        q = (entry.Text or "").strip()
        if not q:
            set_status("Type a catalog #, Discogs URL/ID, or artist + album.")
            return
        set_busy(True)
        st["seq"] += 1
        seq = st["seq"]
        set_status("Searching…")
        show_results([])

        def work() -> None:
            try:
                res = album_lookup.search_albums(q)
            except Exception:
                log("manual album search failed: " + traceback.format_exc())
                res = {"results": [], "message": "Lookup failed (see discplay.log)"}
            _post(form, lambda: on_search(seq, res), log)

        threading.Thread(target=work, name="discplay-manual-search", daemon=True).start()

    def on_search(seq: int, res: dict[str, Any]) -> None:
        try:
            _on_search(seq, res)
        except Exception:
            log("manual album dialog: showing results failed: " + traceback.format_exc())
            set_busy(False)

    def _on_search(seq: int, res: dict[str, Any]) -> None:
        if seq != st["seq"] or form.IsDisposed:
            return
        set_busy(False)
        results = res.get("results") or []
        show_results(results)
        if res.get("direct") and results:
            load_candidate(results[0])
        elif results:
            set_status(f"{len(results)} match(es). Double-click one or press Load.")
        else:
            set_status(res.get("message") or "No matches found", P["err"])

    def load_candidate(c: dict[str, Any]) -> None:
        if st["busy"]:
            return
        set_busy(True)
        set_status(f"Loading {c.get('artist', '')} — {c.get('album', '')}…")

        def work() -> None:
            try:
                details = album_lookup.fetch_album_details(c)
                api.set_manual_album(details)
            except Exception:
                log("manual album load failed: " + traceback.format_exc())
                details = None
            _post(form, lambda: on_loaded(details), log)

        threading.Thread(target=work, name="discplay-manual-load", daemon=True).start()

    def on_loaded(details: dict[str, Any] | None) -> None:
        try:
            _on_loaded(details)
        except Exception:
            log("manual album dialog: showing loaded album failed: " + traceback.format_exc())

    def _on_loaded(details: dict[str, Any] | None) -> None:
        if form.IsDisposed:
            return
        set_busy(False)
        refresh_manual()
        if details:
            set_status(
                f"Loaded: {details.get('artist', '')} — {details.get('album', '')}. Auto-Identify paused.",
                P["accent"],
            )
        else:
            set_status("Could not load that album (see discplay.log).", P["err"])

    def load_selected(_s: Any = None, _e: Any = None) -> None:
        idx = int(lst.SelectedIndex)
        if idx < 0 and st["results"]:
            idx = 0
        if 0 <= idx < len(st["results"]):
            load_candidate(st["results"][idx])
        else:
            set_status("Search first, then pick an album.")

    def clear_manual(_s: Any = None, _e: Any = None) -> None:
        try:
            api.clear_manual_album()
        except Exception:
            log("manual album clear failed: " + traceback.format_exc())
        refresh_manual()
        set_status("Manual album cleared. Auto-Identify resumed.")

    def on_key(sender: Any, e: Any) -> None:
        from System.Windows.Forms import Keys

        if e.KeyCode == Keys.Escape:
            e.Handled = True
            form.Close()

    def lst_key(sender: Any, e: Any) -> None:
        from System.Windows.Forms import Keys

        if e.KeyCode == Keys.Enter:
            e.Handled = True
            e.SuppressKeyPress = True
            load_selected()

    search_btn.Click += do_search
    load_btn.Click += load_selected
    clear_btn.Click += clear_manual
    close_btn.Click += lambda _s, _e: form.Close()
    lst.DoubleClick += load_selected
    lst.KeyDown += lst_key
    form.KeyDown += on_key
    form.AcceptButton = search_btn  # Enter in the text box submits the search

    def on_shown(_s: Any, _e: Any) -> None:
        try:
            # grey cue banner inside the empty text box (EM_SETCUEBANNER, wParam=1: show even when focused)
            ctypes.windll.user32.SendMessageW(int(entry.Handle.ToInt64()), 0x1501, 1, HINT)
        except Exception:
            pass
        entry.Focus()

    form.Shown += on_shown
    refresh_manual()
    try:
        if not album_lookup.discogs_token():
            set_status("MusicBrainz + iTunes search (Discogs lookups need a free DISCOGS_TOKEN).")
    except Exception:
        pass
    return form
