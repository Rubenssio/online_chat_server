"""Locks on users and pairs of users, shared by rooms, contacts and dialogs (3.6)."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User


async def hold_users(db: AsyncSession, *user_ids: int) -> bool:
    """Lock these user rows `FOR KEY SHARE` until the transaction ends; False if any of them is gone.

    Call it before inserting rows that refer to another user. An account deletion that started first has
    the row locked `FOR UPDATE`, so this waits for it and then sees the row gone; one that starts later waits
    for this transaction, and its cascades then remove what was inserted. Either way the insert never fails
    on a foreign key. Rows are locked in id order, like everything else that locks users.
    """
    wanted = sorted(set(user_ids))
    stmt = select(User.id).where(User.id.in_(wanted)).order_by(User.id)
    found = list(await db.scalars(stmt.with_for_update(read=True, key_share=True)))
    return len(found) == len(wanted)


def ordered(x: int, y: int) -> tuple[int, int]:
    return (x, y) if x < y else (y, x)


async def lock_pair(db: AsyncSession, x: int, y: int, *, shared: bool = False) -> None:
    """Advisory lock on the pair {x, y} until the transaction ends. A hash collision only serializes more."""
    a, b = ordered(x, y)
    key = func.hashtextextended(f"pair:{a}:{b}", 0)
    lock = func.pg_advisory_xact_lock_shared if shared else func.pg_advisory_xact_lock
    await db.execute(select(lock(key)))
