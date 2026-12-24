"""Check quota, credits and user-supplied price calculations without live accounts."""
import unittest
from types import SimpleNamespace

from codex_watch_kor.analytics import analytics_rows

NOW = 1800000000


def agent(uid='one', **kwargs):
    defaults = dict(
        id=uid,
        tokens=1_250_000,
        status='running',
        limits={},
        limits_at=0,
        usage_data=dict(
            input_tokens=1_000_000,
            cached_input_tokens=500_000,
            output_tokens=250_000,
            total_tokens=1_250_000,
        ),
    )
    return SimpleNamespace(**dict(defaults, **kwargs))


def screen(*nodes, **kwargs):
    rows = analytics_rows(nodes, {a.id: a.id for a in nodes}, NOW, **kwargs)
    return '\n'.join(s for s, _ in rows)


class AnalyticsTests(unittest.TestCase):
    def test_cost_counts_cached_tokens_once(self):
        s = screen(agent(), agent('two'), rates=(2, 0.5, 8), budget=10)
        self.assertIn('예상 비용 $6.5000', s)
        self.assertIn('잔여 예산 $3.5000', s)
        self.assertIn('2,500,000', s)
        self.assertIn('예산 초과 $3.2500', screen(agent(), rates=(2, 0.5, 8), budget=0))

    def test_no_guesses_on_missing_or_corrupt_data(self):
        self.assertNotIn('$', screen(agent(), budget=20))
        for partial in ({}, dict(input_tokens=3, cached_input_tokens=4, output_tokens=0)):
            s = screen(agent(), agent('two', usage_data=partial), budget=30, rates=(1, 1, 1))
            self.assertNotIn('$', s)
            self.assertIn('계산 보류', s)
        self.assertNotIn('$', screen(agent(), rates=(1, float('nan'), 1)))

    def test_latest_snapshot_and_distinct_credits(self):
        old = agent(limits_at=NOW - 100, limits={'primary': {'used_percent': 3}})
        latest = agent(
            'two',
            limits_at=NOW - 1,
            limits={
                'primary': {'used_percent': 21.5, 'window_minutes': 300, 'resets_at': NOW + 1},
                'secondary': {'used_percent': 75, 'window_minutes': 10080, 'resets_at': NOW + 123},
                'credits': {'balance': '8.75'},
            },
        )
        s = screen(latest, old)
        self.assertIn('78.5% 남음', s)
        self.assertIn('25% 남음', s)
        self.assertIn('5시간 한도', s)
        self.assertIn('주간 한도', s)
        self.assertNotIn('97%', s)
        self.assertIn('잔여 크레딧   8.75', s)
        self.assertNotIn('$', s)

    def test_expired_limits_are_not_current(self):
        s = screen(
            agent(
                limits_at=NOW - 60,
                limits={
                    'primary': {'used_percent': 31, 'resets_at': NOW - 1},
                    'secondary': {'used_percent': 'NaN'},
                    'credits': {'unlimited': True},
                },
            )
        )
        self.assertNotIn('69%', s)
        self.assertIn('새 기록 대기', s)
        self.assertIn('무제한', s)

    def test_absent_usage_and_unknown_quota(self):
        self.assertIn('기록 없음', screen())
        self.assertIn('미기록', screen(agent(usage_data={}, tokens=None)))

    def test_newest_malformed_limit_does_not_hide_an_older_valid_snapshot(self):
        bad = agent(limits_at=NOW, limits={'primary': {'used_percent': 'oops'}})
        good = agent(
            'two', limits_at=NOW - 1, limits={'primary': {'used_percent': 22, 'resets_at': None}}
        )
        output = screen(bad, good)
        self.assertIn('78% 남음', output)
        self.assertIn('갱신 시각 미기록', output)
        self.assertIn('잔여 크레딧   미기록', output)

    def test_zero_credit_is_a_balance_not_a_dollar_amount(self):
        s = screen(agent(limits_at=NOW, limits={'credits': {'balance': '0', 'has_credits': False}}))
        self.assertIn('잔여 크레딧   0', s)
        self.assertNotIn('$', s)
