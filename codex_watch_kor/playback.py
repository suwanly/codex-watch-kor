"""Short-lived graph playback, independent of the monitor and event history."""
from collections import deque
from dataclasses import dataclass, field

from .activity import Activity

HOLD = 0.6


@dataclass
class _Card:
    context: tuple
    seen: Activity
    shown: Activity
    until: float = 0
    waiting: deque = field(default_factory=lambda: deque(maxlen=2))

    def advance(self, events, now):
        if events[-1] is not self.seen:
            # Identity distinguishes retries even with identical timestamps and fields.
            added = []
            for event in reversed(events):
                if event is self.seen:
                    break
                added.append(event)
            else:
                # Log rotation, replacement or more than one history buffer of new events.
                self.waiting.clear()
                self.shown = self.seen = events[-1]
                self.until = 0
                return
            self.seen = events[-1]
            for event in reversed(added):
                if event.state in ('failed', 'aborted') or event.kind in (
                    'ContextCompaction',
                    'task_started',
                    'task_complete',
                    'turn_completed',
                    'final_answer',
                ):
                    self.waiting.clear()
                    self.shown, self.until = event, now + HOLD
                elif now >= self.until and not self.waiting:
                    self.shown, self.until = event, now + HOLD
                else:
                    self.waiting.append(event)
        if self.waiting and now >= self.until:
            self.shown, self.until = self.waiting.popleft(), now + HOLD


class CardPlayback:
    """Call update with monotonic time; only the graph uses its display snapshot."""

    def __init__(self):
        self.cards = {}
        self.root = None
        self.last = None

    def update(self, pair, now):
        root = pair[0].id if pair else None
        if self.root != root or self.last is None or not 0 <= now - self.last < 2 * HOLD:
            self.cards.clear()
        self.root, self.last = root, now
        if not pair:
            self.cards.clear()
            return {}
        current = {}
        for agent in (pair[0], *pair[1]):
            if not agent.activities:
                continue
            context = (agent.started, agent.turn, agent.compact_started, agent.compact_finished)
            card = self.cards.get(agent.id)
            if not card or card.context != context or agent.status in ('done', 'error', 'aborted'):
                latest = agent.activities[-1]
                card = _Card(context, latest, latest)
            else:
                card.advance(agent.activities, now)
            current[agent.id] = card
        self.cards = current
        return {uid: card.shown for uid, card in current.items()}
