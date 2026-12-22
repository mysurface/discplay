"""Generic, declarative Theme Settings for DiscPlay.

Any theme pack may declare a "settings" list in ui/themes/<id>/theme.json:

    "settings": [
      {"key": "photo_dir", "label": "Photo Folder", "type": "folder", "default": ""},
      {"key": "orientation", "label": "Display Photos", "type": "select", "default": "both",
       "options": [{"value": "both", "label": "Both"}, {"value": "landscape", "label": "Landscape"}]},
      {"key": "interval_sec", "label": "Slide Interval (seconds)", "type": "number",
       "default": 10, "min": 3, "max": 300, "step": 1},
      {"key": "shuffle", "label": "Shuffle Order", "type": "toggle", "default": true}
    ]

Supported types: folder, select, number, toggle, text. Optional "help" shows a small hint.

theme.json stays portable: it only holds the schema and the defaults. The user's choices are
saved to cache/theme_config/<theme_id>.json and merged over the defaults when read.

The settings dialog is native WinForms (never Tcl/Tk, which crashed DiscPlay before) on its own
STA thread, with a single-instance guard, the same pattern as manual_album_dialog.py.
"""
from __future__ import annotations

import json
import os
import re
import threading
import traceback
from pathlib import Path
from typing import Any, Callable

FIELD_TYPES = {"folder", "select", "number", "toggle", "text"}
_THEME_ID = re.compile(r"[A-Za-z0-9_-]+")
_KEY = re.compile(r"[A-Za-z0-9_]+")


# ---------------------------------------------------------------- schema + storage
def _themes_root(base_dir: Path) -> Path:
    return Path(base_dir) / "ui" / "themes"


def config_dir(base_dir: Path) -> Path:
    return Path(base_dir) / "cache" / "theme_config"


def config_path(base_dir: Path, theme_id: str) -> Path:
    return config_dir(base_dir) / f"{theme_id}.json"


