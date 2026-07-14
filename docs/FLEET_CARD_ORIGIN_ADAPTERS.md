# Fleet Card Origin Adapters

Overwind converts mutable Anvil, Lore, and Second Brain source views into immutable Universal Hapa Card event streams without writing the owning databases. Each origin has its own SQLite/WAL spool, origin sequence, digest chain, durable acknowledgement cursor, and explicit capability profile.

The live July 11, 2026 genesis contains:

| Origin | Source records | Profile |
| --- | ---: | --- |
| `hapa-anvil-node` | 10 | create/revise/tombstone snapshot adapter |
| `hapa-lore-node` | 21 | create/revise/tombstone snapshot adapter |
| `hapa-second-brain` | 7,428 | 7,268 turn Cards + 160 wisdom Cards, private |
| `hapa-second-brain-agent-notes` | 45 | attributed private agent-note Cards |
| `hapa-worldbuilding-wiki` | content corpus | read-only content projection; not Card history |
| `hapa-agent-registry-node` | identity registry | read-only registry projection; not Card history |

The narrower profiles are deliberate. A source that has no native comment/relationship operation log does not claim those operations. Wiki Markdown and agent registry identities do not receive fabricated Universal Card histories.

Run reconciliation only:

```bash
python3 scripts/sync_fleet_card_origins.py
```

Reconcile and drain durable events:

```bash
python3 scripts/sync_fleet_card_origins.py --upload
```

Second Brain remains authoritative for private raw turns, turn Cards, wisdom Cards, agent attribution, and result lineage. Replacing or deleting a derived Second Brain row now causes an append-only revision or tombstone in Overwind on the next reconciliation; it never erases earlier Card history. Wiki and normal Second Brain compact mirrors remain rebuildable subscribers and are not treated as event ledgers.

Profile details live in `config/fleet-card-origin-profiles.json`. Runtime spools live outside Git under `~/.hapa-overwind/fleet-origins/`.
