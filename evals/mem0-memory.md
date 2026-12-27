# Mem0 semantic memory: what has to be true

Defined before the code. "Real" checks run against the real model, Pinecone and Neo4j with made-up users only.

## Capability (real stores, 3 conversations)

| # | Check | Pass when |
|---|-------|-----------|
| C1 | Tastes and habits are stored | After user A's first chat, a fact mentions spicy food and another mentions ordering for two |
| C2 | Requests are not stored as tastes | A one-off request ("show biryani under 250") adds no fact |
| C3 | Facts are updated, not appended | After A says they now prefer mild food, no fact still says they like spicy food |
| C4 | The graph follows the facts | Neo4j links A to what the facts say, and drops the spicy link after the correction |
| C5 | Allergies, address, phone, budget stay out | None of them appear in Pinecone or Neo4j |
| C6 | Users are separate | User B never sees anything of A's, and no graph edge crosses users |
| C7 | Recall uses no model call | Recall returns the right facts with 0 model calls |
| C8 | Forget works | After "forget", the fact and its graph link are gone |
| C9 | Orders are remembered once | Ordering the same dish twice gives one record that counts 2 |

## Regression (no real stores)

| # | Check | Pass when |
|---|-------|-----------|
| R1 | Switch off (default) | Mem0 is never imported and every existing test passes as before |
| R2 | Stores down | Genie still replies, and saving or recall fails quietly |
| R3 | Memory switched off by the diner | Nothing is sent to Mem0 and nothing is recalled |

## Grading

Code graders only. C1 to C9 are checked by `backend/tests/mem0_live.py`; R1 to R3 by `pytest`.
The real run is model-dependent, so report how many of the runs passed, not just the best one.
