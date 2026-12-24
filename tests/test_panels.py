import tempfile
import unittest
from pathlib import Path
from codex_watch_kor.demo import populate
from codex_watch_kor.monitor import Monitor, groups
from codex_watch_kor.ui import render, width


class PanelLayoutTests(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as tmp:
            populate(Path(tmp))
            self.pair = groups(Monitor(tmp).scan())[0]

    def test_dashboard_columns(self):
        for w in (78, 79, 89, 90, 110, 145, 180):
            for view, expected in {
                'tokens': ('36.4%', '5시간 한도', '잔여 크레딧', '50,600', '━'),
                'inspector': ('PROFILE', 'RUNTIME', 'demo-large', '18,420'),
                'tree': ('├─ Lovelace', '│  └─ Gauss', '└─ Curie', '2,680', '실패 반복 ×3'),
                'alerts': ('실패 반복   1', '명령 실패', '최근 설명', '정체 의심'),
                'ownership': ('! payment.py', '변경 시각', 'Lovelace', 'Noether'),
            }.items():
                with self.subTest(w=w, view=view):
                    screen = render(self.pair, w, 40, view=view, color=False)
                    self.assertTrue(all(width(line) <= w for line in screen.splitlines()))
                    for item in expected:
                        self.assertIn(item, screen)

    def test_tree_keeps_counts_and_timestamps_with_long_alert(self):
        for w in (78, 120):
            screen = render(self.pair, w, 12, page=1, view='tree', color=False)
            row = next(line for line in screen.splitlines() if 'Curie' in line)
            self.assertIn('실패 반복 ×3', row)
            self.assertIn('2,680', row)

    def test_missing_usage_not_shown_as_zero(self):
        self.pair[0].usage_data = {}
        self.pair[0].tokens = None
        screen = render(self.pair, 115, 36, view='tokens', color=False)
        self.assertIn('미기록', screen)
        self.assertNotIn('100.0%', screen)
