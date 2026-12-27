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
    for name in ("status", "cancel", "resolve", "approve"):
        command = commands.add_parser(name)
        command.add_argument("request_id")
        if name == "approve":
            command.add_argument("--backend", choices=("simulator", "livekit"), default="simulator")
    args = parser.parse_args()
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
        print("Operation failed. Inspect the request state before retrying.", file=sys.stderr)
        return 1
    return 0
