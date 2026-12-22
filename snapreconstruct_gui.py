#!/usr/bin/env python3
"""Simple point-and-click window for snapreconstruct and snaparchiverecon.

This is a separate front end: it does not change the command-line tools. It
just lets you pick what to make and your folders with buttons, then runs the
right tool in the background and shows its progress in a window.

Usage:
    python3 snapreconstruct_gui.py

Needs Python 3.8+ with tkinter (included with the python.org installers for
Windows and macOS; on Debian/Ubuntu: sudo apt install python3-tk) and
ffmpeg/ffprobe on your PATH, same as the command-line tool.
"""
import datetime
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from snaparchive.export import ExportError, find_sources, list_media
from snaparchive.library import Archive, ArchiveError
from snaparchive.share import PORT, USER

HERE = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.join(HERE, 'snapreconstruct.py')
ARCHIVE_CLI = os.path.join(HERE, 'snaparchiverecon.py')

# The command-line tool announces each phase with a "▶ <title>" line.
# Map the start of each title to the friendly text and step number shown here.
PHASES = [
    ('Probing', 'Reading your videos'),
    ('Detecting', 'Finding pieces that belong together'),
    ('Stitching', 'Joining the pieces into full videos'),
    ('Renaming', 'Copying videos that were never split'),
]
ARCHIVE_PHASES = [
    ('Reading your export', 'Reading your export'),
    ('Looking for duplicates', 'Looking for duplicates'),
    ('Reading videos', 'Reading your videos'),
    ('Finding split videos', 'Finding pieces that belong together'),
    ('Saving', 'Saving photos and full-length videos'),
    ('Making previews', 'Making previews'),
    ('Writing', 'Writing your chats and statistics'),
]
TOOL_PHASES = {
    'rebuild': [('Writing', 'Writing the pages')],
    'pdf': [('Writing', 'Writing the pages'), ('Making PDFs', 'Making PDFs')],
    'merge': [('Merging', 'Copying photos and videos'), ('Writing', 'Writing the pages')],
    'verify': [('', 'Checking the files')],
}
TOOLS = [
    ('rebuild', 'Rebuild its pages, to give it the newest look'),
    ('pdf', 'Make PDFs, for printing or passing on'),
    ('spreadsheet', 'Save the statistics as a spreadsheet'),
    ('pages', 'Make a separate page for each chat and topic'),
    ('merge', 'Merge it with another archive'),
    ('verify', 'Check that no file is missing or damaged'),
    ('serve', 'Watch it on your phone'),
]
NEEDS_FFMPEG = ('videos', 'organize', 'rebuild', 'pdf', 'merge')
SUMMARY_RES = {  # the closing summary lines of the command-line tools
    'merged': re.compile(r'^✔ (\d+) videos reconstructed from (\d+) segments '
                         r'\(([\d.]+) min'),
    'singles': re.compile(r'^✔ (\d+) single videos'),
    'added': re.compile(r'^✔ (.+?)(?: would be)? added$'),
    'full': re.compile(r'^✔ ([\d,]+) full-length videos? (?:would be )?rebuilt'),
    'more': re.compile(r'^\.\.\. and (\d+) more$'),
    'url': re.compile(r'^Your archive is at\s+(http\S+)$'),
    'result': re.compile(r'^→ (.+)$'),
}
COUNT_RE = re.compile(r'^\s+[^:]+:\s+(\d+)/(\d+)\s*$')  # "  stitching: 12/85"

BG, FIELD, BUTTON, HOVER, LINE = '#17181a', '#222427', '#2e3135', '#3b3f44', '#44484e'
TEXT, DIM, OFF = '#efefef', '#a8abb0', '#73777d'
GOOD, BAD, ACCENT = '#5fcf80', '#ff8a8a', '#338ced'


def apply_dark(root):
    """Colour every widget. Based on the 'clam' theme, because the native
    Windows and macOS themes ignore colours."""
    root.configure(background=BG)
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('.', background=BG, foreground=TEXT, fieldbackground=FIELD,
                    bordercolor=LINE, lightcolor=LINE, darkcolor=LINE,
                    troughcolor=FIELD, insertcolor=TEXT, focuscolor=ACCENT,
                    selectbackground=ACCENT, selectforeground='#ffffff')
    style.map('.', foreground=[('disabled', OFF)])
    style.configure('TLabelframe.Label', background=BG, foreground=TEXT)
    style.configure('TButton', background=BUTTON, padding=(10, 5))
    style.map('TButton', background=[('disabled', BG), ('pressed', LINE), ('active', HOVER)])
    style.map('TEntry', fieldbackground=[('disabled', BG), ('readonly', BG)])
    style.configure('TCombobox', background=BUTTON, arrowcolor=TEXT)
    style.map('TCombobox', fieldbackground=[('disabled', BG)], background=[('active', HOVER)],
              arrowcolor=[('disabled', OFF)])
    for option, colour in (('background', FIELD), ('foreground', TEXT),
                           ('selectBackground', ACCENT), ('selectForeground', '#ffffff')):
        root.option_add('*TCombobox*Listbox.' + option, colour)
    for name in ('TRadiobutton', 'TCheckbutton'):
        style.configure(name, indicatorbackground=FIELD, indicatorforeground='#ffffff')
        style.map(name, background=[('active', BG)],
                  indicatorbackground=[('disabled', BG), ('selected', ACCENT), ('active', HOVER)])
    style.configure('TScrollbar', background=BUTTON, arrowcolor=TEXT)
    style.map('TScrollbar', background=[('disabled', BG), ('active', HOVER)])
    style.configure('Snap.Horizontal.TProgressbar', background='#2e9d4f', troughcolor=FIELD)
    dark_title_bar(root)


