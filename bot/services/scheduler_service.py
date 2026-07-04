"""(future) APScheduler job create/cancel for dose reminders.

Not implemented in Phase 0 — see Phase 3 in the bootstrap plan. Note: APScheduler's
SQLAlchemyJobStore is sync-only and will need its own plain `sqlite:///` URL distinct
from the async app engine in `db/session.py`.
"""