def _norm_options(raw: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not isinstance(raw, list):
        return out
    for o in raw:
        if isinstance(o, dict):
            v = o.get("value")
            if v is None:
                continue
            out.append({"value": str(v), "label": str(o.get("label") or v)})
        elif isinstance(o, (str, int, float)):
            out.append({"value": str(o), "label": str(o)})
    return out


def load_schema(base_dir: Path, theme_id: str) -> tuple[str, list[dict[str, Any]]]:
    """Return (theme label, cleaned settings schema). Empty schema if the theme has none."""
    theme_id = str(theme_id or "")
    if not _THEME_ID.fullmatch(theme_id):
        return "", []
    meta_path = _themes_root(base_dir) / theme_id / "theme.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return theme_id, []
    if not isinstance(meta, dict):
        return theme_id, []
    label = str(meta.get("label") or meta.get("name") or theme_id)
    raw = meta.get("settings")
    schema: list[dict[str, Any]] = []
    if isinstance(raw, list):
        seen: set[str] = set()
        for f in raw:
            if not isinstance(f, dict):
                continue
            key = str(f.get("key") or "")
            ftype = str(f.get("type") or "text").lower()
            if not _KEY.fullmatch(key) or key in seen or ftype not in FIELD_TYPES:
                continue
            seen.add(key)
            item: dict[str, Any] = {
                "key": key,
                "label": str(f.get("label") or key),
                "type": ftype,
                "default": f.get("default"),
            }
            if f.get("help"):
                item["help"] = str(f.get("help"))
            if ftype == "select":
                item["options"] = _norm_options(f.get("options"))
                if not item["options"]:
                    continue
                if item["default"] is None or str(item["default"]) not in {o["value"] for o in item["options"]}:
                    item["default"] = item["options"][0]["value"]
                item["default"] = str(item["default"])
            elif ftype == "number":
                for k in ("min", "max", "step"):
                    if isinstance(f.get(k), (int, float)):
                        item[k] = f[k]
                try:
                    item["default"] = float(item["default"]) if item["default"] is not None else float(item.get("min", 0))
                except Exception:
                    item["default"] = float(item.get("min", 0))
                if float(item["default"]).is_integer():
                    item["default"] = int(item["default"])
            elif ftype == "toggle":
                item["default"] = bool(item["default"]) if item["default"] is not None else False
            else:
                item["default"] = "" if item["default"] is None else str(item["default"])
            schema.append(item)
    return label, schema


def has_settings(base_dir: Path, theme_id: str) -> bool:
    return bool(load_schema(base_dir, theme_id)[1])


def _coerce(field: dict[str, Any], value: Any) -> Any:
    t = field["type"]
    try:
        if t == "toggle":
            if isinstance(value, str):
                return value.strip().lower() in {"1", "true", "yes", "on"}
            return bool(value)
        if t == "number":
            v = float(value)
            if "min" in field:
                v = max(float(field["min"]), v)
            if "max" in field:
                v = min(float(field["max"]), v)
            step = field.get("step", 1)
            if float(step).is_integer() and v.is_integer():
                return int(v)
            return v
        if t == "select":
            s = str(value)
            return s if s in {o["value"] for o in field.get("options", [])} else field["default"]
        return "" if value is None else str(value)
    except Exception:
        return field["default"]


def _read_overrides(base_dir: Path, theme_id: str) -> dict[str, Any]:
    p = config_path(base_dir, theme_id)
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_config(base_dir: Path, theme_id: str) -> dict[str, Any]:
    """Defaults from theme.json merged with the user's saved overrides (unknown keys dropped)."""
    _label, schema = load_schema(base_dir, theme_id)
    saved = _read_overrides(base_dir, theme_id)
    cfg: dict[str, Any] = {}
    for f in schema:
        cfg[f["key"]] = _coerce(f, saved[f["key"]]) if f["key"] in saved else f["default"]
    return cfg


def defaults(base_dir: Path, theme_id: str) -> dict[str, Any]:
    _label, schema = load_schema(base_dir, theme_id)
    return {f["key"]: f["default"] for f in schema}


def save_config(base_dir: Path, theme_id: str, values: dict[str, Any]) -> dict[str, Any]:
    """Validate against the schema and write cache/theme_config/<id>.json (UTF-8, no BOM)."""
    _label, schema = load_schema(base_dir, theme_id)
    if not schema:
        return get_config(base_dir, theme_id)
    current = get_config(base_dir, theme_id)
    out: dict[str, Any] = {}
    for f in schema:
        v = values.get(f["key"], current.get(f["key"], f["default"])) if isinstance(values, dict) else f["default"]
        out[f["key"]] = _coerce(f, v)
    d = config_dir(base_dir)
    d.mkdir(parents=True, exist_ok=True)
    tmp = config_path(base_dir, theme_id).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, config_path(base_dir, theme_id))
    return out


def reset_config(base_dir: Path, theme_id: str) -> dict[str, Any]:
    try:
        config_path(base_dir, theme_id).unlink()
    except FileNotFoundError:
        pass
    except Exception:
        pass
    return defaults(base_dir, theme_id)


# ---------------------------------------------------------------- dialog (WinForms, STA)
_lock = threading.Lock()
_state: dict[str, Any] = {"form": None, "thread": None, "starting": False, "theme": None, "focus": False}


def _alive(form: Any) -> bool:
    try:
        return form is not None and not form.IsDisposed and form.IsHandleCreated
    except Exception:
        return False


def _post(form: Any, fn: Callable[[], None]) -> bool:
    try:
        if not _alive(form):
            return False
        from System import Action

        form.BeginInvoke(Action(fn))
        return True
    except Exception:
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


def open_dialog(
    base_dir: Path,
    theme_id: str,
    on_saved: Callable[[str, dict[str, Any]], None],
    log: Callable[[str], None],
) -> None:
    """Open the settings dialog for theme_id (or bring the open one to the front)."""
    with _lock:
        form = _state["form"]
        if _alive(form):
            if _state["theme"] == theme_id:
                _post(form, lambda: _bring_to_front(form))
                return
            # a different theme: close the old dialog, then open the new one
            _post(form, lambda: form.Close())
        if _state["starting"]:
            _state["focus"] = True
            return
        _state["starting"] = True
        _state["focus"] = False
        _state["theme"] = theme_id
    try:
        import clr  # pythonnet, already loaded by pywebview

        clr.AddReference("System.Windows.Forms")
        clr.AddReference("System.Drawing")
        from System.Threading import ApartmentState, Thread, ThreadStart

        t = Thread(ThreadStart(lambda: _run(base_dir, theme_id, on_saved, log)))
        t.SetApartmentState(ApartmentState.STA)
        t.IsBackground = True
        t.Name = "discplay-theme-settings"
        with _lock:
            _state["thread"] = t
        t.Start()
    except Exception:
        with _lock:
            _state["starting"] = False
        log("theme settings dialog: could not start: " + traceback.format_exc())


