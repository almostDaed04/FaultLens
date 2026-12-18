"""Small in-memory payment ledger. No money or external APIs are involved."""

import time


def charge(data, ledger, log):
    if data["delayed"]:
        time.sleep(0.12)
    key = data["key"]
    if key in ledger:
        log("payment_reused", charge=ledger[key])
        return 200, {"charge_id": ledger[key]}

    charge_id = f"ch_{len(ledger) + 1}"
    ledger[key] = charge_id
    log("payment_created", charge=charge_id, key=key)
    return 200, {"charge_id": charge_id}
