"""Shared display strings for the brief, Markdown and browser."""


def quantity(n, noun):
    return f"{n} {noun}" + ("" if n == 1 else "s")


def percent(value):
    return "Unavailable" if value is None else f"{value:g}%"


def money(amount, currency):
    symbol = {"USD": "$", "GBP": "£", "INR": "₹", "EUR": "€"}.get(currency, (currency or "?") + " ")
    whole, fraction = f"{amount:,.2f}".split(".")
    if currency == "INR":
        digits = whole.replace(",", "")
        groups = [digits[-3:]]
        digits = digits[:-3]
        while digits:
            groups.insert(0, digits[-2:])
            digits = digits[:-2]
        whole = ",".join(groups)
    return symbol + whole + ("." + fraction if fraction != "00" else "")


def pay_range(low, high, currency, period):
    if low == high:
        amount = money(low, currency)
    elif low is None:
        amount = "up to " + money(high, currency)
    elif high is None:
        amount = "from " + money(low, currency)
    else:
        amount = f"{money(low, currency)}–{money(high, currency)}"
    return f"{amount} per {period}" if period else f"{amount} (period unknown)"
