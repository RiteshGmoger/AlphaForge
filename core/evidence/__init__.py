"""Evidence packets and the checks that decide what a packet may claim (§9, `core.simulation`'s
pure sibling).

Nothing is re-exported here either, for the same reason as `core.simulation`: a flat import
graph is greppable, and §40's verification commands grep. Import the module you need.

    `redaction`         the single scrub/redact/fingerprint implementation (S-7)
    `packet_schema`     the `{schema, records}` decoder and the packet field table (S-9)
    `coverage_check`    the <60%-of-final-count rule as a computation (§9.9)
    `correlation_basis` daily-pnl or nothing (§9.2, `2.md:3077`)
    `record_sets`       the nineteen sets, fetched, with four-state availability (§9.1)
    `packet_builder`    one child plus its sets becomes one immutable hashed packet (§9.3)

Only `record_sets` touches the gateway. The other five are pure, which is what lets §24 step
11 rebuild a stored packet's hash at boot without a network, a clock, or a credential.
"""
