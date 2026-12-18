def lookup(data, log):
    active = data["user"] == "demo-user"
    log("account_checked", active=active)
    return (200 if active else 403), {"active": active}
