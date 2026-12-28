"""Run with the operator connection. No HTTP route imports this module."""

import argparse
from uuid import UUID

from pydantic import ValidationError

from app.db.database import Session
from app.services.role_bootstrap import ReviewRequired, prepare


def main():
    parser = argparse.ArgumentParser(
        description="Review and stage the initial roles by internal account UUID."
    )
    parser.add_argument("--owner", required=True, type=UUID)
    parser.add_argument("--moderator", action="append", type=UUID, default=[])
    parser.add_argument("--auditor", action="append", type=UUID, default=[])
    parser.add_argument("--reason", required=True)
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Explicit first setup with no legacy grants",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit the reviewed plan. Default is preview",
    )
    parser.add_argument(
        "--activate",
        action="store_true",
        help="With --apply, recheck a staged plan and retire legacy grants",
    )
    args = parser.parse_args()
    if args.activate and not args.apply:
        parser.error("Activation requires --apply")
    try:
        with Session.begin() as db:
            result = prepare(
                db,
                args.owner,
                moderators=args.moderator,
                auditors=args.auditor,
                reason=args.reason,
                fresh=args.fresh,
                apply=args.apply,
                activate=args.activate,
            )
    except ReviewRequired as exc:
        parser.error(str(exc))
    except ValidationError:
        parser.error("Supply a nonblank reason of up to 500 characters")
    print(result)


if __name__ == "__main__":
    main()
