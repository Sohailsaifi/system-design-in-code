import threading
from collections import Counter

import pytest

from blocks.pub_sub import Broker


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def broker_with_topic(clock: FakeClock | None = None) -> Broker:
    broker = Broker(clock=clock or FakeClock())
    broker.create_topic("orders")
    return broker


def test_publish_pull_ack():
    broker = broker_with_topic()
    billing = broker.subscribe("orders", "billing")
    message_id = broker.publish("orders", {"order": 101})
    [delivery] = billing.pull()
    assert delivery.message.id == message_id
    assert delivery.message.data == {"order": 101}
    assert delivery.attempt == 1
    assert billing.ack(message_id) is True
    assert billing.pending() == 0
    assert billing.pull() == []


def test_every_subscription_gets_its_own_copy():
    broker = broker_with_topic()
    billing = broker.subscribe("orders", "billing")
    sms = broker.subscribe("orders", "sms")
    broker.publish("orders", "a")
    broker.publish("orders", "b")
    assert [d.message.data for d in billing.pull(10)] == ["a", "b"]
    assert [d.message.data for d in sms.pull(10)] == ["a", "b"]


def test_consumers_of_one_subscription_share_the_work():
    broker = broker_with_topic()
    workers = broker.subscribe("orders", "workers")
    for n in range(4):
        broker.publish("orders", n)
    first = [d.message.data for d in workers.pull(2)]
    second = [d.message.data for d in workers.pull(2)]
    assert first == [0, 1] and second == [2, 3]


def test_a_pulled_message_is_hidden_until_its_lease_runs_out():
    clock = FakeClock()
    broker = broker_with_topic(clock)
    sms = broker.subscribe("orders", "sms", ack_timeout=10)
    broker.publish("orders", "x")
    sms.pull()
    clock.now = 9.9
    assert sms.pull() == []
    clock.now = 10.0
    [again] = sms.pull()
    assert again.attempt == 2  # at least once: delivered again


def test_an_ack_after_the_lease_ran_out_still_counts():
    clock = FakeClock()
    broker = broker_with_topic(clock)
    sms = broker.subscribe("orders", "sms", ack_timeout=10)
    message_id = broker.publish("orders", "x")
    sms.pull()
    clock.now = 15.0  # lease expired, but nobody pulled it again yet
    assert sms.ack(message_id) is True
    assert sms.pull() == []


def test_nack_makes_a_message_available_at_once():
    broker = broker_with_topic()
    sms = broker.subscribe("orders", "sms")
    message_id = broker.publish("orders", "x")
    sms.pull()
    assert sms.nack(message_id) is True
    [again] = sms.pull()
    assert again.attempt == 2
    assert sms.nack(12345) is False


def test_a_poison_message_goes_to_dead_letters():
    broker = broker_with_topic()
    sms = broker.subscribe("orders", "sms", max_deliveries=3)
    poison = broker.publish("orders", "bad")
    broker.publish("orders", "good")
    attempts = []
    for _ in range(3):
        delivery = next(d for d in sms.pull(2) if d.message.id == poison)
        attempts.append(delivery.attempt)
        sms.nack(poison)
    assert attempts == [1, 2, 3]
    remaining = sms.pull(5)
    assert all(d.message.id != poison for d in remaining)
    assert [m.data for m in sms.dead_letters] == ["bad"]


def test_acks_for_unknown_or_finished_messages_return_false():
    broker = broker_with_topic()
    sms = broker.subscribe("orders", "sms")
    message_id = broker.publish("orders", "x")
    assert sms.ack(999) is False
    sms.pull()
    assert sms.ack(message_id) is True
    assert sms.ack(message_id) is False


def test_a_new_subscription_only_sees_new_messages():
    broker = broker_with_topic()
    broker.publish("orders", "before")  # no subscribers yet: dropped
    late = broker.subscribe("orders", "late")
    broker.publish("orders", "after")
    assert [d.message.data for d in late.pull(10)] == ["after"]


def test_pull_returns_at_most_the_requested_batch():
    broker = broker_with_topic()
    sub = broker.subscribe("orders", "sub")
    for n in range(5):
        broker.publish("orders", n)
    assert len(sub.pull(3)) == 3
    assert len(sub.pull(3)) == 2


def test_errors_for_unknown_topics_and_duplicate_names():
    broker = broker_with_topic()
    broker.subscribe("orders", "billing")
    with pytest.raises(ValueError):
        broker.subscribe("orders", "billing")
    with pytest.raises(KeyError):
        broker.subscribe("payments", "billing")
    with pytest.raises(KeyError):
        broker.publish("payments", "x")
    with pytest.raises(ValueError):
        broker.subscribe("orders", "bad-timeout", ack_timeout=0)
    with pytest.raises(ValueError):
        broker.subscribe("orders", "bad-max", max_deliveries=0)


def test_many_producers_and_consumers_process_every_message_once():
    broker = broker_with_topic()  # the fake clock never moves, so no lease expires
    sub = broker.subscribe("orders", "workers")
    processed: Counter[int] = Counter()
    lock = threading.Lock()
    producers_done = threading.Event()

    def produce(start: int) -> None:
        for n in range(start, start + 250):
            broker.publish("orders", n)

    def consume() -> None:
        while True:
            batch = sub.pull(10)
            if not batch:
                if producers_done.is_set() and sub.pending() == 0:
                    return
                continue
            for delivery in batch:
                with lock:
                    processed[delivery.message.data] += 1
                sub.ack(delivery.message.id)

    producers = [threading.Thread(target=produce, args=(n * 250,)) for n in range(4)]
    consumers = [threading.Thread(target=consume) for _ in range(4)]
    for thread in consumers + producers:
        thread.start()
    for thread in producers:
        thread.join()
    producers_done.set()
    for thread in consumers:
        thread.join(timeout=10)

    assert sorted(processed) == list(range(1000))
    assert set(processed.values()) == {1}
