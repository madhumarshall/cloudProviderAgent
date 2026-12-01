---
name: messaging-queues
description: Messaging and streaming - Kafka, RabbitMQ, SQS/SNS; consumers, retries, dead letters, ordering, lag.
keywords: [kafka, rabbitmq, amqp, queue, queues, topic, topics, consumer, producer, sqs, sns, dlq, lag, offset, partition]
allowed_tools: []
---

# Messaging

- Diagnose read-only first: topic/queue depth, consumer-group lag, DLQ counts, unacked messages.
- Design: idempotent consumers, retry with backoff, dead-letter queues, explicit ack/commit after processing, schema versioning.
- Kafka: partition key drives ordering; check offsets/rebalances. RabbitMQ: exchange/binding/routing-key mismatches are the usual cause of "lost" messages.
- Never publish, purge, delete or reset offsets without explicit approval and stating the target cluster/queue.
- Connect with `/mcp add kafka` or `/mcp add rabbitmq`; credentials are asked for securely.
