# Pub/sub with at-least-once delivery

When a customer places an order, several things must happen: bill them, send
an SMS, notify the restaurant, update analytics. If the order service called
each of those directly, it would wait on all of them, and fail when any one
was down. With publish/subscribe, the order service publishes one "order
placed" message to a topic and moves on. Each interested service has a
subscription to that topic and processes messages at its own pace.

This broker delivers **at least once**: a message is never lost because a
consumer crashed, but it may arrive more than once. The demo shows how a
consumer copes with that.

## When to use it

- One event, many reactions: orders, signups, payments, uploads.
- Decoupling services, so a slow or broken consumer does not slow down or
  break the producer.
- Absorbing bursts: the queue holds the backlog while consumers catch up.
- Spreading work over many workers that pull from the same subscription.

## How it works

```mermaid
flowchart LR
    P["order service"] -- "publish('orders', ...)" --> T(("topic: orders"))
    T --> B["subscription: billing"]
    T --> S["subscription: sms"]
    B --> BW["billing worker"]
    S --> S1["sms worker 1"]
    S --> S2["sms worker 2"]
```

- **Topics and subscriptions.** Every subscription on a topic gets its own
  copy of every message published after it was created (fan-out). Billing and
  SMS each see every order.
- **Consumers pull.** Workers sharing one subscription share its messages:
  each message goes to one of them at a time.
- **Pulling is a lease, not a delete.** A pulled message is hidden for
  `ack_timeout` seconds. The worker calls `ack(message_id)` when it has
  finished, and only then is the message gone.
- **No ack in time means redelivery.** If the lease runs out, because the
  worker crashed or got stuck, the message becomes visible again and the next
  pull delivers it with `attempt` one higher. `nack()` gives a message back at
  once.
- **Poison messages go to dead letters.** A message that keeps failing would
  otherwise be retried forever. After `max_deliveries` deliveries without an
  ack, it moves to `subscription.dead_letters` for a human to inspect.

The life of one message in one subscription:

```mermaid
stateDiagram-v2
    state "Dead letter" as DeadLetter
    [*] --> Ready: published
    Ready --> Leased: pull()
    Leased --> [*]: ack()
    Leased --> Ready: lease ran out, or nack()
    Ready --> DeadLetter: already delivered max_deliveries times
```

**Why at least once?** A consumer can crash at any moment. If the message
were deleted when pulled, a crash before finishing the work would lose it
(that is "at most once"). Keeping it until the ack means the work always
happens, but a crash after the work and before the ack means it happens
twice. So consumers must be **idempotent**: processing the same message twice
must have the same effect as once.

## Run the demo

```bash
python -m blocks.pub_sub.demo
```

```text
Topic 'orders' has two subscriptions, 'billing' and 'sms'. Ack timeout: 10 s.

1. Fan-out: each subscription gets its own copy of every order
t =  0 s  published orders 101, 102 and 103
t =  1 s  billing: order 101 billed, ack
t =  1 s  billing: order 102 billed, ack
t =  1 s  billing: order 103 billed, ack

2. The SMS worker crashes after sending two SMS, before acking them
t =  2 s  sms: order 101 (attempt 1) sent
t =  2 s  sms: order 102 (attempt 1) sent
t =  2 s  sms: worker CRASHES before acking
t =  3 s  sms: order 103 (attempt 1) sent, ack
        (orders 101 and 102 stay hidden until their leases end at t = 12 s)
t = 12 s  sms: order 101 (attempt 2) is already in the sent log: skip, ack
t = 12 s  sms: order 102 (attempt 2) is already in the sent log: skip, ack
        SMS sent: 3 for 3 orders. Without the sent log it would be 5.

3. A poison message fails on every attempt
t = 20 s  published order 104, which has no phone number
t = 20 s  billing: order 104 billed, ack
t = 20 s  sms: order 104 (attempt 1) has no phone number: fails, nack
t = 20 s  sms: order 104 (attempt 2) has no phone number: fails, nack
t = 20 s  sms: order 104 (attempt 3) has no phone number: fails, nack
t = 20 s  sms: nothing to pull
        dead letters after 3 failed deliveries: [104]

Still waiting for an ack: billing 0, sms 0
```

What to notice:

