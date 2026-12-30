import argparse
import asyncio
import getpass
import logging

from . import service


async def login():
    cfg = service.config()
    if not cfg:
        print("Create an app at https://my.telegram.org (API development tools) first.")
        cfg = {"api_id": int(input("api_id: ")),
               "api_hash": getpass.getpass("api_hash (hidden): ").strip()}
    attempt = service.Login(cfg["api_id"], cfg["api_hash"])
    if not await attempt.send_code(input("Phone, with country code: ")):
        if not await attempt.enter_code(input("Code Telegram sent you: ")):
            await attempt.enter_password(getpass.getpass("Two-step password (hidden): "))
    existed = await attempt.finish()
    print("Reconnected to your existing storage." if existed else "Created your storage channel.")
    print("Signed in. Now run: python -m tgdrive mount")


def mount(letter, demo):
    service.load_fuse()
    if letter not in service.free_letters():
        raise service.SetupError(f"{letter}: is already in use. Pick another with --drive.")
    session = service.Session(demo)
    try:
        print(f"Mounting at {letter}:  Press Ctrl+C to unmount.")
        session.serve(letter)
        if session.store.pending():
            print("Finishing uploads. Ctrl+C leaves them for the next mount.")
            session.store.drain()
    except KeyboardInterrupt:
        pass
    finally:
        session.close()


def main():
    p = argparse.ArgumentParser(prog="tgdrive")
    sub = p.add_subparsers(dest="cmd")
    a = sub.add_parser("app", help="open the app window (default)")
    a.add_argument("--demo", action="store_true")
    a.add_argument("--background", action="store_true", help="start in the tray and connect")
    sub.add_parser("login", help="sign in and create the storage channel")
    m = sub.add_parser("mount", help="show the channel as a drive")
    m.add_argument("--drive", default="T", help="drive letter (default T)")
    m.add_argument("--demo", action="store_true",
                   help="use a local folder instead of Telegram")
    args = p.parse_args()
    if args.cmd in (None, "app"):
        from .app import main as app
        return app()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        if args.cmd == "login":
            asyncio.run(login())
        else:
            mount(args.drive.rstrip(":").upper(), args.demo)
    except (service.SetupError, PermissionError) as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main()
