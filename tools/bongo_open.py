"""Shared interpretation of a dispatched chest request."""

DISPATCH_TIMEOUT = 4.0
IDLE_GRACE = 1.0
WAIT_NOTICE_AFTER = 15.0


def open_outcome(stats, state, instance, spent_before):
    if stats.get("exception"):
        return "exception"
    if not stats.get("clicked"):
        return "dispatching"
    target = next((s for s in state["shops"] if s["instance"] == instance), None)
    if target is None:
        return "changed"
    # The click marker only acknowledges OnClick, not the asynchronous purchase.
    if target["opening"] or target.get("waiting_for_server", False):
        return "waiting"
    return "success" if state["spent"] > spent_before else "unspent"