def dark_title_bar(window):
    """Windows 10 2004 and newer. Other systems choose this themselves."""
    if not sys.platform.startswith('win'):
        return
    try:
        import ctypes
        window.update_idletasks()
        handle = ctypes.windll.user32.GetParent(window.winfo_id())
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(handle), 20, ctypes.byref(on), ctypes.sizeof(on))
    except (AttributeError, OSError):
        pass


def timezones():
    try:
        import zoneinfo
        return ['local', 'UTC'] + sorted(z for z in zoneinfo.available_timezones() if '/' in z)
    except ImportError:         # Python 3.8
        return ['local', 'UTC']


class Problem(Exception):
    """Something to fix in the window before starting."""


def find_export_dir(path):
    """Accept the export folder, chat_media itself, or a folder that holds
    exactly one export (same rules as the command-line tool)."""
    if not path or not os.path.isdir(path):
        return None
    if os.path.isdir(os.path.join(path, 'chat_media')):
        return path
    if os.path.basename(os.path.normpath(path)) == 'chat_media':
        return os.path.dirname(os.path.normpath(path))
    subs = [os.path.join(path, d) for d in os.listdir(path)
            if os.path.isdir(os.path.join(path, d, 'chat_media'))]
    return subs[0] if len(subs) == 1 else None


def open_in_file_manager(path):
    if sys.platform.startswith('win'):
        os.startfile(path)  # noqa: E1101 (Windows only)
    elif sys.platform == 'darwin':
        subprocess.Popen(['open', path])
    else:
        subprocess.Popen(['xdg-open', path])


