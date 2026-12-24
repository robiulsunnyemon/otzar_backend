from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.system_setting import SystemSetting

IS_MODEL_ACTIVE_KEY = "is_model_active"


async def get_is_model_active(session: AsyncSession) -> bool:
    row = await session.get(SystemSetting, IS_MODEL_ACTIVE_KEY)
    if row is None:
        return False
    return row.value.strip().lower() in {"1", "true", "yes", "on"}


async def set_is_model_active(session: AsyncSession, is_active: bool) -> bool:
    row = await session.get(SystemSetting, IS_MODEL_ACTIVE_KEY)
    value = "true" if is_active else "false"
    if row is None:
        session.add(SystemSetting(key=IS_MODEL_ACTIVE_KEY, value=value))
    else:
        row.value = value
        session.add(row)
    await session.commit()
    return is_active
