"""An in-memory pub/sub broker with at-least-once delivery.

Publishers send messages to a topic. Every subscription on that topic gets
its own copy of each message (fan-out), and consumers pull messages from a
subscription. Several consumers can pull from the same subscription to share
the work.

At-least-once delivery: pulling a message does not delete it. It only hides
it for `ack_timeout` seconds (a lease). The consumer acks the message once it
has been processed. If no ack arrives in time, because the consumer crashed
or was too slow, the message becomes visible again and is delivered again.
Nothing is lost, but a message can arrive more than once, so consumers must
handle duplicates.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

Clock = Callable[[], float]


@dataclass(frozen=True)
class Message:
    id: int
    topic: str
    data: Any
    published_at: float


@dataclass(frozen=True)
class Delivery:
    """One delivery of a message to a consumer."""

    message: Message
    attempt: int  # 1 the first time, 2 for the first redelivery, and so on


class Subscription:
    """A queue of messages for one group of consumers, with leases and acks."""

    def __init__(self, name: str, clock: Clock, ack_timeout: float, max_deliveries: int) -> None:
        if ack_timeout <= 0:
            raise ValueError(f"ack_timeout must be positive, got {ack_timeout}")
        if max_deliveries < 1:
            raise ValueError(f"max_deliveries must be at least 1, got {max_deliveries}")
        self.name = name
        self.ack_timeout = ack_timeout
        self.max_deliveries = max_deliveries
        self.dead_letters: list[Message] = []
        self._clock = clock
        self._messages: dict[int, Message] = {}  # every message not yet acked
        self._ready: OrderedDict[int, None] = OrderedDict()  # visible, oldest first
        self._leases: dict[int, float] = {}  # in flight: message id -> lease deadline
        self._attempts: dict[int, int] = {}
        self._lock = threading.Lock()

    def pull(self, max_messages: int = 1) -> list[Delivery]:
        """Lease up to `max_messages` visible messages. Ack each one when done."""
        with self._lock:
            now = self._clock()
            self._return_expired_leases(now)
            deliveries: list[Delivery] = []
            while self._ready and len(deliveries) < max_messages:
                message_id, _ = self._ready.popitem(last=False)
                attempt = self._attempts.get(message_id, 0) + 1
                if attempt > self.max_deliveries:
                    # Delivered again and again without an ack: probably a
                    # "poison" message that crashes every consumer. Park it
                    # so it stops blocking everything else.
                    self.dead_letters.append(self._messages.pop(message_id))
                    del self._attempts[message_id]
                    continue
                self._attempts[message_id] = attempt
                self._leases[message_id] = now + self.ack_timeout
                deliveries.append(Delivery(self._messages[message_id], attempt))
            return deliveries

    def ack(self, message_id: int) -> bool:
        """Mark a message as processed so it is never delivered again.

        A late ack (after the lease ran out) still counts: the work was done.
        Returns False for an unknown or already acked message.
        """
        with self._lock:
            if self._messages.pop(message_id, None) is None:
                return False
            self._attempts.pop(message_id, None)
            self._leases.pop(message_id, None)
            self._ready.pop(message_id, None)
            return True

    def nack(self, message_id: int) -> bool:
        """Give a leased message back now, so it can be redelivered at once."""
        with self._lock:
            if self._leases.pop(message_id, None) is None:
                return False
            self._ready[message_id] = None
            return True

    def pending(self) -> int:
        """Messages not yet acked: waiting plus in flight."""
        with self._lock:
            return len(self._messages)

    def _enqueue(self, message: Message) -> None:
        with self._lock:
            self._messages[message.id] = message
            self._ready[message.id] = None

    def _return_expired_leases(self, now: float) -> None:
        # Expired messages go to the back of the queue. Like many real queues,
        # this one does not promise order once redeliveries happen.
        expired = [message_id for message_id, deadline in self._leases.items() if deadline <= now]
        for message_id in expired:
            del self._leases[message_id]
            self._ready[message_id] = None


class Broker:
    """Topics and their subscriptions."""

    def __init__(self, clock: Clock = time.monotonic) -> None:
        self._clock = clock
        self._topics: dict[str, dict[str, Subscription]] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def create_topic(self, topic: str) -> None:
        with self._lock:
            self._topics.setdefault(topic, {})

    def subscribe(
        self, topic: str, name: str, *, ack_timeout: float = 30.0, max_deliveries: int = 5
    ) -> Subscription:
        """Create a subscription. It receives messages published from now on."""
        with self._lock:
            subscriptions = self._topic(topic)
            if name in subscriptions:
                raise ValueError(f"{topic!r} already has a subscription called {name!r}")
            subscription = Subscription(name, self._clock, ack_timeout, max_deliveries)
            subscriptions[name] = subscription
            return subscription

    def publish(self, topic: str, data: Any) -> int:
        """Send `data` to every subscription of `topic`. Returns the message id.

        With no subscriptions, nobody is listening and the message is dropped.
        """
        with self._lock:
            subscriptions = list(self._topic(topic).values())
            message = Message(next(self._ids), topic, data, self._clock())
        for subscription in subscriptions:
            subscription._enqueue(message)
        return message.id

    def _topic(self, topic: str) -> dict[str, Subscription]:
        if topic not in self._topics:
            raise KeyError(f"no topic called {topic!r}")
        return self._topics[topic]
