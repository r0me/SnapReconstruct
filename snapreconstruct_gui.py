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
REBUILD_PHASES = [('Writing', 'Writing the pages')]
SUMMARY_RES = {  # the closing summary lines of the command-line tool
    'merged': re.compile(r'^✔ (\d+) videos reconstructed from (\d+) segments '
                         r'\(([\d.]+) min'),
    'singles': re.compile(r'^✔ (\d+) single videos'),
    'added': re.compile(r'^✔ (.+) added$'),
    'full': re.compile(r'^✔ ([\d,]+) full-length videos? rebuilt'),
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
    for name in ('TRadiobutton', 'TCheckbutton'):
        style.configure(name, indicatorbackground=FIELD, indicatorforeground='#ffffff')
        style.map(name, background=[('active', BG)],
                  indicatorbackground=[('disabled', BG), ('selected', ACCENT), ('active', HOVER)])
    style.configure('TScrollbar', background=BUTTON, arrowcolor=TEXT)
    style.map('TScrollbar', background=[('disabled', BG), ('active', HOVER)])
    style.configure('Snap.Horizontal.TProgressbar', background='#2e9d4f', troughcolor=FIELD)
    if sys.platform.startswith('win'):
        try:        # dark title bar, Windows 10 2004 and newer
            import ctypes
            root.update_idletasks()
            window = ctypes.windll.user32.GetParent(root.winfo_id())
            on = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(window), 20, ctypes.byref(on), ctypes.sizeof(on))
        except (AttributeError, OSError):
            pass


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
        self.out_dir = None
        self.phases = PHASES
        self.phase_count = len(PHASES)

        root.title('SnapReconstruct')
        root.minsize(560, 0)
        self.mode = tk.StringVar(value='archive')
        self.export_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.copy_singles_var = tk.BooleanVar(value=True)
        self.archive_var = tk.StringVar()
        self.export_status = tk.StringVar(value='Nothing chosen yet.')
        self.archive_status = tk.StringVar()
        self.status = tk.StringVar(value='Choose your Snapchat export to begin.')
        self.output_touched = False

        self._build()
        self.export_var.trace_add('write', lambda *_: self._check_export())
        self.archive_var.trace_add('write', lambda *_: self._check_archive())
        self.output_var.trace_add('write', lambda *_: self._update_start())
        self.mode.trace_add('write', lambda *_: self._mode_changed())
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

        s0 = ttk.Frame(main)
        s0.grid(sticky='ew', pady=(0, p))
        self.mode_btns = []
        for value, text in (
                ('archive', 'Everything: chats, photos, full-length videos, statistics and a map'),
                ('videos', 'Only the full-length videos from chats, in one folder'),
                ('rebuild', 'Rebuild an archive you already made, to give it the newest look')):
            btn = ttk.Radiobutton(s0, text=text, value=value, variable=self.mode)
            btn.pack(anchor='w', pady=1)
            self.mode_btns.append(btn)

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

        # Instead of steps 1 and 2 when rebuilding
        sa = self.archive_frame = ttk.LabelFrame(main, text=' 1. Your archive ', padding=p)
        sa.grid(sticky='ew', pady=(0, p))
        sa.columnconfigure(0, weight=1)
        ttk.Label(sa, foreground=DIM, wraplength=500, justify='left', text=(
            'The archive folder this program made earlier, with "index.html" inside. Only its '
            'pages are written again. Your photos and videos stay as they are, and you '
            'don\'t need the Snapchat export.')).grid(columnspan=2, sticky='w')
        self.archive_entry = ttk.Entry(sa, textvariable=self.archive_var)
        self.archive_entry.grid(row=1, column=0, sticky='ew', pady=(6, 0))
        self.archive_btn = ttk.Button(sa, text='Choose…', command=self._pick_archive)
        self.archive_btn.grid(row=1, column=1, padx=(6, 0), pady=(6, 0))
        self.archive_status_lbl = ttk.Label(sa, textvariable=self.archive_status,
                                            wraplength=500, justify='left')
        self.archive_status_lbl.grid(row=2, columnspan=2, sticky='w', pady=(4, 0))

        # Step 3
        s3 = self.start_frame = ttk.LabelFrame(main, text=' 3. Start ', padding=p)
        s3.grid(sticky='ew')
        s3.columnconfigure(0, weight=1)
        btns = ttk.Frame(s3)
        btns.grid(sticky='w')
        self.start_btn = ttk.Button(btns, text='Start', command=self._start,
                                    state='disabled')
        self.start_btn.pack(side='left')
        self.cancel_btn = ttk.Button(btns, text='Cancel', command=self._cancel)
        self.open_btn = ttk.Button(btns, command=self._open_result)
        self.progress = ttk.Progressbar(s3, mode='determinate', maximum=100,
                                        style='Snap.Horizontal.TProgressbar')
        self.progress.grid(sticky='ew', pady=(10, 4))
        ttk.Label(s3, textvariable=self.status, wraplength=520,
                  justify='left').grid(sticky='w')

        # Details (hidden until asked for)
        self.details_shown = False
        self.details_btn = ttk.Button(main, text='Show details ▸',
                                      command=self._toggle_details)
        self.details_btn.grid(sticky='w', pady=(p, 0))
        self.details = ttk.Frame(main)
        self.details.columnconfigure(0, weight=1)
        self.details.rowconfigure(0, weight=1)
        self.log = tk.Text(self.details, height=12, wrap='none', state='disabled',
                           font=('TkFixedFont', 9), background=FIELD, foreground=TEXT,
                           insertbackground=TEXT, selectbackground=ACCENT, relief='flat',
                           highlightthickness=1, highlightbackground=LINE)
        sb = ttk.Scrollbar(self.details, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.grid(row=0, column=0, sticky='nsew')
        sb.grid(row=0, column=1, sticky='ns')
        self.main = main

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
    def rebuilding(self):
        return self.mode.get() == 'rebuild'

    def _mode_changed(self):
        steps, archive = (self.export_frame, self.output_frame), (self.archive_frame,)
        for frame in steps if self.rebuilding else archive:
            frame.grid_remove()
        for frame in archive if self.rebuilding else steps:
            frame.grid()
        self.start_frame.configure(text=' 2. Start ' if self.rebuilding else ' 3. Start ')
        if self.rebuilding:
            self.open_btn.configure(text='Open the archive')
            made = self.output_var.get().strip()
            if not self.archive_var.get().strip() and made and Archive(made).exists:
                self.archive_var.set(made)
            else:
                self._check_archive()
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
            self.open_btn.configure(text='Open the archive')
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
            self.open_btn.configure(text='Open the finished videos')
        self._check_export()

    def _open_result(self):
        if self.archiving or self.rebuilding:
            webbrowser.open(Path(self.out_dir, 'index.html').as_uri())
        else:
            open_in_file_manager(self.out_dir)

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
        chosen = self.archive_dir if self.rebuilding else self.export_dir
        ready = bool(chosen and self.proc is None
                     and (self.rebuilding or self.output_var.get().strip()))
        self.start_btn.configure(state='normal' if ready else 'disabled')
        if self.proc is None and not chosen:
            self.status.set('Choose your archive to begin.' if self.rebuilding
                            else 'Choose your Snapchat export to begin.')
        elif self.proc is None and ready and self.progress['value'] == 0:
            self.status.set('Ready. Press Start.')

    # ---- running --------------------------------------------------------
    def _start(self):
        exe = '.exe' if sys.platform.startswith('win') else ''
        missing = [t for t in ('ffmpeg', 'ffprobe')
                   if not (shutil.which(t)
                           or os.path.isfile(os.path.join(HERE, t + exe)))]
        if missing:
            messagebox.showerror('ffmpeg is needed', (
                'SnapReconstruct uses the free tool ffmpeg to join videos, '
                'but it was not found on this computer.\n\n'
                'Install it, then try again:\n'
                '  Windows:  winget install ffmpeg\n'
                '  macOS:    brew install ffmpeg\n'
                '  Linux:    sudo apt install ffmpeg'), parent=self.root)
            return
        cli = ARCHIVE_CLI if self.archiving or self.rebuilding else CLI
        if not os.path.exists(cli):
            messagebox.showerror('File missing', (
                f'Could not find {os.path.basename(cli)} next to this program:\n{cli}'),
                parent=self.root)
            return
        self.out_dir = self.archive_dir if self.rebuilding else os.path.abspath(
            os.path.expanduser(self.output_var.get().strip()))
        cmd = [sys.executable, '-u', cli]
        if self.rebuilding:
            cmd += ['rebuild', self.out_dir]
            self.phases, self.phase_count = REBUILD_PHASES, len(REBUILD_PHASES)
        elif self.archiving:
            cmd += ['organize', self.export_dir, '-o', self.out_dir]
            self.phases, self.phase_count = ARCHIVE_PHASES, len(ARCHIVE_PHASES)
        else:
            cmd += [self.export_dir, '-o', self.out_dir]
            if not self.copy_singles_var.get():
                cmd.append('--merged-only')
            self.phases = PHASES
            self.phase_count = len(PHASES) - (0 if self.copy_singles_var.get() else 1)

        self._clear_log()
        self._log('$ ' + ' '.join(cmd) + '\n')
        env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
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
        self.status.set('Starting…')
        self._set_running(True)
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self.root.after(100, self._poll)

    def _reader(self, proc):
        for line in proc.stdout:
            self.lines.put(line)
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
        if stripped.startswith('Error: '):
            self.error = stripped[7:]
        if stripped.startswith('✗') and self.archiving and ' had a problem' in stripped:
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
        if cancelled:
            self.progress.configure(value=0)
            self.status.set('Cancelled. Press Start to write the pages again.' if self.rebuilding
                            else 'Cancelled. Files already finished were kept in the '
                                 'output folder.')
        elif code == 0:
            self.progress.configure(value=100)
            self.status.set(self._summary_text())
            self.open_btn.pack(side='left', padx=(6, 0))
            if self.failed_count and not self.details_shown:
                self._toggle_details()
        else:
            self.status.set(self.error or 'Something went wrong. The details below '
                            'show what happened.')
            if not self.details_shown:
                self._toggle_details()

    def _summary_text(self):
        if self.rebuilding:
            return ('Done! The pages were written again. If the archive is already open in '
                    'your browser, reload it there.')
        def n(count, one, many):
            return f'{count} {one if int(count) == 1 else many}'
        parts = []
        if 'added' in self.summary:
            parts.append(f'Added {self.summary["added"][0]}.')
        if 'full' in self.summary:
            k = self.summary['full'][0]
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
        return 'Done! ' + ' '.join(parts)

    def _cancel(self):
        if self.proc and self.proc.poll() is None:
            self.cancelled = True
            self.status.set('Cancelling…')
            self.proc.terminate()

    def _set_running(self, running):
        state = 'disabled' if running else 'normal'
        for w in (self.export_entry, self.export_btn, self.zip_btn, self.output_entry,
                  self.output_btn, self.singles_chk, self.archive_entry, self.archive_btn, *self.mode_btns):
            w.configure(state=state)
        self.start_btn.configure(state='disabled')
        if running:
            self.open_btn.pack_forget()
            self.cancel_btn.pack(side='left', padx=(6, 0))
        else:
            self.cancel_btn.pack_forget()

    def _on_close(self):
        if self.proc and self.proc.poll() is None:
            if not messagebox.askyesno(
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
