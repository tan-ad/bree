#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def utc_now_iso_z() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def post_json(url: str, payload: dict[str, str]) -> tuple[int, dict]:
    body = json.dumps(payload).encode("utf-8")
    request = Request(
        url=url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            response_body = response.read().decode("utf-8")
            return response.status, json.loads(response_body)
    except HTTPError as error:
        error_body = error.read().decode("utf-8")
        try:
            parsed_error = json.loads(error_body)
        except json.JSONDecodeError:
            parsed_error = {"detail": error_body}
        return error.code, parsed_error
    except URLError as error:
        return 0, {"detail": f"connection error: {error}"}


def send_webhook(
    base_url: str,
    application_id: str,
    transaction_id: str,
    status: str,
) -> None:
    payload = {
        "application_id": application_id,
        "transaction_id": transaction_id,
        "status": status,
        "timestamp": utc_now_iso_z(),
    }
    status_code, response_body = post_json(
        f"{base_url.rstrip('/')}/webhook/disbursement", payload
    )
    print(
        json.dumps(
            {
                "request": payload,
                "response_status": status_code,
                "response_body": response_body,
            },
            indent=2,
            sort_keys=True,
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulate disbursement webhooks")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--application-id", required=True)
    parser.add_argument("--mode", choices=["success", "failure", "replay", "all"], default="all")
    parser.add_argument("--transaction-id", default="txn_simulator")
    args = parser.parse_args()

    if args.mode in {"success", "all"}:
        send_webhook(
            args.base_url,
            args.application_id,
            f"{args.transaction_id}_success",
            "success",
        )
    if args.mode in {"failure", "all"}:
        send_webhook(
            args.base_url,
            args.application_id,
            f"{args.transaction_id}_failed",
            "failed",
        )
    if args.mode in {"replay", "all"}:
        replay_id = f"{args.transaction_id}_replay"
        send_webhook(args.base_url, args.application_id, replay_id, "success")
        send_webhook(args.base_url, args.application_id, replay_id, "success")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
