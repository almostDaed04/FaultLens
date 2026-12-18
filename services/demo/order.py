"""Checkout orchestration. The HTTP client propagates the current trace."""

import socket


def checkout(data, post, log):
    status, account = post("user", data)
    if status != 200 or not account["active"]:
        log("account_rejected")
        return 403, {"error": "account_rejected"}

    ids = []
    for _ in range(data["attempts"]):
        try:
            status, payment = post("payment", data, timeout=1.0)
        except socket.timeout:
            log("payment_timeout")
            return 504, {"error": "payment_timeout"}
        if status != 200 or "charge_id" not in payment:
            log("invalid_payment_response", fields=sorted(payment))
            return 500, {"error": "invalid_payment_response"}
        ids.append(payment["charge_id"])

    if len(set(ids)) > 1:
        log("duplicate_charge", charges=ids)
        return 409, {"error": "duplicate_charge"}
    log("checkout_completed", charges=ids)
    return 200, {"charges": ids}
