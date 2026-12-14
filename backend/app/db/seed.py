from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings, validate_seed_admin_password
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.calendar import SystemSetting
from app.models.enums import UserRole
from app.models.user import User

DEFAULT_SYSTEM_SETTINGS: dict[str, dict] = {
    "leave_approval_authority": {"mode": "ADMIN_ONLY"},
    "past_leave_max_days": {"days": 7},
    "trainer_correction_days": {"days": 3},
    "default_weekly_offs": {"weekdays": [5, 6]},  # Python weekday(): 5=Saturday, 6=Sunday
    "pending_leave_reminder_hours": {"hours": 48},
    "email_notification_preferences": {
        "ACCOUNT_CREATED": True,
        "LEAVE_SUBMITTED": True,
        "LEAVE_DECISION": True,
        "LEAVE_REVOKED": True,
        "ATTENDANCE_CORRECTED": True,
        "BATCH_TRANSFER": True,
        "HOLIDAY_UPDATED": True,
        "PENDING_LEAVE_REMINDER": True,
        "PASSWORD_RESET": True,
    },
}


def seed_defaults(db: Session) -> None:
    settings = get_settings()

    admin = db.scalar(select(User).where(User.email == settings.SEED_ADMIN_EMAIL.lower()))
    if not admin:
        # Never create the first Admin with an empty, placeholder or built-in
        # development password: fail loudly instead of silently seeding one.
        password_problems = validate_seed_admin_password(
            settings.SEED_ADMIN_PASSWORD, production=settings.is_production
        )
        if password_problems:
            details = "\n".join(f"  - {problem}" for problem in password_problems)
            raise RuntimeError(
                "Refusing to create the seed Admin account:\n"
                f"{details}\n"
                "Set SEED_ADMIN_PASSWORD explicitly (for example in backend/.env) "
                "and re-run `python -m app.db.seed`."
            )
        admin = User(
            email=settings.SEED_ADMIN_EMAIL.lower(),
            username=settings.SEED_ADMIN_USERNAME,
            password_hash=hash_password(settings.SEED_ADMIN_PASSWORD),
            role=UserRole.ADMIN,
            is_active=True,
            must_change_password=False,
        )
        db.add(admin)
        db.flush()

    for key, val in DEFAULT_SYSTEM_SETTINGS.items():
        existing = db.scalar(select(SystemSetting).where(SystemSetting.key == key))
        if not existing:
            db.add(SystemSetting(key=key, value=val, updated_by=admin.id))

    db.commit()


if __name__ == "__main__":
    with SessionLocal() as db:
        seed_defaults(db)
        print("Seeded admin user and default system settings.")
