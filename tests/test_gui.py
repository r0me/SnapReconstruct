"""The window: every setting must reach the command-line tool as a valid
argument. Skipped where there is no tkinter or no screen."""
import json
import os
import tempfile
import time
import unittest

import snaparchiverecon

try:
    import tkinter as tk
    import snapreconstruct_gui as gui
    tk.Tk().destroy()
except Exception as e:      # ImportError or TclError, which needs tkinter to name
    raise unittest.SkipTest(f'no window here: {e}')


class GuiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.realpath(tmp.name)
        self.export = os.path.join(self.dir, 'export')
        os.makedirs(os.path.join(self.export, 'chat_media'))
        open(os.path.join(self.export, 'chat_media', '2026-01-01_b~x.jpg'), 'w').close()
        self.archive = os.path.join(self.dir, 'archive')
        os.makedirs(os.path.join(self.archive, '_data'))
        with open(os.path.join(self.archive, '_data', 'catalog.json'), 'w') as fh:
            json.dump({'version': 1, 'timezone': 'UTC', 'exports': [], 'problems': [], 'media': []}, fh)
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        gui.apply_dark(self.root)
        self.app = gui.App(self.root)

    def parse(self, job):
        return snaparchiverecon.build_parser().parse_args(self.app._command(job))

    def run_job(self, job=None):
        self.app._start(job)
        end = time.monotonic() + 60
        while self.app.proc and time.monotonic() < end:
            self.root.update()
            time.sleep(.01)
        self.assertIsNone(self.app.proc)
        return self.app.status.get()

    def test_archive_settings(self):
        app = self.app
        app.export_var.set(self.export)
        self.assertEqual(app._organize_options(), [])
        for name in ('memories', 'photos', 'stitch', 'overlays'):
            app.opt[name].set(False)
        for name in ('month', 'h265', 'dry_run'):
            app.opt[name].set(True)
        app.opt['since'].set('2026-01-02')
        app.opt['until'].set('2026-02-03')
        app.opt['timezone'].set('UTC')
        a = self.parse('organize')
        self.assertEqual((a.media, a.types, a.since, a.until, a.timezone, a.layout),
                         (['chat'], ['videos', 'voice'], '2026-01-02', '2026-02-03', 'UTC', 'month'))
        self.assertTrue(a.no_stitch and a.no_overlays and a.h265 and a.dry_run)
        for text in ('only chats', 'smaller videos', 'trial run'):
            self.assertIn(text, app.options_text.get().lower())
        app.opt['until'].set('2025-01-01')
        self.assertRaises(gui.Problem, app._command, 'organize')
        app.opt['until'].set('tomorrow')
        self.assertRaises(gui.Problem, app._command, 'organize')
        app._show_options()
        app._reset_options()
        self.assertEqual((app._organize_options(), app.options_text.get()), ([], ''))

    def test_tool_settings(self):
        app = self.app
        app.mode.set('tools')
        app.archive_var.set(self.archive)
        for tool, _ in gui.TOOLS:
            app.tool.set(tool)
            app.merge_other.set(self.export)
            app.password.set('secret')
            self.assertEqual(self.parse(tool).command, tool)
            self.assertNotIn('secret', app._command(tool))
        app.pdf_parts['media'].set(False)
        app.chats_with.set('Bob, alice')
        a = self.parse('pdf')
        self.assertEqual((a.only, a.chats_with), (['stats', 'pictures', 'chats'], {'bob', 'alice'}))
        app.password.set('')
        self.assertRaises(gui.Problem, app._command, 'serve')
        app.only_here.set(True)
        self.assertTrue(self.parse('serve').only_here)

    def test_running(self):
        app = self.app
        app.export_var.set(self.export)
        self.assertIn('details below', self.run_job('info'))
        self.assertIn('chat_media', app.log.get('1.0', 'end'))
        app.mode.set('tools')
        app.archive_var.set(self.archive)
        app.tool.set('verify')
        self.assertEqual(self.run_job(), 'Done! Every file is there.')
        app.tool.set('merge')
        app.merge_other.set(self.export)
        self.assertIn('is not an archive', self.run_job())


if __name__ == '__main__':
    unittest.main()
