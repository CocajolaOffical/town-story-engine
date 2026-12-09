"""Finance maths used by scripts. Every number a finance video shows comes from here, so it can be checked.

A script declares calculations by name:
    "calcs": {"k1": {"fn": "fv_monthly", "args": {"pmt": 200, "annual_rate": 0.06, "years": 40}}}
and links the numbers it says or shows to them:
    "numbers": [{"say": "$398,000", "calc": "k1", "round": 1000}]
`python docu/run.py check` recomputes each calc and refuses the script if a number doesn't match.

All rates are yearly decimals (0.06 = 6 %). Results are in the same currency as the inputs, before fees and
taxes unless the function says otherwise. State the assumptions in the script ("assumptions").
"""
import json
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def fv_monthly(pmt, annual_rate, years, timing="end"):
    """Future value of a fixed monthly deposit, compounded monthly. timing 'start' = deposit at the start of
    each month (one more month of growth on each deposit)."""
    n = int(round(years * 12))
    r = annual_rate / 12.0
    if r == 0:
        v = pmt * n
    else:
        v = pmt * ((1 + r) ** n - 1) / r
    return v * (1 + r) if timing == "start" else v


def fv_lump(pv, annual_rate, years, per_year=1):
    """Future value of one amount invested now, compounded per_year times a year."""
    return pv * (1 + annual_rate / per_year) ** (per_year * years)


def contributed(pmt, years):
    """Money put in: monthly deposit x months."""
    return pmt * int(round(years * 12))


def growth_monthly(pmt, annual_rate, years, timing="end"):
    """The part of fv_monthly that is growth (not deposits)."""
    return fv_monthly(pmt, annual_rate, years, timing) - contributed(pmt, years)


def growth_in_year(pmt, annual_rate, year, timing="end"):
    """Growth earned during one year (not counting that year's deposits)."""
    return fv_monthly(pmt, annual_rate, year, timing) - fv_monthly(pmt, annual_rate, year - 1, timing) - 12 * pmt


def growth_passes_deposits(pmt, annual_rate, max_years=100, timing="end"):
    """First whole year in which the total growth is larger than the total deposits."""
    for y in range(1, max_years + 1):
        if growth_monthly(pmt, annual_rate, y, timing) > contributed(pmt, y):
            return y
    return float("inf")


def real_value(amount, inflation, years):
    """What `amount` in `years` is worth in today's money at a steady yearly inflation."""
    return amount / (1 + inflation) ** years


def years_to_double(annual_rate, per_year=1):
    """Exact doubling time in years."""
    return math.log(2) / (per_year * math.log(1 + annual_rate / per_year))


def rule_of_72(annual_rate):
    """The quick estimate (72 / rate in %)."""
    return 72.0 / (annual_rate * 100)


def schedule_monthly(pmt, annual_rate, years, timing="end"):
    """Year by year: [(year, contributed, value)], year 0..years. For growth charts."""
    return [(y, contributed(pmt, y), fv_monthly(pmt, annual_rate, y, timing)) for y in range(int(years) + 1)]


def loan_payment(principal, annual_rate, years):
    """Monthly payment of an amortized loan (fixed rate, monthly payments)."""
    n = int(round(years * 12))
    r = annual_rate / 12.0
    return principal / n if r == 0 else principal * r / (1 - (1 + r) ** -n)


def months_to_payoff(balance, annual_rate, payment):
    """Months to pay off a balance with a fixed monthly payment (inf if the payment never covers the interest)."""
    r = annual_rate / 12.0
    if payment <= balance * r:
        return float("inf")
    if r == 0:
        return math.ceil(balance / payment)
    return math.ceil(-math.log(1 - balance * r / payment) / math.log(1 + r))


def canada():
    """Canadian rule data with its sources (docu/data/canada.json)."""
    with open(os.path.join(HERE, "data", "canada.json"), encoding="utf8") as f:
        return json.load(f)


def tfsa_limit(year):
    lim = canada()["tfsa"]["annual_limits"]
    if str(year) not in lim:
        raise KeyError("no TFSA limit for %s in docu/data/canada.json (check canada.ca and add it)" % year)
    return lim[str(year)]


def tfsa_room(eligible_from, year):
    """Total TFSA room for someone eligible (18+, resident, with a SIN) every year from `eligible_from` (not before
    2009) to `year`, who never contributed. Real room also adds back withdrawals the next year (CRA rule)."""
    return sum(tfsa_limit(y) for y in range(max(2009, eligible_from), year + 1))


def tfsa_next_room(unused, withdrawals, year):
    """Room on January 1 of `year`: unused room at the end of last year + last year's withdrawals + this year's limit
    (CRA "How your room is calculated"), before any contribution this year."""
    return unused + withdrawals + tfsa_limit(year)


def tfsa_excess_tax(excess, months, rate_per_month=0.01):
    """CRA tax on an over-contribution: 1% of the highest excess for each month it stays (simplified: same excess
    every month, no other tax consequences)."""
    return excess * rate_per_month * months


FUNCS = {f.__name__: f for f in (fv_monthly, fv_lump, contributed, growth_monthly, growth_in_year,
                                 growth_passes_deposits, real_value, years_to_double,
                                 rule_of_72, loan_payment, months_to_payoff, tfsa_limit, tfsa_room,
                                 tfsa_next_room, tfsa_excess_tax)}


def run(calc):
    """calc = {"fn": name, "args": {...}} -> number."""
    fn = FUNCS.get(calc.get("fn"))
    if fn is None:
        raise ValueError("unknown calculation %r (known: %s)" % (calc.get("fn"), ", ".join(sorted(FUNCS))))
    return fn(**calc.get("args", {}))


def parse_amount(text):
    """'$398,000' / '398 000 $' / '6%' / '1.5 million' -> float (percent as a decimal fraction of 100: 6% -> 6)."""
    t = text.lower().replace(" ", " ").replace("$", "").replace("%", "").strip()
    mult = 1.0
    for word, m in (("million", 1e6), ("thousand", 1e3), ("billion", 1e9), ("k", 1e3)):
        if t.endswith(word):
            mult, t = m, t[: -len(word)].strip()
            break
    t = t.replace(" ", "")
    if t.count(",") == 1 and len(t.split(",")[1]) in (1, 2) and "." not in t:   # French decimal comma: 6,5
        t = t.replace(",", ".")
    t = t.replace(",", "")
    return float(t) * mult


def check_number(num, calcs):
    """num = {"say": "$398,000", "calc": "k1", "round": 1000, "scale": 1} -> (ok, expected, said)."""
    value = run(calcs[num["calc"]]) * num.get("scale", 1)
    step = num.get("round", 1)
    expected = round(value / step) * step
    said = parse_amount(num["say"])
    tol = num.get("tolerance", step / 2.0 + 1e-6)
    return abs(said - value) <= tol or abs(said - expected) < 1e-6, value, said


def fmt_amount(value, step=1, unit="$", lang="en"):
    """398298.3 -> '$398,298' (en) / '398 298 $' (fr). step: round to this (1000 -> '$398,000'); unit '%' or ''."""
    v = round(value / step) * step
    dec = 0 if step >= 1 else len(("%f" % step).rstrip("0").split(".")[1])
    s = "{:,.{d}f}".format(v, d=dec)
    if lang == "fr":
        s = s.replace(",", " ").replace(".", ",")
        return s + (" $" if unit == "$" else " %" if unit == "%" else ("" if not unit else " " + unit))
    return ("$" + s) if unit == "$" else s + unit
