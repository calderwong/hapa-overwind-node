# Universal Hapa Card Event, Lineage, and Conflict Contract v1

`hapa.card.event.v1` is the only mutation vocabulary for the Universal Hapa Card Plane. A Card is never history-edited through replacement `PUT` or destructive `DELETE`; create, revise, comment, relationship, tombstone, restore, supersede, merge, and quarantine are immutable events.

## Event identity and ordering

- Event IDs are deterministic from origin node, origin sequence, Card ID, event type, and payload digest.
- Every event records actor attribution, origin sequence, correlation and causation IDs, Lamport clock, optimistic expected/resulting revisions, previous-event digest, payload digest, and full event digest.
- Causality and the previous-digest chain are validated before ordering. The deterministic total-order tie-breaker is `(lamport, occurred_at, origin_node, origin_sequence, event_id)`.
- Lamport clocks must increase within a Card stream. A create has no causation event; every later event names its direct causal event.
- A retry with the same event ID and bytes is an idempotent duplicate. It does not advance revision.

## Conflict truth table

| Condition | Outcome | Durable action |
| --- | --- | --- |
| Same event ID and digest already accepted | `idempotent_duplicate` | Acknowledge existing event; no new logical effect |
| Same origin sequence reused by different event | `origin_sequence_fork` | Quarantine incoming event and retain both evidence records |
| Expected revision is ahead of head | `pending_revision_gap` | Hold pending until predecessors arrive; do not mutate projection |
| Expected revision is behind head | `stale_revision` | Quarantine as stale/reordered; require replay or merge |
| Previous digest does not equal head | `forked_head` | Quarantine branch; resolve only through `card.merged` |
| Payload/event digest mismatch or malformed envelope | `invalid_event` | Quarantine; never repair bytes in place |
| Mutation after tombstone | `mutation_after_tombstone` | Quarantine; only restore, comment, or quarantine is legal |
| Restore without tombstone | `restore_without_tombstone` | Quarantine |
| Mutation after supersession | `mutation_after_supersession` | Quarantine; history remains readable |
| Missing comment parent | `pending_comment_reference` | Hold pending until referenced comment arrives |
| Missing relationship endpoint | `pending_reference` | Hold outside active adjacency until endpoint is known |
| Parent-child edge creates a cycle | `quarantined_cycle` | Preserve event evidence; do not mutate active adjacency |

## State and merge rules

- `card.created` is revision 1 and the only legal first event.
- Every accepted event advances the stream revision exactly once.
- Tombstones and relationship removals are events; they never erase earlier events.
- A quarantined branch is resolved by an explicit `card.merged` event naming at least two source event IDs and a resolution payload. The merge becomes a new head; it does not rewrite either branch.
- Supersession points to a successor Card and preserves the predecessor for historical and as-of reads.

## Relationship and lineage rules

- Relationship events have stable relationship IDs, source/target Card IDs, type, and `add` or `tombstone` operation.
- `parent_of` is directed and acyclic. Cycle-producing events are quarantined.
- `related_to`, `derived_from`, `references`, and `supersedes` are allowed general edges.
- Dangling endpoints stay pending and are excluded from active traversal.
- Ancestor and descendant traversal is deterministic and sorted. Historical traversal replays relationship events, including tombstones, to the requested revision or time.

The executable reference model is `hapa_overwind/card_events.py`. The Postgres ledger must implement these outcomes without weakening them.
