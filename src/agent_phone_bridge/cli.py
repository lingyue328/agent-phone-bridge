"""Operator-facing commands for approving one call."""

import argparse
import asyncio
import json
import logging
import sys

from .control import Simulator, dispatch
from .queue import RequestError, local_queue


def run():
    parser = argparse.ArgumentParser(prog="agent-phone")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="stage a call without dialing")
    prepare.add_argument("request_id")
    prepare.add_argument("destination")
    prepare.add_argument("purpose")
    mac_commands = {
        "setup-mac": "install the pinned AI Caller Bluetooth runtime",
        "pair-mac": "pair an Android through matching Bluetooth codes",
        "check-mac": "check encrypted HFP and idle SIM state without dialing",
        "check-bailian": "check model authentication without sending audio or text",
    }
    for command_name, help_text in mac_commands.items():
        commands.add_parser(command_name, help=help_text)
    for name in ("status", "cancel", "resolve", "approve"):
        command = commands.add_parser(name)
        command.add_argument("request_id")
        if name == "approve":
            command.add_argument(
                "--backend", choices=("simulator", "livekit", "mac-bluetooth"), default="simulator"
            )
    args = parser.parse_args()
    if args.command == "setup-mac":
        from .mac_runtime import install

        return install()
    if args.command in ("pair-mac", "check-mac"):
        from .mac_bluetooth import check_hardware

        if args.command == "pair-mac" and not sys.stdin.isatty():
            raise RequestError("Use an interactive terminal to compare the Bluetooth pairing numbers.")
        logging.disable(logging.CRITICAL)
        return asyncio.run(check_hardware(pair=args.command == "pair-mac"))
    if args.command == "check-bailian":
        from .bailian import Bailian

        asyncio.run(Bailian.from_environment().check())
        return {"bailian": "speech_sockets_ready", "inference": "not_requested"}
    queue = local_queue()
    if args.command == "prepare":
        return queue.prepare(args.request_id, args.destination, args.purpose)
    if args.command == "status":
        return queue.status(args.request_id)
    if args.command == "cancel":
        return queue.cancel(args.request_id)
    if not sys.stdin.isatty():
        raise RequestError("Use an interactive operator terminal for this command.")
    if args.command == "resolve":
        if input("Confirm the call and worker have stopped. Type RESOLVE: ") != "RESOLVE":
            return {"state": "unchanged"}
        return queue.resolve(args.request_id)
    destination, purpose = queue.review(args.request_id)
    print(f"Backend: {args.backend}\nDestination: {destination}\nPurpose: {purpose}")
    if args.backend == "livekit":
        from .livekit import LiveKitDialer

        backend = LiveKitDialer.from_environment()
    elif args.backend == "mac-bluetooth":
        from .mac_bluetooth import MacBluetoothDialer

        backend = MacBluetoothDialer.from_environment()
    else:
        backend = Simulator()
    if input("Type CALL to proceed: ") != "CALL":
        return {"state": "unchanged"}
    logging.disable(logging.CRITICAL)
    return asyncio.run(dispatch(queue, args.request_id, backend))


def main():
    try:
        print(json.dumps(run(), ensure_ascii=False))
    except RequestError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        return 130
    except Exception:  # noqa: BLE001  Provider errors can include private connection details.
        message = {
            "check-bailian": "Model Studio check failed. Verify Beijing region, key and model access.",
            "check-mac": "HFP check failed. Verify the phone is in range and previously paired.",
            "pair-mac": "Pairing failed. Verify the Android Bluetooth screen and matching code.",
            "setup-mac": "Setup failed. Check the preceding installation output and retry.",
        }.get(
            sys.argv[1] if len(sys.argv) > 1 else "",
            "Operation failed. Inspect the request state before retrying.",
        )
        print(message, file=sys.stderr)
        return 1
    return 0
