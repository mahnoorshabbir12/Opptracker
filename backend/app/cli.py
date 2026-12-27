"""Owner CLI for account provisioning (never exposes password hashes)."""

import argparse

from app.bootstrap import assign_calendar, bootstrap_accounts, create_account, sync_demo_listings
from app.db import SessionLocal
from app.models import Profile, User


def main() -> None:
    parser = argparse.ArgumentParser(description="OppTracker owner account administration")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("bootstrap", help="Seed/update owner and demo accounts from env vars")
    sub.add_parser("list-accounts", help="List all accounts and calendar assignments")
    sub.add_parser("sync-demo", help="Refresh the demo listing copy from owner's public listings")

    p_create = sub.add_parser("create-account", help="Create a user account (owner only)")
    p_create.add_argument("--email", required=True)
    p_create.add_argument("--name", default="")
    p_create.add_argument("--password", required=True)
    p_create.add_argument("--role", default="user", choices=["user", "demo"])
    p_create.add_argument("--calendar-id", default=None)

    p_cal = sub.add_parser("assign-calendar", help="Assign a globally unique calendar ID")
    p_cal.add_argument("--user-id", required=True)
    p_cal.add_argument("--calendar-id", default=None)

    p_pwd = sub.add_parser("reset-password", help="Hash and store a new password")
    p_pwd.add_argument("--email", required=True)
    p_pwd.add_argument("--password", required=True)

    args = parser.parse_args()
    db = SessionLocal()
    try:
        if args.command == "bootstrap":
            print(bootstrap_accounts(db))
        elif args.command == "list-accounts":
            rows = (
                db.query(User, Profile)
                .outerjoin(Profile, Profile.user_id == User.id)
                .order_by(User.role, User.email)
                .all()
            )
            for user, profile in rows:
                print(
                    f"{user.role:5} active={str(user.is_active):5} "
                    f"id={user.id} email={user.email} "
                    f"calendar_id={profile.calendar_id if profile else None}"
                )
        elif args.command == "create-account":
            user = create_account(
                db,
                email=args.email,
                name=args.name,
                password=args.password,
                role=args.role,
                calendar_id=args.calendar_id,
            )
            print(f"Created {user.role} account {user.email} ({user.id})")
        elif args.command == "assign-calendar":
            profile = assign_calendar(db, args.user_id, args.calendar_id)
            print(f"Assigned calendar_id={profile.calendar_id} to user_id={profile.user_id}")
        elif args.command == "sync-demo":
            demo = db.query(User).filter(User.role == "demo").first()
            if demo is None:
                raise SystemExit("No demo account exists; run bootstrap first.")
            print(sync_demo_listings(db, demo))
        elif args.command == "reset-password":
            from app.auth import hash_password
            from datetime import datetime, timezone

            user = db.query(User).filter(User.email == args.email.strip().lower()).first()
            if user is None:
                raise SystemExit("Account not found.")
            if len(args.password) < 8:
                raise SystemExit("Password must be at least 8 characters.")
            user.password_hash = hash_password(args.password)
            user.session_valid_from = datetime.now(timezone.utc)
            db.commit()
            print(f"Password updated and sessions invalidated for {user.email}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
