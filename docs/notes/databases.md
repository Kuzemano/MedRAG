database/
│
├── config/
│   ├── settings.py
│   └── environments.py
│
├── connections/
│   ├── postgres.py
│   └── sqlite.py
│
├── synchronization/
│   ├── pull_authoritative.py
│   ├── pull_sandbox.py
│   ├── push_sandbox.py
│   ├── change_detection.py
│   └── conflict_resolution.py
│
├── sandbox/
│   ├── factory.py
│   ├── snapshots.py
│   └── registry.py
│
├── migrations/
│
└── models/



Hosted infrastructure
Authoritative PostgreSQL
Canonical

Developer 1 PostgreSQL

Owned by you

Developer 2 PostgreSQL

Owned by teammate



Local infrastructure (both developers)
Production SQLite

Authoritative snapshot

Updater SQLite

Integration, synchronization and validation

EXP 01

EXP 02

EXP N


Versioned change sets + FAISS indexes

Published and reproducible experimental artifacts






rag_project/
│
├── storage/
│   │
│   ├── production/
│   │   └── production.db
│   │
│   ├── updater/
│   │   └── updater.db
│   │
│   ├── sandboxes/
│   │   ├── experiment_001/
│   │   │   └── database.db
│   │   ├── experiment_002/
│   │   │   └── database.db
│   │   └── experiment_003/
│   │       └── database.db
│   │
│   └── change_sets/
│       ├── published/
│       ├── imported/
│       └── pending/
│
└── database/
    ├── synchronization/
    ├── sandbox/
    └── repositories/