class App:
    PAD = 12

    def __init__(self, root):
        self.root = root
        self.proc = None
        self.lines = queue.Queue()
        self.export_dir = None
        self.archive_dir = None
        self.phases = PHASES
        self.phase_count = len(PHASES)
        self.job = None         # the command that runs or ran last
        self.summary = {}
        self.options_window = None

        root.title('SnapReconstruct')
        root.minsize(560, 0)
        self.mode = tk.StringVar(value='archive')
        self.export_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.copy_singles_var = tk.BooleanVar(value=True)
        self.archive_var = tk.StringVar()
        self.export_status = tk.StringVar(value='Nothing chosen yet.')
        self.archive_status = tk.StringVar()
        self.tool = tk.StringVar(value='rebuild')
        # Settings for making an archive ("More options")
        self.opt = {name: tk.BooleanVar(value=True) for name in (
            'memories', 'chat', 'photos', 'videos', 'voice', 'overlays', 'stitch')}
        self.opt.update({name: tk.BooleanVar(value=False) for name in (
            'month', 'h265', 'dry_run')})
        self.opt.update({name: tk.StringVar() for name in ('since', 'until', 'timezone')})
        self.options_text = tk.StringVar()
        # Settings of the tools
        self.tool_zone = tk.StringVar()
        self.pdf_parts = {name: tk.BooleanVar(value=True)
                          for name in ('stats', 'media', 'pictures', 'chats')}
        self.chats_with = tk.StringVar()
        self.sheet_format = tk.StringVar(value='xlsx')
        self.merge_other = tk.StringVar()
        self.merge_output = tk.StringVar()
        self.merge_filled = ''
        self.verify_full = tk.BooleanVar()
        self.password = tk.StringVar()
        self.no_password = tk.BooleanVar()
        self.only_here = tk.BooleanVar()
        self.port = tk.StringVar(value=str(PORT))
        self.status = tk.StringVar(value='Choose your Snapchat export to begin.')
        self.output_touched = False

        self._build()
        self.export_var.trace_add('write', lambda *_: self._check_export())
        self.archive_var.trace_add('write', lambda *_: self._check_archive())
        self.output_var.trace_add('write', lambda *_: self._update_start())
        self.mode.trace_add('write', lambda *_: self._mode_changed())
        self.tool.trace_add('write', lambda *_: self._tool_changed())
        for var in self.opt.values():
            var.trace_add('write', lambda *_: self._describe_options())
        self._mode_changed()
        root.protocol('WM_DELETE_WINDOW', self._on_close)

    # ---- layout ---------------------------------------------------------
    def _build(self):
        p = self.PAD
        main = ttk.Frame(self.root, padding=p)
        main.pack(fill='both', expand=True)
        main.columnconfigure(0, weight=1)

        ttk.Label(main, text='Get your Snapchat memories and chats back',
                  font=('TkDefaultFont', 13, 'bold')).grid(sticky='w')
        ttk.Label(main, wraplength=520, justify='left', text=(
            'Snapchat\'s data download cuts long videos into 10-second pieces. '
            'This joins them back into full videos. Your original files are '
            'never changed, and nothing leaves your computer.')
        ).grid(sticky='w', pady=(2, p))

        s0 = self.mode_frame = ttk.Frame(main)
        s0.grid(sticky='ew', pady=(0, p))
        for value, text in (
                ('archive', 'Everything: chats, photos, full-length videos, statistics and a map'),
                ('videos', 'Only the full-length videos from chats, in one folder'),
                ('tools', 'Something with an archive you already made: rebuild, PDFs, phone and more')):
            ttk.Radiobutton(s0, text=text, value=value, variable=self.mode).pack(anchor='w', pady=1)

        # Step 1
        s1 = self.export_frame = ttk.LabelFrame(main, text=' 1. Your Snapchat export ', padding=p)
        s1.grid(sticky='ew', pady=(0, p))
        s1.columnconfigure(0, weight=1)
        self.export_help = ttk.Label(s1, foreground=DIM, wraplength=500, justify='left')
        self.export_help.grid(columnspan=3, sticky='w')
        self.export_entry = ttk.Entry(s1, textvariable=self.export_var)
        self.export_entry.grid(row=1, column=0, sticky='ew', pady=(6, 0))
        self.export_btn = ttk.Button(s1, text='Choose…', command=self._pick_export)
        self.export_btn.grid(row=1, column=2, padx=(6, 0), pady=(6, 0))
        self.zip_btn = ttk.Button(s1, text='Choose ZIP…', command=self._pick_zip)
        self.export_status_lbl = ttk.Label(s1, textvariable=self.export_status,
                                           foreground=DIM)
        self.export_status_lbl.grid(row=2, columnspan=3, sticky='w', pady=(4, 0))

        # Step 2
        s2 = self.output_frame = ttk.LabelFrame(main, text=' 2. Where to save it ', padding=p)
        s2.grid(sticky='ew', pady=(0, p))
        s2.columnconfigure(0, weight=1)
        self.output_help = ttk.Label(s2, foreground=DIM, wraplength=500, justify='left')
        self.output_help.grid(columnspan=2, sticky='w')
        self.output_entry = ttk.Entry(s2, textvariable=self.output_var)
        self.output_entry.grid(row=1, column=0, sticky='ew', pady=(6, 0))
        self.output_entry.bind('<Key>', lambda e: setattr(self, 'output_touched', True))
        self.output_btn = ttk.Button(s2, text='Choose…', command=self._pick_output)
        self.output_btn.grid(row=1, column=1, padx=(6, 0), pady=(6, 0))
        self.singles_chk = ttk.Checkbutton(
            s2, variable=self.copy_singles_var,
            text='Also copy videos that were never split, so every video is in one place')
        self.singles_chk.grid(row=2, columnspan=2, sticky='w', pady=(8, 0))

        self.options_row = ttk.Frame(s2)
        self.options_row.grid(row=3, columnspan=2, sticky='ew', pady=(8, 0))
        ttk.Button(self.options_row, text='More options…',
                   command=self._show_options).pack(side='left')
        ttk.Label(self.options_row, textvariable=self.options_text, foreground=DIM,
                  wraplength=370, justify='left').pack(side='left', padx=(8, 0))

        # Instead of steps 1 and 2 for an archive that exists
        sa = self.archive_frame = ttk.LabelFrame(main, text=' 1. Your archive ', padding=p)
        sa.grid(sticky='ew', pady=(0, p))
        sa.columnconfigure(0, weight=1)
        ttk.Label(sa, foreground=DIM, wraplength=500, justify='left', text=(
            'The archive folder this program made earlier, with "index.html" inside. '
            'You don\'t need the Snapchat export for this.')).grid(columnspan=2, sticky='w')
        self.archive_entry = ttk.Entry(sa, textvariable=self.archive_var)
        self.archive_entry.grid(row=1, column=0, sticky='ew', pady=(6, 0))
        self.archive_btn = ttk.Button(sa, text='Choose…', command=self._pick_archive)
        self.archive_btn.grid(row=1, column=1, padx=(6, 0), pady=(6, 0))
        self.archive_status_lbl = ttk.Label(sa, textvariable=self.archive_status,
                                            wraplength=500, justify='left')
        self.archive_status_lbl.grid(row=2, columnspan=2, sticky='w', pady=(4, 0))

        self._build_tools(main)

        # Step 3
        s3 = self.start_frame = ttk.LabelFrame(main, text=' 3. Start ', padding=p)
        s3.grid(sticky='ew')
        s3.columnconfigure(0, weight=1)
        btns = ttk.Frame(s3)
        btns.grid(sticky='w')
        self.start_btn = ttk.Button(btns, text='Start', command=lambda: self._start(),
                                    state='disabled')
        self.start_btn.pack(side='left')
        self.cancel_btn = ttk.Button(btns, text='Cancel', command=self._cancel)
        self.open_btn = ttk.Button(btns, command=self._open_result)
        self.info_btn = ttk.Button(btns, text='Show what\'s in the export', command=lambda: self._start('info'))
        self.progress = ttk.Progressbar(s3, mode='determinate', maximum=100,
                                        style='Snap.Horizontal.TProgressbar')
        self.progress.grid(sticky='ew', pady=(10, 4))
        ttk.Label(s3, textvariable=self.status, wraplength=520,
                  justify='left').grid(sticky='w')

        # Details (hidden until asked for)
        self.details_shown = False
        bottom = ttk.Frame(main)
        bottom.grid(sticky='ew', pady=(p, 0))
        self.details_btn = ttk.Button(bottom, text='Show details ▸',
                                      command=self._toggle_details)
        self.details_btn.pack(side='left')
        self.doctor_btn = ttk.Button(bottom, text='Check this computer',
                                     command=lambda: self._start('doctor'))
        self.doctor_btn.pack(side='right')
        self.details = ttk.Frame(main)
        self.details.columnconfigure(0, weight=1)
        self.details.rowconfigure(0, weight=1)
        self.log = tk.Text(self.details, height=10, wrap='none', state='disabled',
                           font=('TkFixedFont', 9), background=FIELD, foreground=TEXT,
                           insertbackground=TEXT, selectbackground=ACCENT, relief='flat',
                           highlightthickness=1, highlightbackground=LINE)
        sb = ttk.Scrollbar(self.details, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.grid(row=0, column=0, sticky='nsew')
        sb.grid(row=0, column=1, sticky='ns')
        self.main = main

    def _build_tools(self, main):
        p = self.PAD
        frame = self.tools_frame = ttk.LabelFrame(main, text=' 2. What to do ', padding=p)
        frame.grid(sticky='ew', pady=(0, p))
        frame.columnconfigure(0, weight=1)
        for value, text in TOOLS:
            ttk.Radiobutton(frame, text=text, value=value, variable=self.tool).grid(sticky='w', pady=1)
        self.tool_frames = {}

        def options(tool, text):
            box = self.tool_frames[tool] = ttk.Frame(frame)
            box.grid(row=len(TOOLS), sticky='ew', pady=(10, 0))
            box.columnconfigure(1, weight=1)
            ttk.Label(box, text=text, foreground=DIM, wraplength=500, justify='left').grid(
                columnspan=3, sticky='w')
            return box

        def field(box, row, label, var, button=None, values=None):
            ttk.Label(box, text=label).grid(row=row, column=0, sticky='w', pady=(6, 0))
            if values:
                entry = ttk.Combobox(box, textvariable=var, values=values)
            else:
                entry = ttk.Entry(box, textvariable=var)
            entry.grid(row=row, column=1, sticky='ew', padx=(8, 0), pady=(6, 0))
            if button:
                ttk.Button(box, text='Choose…', command=button).grid(
                    row=row, column=2, padx=(6, 0), pady=(6, 0))

        def checks(box, row, items):
            line = ttk.Frame(box)
            line.grid(row=row, columnspan=3, sticky='w', pady=(6, 0))
            for text, var in items:
                ttk.Checkbutton(line, text=text, variable=var).pack(side='left', padx=(0, 12))

        self.zones = timezones()
        box = options('rebuild', 'Only the pages are written again. Your photos and videos stay as '
                                 'they are. Leave the timezone empty to keep the one it has.')
        field(box, 1, 'Timezone', self.tool_zone, values=self.zones)

        box = options('pdf', 'Uses the Chrome, Edge, Chromium or Brave you already have. '
                             'Many photos or messages can take a while.')
        checks(box, 1, (('Statistics', self.pdf_parts['stats']),
                        ('Photos with dates', self.pdf_parts['media']),
                        ('Photos only', self.pdf_parts['pictures']),
                        ('Chats', self.pdf_parts['chats'])))
        field(box, 2, 'Only these chats', self.chats_with)
        ttk.Label(box, foreground=DIM, text='Names with commas between them. Empty means all.').grid(
            row=3, column=1, sticky='w', padx=(8, 0))

        box = options('spreadsheet', 'Saved in a "spreadsheet" folder in the archive.')
        line = ttk.Frame(box)
        line.grid(row=1, columnspan=3, sticky='w', pady=(6, 0))
        for value, text in (('xlsx', 'Excel, with charts'), ('ods', 'OpenDocument'), ('csv', 'CSV files')):
            ttk.Radiobutton(line, text=text, value=value, variable=self.sheet_format).pack(
                side='left', padx=(0, 12))

        box = options('pages', 'Saved in a "pages" folder in the archive. They load photos and videos '
                               'from the archive, so keep them there.')
        field(box, 1, 'Only these chats', self.chats_with)
        ttk.Label(box, foreground=DIM, text='Names with commas between them. Empty means all.').grid(
            row=2, column=1, sticky='w', padx=(8, 0))

        box = options('merge', 'Makes a new archive with everything from both. '
                               'The two you choose are not changed.')
        field(box, 1, 'Other archive', self.merge_other,
              lambda: self._pick_folder(self.merge_other, 'Choose the other archive'))
        field(box, 2, 'Save to a new folder', self.merge_output,
              lambda: self._pick_folder(self.merge_output, 'Choose an empty folder'))

        box = options('verify', 'Nothing is changed. The thorough check reads every file, '
                                'so it takes longer.')
        checks(box, 1, (('Thorough check, also finds silent damage', self.verify_full),))

        box = options('serve', 'Your phone has to be on the same Wi-Fi. It works until you press Stop. '
                               'If your computer asks, allow it on private networks.')
        field(box, 1, 'Choose a password', self.password)
        field(box, 2, 'Port', self.port)
        checks(box, 3, (('No password', self.no_password),
                        ('Only on this computer', self.only_here)))

    def _show_options(self):
        if self.options_window:
            self.options_window.lift()
            return
        p = self.PAD
        win = self.options_window = tk.Toplevel(self.root, background=BG)
        win.title('More options')
        win.transient(self.root)
        win.resizable(False, False)
        win.protocol('WM_DELETE_WINDOW', self._close_options)
        win.bind('<Escape>', lambda e: self._close_options())
        dark_title_bar(win)
        box = ttk.Frame(win, padding=p)
        box.pack(fill='both', expand=True)

        def row(n, label, *checks):
            ttk.Label(box, text=label).grid(row=n, column=0, sticky='nw', pady=4)
            line = ttk.Frame(box)
            line.grid(row=n, column=1, sticky='w', padx=(p, 0), pady=4)
            for text, name in checks:
                ttk.Checkbutton(line, text=text, variable=self.opt[name]).pack(
                    side='left', padx=(0, 12))
            return line
        row(0, 'Take from', ('Memories', 'memories'), ('Chats', 'chat'))
        row(1, 'Include', ('Photos', 'photos'), ('Videos', 'videos'), ('Voice messages', 'voice'))
        line = row(2, 'Only from')
        ttk.Entry(line, textvariable=self.opt['since'], width=12).pack(side='left')
        ttk.Label(line, text='to').pack(side='left', padx=6)
        ttk.Entry(line, textvariable=self.opt['until'], width=12).pack(side='left')
        ttk.Label(line, text='like 2026-07-20', foreground=DIM).pack(side='left', padx=8)
        line = row(3, 'Timezone')
        ttk.Combobox(line, textvariable=self.opt['timezone'], values=self.zones, width=26).pack(side='left')
        ttk.Label(line, text='empty: this computer\'s', foreground=DIM).pack(side='left', padx=8)
        for n, (text, name) in enumerate((
                ('Put split videos back to full length', 'stitch'),
                ('Draw text and stickers on memories', 'overlays'),
                ('One folder per month instead of per year', 'month'),
                ('Smaller videos (H.265). Slow, and slightly lower quality', 'h265'),
                ('Trial run: only say what would be added, save nothing', 'dry_run')), 4):
            ttk.Checkbutton(box, text=text, variable=self.opt[name]).grid(
                row=n, columnspan=2, sticky='w', pady=3)
        line = ttk.Frame(box)
        line.grid(row=9, columnspan=2, sticky='ew', pady=(p, 0))
        ttk.Button(line, text='Done', command=self._close_options).pack(side='right')
        ttk.Button(line, text='Reset', command=self._reset_options).pack(side='right', padx=(0, 6))

    def _close_options(self):
        if self.options_window:
            self.options_window.destroy()
            self.options_window = None

    def _reset_options(self):
        for name, var in self.opt.items():
            var.set('' if name in ('since', 'until', 'timezone')
                    else name not in ('month', 'h265', 'dry_run'))

    def _describe_options(self):
        """Say next to the button what differs from normal, so a setting made
        earlier is not forgotten."""
        on = {name: var.get() for name, var in self.opt.items()}
        parts = []
        if on['dry_run']:
            parts.append('trial run')
        for names in (('memories', 'chat'), ('photos', 'videos', 'voice')):
            if not all(on[n] for n in names):
                parts.append('only ' + (' and '.join(
                    {'chat': 'chats', 'voice': 'voice messages'}.get(n, n) for n in names if on[n])
                    or 'nothing'))
        if on['since'].strip():
            parts.append('from ' + on['since'].strip())
        if on['until'].strip():
            parts.append('up to ' + on['until'].strip())
        if on['timezone'].strip():
            parts.append('timezone ' + on['timezone'].strip())
        parts += [text for name, text in (('month', 'folders per month'), ('h265', 'smaller videos'))
                  if on[name]]
        parts += [text for name, text in (('stitch', 'videos left in pieces'),
                                          ('overlays', 'no text or stickers')) if not on[name]]
        text = ', '.join(parts)
        self.options_text.set(text[:1].upper() + text[1:])

    def _toggle_details(self):
        self.details_shown = not self.details_shown
        if self.details_shown:
            self.details.grid(sticky='nsew', pady=(6, 0))
            self.main.rowconfigure(self.details.grid_info()['row'], weight=1)
            self.details_btn.configure(text='Hide details ▾')
        else:
            self.details.grid_remove()
            self.details_btn.configure(text='Show details ▸')

    # ---- what to make ---------------------------------------------------
    @property
    def archiving(self):
        return self.mode.get() == 'archive'

    @property
    def tooling(self):
        return self.mode.get() == 'tools'

    def _mode_changed(self):
        self._close_options()
        making, tools = (self.export_frame, self.output_frame), (self.archive_frame, self.tools_frame)
        for frame in making if self.tooling else tools:
            frame.grid_remove()
        for frame in tools if self.tooling else making:
            frame.grid()
        if self.archiving:
            self.options_row.grid()
            self.info_btn.pack(side='left', padx=(6, 0))
        else:
            self.options_row.grid_remove()
            self.info_btn.pack_forget()
        if self.tooling:
            made = self.output_var.get().strip()
            if not self.archive_var.get().strip() and made and \
                    Archive(os.path.expanduser(made)).exists:
                self.archive_var.set(made)
            self._tool_changed()
            return
        if self.archiving:
            self.zip_btn.grid(row=1, column=1, padx=(6, 0), pady=(6, 0))
            self.export_btn.configure(text='Choose folder…')
            self.export_help.configure(text=(
                'The ZIP you downloaded from Snapchat, or the unzipped folder. If you got '
                'several ZIPs, put them in one folder and choose that folder.'))
            self.output_help.configure(text=(
                'A "snapchat_archive" folder next to your export is filled in for you. '
                'Choose an archive you made earlier to add only what is new.'))
            self.singles_chk.grid_remove()
        else:
            self.zip_btn.grid_remove()
            self.export_btn.configure(text='Choose…')
            self.export_help.configure(text=(
                'The unzipped folder you downloaded from Snapchat. '
                'It has a "chat_media" folder inside.'))
            self.output_help.configure(text=(
                'A "merged_videos" folder next to your export is filled in for you. '
                'Change it if you like.'))
            self.singles_chk.grid()
        self._check_export()

    def _tool_changed(self):
        for tool, frame in self.tool_frames.items():
            if tool == self.tool.get():
                frame.grid()
            else:
                frame.grid_remove()
        self._check_archive()

    def _open_result(self):
        if self.job == 'serve':
            webbrowser.open(self.summary['url'][0])
            return
        path = self.summary['result'][0]
        if path.endswith('.html'):
            webbrowser.open(Path(path).as_uri())
        else:
            open_in_file_manager(path if os.path.isdir(path) else os.path.dirname(path))

    # ---- folder choice --------------------------------------------------
    def _pick_zip(self):
        path = filedialog.askopenfilename(
            parent=self.root, title='Choose the ZIP from Snapchat',
            filetypes=[('ZIP files', '*.zip')])
        if path:
            self.export_var.set(os.path.normpath(path))

    def _pick_export(self):
        path = filedialog.askdirectory(
            parent=self.root, title='Choose your Snapchat export folder',
            initialdir=self.export_var.get() or os.path.expanduser('~'))
        if path:
            self.export_var.set(os.path.normpath(path))

    def _pick_folder(self, var, title):
        path = filedialog.askdirectory(parent=self.root, title=title, initialdir=os.path.dirname(
            var.get() or self.archive_dir or '') or os.path.expanduser('~'))
        if path:
            var.set(os.path.normpath(path))

    def _pick_archive(self):
        path = filedialog.askdirectory(
            parent=self.root, title='Choose your archive folder',
            initialdir=self.archive_var.get() or os.path.expanduser('~'))
        if path:
            self.archive_var.set(os.path.normpath(path))

    def _check_archive(self):
        raw = self.archive_var.get().strip()
        self.archive_dir, colour = None, DIM
        if self.proc is None:
            self.progress.configure(value=0)
            self.open_btn.pack_forget()
        if not raw:
            self.archive_status.set('Nothing chosen yet.')
        else:
            try:
                archive = Archive.open(raw)
                self.archive_dir, colour = archive.path, GOOD
                if self.merge_output.get() == self.merge_filled:
                    self.merge_filled = os.path.join(os.path.dirname(archive.path), 'merged_archive')
                    self.merge_output.set(self.merge_filled)
                n = len(archive.media)
                self.archive_status.set(
                    f'✓ Found an archive with {n:,} file{"s" if n != 1 else ""}.')
            except (ArchiveError, OSError) as e:
                colour = BAD
                self.archive_status.set(
                    '✗ No archive found here. Choose the folder that has "index.html" in it.'
                    if not Archive(os.path.expanduser(raw)).exists else f'✗ {e}')
        self.archive_status_lbl.configure(foreground=colour)
        self._update_start()

    def _pick_output(self):
        start = self.output_var.get()
        start = start if os.path.isdir(start) else os.path.dirname(start) or \
            os.path.expanduser('~')
        path = filedialog.askdirectory(
            parent=self.root, title='Choose where to save it',
            initialdir=start)
        if path:
            self.output_touched = True
            self.output_var.set(os.path.normpath(path))

    def _check_export(self):
        raw = self.export_var.get().strip()
        found, files = None, []
        if raw and self.archiving:
            try:
                sources = find_sources([raw])
                files = list(list_media(sources))
                found = os.path.abspath(os.path.expanduser(raw))
            except (ExportError, OSError):
                pass
        elif raw:
            found = find_export_dir(os.path.expanduser(raw))
        self.export_dir = found
        if self.proc is None:  # a new folder clears the previous result
            self.progress.configure(value=0)
            self.open_btn.pack_forget()
        if not raw:
            self.export_status.set('Nothing chosen yet.')
            self.export_status_lbl.configure(foreground=DIM)
        elif not found and self.archiving:
            self.export_status.set('✗ No Snapchat export found here.')
            self.export_status_lbl.configure(foreground=BAD)
        elif self.archiving:
            self.export_status.set(f'✓ Found {len(files):,} photos, videos and other files.')
            self.export_status_lbl.configure(foreground=GOOD)
            if not self.output_touched:
                self.output_var.set(os.path.join(os.path.dirname(sources[0]), 'snapchat_archive'))
        elif not found:
            self.export_status.set('✗ No "chat_media" folder found here. '
                                   'Pick the folder you unzipped from Snapchat.')
            self.export_status_lbl.configure(foreground=BAD)
        else:
            media = os.path.join(found, 'chat_media')
            n = sum(1 for f in os.listdir(media) if f.lower().endswith('.mp4'))
            names = os.path.isdir(os.path.join(found, 'json'))
            msg = f'✓ Found {n} video file{"s" if n != 1 else ""}.'
            if not names:
                msg += ' (No "json" folder, so sender names will show as "unknown".)'
            self.export_status.set(msg)
            self.export_status_lbl.configure(foreground=GOOD if n else BAD)
            if not self.output_touched:
                self.output_var.set(os.path.normpath(
                    os.path.join(found, os.pardir, 'merged_videos')))
        self._update_start()

    def _update_start(self):
        chosen = self.archive_dir if self.tooling else self.export_dir
        ready = bool(chosen and self.proc is None
                     and (self.tooling or self.output_var.get().strip()))
        self.start_btn.configure(state='normal' if ready else 'disabled')
        self.info_btn.configure(state='normal' if self.export_dir and self.proc is None else 'disabled')
        if self.proc is None and not chosen:
            self.status.set('Choose your archive to begin.' if self.tooling
                            else 'Choose your Snapchat export to begin.')
        elif self.proc is None and ready and self.progress['value'] == 0:
            self.status.set('Ready. Press Start.')

    # ---- running --------------------------------------------------------
    def _command(self, job):
        """The command line for a job, without the program. Raises Problem."""
        output = os.path.abspath(os.path.expanduser(self.output_var.get().strip()))
        if job == 'doctor':
            return ['doctor']
        if job == 'info':
            return ['info', self.export_dir]
        if job == 'videos':
            return [self.export_dir, '-o', output] + (
                [] if self.copy_singles_var.get() else ['--merged-only'])
        if job == 'organize':
            return ['organize', self.export_dir, '-o', output] + self._organize_options()
        args = [job, self.archive_dir]
        chats = ['--chats-with', self.chats_with.get()] if self.chats_with.get().strip(' ,') else []
        if job == 'rebuild' and self.tool_zone.get().strip():
            args += ['--timezone', self.tool_zone.get().strip()]
        elif job == 'pdf':
            parts = [name for name, var in self.pdf_parts.items() if var.get()]
            if not parts:
                raise Problem('Tick what you want PDFs of.')
            args += ['--only', ','.join(parts)] + chats
        elif job == 'pages':
            args += chats
        elif job == 'spreadsheet':
            args += ['--format', self.sheet_format.get()]
        elif job == 'merge':
            other, target = self.merge_other.get().strip(), self.merge_output.get().strip()
            if not other or not target:
                raise Problem('Choose the other archive and a new folder to save to.')
            args += [os.path.abspath(os.path.expanduser(other)),
                     '-o', os.path.abspath(os.path.expanduser(target))]
        elif job == 'verify' and self.verify_full.get():
            args.append('--full')
        elif job == 'serve':
            port = self.port.get().strip()
            if not port.isdigit() or not 1024 <= int(port) <= 65535:
                raise Problem('The port has to be a number from 1024 to 65535.')
            args += ['--port', port]
            if self.only_here.get():
                args.append('--only-here')
            elif self.no_password.get():
                args.append('--no-password')
            elif not self.password.get():
                raise Problem('Choose a password first, or tick "No password".')
        return args

    def _organize_options(self):
        on = {name: var.get() for name, var in self.opt.items()}
        args = []
        for flag, names, what in (('--media', ('memories', 'chat'), 'memories, chats or both'),
                                  ('--types', ('photos', 'videos', 'voice'),
                                   'photos, videos or voice messages')):
            picked = [n for n in names if on[n]]
            if not picked:
                raise Problem(f'Nothing to add. Tick {what} in More options.')
            if len(picked) < len(names):
                args += [flag, ','.join(picked)]
        days = {}
        for name in ('since', 'until'):
            text = on[name].strip()
            if text:
                try:
                    days[name] = datetime.datetime.strptime(text, '%Y-%m-%d').strftime('%Y-%m-%d')
                except ValueError:
                    raise Problem(f'"{text}" in More options is not a date like 2026-07-20.') from None
                args += ['--' + name, days[name]]
        if len(days) == 2 and days['since'] > days['until']:
            raise Problem('The first date in More options is after the last one.')
        if on['timezone'].strip():
            args += ['--timezone', on['timezone'].strip()]
        if on['month']:
            args += ['--layout', 'month']
        return args + [flag for flag, wanted in (
            ('--h265', on['h265']), ('--no-stitch', not on['stitch']),
            ('--no-overlays', not on['overlays']), ('--dry-run', on['dry_run'])) if wanted]

    def _start(self, job=None):
        job = job or (self.tool.get() if self.tooling else 'organize' if self.archiving else 'videos')
        exe = '.exe' if sys.platform.startswith('win') else ''
        missing = [t for t in ('ffmpeg', 'ffprobe')
                   if not (shutil.which(t)
                           or os.path.isfile(os.path.join(HERE, t + exe)))]
        if missing and job in NEEDS_FFMPEG:
            messagebox.showerror('ffmpeg is needed', (
                'SnapReconstruct uses the free tool ffmpeg to join videos, '
                'but it was not found on this computer.\n\n'
                'Install it, then try again:\n'
                '  Windows:  winget install ffmpeg\n'
                '  macOS:    brew install ffmpeg\n'
                '  Linux:    sudo apt install ffmpeg'), parent=self.root)
            return
        cli = CLI if job == 'videos' else ARCHIVE_CLI
        if not os.path.exists(cli):
            messagebox.showerror('File missing', (
                f'Could not find {os.path.basename(cli)} next to this program:\n{cli}'),
                parent=self.root)
            return
        try:
            args = self._command(job)
        except Problem as e:
            self.status.set(str(e))
            return
        self._close_options()
        self.job, self.job_args = job, args
        cmd = [sys.executable, '-u', cli] + args
        self.phases = PHASES if job == 'videos' else ARCHIVE_PHASES if job == 'organize' \
            else TOOL_PHASES.get(job, [])
        self.phase_count = len(self.phases) - ('--merged-only' in args)

        self._clear_log()
        self._log('$ ' + ' '.join(cmd) + '\n')
        env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
        if job == 'serve':      # not in the arguments, where other programs could read it
            env['SNAPARCHIVE_PASSWORD'] = self.password.get()
        kwargs = {}
        if sys.platform.startswith('win'):
            kwargs['creationflags'] = 0x08000000  # CREATE_NO_WINDOW
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, env=env, encoding='utf-8',
                errors='replace', **kwargs)
        except OSError as e:
            self.proc = None
            messagebox.showerror('Could not start', str(e), parent=self.root)
            return

        self.summary = {}
        self.failed_count = 0
        self.error = ''
        self.progress.configure(value=0)
        if job == 'verify':     # announces no phases
            self.phase_index, self.phase_text = 0, self.phases[0][1]
        self.status.set('Starting…')
        self._set_running(True)
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self.root.after(100, self._poll)

    def _reader(self, proc):
        for line in proc.stdout:
            self.lines.put(line)
        proc.stdout.close()
        proc.wait()
        self.lines.put(None)

    def _poll(self):
        done = False
        try:
            while True:
                line = self.lines.get_nowait()
                if line is None:
                    done = True
                    break
                self._log(line)
                self._interpret(line.rstrip('\n'))
        except queue.Empty:
            pass
        if done:
            self._finished()
        else:
            self.root.after(100, self._poll)

    def _interpret(self, line):
        if line.startswith('▶ '):
            title = line[2:]
            for i, (key, text) in enumerate(self.phases):
                if title.startswith(key):
                    self.phase_index = min(i, self.phase_count - 1)
                    self.phase_text = text
                    self._show_phase(0, 0)
                    break
            return
        m = COUNT_RE.match(line)
        if m and hasattr(self, 'phase_index'):
            self._show_phase(int(m.group(1)), int(m.group(2)))
            return
        stripped = line.strip()
        for key, rx in SUMMARY_RES.items():
            m = rx.match(stripped)
            if m:
                self.summary[key] = m.groups()
        if self.job == 'serve' and 'url' in self.summary and not self.open_btn.winfo_ismapped():
            url = self.summary['url'][0]
            login = '' if '--no-password' in self.job_args or '--only-here' in self.job_args \
                else f' Log in as "{USER}" with your password.'
            where = 'in a browser here' if '--only-here' in self.job_args else 'on your phone'
            self.status.set(f'Ready. Open {url} {where}.{login}')
            self.open_btn.configure(text='Open it here')
            self.open_btn.pack(side='left', padx=(6, 0))
        if stripped.startswith('Error: '):
            self.error = stripped[7:]
        if stripped.startswith('✗') and self.job == 'organize' and ' had a problem' in stripped:
            return      # the closing summary, each file was already counted
        if stripped.startswith('✗') and 'FAILED' not in stripped:
            self.failed_count += 1

    def _show_phase(self, n, total):
        share = 100 / self.phase_count
        frac = n / total if total else 0
        self.progress.configure(value=share * (self.phase_index + frac))
        step = f'Step {self.phase_index + 1} of {self.phase_count}: {self.phase_text}'
        self.status.set(f'{step} ({n} of {total})…' if total else step + '…')

    def _finished(self):
        code = self.proc.returncode
        cancelled = getattr(self, 'cancelled', False)
        self.proc = None
        self.cancelled = False
        self._set_running(False)
        self._update_start()
        if hasattr(self, 'phase_index'):
            del self.phase_index
        # These two end with an error code when they find something
        found = self.job in ('verify', 'pdf') and self.failed_count and not self.error
        if cancelled:
            self.progress.configure(value=0)
            self.open_btn.pack_forget()
            self.status.set({
                'serve': 'Stopped. Your phone can no longer open the archive.',
                'organize': 'Cancelled. What was finished is kept. Press Start to continue.',
                'videos': 'Cancelled. Files already finished were kept in the output folder.',
                'merge': 'Cancelled. The new folder holds an unfinished archive you can delete. '
                         'To try again, choose another folder.',
            }.get(self.job, 'Cancelled.'))
        elif code == 0 or found:
            self.progress.configure(value=100)
            self.status.set(self._summary_text())
            if 'result' in self.summary:
                name = self.summary['result'][0]
                self.open_btn.configure(text='Open the finished videos' if self.job == 'videos' else
                                        'Open the archive' if name.endswith('.html') else
                                        'Open the folder')
                self.open_btn.pack(side='left', padx=(6, 0))
            if (self.failed_count or self.job in ('info', 'doctor')) and not self.details_shown:
                self._toggle_details()
        else:
            self.progress.configure(value=0)
            self.status.set(self._error_text())
            if not self.details_shown:
                self._toggle_details()

    def _error_text(self):
        """Errors name command-line options in places; say it for the window."""
        if self.job == 'doctor':
            return 'Something is missing. The details below say what.'
        text = self.error.replace(' with --port', '').replace('Use --timezone local', 'Use local')
        if ' To change it, run: ' in text:
            text = text.split(' To change it')[0] + (
                ' To change it, choose the archive under "Something with an archive you already '
                'made" and rebuild its pages.')
        return text or 'Something went wrong. The details below show what happened.'

    def _summary_text(self):
        def n(count, one, many):
            return f'{count} {one if int(count) == 1 else many}'
        if self.job == 'verify':
            if not self.failed_count:
                return 'Done! Every file is there' + (
                    ' and unchanged.' if '--full' in self.job_args else '.')
            count = self.failed_count + int(self.summary.get('more', ['0'])[0])
            return f'{n(count, "file is", "files are")} missing or changed. The details below say which.'
        simple = {
            'info': 'The details below show what is in this export.',
            'doctor': 'Everything needed is installed. The details below show what was found.',
            'rebuild': 'Done! The pages were written again. If the archive is already open in '
                       'your browser, reload it there.',
            'merge': 'Done! The new archive has everything from both.',
            'pages': 'Done! The pages are in the "pages" folder in your archive.',
            'spreadsheet': 'Done! The spreadsheet is in your archive folder.',
            'pdf': 'Done! The PDFs are in the "pdf" folder in your archive.',
        }
        parts = [simple[self.job]] if self.job in simple else []
        trial = '--dry-run' in self.job_args
        if 'added' in self.summary:
            parts.append(f'{"It would add" if trial else "Added"} {self.summary["added"][0]}.')
        if 'full' in self.summary:
            k = self.summary['full'][0]
            if trial:
                parts.append(f'{k} would be put back to full length.')
            else:
                parts.append(f'{n(k, "video was", "videos were") if k.isdigit() else k + " videos were"}'
                             ' put back to full length.')
        if 'merged' in self.summary:
            vids, segs, mins = self.summary['merged']
            if int(vids):
                parts.append(f'Joined {n(vids, "video", "videos")} from '
                             f'{n(segs, "piece", "pieces")} ({mins} minutes in total).')
            else:
                parts.append('No split videos were found.')
        if 'singles' in self.summary:
            k = self.summary['singles'][0]
            parts.append(f'Copied {n(k, "video", "videos")} that '
                         f'{"was" if int(k) == 1 else "were"} never split.')
        if self.failed_count:
            parts.append(f'{n(self.failed_count, "file", "files")} had a problem; '
                         'the details below say why.')
        start = '' if self.job in simple else \
            'Trial run, nothing was saved. ' if trial else 'Done! '
        return start + ' '.join(parts)

    def _cancel(self):
        if self.proc and self.proc.poll() is None:
            self.cancelled = True
            self.status.set('Stopping…')
            self.proc.terminate()

    def _set_running(self, running):
        def switch(widget):
            if isinstance(widget, (ttk.Button, ttk.Entry, ttk.Radiobutton, ttk.Checkbutton)):
                widget.state(['disabled' if running else '!disabled'])
            for child in widget.winfo_children():
                switch(child)
        for frame in (self.mode_frame, self.export_frame, self.output_frame,
                      self.archive_frame, self.tools_frame, self.doctor_btn):
            switch(frame)
        self.info_btn.configure(state='disabled')
        self.start_btn.configure(state='disabled')
        if running:
            self.open_btn.pack_forget()
            self.cancel_btn.configure(text='Stop' if self.job == 'serve' else 'Cancel')
            self.cancel_btn.pack(side='left', padx=(6, 0))
        else:
            self.cancel_btn.pack_forget()

    def _on_close(self):
        if self.proc and self.proc.poll() is None:
            if self.job != 'serve' and not messagebox.askyesno(
                    'Still working', 'This is not finished yet. Stop and quit?',
                    parent=self.root):
                return
            self.proc.terminate()
        self.root.destroy()

    # ---- log ------------------------------------------------------------
    def _log(self, text):
        self.log.configure(state='normal')
        self.log.insert('end', text)
        self.log.see('end')
        self.log.configure(state='disabled')

    def _clear_log(self):
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')


def main():
    root = tk.Tk()
    apply_dark(root)
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
