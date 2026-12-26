import argparse

from app.services.admin_service import change_admin

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["grant", "revoke"])
    parser.add_argument("clerk_subject")
    args = parser.parse_args()
    change_admin(args.clerk_subject, args.action == "grant")
