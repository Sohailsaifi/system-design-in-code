"""Fan out food orders to billing and SMS, crash the SMS worker, and recover.

    python -m blocks.pub_sub.demo

Time is simulated, so the output is the same on every run.
"""

from blocks.pub_sub import Broker, Delivery, Subscription


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class SmsWorker:
    """Sends one SMS per order, and never sends the same order twice.

    At-least-once delivery means a message can arrive more than once, so the
    worker writes every message id it has handled to a sent log. The log
    outlives the worker: in production it is a database table, written in
    the same transaction as the work.
    """

    def __init__(self, subscription: Subscription, sent_log: set[int], clock: FakeClock) -> None:
        self.subscription = subscription
        self.sent_log = sent_log
        self.clock = clock
        self.sent = 0
        self.skipped = 0

    def run_once(self, max_messages: int = 10, crash_before_ack: bool = False) -> None:
        deliveries = self.subscription.pull(max_messages)
        if not deliveries:
            self.say("sms: nothing to pull")
        for delivery in deliveries:
            self.handle(delivery, crash_before_ack)
        if crash_before_ack:
            self.say("sms: worker CRASHES before acking")

    def handle(self, delivery: Delivery, crash_before_ack: bool) -> None:
        message = delivery.message
        label = f"order {message.data['order']} (attempt {delivery.attempt})"
        if message.data["phone"] is None:
            self.say(f"sms: {label} has no phone number: fails, nack")
            self.subscription.nack(message.id)
            return
        if message.id in self.sent_log:
            self.skipped += 1
            self.say(f"sms: {label} is already in the sent log: skip, ack")
        else:
            self.sent += 1
            self.sent_log.add(message.id)
            self.say(f"sms: {label} sent" + ("" if crash_before_ack else ", ack"))
        if not crash_before_ack:
            self.subscription.ack(message.id)

    def say(self, text: str) -> None:
        print(f"t = {self.clock.now:>2.0f} s  {text}")


def main() -> None:
    clock = FakeClock()
    broker = Broker(clock=clock)
    broker.create_topic("orders")
    billing = broker.subscribe("orders", "billing", ack_timeout=10)
    sms = broker.subscribe("orders", "sms", ack_timeout=10, max_deliveries=3)
    sent_log: set[int] = set()
    print("Topic 'orders' has two subscriptions, 'billing' and 'sms'. Ack timeout: 10 s.\n")

    print("1. Fan-out: each subscription gets its own copy of every order")
    for order in (101, 102, 103):
        broker.publish("orders", {"order": order, "phone": "98xxxxxx01"})
    print(f"t = {clock.now:>2.0f} s  published orders 101, 102 and 103")
    clock.now = 1
    for delivery in billing.pull(max_messages=10):
        billing.ack(delivery.message.id)
        print(f"t = {clock.now:>2.0f} s  billing: order {delivery.message.data['order']} billed, ack")
    print()

    print("2. The SMS worker crashes after sending two SMS, before acking them")
    clock.now = 2
    crashed = SmsWorker(sms, sent_log, clock)
    crashed.run_once(max_messages=2, crash_before_ack=True)
    clock.now = 3
    restarted = SmsWorker(sms, sent_log, clock)
    restarted.run_once()
    lease_end = 2 + sms.ack_timeout
    print(f"        (orders 101 and 102 stay hidden until their leases end at t = {lease_end:.0f} s)")
    clock.now = lease_end
    restarted.run_once()
    sent = crashed.sent + restarted.sent
    print(f"        SMS sent: {sent} for 3 orders. Without the sent log it would be"
          f" {sent + restarted.skipped}.")
    print()

    print("3. A poison message fails on every attempt")
    clock.now = 20
    broker.publish("orders", {"order": 104, "phone": None})
    print(f"t = {clock.now:>2.0f} s  published order 104, which has no phone number")
    for delivery in billing.pull(max_messages=10):
        billing.ack(delivery.message.id)
        print(f"t = {clock.now:>2.0f} s  billing: order {delivery.message.data['order']} billed, ack")
    for _ in range(4):
        restarted.run_once()
    print(f"        dead letters after {sms.max_deliveries} failed deliveries:"
          f" {[message.data['order'] for message in sms.dead_letters]}")
    print()

    print(f"Still waiting for an ack: billing {billing.pending()}, sms {sms.pending()}")


if __name__ == "__main__":
    main()