def _run(base_dir: Path, theme_id: str, on_saved: Callable[[str, dict[str, Any]], None], log: Callable[[str], None]) -> None:
    form = None
    try:
        from System.Windows.Forms import Application

        form = build_form(base_dir, theme_id, on_saved, log)
        with _lock:
            _state["form"] = form
            _state["starting"] = False
            want_focus = _state["focus"]
            _state["focus"] = False
        if want_focus:
            form.Shown += lambda _s, _e: _bring_to_front(form)
        Application.Run(form)
    except Exception:
        log("theme settings dialog failed: " + traceback.format_exc())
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


def build_form(
    base_dir: Path,
    theme_id: str,
    on_saved: Callable[[str, dict[str, Any]], None],
    log: Callable[[str], None],
) -> Any:
    from System import Decimal as NetDecimal
    from System.Drawing import Color, ContentAlignment, Point, Size
    from System.Windows.Forms import (
        AnchorStyles,
        AutoScaleMode,
        BorderStyle,
        Button,
        CheckBox,
        ComboBox,
        ComboBoxStyle,
        FlatStyle,
        FolderBrowserDialog,
        Form,
        FormBorderStyle,
        FormStartPosition,
        Label,
        NumericUpDown,
        Padding,
        Panel,
        TextBox,
        TextFormatFlags,
        TextRenderer,
    )

    P = {k: _rgb(v) for k, v in PALETTE.items()}
    TOP_LR = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right

    label_text, schema = load_schema(base_dir, theme_id)
    values = get_config(base_dir, theme_id)

    form = Form()
    form.AutoScaleMode = getattr(AutoScaleMode, "None")  # we scale every pixel ourselves via px()
    form.Text = "DiscPlay — Theme Settings"
    form.ShowIcon = False
    form.BackColor = P["bg"]
    form.ForeColor = P["fg"]
    f_body = _font(10.0)
    form.Font = f_body
    form.StartPosition = FormStartPosition.CenterScreen
    form.TopMost = True
    form.ShowInTaskbar = True
    form.FormBorderStyle = FormBorderStyle.FixedDialog
    form.MaximizeBox = False
    form.MinimizeBox = False
    form.KeyPreview = True
    _apply_dark_chrome(form)

    # force handle creation so DeviceDpi is the real monitor DPI before we lay out
    _dark_app_mode()
    _ = form.Handle
    s = _dpi_scale(form)

    def px(n: float) -> int:
        return int(round(n * s))

    f_head = _font(13.0, semibold=True)
    f_sub = _font(9.0)
    f_help = _font(8.75)
    f_btn = _font(9.75)
    f_btn_p = _font(9.75, semibold=True)
    f_input = _font(10.0)

    PAD = px(24)
    ROW_H = px(36)
    ROW_GAP = px(12)
    BROWSE_W = px(92)
    BROWSE_GAP = px(8)

    # label column: wide enough for the longest label (never narrower than 190)
    label_w = px(190)
    for f in schema:
        label_w = max(label_w, TextRenderer.MeasureText(f["label"], f_body).Width + px(6))
    COL_GAP = px(16)
    CTRL_W = px(340)
    CTRL_X = PAD + label_w + COL_GAP
    W = CTRL_X + CTRL_W + PAD

    # ---- header
    head = Label()
    head.Text = label_text or "Theme"
    head.Font = f_head
    head.ForeColor = P["fg"]
    head.AutoSize = False
    head.TextAlign = ContentAlignment.MiddleLeft
    head.UseMnemonic = False
    head.Location = Point(PAD - px(2), px(16))
    head.Size = Size(W - 2 * PAD + px(4), px(34))
    form.Controls.Add(head)

    sub = Label()
    sub.Text = "Changes apply live when you save."
    sub.Font = f_sub
    sub.ForeColor = P["muted"]
    sub.AutoSize = False
    sub.TextAlign = ContentAlignment.MiddleLeft
    sub.UseMnemonic = False
    sub.Location = Point(PAD, px(50))
    sub.Size = Size(W - 2 * PAD, px(22))
    form.Controls.Add(sub)

    div_y = px(84)
    _hline(form, 0, div_y, W, P["line"])

    body = Panel()
    body.Location = Point(0, div_y + 1)
    body.BackColor = P["bg"]
    body.AutoScroll = True
    form.Controls.Add(body)

    getters: dict[str, Callable[[], Any]] = {}
    setters: dict[str, Callable[[Any], None]] = {}
    y = px(18)

    def frame_input(ctrl: Any, x: int, yy: int, w: int, h: int) -> Any:
        """Put a borderless input inside a panel with a painted 1px border (accent on focus)."""
        fr = Panel()
        fr.Location = Point(x, yy)
        fr.Size = Size(w, h)
        set_focus = _frame_painter(fr, px)
        pad = max(1, px(1))
        inner_h = ctrl.Height  # single-line edits size themselves to the font
        top = max(pad, (h - inner_h) // 2)
        ctrl.Location = Point(px(10), top)
        ctrl.Width = w - px(10) - px(8)
        fr.Controls.Add(ctrl)
        body.Controls.Add(fr)
        ctrl.HandleCreated += lambda _s, _e, ctrl=ctrl: _set_margins(ctrl, 0)
        ctrl.GotFocus += lambda _s, _e, sf=set_focus: sf(True)
        ctrl.LostFocus += lambda _s, _e, sf=set_focus: sf(False)
        return fr

    def mk_label(text: str, yy: int) -> None:
        lb = Label()
        lb.Text = text
        lb.Font = f_body
        lb.ForeColor = P["fg"]
        lb.AutoSize = False
        lb.UseMnemonic = False
        lb.TextAlign = ContentAlignment.MiddleLeft
        lb.Location = Point(PAD, yy)
        lb.Size = Size(label_w, ROW_H)
        body.Controls.Add(lb)

    def mk_button(text: str, kind: str = "secondary") -> Any:
        b = Button()
        _style_button(b, text, kind, f_btn_p if kind == "primary" else f_btn, px)
        return b

    for f in schema:
        key, ftype = f["key"], f["type"]
        mk_label(f["label"], y)
        cur = values.get(key, f["default"])
        if ftype == "folder":
            tb = TextBox()
            tb.BorderStyle = getattr(BorderStyle, "None")
            tb.BackColor = P["surface"]
            tb.ForeColor = P["fg"]
            tb.Font = f_input
            tb.Text = str(cur or "")
            frame_input(tb, CTRL_X, y, CTRL_W - BROWSE_W - BROWSE_GAP, ROW_H)
            br = mk_button("Browse…")
            br.Location = Point(CTRL_X + CTRL_W - BROWSE_W, y)
            br.Size = Size(BROWSE_W, ROW_H)
            body.Controls.Add(br)

            def browse(_s: Any = None, _e: Any = None, tb: Any = tb) -> None:
                try:
                    dlg = FolderBrowserDialog()
                    dlg.Description = "Choose a photo folder"
                    dlg.ShowNewFolderButton = False
                    if tb.Text and os.path.isdir(tb.Text):
                        dlg.SelectedPath = tb.Text
                    from System.Windows.Forms import DialogResult

                    if dlg.ShowDialog(form) == DialogResult.OK and dlg.SelectedPath:
                        tb.Text = dlg.SelectedPath
                except Exception:
                    log("theme settings: folder browse failed: " + traceback.format_exc())

            br.Click += browse
            getters[key] = lambda tb=tb: str(tb.Text or "").strip().strip('"')
            setters[key] = lambda v, tb=tb: setattr(tb, "Text", str(v or ""))
        elif ftype == "select":
            cb = ComboBox()
            cb.DropDownStyle = ComboBoxStyle.DropDownList
            cb.BackColor = P["surface"]
            cb.ForeColor = P["fg"]
            cb.FlatStyle = FlatStyle.Flat
            cb.Font = f_input
            cb.DrawMode = getattr(__import__("System.Windows.Forms", fromlist=["DrawMode"]).DrawMode, "OwnerDrawFixed")
            cb.ItemHeight = px(28)
            opts = f.get("options", [])
            for o in opts:
                cb.Items.Add(o["label"])
            idx = next((i for i, o in enumerate(opts) if o["value"] == str(cur)), 0)
            if opts:
                cb.SelectedIndex = idx
            sel_w = min(CTRL_W, px(280))

            def draw_cb(sender: Any, e: Any) -> None:
                from System.Windows.Forms import DrawItemState

                if e.Index < 0:
                    return
                combo_edit = not bool(e.State & DrawItemState.ComboBoxEdit)
                selected = combo_edit and bool(int(e.State) & int(DrawItemState.Selected))
                g = e.Graphics
                from System.Drawing import SolidBrush

                br_ = SolidBrush(P["btn_hi"] if selected else P["surface"])
                try:
                    g.FillRectangle(br_, e.Bounds)
                finally:
                    br_.Dispose()
                r = e.Bounds
                txt_rect = type(r)(r.X + px(6), r.Y, r.Width - px(8), r.Height)
                TextRenderer.DrawText(
                    g, str(sender.Items[e.Index]), sender.Font, txt_rect, P["fg"],
                    TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine
                    | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix,
                )

            cb.DrawItem += draw_cb
            # frame so the closed combo gets the same 1px border as text inputs
            fr = Panel()
            fr.Location = Point(CTRL_X, y)
            fr.Size = Size(sel_w, ROW_H)
            _frame_painter(fr, px)
            pad = max(1, px(1))
            cb.Location = Point(px(4), max(pad, (ROW_H - cb.Height) // 2))
            cb.Width = sel_w - px(4) - pad - px(1)
            fr.Controls.Add(cb)
            body.Controls.Add(fr)
            _dark_theme_control(cb, "DarkMode_CFD")
            getters[key] = lambda cb=cb, opts=opts: opts[cb.SelectedIndex]["value"] if cb.SelectedIndex >= 0 else None
            setters[key] = lambda v, cb=cb, opts=opts: setattr(
                cb, "SelectedIndex", next((i for i, o in enumerate(opts) if o["value"] == str(v)), 0)
            )
        elif ftype == "number":
            nu = NumericUpDown()
            nu.BackColor = P["surface"]
            nu.ForeColor = P["fg"]
            nu.BorderStyle = getattr(BorderStyle, "None")
            nu.Font = f_input
            step = f.get("step", 1)
            nu.DecimalPlaces = 0 if float(step).is_integer() else 1
            nu.Minimum = NetDecimal(float(f.get("min", -1000000)))
            nu.Maximum = NetDecimal(float(f.get("max", 1000000)))
            nu.Increment = NetDecimal(float(step))
            try:
                nu.Value = NetDecimal(float(cur))
            except Exception:
                nu.Value = nu.Minimum
            frame_input(nu, CTRL_X, y, px(120), ROW_H)
            getters[key] = lambda nu=nu: float(str(nu.Value))
            setters[key] = lambda v, nu=nu: setattr(nu, "Value", NetDecimal(min(float(str(nu.Maximum)), max(float(str(nu.Minimum)), float(v)))))
        elif ftype == "toggle":
            ck = CheckBox()
            ck.Text = ""
            ck.ForeColor = P["fg"]
            ck.BackColor = P["bg"]
            ck.Checked = bool(cur)
            ck.AutoSize = False
            ck_sz = px(22)
            ck.Size = Size(px(28), ROW_H)
            ck.Location = Point(CTRL_X - px(2), y)
            body.Controls.Add(ck)
            _dark_theme_control(ck)
            getters[key] = lambda ck=ck: bool(ck.Checked)
            setters[key] = lambda v, ck=ck: setattr(ck, "Checked", bool(v))
            del ck_sz
        else:
            tb = TextBox()
            tb.BorderStyle = getattr(BorderStyle, "None")
            tb.BackColor = P["surface"]
            tb.ForeColor = P["fg"]
            tb.Font = f_input
            tb.Text = str(cur or "")
            frame_input(tb, CTRL_X, y, CTRL_W, ROW_H)
            getters[key] = lambda tb=tb: str(tb.Text or "")
            setters[key] = lambda v, tb=tb: setattr(tb, "Text", str(v or ""))
        y += ROW_H
        if f.get("help"):
            help_w = W - PAD - CTRL_X
            flags = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix | TextFormatFlags.Left
            measured = TextRenderer.MeasureText(str(f["help"]), f_help, Size(help_w, px(2000)), flags)
            hp = Label()
            hp.Text = str(f["help"])
            hp.ForeColor = P["muted"]
            hp.Font = f_help
            hp.AutoSize = False
            hp.UseMnemonic = False
            hp.Location = Point(CTRL_X, y + px(6))
            hp.Size = Size(help_w, measured.Height + px(4))
            body.Controls.Add(hp)
            y += px(6) + hp.Height
        y += ROW_GAP

    if not schema:
        none = Label()
        none.Text = "This theme has no settings."
        none.ForeColor = P["muted"]
        none.AutoSize = False
        none.TextAlign = ContentAlignment.MiddleLeft
        none.Location = Point(PAD, y)
        none.Size = Size(W - 2 * PAD, px(28))
        body.Controls.Add(none)
        y += px(40)

    y += px(6)
    body_h = min(y, px(560))
    body.Size = Size(W, body_h)

    # ---- status line: its own row ABOVE the footer divider, never sharing space with buttons
    status = Label()
    status.Text = ""
    status.ForeColor = P["muted"]
    status.Font = f_sub
    status.AutoSize = False
    status.AutoEllipsis = True
    status.UseMnemonic = False
    status.TextAlign = ContentAlignment.MiddleLeft
    status_h = px(24)
    status.Location = Point(PAD, div_y + 1 + body_h + px(2))
    status.Size = Size(W - 2 * PAD, status_h)
    form.Controls.Add(status)

    footer_y = status.Location.Y + status_h + px(6)
    FOOTER_H = px(64)
    footer = Panel()
    footer.BackColor = P["footer"]
    footer.Location = Point(0, footer_y)
    footer.Size = Size(W, FOOTER_H)
    form.Controls.Add(footer)
    _hline(footer, 0, 0, W, P["line"])

    BTN_H = px(36)
    btn_y = (FOOTER_H - BTN_H) // 2 + px(1)

    reset_btn = mk_button("Reset Defaults")
    reset_btn.Size = Size(px(136), BTN_H)
    reset_btn.Location = Point(PAD, btn_y)
    footer.Controls.Add(reset_btn)

    save_btn = mk_button("Save", "primary")
    save_btn.Size = Size(px(104), BTN_H)
    save_btn.Location = Point(W - PAD - px(104), btn_y)
    footer.Controls.Add(save_btn)

    cancel_btn = mk_button("Cancel")
    cancel_btn.Size = Size(px(104), BTN_H)
    cancel_btn.Location = Point(W - PAD - px(104) - px(10) - px(104), btn_y)
    footer.Controls.Add(cancel_btn)

    form.ClientSize = Size(W, footer_y + FOOTER_H)

    def collect() -> dict[str, Any]:
        return {k: g() for k, g in getters.items()}

    def do_save(_s: Any = None, _e: Any = None) -> None:
        try:
            saved = save_config(base_dir, theme_id, collect())
            try:
                on_saved(theme_id, saved)
            except Exception:
                log("theme settings: live apply failed: " + traceback.format_exc())
            form.Close()
        except Exception:
            log("theme settings: save failed: " + traceback.format_exc())
            status.ForeColor = P["err"]
            status.Text = "Could not save (see discplay.log)."

    def do_reset(_s: Any = None, _e: Any = None) -> None:
        d = defaults(base_dir, theme_id)
        for k, st_ in setters.items():
            try:
                st_(d.get(k))
            except Exception:
                pass
        status.ForeColor = P["muted"]
        status.Text = "Defaults restored in this window. Press Save to apply."

    save_btn.Click += do_save
    cancel_btn.Click += lambda _s, _e: form.Close()
    reset_btn.Click += do_reset
    form.AcceptButton = save_btn
    form.CancelButton = cancel_btn
    return form
