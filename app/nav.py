# Copyright Greybard Diagnostic and Design. AGPL-3.0 with an attribution term: see NOTICE.
"""The top navigation: six sections, each with a row of tabs, chosen by the request's
blueprint (or endpoint, where one blueprint serves two tabs)."""

from flask import request

from app.auth.decorators import COST_ROLES

# (key, label, roles or None for everyone, [(tab label, endpoint, matches)]).
# A match with a dot is an endpoint, without one a blueprint; endpoints win.
SECTIONS = (
    ("dashboard", "Dashboard", None, [("Dashboard", "dashboard.index", ("dashboard",))]),
    ("work", "Work", None, [("Work orders", "work.index", ("work", "traces")),
                            ("Board", "work.board", ("work.board",)),
                            ("Dispatch", "work.dispatch", ("work.dispatch",
                                                           "work.appointment_edit")),
                            ("Estimates", "estimates.index", ("estimates",))]),
    ("customers", "Customers", None, [("Customers", "customers.index", ("customers",)),
                                      ("Assets", "assets.index", ("assets",))]),
    ("money", "Money", COST_ROLES, [
        ("Invoices", "billing.index", ("billing",)),
        ("Statements", "billing.statements", ("billing.statements",)),
        ("Payments", "billing.payment_list", (
            "billing.payment_list", "billing.payment", "billing.receipt_pdf", "billing.reverse",
            "billing.refund_payment", "billing.apply_payment", "billing.customer_payment")),
        ("Books", "books.index", ("books",)),
        ("Bank", "bank.index", ("bank",)),
        ("Reports", "reports.index", ("reports",))]),
    ("parts", "Parts", None, [("Parts", "parts.index", ("parts",)),
                              ("Links", "partlinks.index", ("partlinks",)),
                              ("Buying", "purchasing.index", ("purchasing",)),
                              ("Price book", "pricebook.index", ("pricebook",))]),
    ("settings", "Settings", ("owner",), [("Settings", "settings.index", ("settings",))]),
)


# Tabs only the desktop sidebar shows: phones keep the grouped list and get a day agenda
# at these addresses, but no tab for them.
DESK_ONLY = frozenset({"work.board", "work.dispatch"})


def current(role):
    """{"sections": [(label, endpoint, active)], "tabs": [(label, endpoint, active, desk)]}:
    the sections this role sees, and the tabs of the one this page is in (when it has more
    than one); `desk` marks a tab for the desktop sidebar only."""
    endpoint, blueprint = request.endpoint or "", request.blueprint or ""
    visible = [s for s in SECTIONS if s[2] is None or role in s[2]]
    here = None
    for match in (endpoint, blueprint):
        for key, _, _, tabs in visible:
            for label, _, matches in tabs:
                if match in matches:
                    here = here or (key, label)
    sections = [(label, tabs[0][1], here is not None and key == here[0])
                for key, label, _, tabs in visible]
    tabs = []
    if here is not None:
        section_tabs = next(tabs for key, _, _, tabs in visible if key == here[0])
        if len(section_tabs) > 1:
            tabs = [(label, ep, label == here[1], ep in DESK_ONLY)
                    for label, ep, _ in section_tabs]
    return {"sections": sections, "tabs": tabs}


# The desktop command bar's actions (Ctrl K), by who may use them.
EDIT = ("owner", "tech")
COMMANDS = (
    ("Dashboard", "dashboard.index", None, "g d"),
    ("Work orders", "work.index", None, "g w"),
    ("Work board", "work.board", None, "g o"),
    ("Dispatch calendar", "work.dispatch", None, "g l"),
    ("New work order", "work.new", EDIT, "n"),
    ("Estimates", "estimates.index", None, "g e"),
    ("New estimate", "estimates.new", EDIT, None),
    ("Customers", "customers.index", None, "g c"),
    ("New customer", "customers.new", EDIT, None),
    ("Assets", "assets.index", None, "g a"),
    ("Invoices", "billing.index", COST_ROLES, "g i"),
    ("Invoice ready work", "billing.bulk", ("owner",), None),
    ("Statements", "billing.statements", COST_ROLES, None),
    ("Payments", "billing.payment_list", COST_ROLES, None),
    ("Bank", "bank.index", COST_ROLES, None),
    ("Books", "books.index", COST_ROLES, "g b"),
    ("Add an expense", "books.expense_new", ("owner",), None),
    ("Log a trip", "books.trip_new", ("owner",), None),
    ("Reports", "reports.index", COST_ROLES, "g r"),
    ("For an accountant", "reports.accountant", COST_ROLES, None),
    ("Parts", "parts.index", None, "g p"),
    ("Add a part", "parts.new", EDIT, None),
    ("Shopping list", "purchasing.index", None, "g s"),
    ("Purchase orders", "purchasing.orders", None, None),
    ("Parts links", "partlinks.index", None, None),
    ("Price book", "pricebook.index", None, None),
    ("Settings", "settings.index", ("owner",), None),
    ("Devices (GATBOX)", "settings.devices", ("owner",), None),
    ("My account", "auth.account", None, None),
)


def commands(role):
    from flask import url_for
    return [{"label": label, "url": url_for(endpoint), "keys": keys or ""}
            for label, endpoint, roles, keys in COMMANDS if roles is None or role in roles]