- **Nothing was lost.** The SMS worker crashed holding orders 101 and 102.
  Once their leases ran out, the restarted worker got them again (attempt 2).
- **Duplicates arrived, and were harmless.** The worker records each message
  id in a sent log that survives crashes, so the redelivered orders were
  skipped. Customers got 3 SMS for 3 orders, not 5.
- **Billing never noticed.** The SMS crash had no effect on the billing
  subscription: each subscription has its own copy and its own pace.
- **The poison message stopped after 3 tries** and went to dead letters,
  instead of failing forever.

## Use it

```python
>>> from blocks.pub_sub import Broker
>>> broker = Broker()
>>> broker.create_topic("orders")
>>> billing = broker.subscribe("orders", "billing", ack_timeout=30)
>>> sms = broker.subscribe("orders", "sms", ack_timeout=30)
>>> message_id = broker.publish("orders", {"order": 101})
>>> [delivery] = billing.pull()
>>> delivery.message.data, delivery.attempt
({'order': 101}, 1)
>>> billing.ack(message_id)
True
>>> billing.pending(), sms.pending()  # sms still has its own copy
(0, 1)

```

## Complexity

With `S` subscriptions on a topic and `L` messages leased out in one
subscription:

| Operation | Time | Notes |
| --- | --- | --- |
| `publish` | O(S) | one copy per subscription |
| `pull(k)` | O(L + k) | scans the leases for expired ones; a heap ordered by deadline would make that O(log L) per expiry |
| `ack`, `nack` | O(1) | |
| Memory | O(unacked messages) per subscription | acked messages are forgotten |

## Trade-offs

- **At most once, at least once, exactly once.** Ack before doing the work and
  a crash loses the message. Ack after and a crash repeats it. "Exactly once"
  in practice means at-least-once delivery plus idempotent processing, as in
  the demo, or a transaction that covers both the work and the ack.
- **Choosing `ack_timeout`.** Too short, and slow but healthy consumers get
  their messages redelivered to someone else (more duplicates). Too long, and
  a crashed consumer's messages wait that long before anyone retries. Real
  brokers let a consumer extend its lease while it works.
- **No ordering promise.** Redelivered messages go to the back of the queue.
  If order matters (say, all events of one order in sequence), partition by
  key and process each partition one message at a time, as Kafka does.
- **In memory only.** If this process dies, every message dies with it. Real
  brokers write messages to disk and replicate them before confirming a
  publish (the [`kv_store_wal`](../kv_store_wal/) block shows the logging
  half of that).
- **Pull or push?** Pulling lets each consumer control its own pace, which is
  natural backpressure. Pushing has lower latency but needs flow control so a
  slow consumer is not flooded.
- **Dead letters need an owner.** Someone must watch the dead letter list,
  fix the cause, and replay the messages.

## How to explain it in an interview

1. "The order service publishes an 'order placed' event to a topic. Billing,
   SMS and analytics each have their own subscription, so each gets every
   event and they can fail or lag independently."
2. "Consumers pull messages. Pulling doesn't delete a message; it leases it
   for a visibility timeout. The consumer acks after processing, and only then
   is it deleted."
3. "If the consumer crashes, the lease expires and the message is delivered
   again. That's at-least-once: no message is lost, but some arrive twice."
4. "So consumers are idempotent. I keep a processed-message id table, updated
   in the same transaction as the work, and skip ids I have already seen."
5. "Messages that fail repeatedly go to a dead-letter queue after N attempts,
   with an alert, so one bad message can't block the rest."

Follow-up questions to expect:

- *How is this different from Kafka?* Kafka keeps messages in a partitioned,
  replicated log and consumers track an offset instead of acking each
  message. Messages stay after being read, so consumers can replay history.
- *How do you get ordering?* Partition by key (for example the order id) and
  have one consumer per partition handle messages in sequence.
- *What if the broker crashes?* Persist and replicate messages before
  acknowledging the publish, so a confirmed message survives a broker crash.

## Files

- `broker.py`: `Broker`, `Subscription`, `Message` and `Delivery`.
- `test_broker.py`: fan-out, shared work, leases and redelivery, late acks, nacks, dead letters, error cases, and 4 producer plus 4 consumer threads processing 1,000 messages exactly once.
- `demo.py`: the demo above.
