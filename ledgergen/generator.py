"""Build the synthetic ledger in memory.

Noise is generated under caps that make an oracle hit impossible by
construction. Planted cases then add exactly the patterns in the spec, and the
oracles in ``oracles.py`` verify the result before anything is written.
"""

import calendar
import datetime

from . import oracles
from .rng import Rng

GENERATOR_VERSION = "1.0.0"
DEFAULT_AS_OF = "2026-11-01"

HOUR = 3600
DAY = 86400

N_NOISE_CUSTOMERS = 200
N_NOISE_BUSINESS = 20
N_NOISE_ACCOUNTS = 300
N_NOISE_INTERNAL = 40
N_NOISE_ALERTS = 40
N_SANCTIONS = 25
N_EMPLOYERS = 40
N_MERCHANTS = 120
N_PEOPLE = 130
N_COMPANIES = 110

_SYL = ["ka", "vo", "ren", "mil", "tor", "an", "del", "sa", "ur", "bel", "fi", "kon",
        "zel", "mar", "pen", "lu", "quo", "ri", "sev", "thal"]
_SYL_SANCTIONS = ["xa", "zhi", "vek", "dru", "yor", "kha", "tev", "omi", "bru", "zan",
                  "qel", "hov"]
_EMPLOYER_SUFFIX = ["Logistics", "Systems", "Holdings", "Partners", "Industries", "Studios"]
_MERCHANT_SUFFIX = ["Market", "Cafe", "Pharmacy", "Hardware", "Books", "Fuel", "Bakery", "Foods"]
_COMPANY_SUFFIX = ["Trading", "Supply", "Consulting", "Imports", "Works", "Services"]

MEMO_OUT = ["groceries", "fuel", "utilities", "subscription", "dining", "pharmacy",
            "transport", "online order"]
MEMO_PAYROLL = ["payroll", "salary credit", "wages"]
MEMO_CASH = ["cash deposit", "branch deposit"]
MEMO_WIRE = ["invoice payment", "supplier payment", "consulting fee", "services"]
MEMO_ATM = ["atm withdrawal"]
MEMO_TRANSFER = ["transfer", "family transfer", "shared costs"]

SCENARIO_ORDER = (
    "structuring", "structuring", "structuring", "fan_in", "fan_out", "rapid_movement",
    "cycle", "mule_like", "sanctions_hit", "lookalike_cash_business", "lookalike_exact_10000",
    "lookalike_sanctions_decoy", "lookalike_salary", "r5_boundary_met", "r5_boundary_below",
)
SAR_STATES = ("filed", "not_filed", "undecided")


class GenerationError(Exception):
    pass


class Cust:
    __slots__ = ("kind", "accts", "id")

    def __init__(self, kind):
        self.kind = kind
        self.accts = []
        self.id = None


class Acct:
    __slots__ = ("cust", "kind", "opened", "id")

    def __init__(self, cust, kind, opened):
        self.cust = cust
        self.kind = kind
        self.opened = opened
        self.id = None


class CP:
    __slots__ = ("name", "kind", "id")

    def __init__(self, name, kind):
        self.name = name
        self.kind = kind
        self.id = None


class Txn:
    __slots__ = ("seq", "t", "acct", "direction", "channel", "amount", "cp", "cp_acct",
                 "xfer", "memo", "id")

    def __init__(self, seq, t, acct, direction, channel, amount, cp, cp_acct, xfer, memo):
        self.seq = seq
        self.t = t
        self.acct = acct
        self.direction = direction
        self.channel = channel
        self.amount = amount
        self.cp = cp
        self.cp_acct = cp_acct
        self.xfer = xfer
        self.memo = memo
        self.id = None


def _fmt(prefix, number, width):
    if number >= 10 ** width:
        raise GenerationError("identifier overflow for prefix " + prefix)
    return "%s%0*d" % (prefix, width, number)


def _iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _day_of(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).date()


def _word(rng, syllables=_SYL):
    count = rng.randint(2, 3)
    return "".join(rng.pick(syllables) for _ in range(count)).capitalize()


def _unique(taken, make):
    while True:
        name = make()
        if name not in taken:
            taken.add(name)
            return name


def _spaced(times, t, gap):
    return all(abs(t - other) >= gap for other in times)


class Builder:
    def __init__(self, seed, as_of):
        self.rng = Rng(seed)
        self.as_of = as_of
        start = as_of - datetime.timedelta(days=89)
        self.ps = calendar.timegm(start.timetuple())
        self.pe = calendar.timegm(as_of.timetuple()) + DAY - 1
        self.txns = []
        self.custs = []
        self.accts = []
        self.cps = []
        self.xfer_count = 0
        self.sanctions = []
        self.noise = []
        self.state = {}
        self.cases = []

    # ---- entities -------------------------------------------------------

    def make_pools(self):
        rng = self.rng
        taken = set()
        for _ in range(N_SANCTIONS):
            self.sanctions.append(_unique(
                taken, lambda: _word(rng, _SYL_SANCTIONS) + " " + _word(rng, _SYL_SANCTIONS)))

        def pool(kind, count, namer):
            items = []
            for _ in range(count):
                cp = CP(_unique(taken, namer), kind)
                self.cps.append(cp)
                items.append(cp)
            return items

        self.employers = pool("employer", N_EMPLOYERS,
                              lambda: _word(rng) + " " + rng.pick(_EMPLOYER_SUFFIX))
        self.merchants = pool("merchant", N_MERCHANTS,
                              lambda: _word(rng) + " " + rng.pick(_MERCHANT_SUFFIX))
        self.people = pool("person", N_PEOPLE, lambda: _word(rng) + " " + _word(rng))
        self.companies = pool("company", N_COMPANIES,
                              lambda: _word(rng) + " " + rng.pick(_COMPANY_SUFFIX))
        self.taken_names = taken

    def draw(self, pool, count):
        items = list(pool)
        self.rng.shuffle(items)
        return items[:count]

    def new_cust(self, kind):
        cust = Cust(kind)
        self.custs.append(cust)
        return cust

    def new_acct(self, cust, kind, opened):
        acct = Acct(cust, kind, opened)
        self.accts.append(acct)
        cust.accts.append(acct)
        return acct

    def _old_date(self):
        return self.as_of - datetime.timedelta(days=self.rng.randint(130, 1600))

    def make_noise_accounts(self):
        rng = self.rng
        custs = [self.new_cust("business" if i < N_NOISE_BUSINESS else "individual")
                 for i in range(N_NOISE_CUSTOMERS)]
        for i in range(N_NOISE_ACCOUNTS):
            cust = custs[i] if i < len(custs) else rng.pick(custs)
            kind = "business_checking" if cust.kind == "business" else rng.pick(["checking", "savings"])
            acct = self.new_acct(cust, kind, self._old_date())
            self.noise.append(acct)
            self.state[acct] = {"outs": [], "rec_outs": [], "nc_ins": []}

    def new_planted_acct(self, kind="individual"):
        cust = self.new_cust(kind)
        acct_kind = "business_checking" if kind == "business" else self.rng.pick(["checking", "savings"])
        return self.new_acct(cust, acct_kind, self._old_date())

    # ---- transactions ---------------------------------------------------

    def add_txn(self, acct, t, direction, channel, amount, cp=None, cp_acct=None,
                xfer=None, memo=""):
        if not isinstance(amount, int) or amount <= 0:
            raise GenerationError("amount must be a positive integer number of cents")
        if not self.ps <= t <= self.pe:
            raise GenerationError("timestamp outside the generated period")
        txn = Txn(len(self.txns), t, acct, direction, channel, amount, cp, cp_acct, xfer, memo)
        self.txns.append(txn)
        return txn

    def add_internal(self, src, dst, t, amount, memo):
        self.xfer_count += 1
        xfer = self.xfer_count
        out = self.add_txn(src, t, "out", "internal", amount, cp_acct=dst, xfer=xfer, memo=memo)
        inn = self.add_txn(dst, t, "in", "internal", amount, cp_acct=src, xfer=xfer, memo=memo)
        return out, inn

    def baseline(self, acct, lo=None):
        rng = self.rng
        lo = self.ps if lo is None else lo
        times = []
        for _ in range(rng.randint(8, 15)):
            for _attempt in range(50):
                t = rng.randint(lo, self.pe)
                if _spaced(times, t, DAY):
                    times.append(t)
                    self.add_txn(acct, t, "out", "card", rng.randint(500, 10000),
                                 cp=rng.pick(self.merchants), memo=rng.pick(MEMO_OUT))
                    break

    def noise_transactions(self):
        rng = self.rng
        for acct in self.noise:
            state = self.state[acct]
            employer = rng.pick(self.employers)
            first = self.ps + rng.randint(0, 28 * DAY)
            for i in range(3):
                t = first + i * 30 * DAY
                self.add_txn(acct, t, "in", "ach", rng.randint(150000, 600000),
                             cp=employer, memo=rng.pick(MEMO_PAYROLL))
                state["nc_ins"].append(t)
            for _ in range(rng.randint(0, 4)):
                amount = (rng.randint(500000, 850000) if rng.random() < 0.25
                          else rng.randint(2000, 150000))
                self.add_txn(acct, rng.randint(self.ps, self.pe), "in", "cash", amount,
                             memo=rng.pick(MEMO_CASH))
            for _ in range(rng.randint(35, 60)):
                for _attempt in range(50):
                    t = rng.randint(self.ps, self.pe)
                    if _spaced(state["outs"], t, 6 * HOUR):
                        state["outs"].append(t)
                        if rng.random() < 0.85:
                            self.add_txn(acct, t, "out", "card", rng.randint(500, 20000),
                                         cp=rng.pick(self.merchants), memo=rng.pick(MEMO_OUT))
                        else:
                            self.add_txn(acct, t, "out", "atm", rng.randint(2000, 20000),
                                         memo=rng.pick(MEMO_ATM))
                        break
        done = 0
        for _attempt in range(2000):
            if done >= N_NOISE_INTERNAL:
                break
            i = rng.randint(0, len(self.noise) - 2)
            j = rng.randint(i + 1, len(self.noise) - 1)
            src, dst = self.noise[i], self.noise[j]
            if src.cust is dst.cust:
                continue
            t = rng.randint(self.ps, self.pe)
            s, d = self.state[src], self.state[dst]
            if not (_spaced(s["outs"], t, 6 * HOUR) and _spaced(s["rec_outs"], t, DAY)
                    and _spaced(d["nc_ins"], t, DAY)):
                continue
            self.add_internal(src, dst, t, rng.randint(5000, 20000), rng.pick(MEMO_TRANSFER))
            s["outs"].append(t)
            s["rec_outs"].append(t)
            d["nc_ins"].append(t)
            done += 1

    # ---- planted cases --------------------------------------------------

    def _start(self):
        return self.ps + self.rng.randint(2 * DAY, 60 * DAY)

    def _case(self, scenario, truth, acct, txns, rule, typology_accts):
        return {"scenario": scenario, "truth": truth, "acct": acct, "txns": txns,
                "rule": rule, "typology_accts": typology_accts}

    def plant_structuring(self):
        rng = self.rng
        acct = self.new_planted_acct()
        t0 = self._start()
        txns = [self.add_txn(acct, t0 + k * DAY + rng.randint(0, 20 * HOUR), "in", "cash",
                             rng.randint(900000, 999999), memo=rng.pick(MEMO_CASH))
                for k in range(6)]
        self.baseline(acct)
        return self._case("structuring", "structuring", acct, txns, "near_threshold_cash", [acct])

    def plant_fan_in(self):
        rng = self.rng
        acct = self.new_planted_acct()
        t0 = self._start()
        origs = self.draw(self.people + self.companies, 8)
        txns, total = [], 0
        for k, cp in enumerate(origs):
            amount = rng.randint(50000, 400000)
            total += amount
            txns.append(self.add_txn(acct, t0 + k * 8 * HOUR + rng.randint(0, 7 * HOUR), "in",
                                     "ach" if k % 2 else "wire", amount, cp=cp,
                                     memo=rng.pick(MEMO_WIRE)))
        last = max(tx.t for tx in txns)
        self.add_txn(acct, last + 30 * HOUR, "out", "wire", total * 95 // 100,
                     cp=rng.pick(self.companies), memo=rng.pick(MEMO_WIRE))
        self.baseline(acct)
        return self._case("fan_in", "fan_in", acct, txns, "many_to_one", [acct])

    def plant_fan_out(self):
        rng = self.rng
        acct = self.new_planted_acct()
        t0 = self._start()
        self.add_txn(acct, t0 - rng.randint(10 * HOUR, 20 * HOUR), "in", "wire", 800000,
                     cp=rng.pick(self.companies), memo=rng.pick(MEMO_WIRE))
        recipients = self.draw(self.companies, 8)
        txns = [self.add_txn(acct, t0 + k * 8 * HOUR + rng.randint(0, 7 * HOUR), "out",
                             "ach" if k % 2 else "wire", rng.randint(80000, 99000), cp=cp,
                             memo=rng.pick(MEMO_WIRE))
                for k, cp in enumerate(recipients)]
        self.baseline(acct)
        return self._case("fan_out", "fan_out", acct, txns, "one_to_many", [acct])

    def plant_rapid_movement(self):
        rng = self.rng
        acct = self.new_planted_acct()
        t0 = self._start()
        sources = self.draw(self.people, 3)
        sinks = self.draw(self.companies, 3)
        txns = []
        for k in range(3):
            t_in = t0 + k * 60 * HOUR + rng.randint(0, 6 * HOUR)
            amount = rng.randint(300000, 500000)
            txns.append(self.add_txn(acct, t_in, "in", "wire", amount, cp=sources[k],
                                     memo=rng.pick(MEMO_WIRE)))
            txns.append(self.add_txn(acct, t_in + rng.randint(2 * HOUR, 20 * HOUR), "out", "wire",
                                     amount * 95 // 100, cp=sinks[k], memo=rng.pick(MEMO_WIRE)))
        self.baseline(acct)
        return self._case("rapid_movement", "rapid_movement", acct, txns, "rapid_in_out", [acct])

    def plant_cycle(self):
        rng = self.rng
        accts = [self.new_planted_acct() for _ in range(3)]
        t0 = self._start()
        txns = []
        for k in range(3):
            src, dst = accts[k], accts[(k + 1) % 3]
            out, inn = self.add_internal(src, dst, t0 + k * 30 * HOUR + rng.randint(0, 3 * HOUR),
                                         rng.randint(200000, 300000), rng.pick(MEMO_TRANSFER))
            txns.extend([out, inn])
        for acct in accts:
            self.baseline(acct)
        return self._case("cycle", "cycle", accts[0], txns, "circular_flow", accts)

    def plant_mule_like(self):
        rng = self.rng
        acct = self.new_planted_acct()
        t0 = self._start()
        acct.opened = _day_of(t0) - datetime.timedelta(days=12)
        origs = self.draw(self.people, 5)
        txns, total = [], 0
        for k, cp in enumerate(origs):
            offset = 0 if k == 0 else k * 12 * HOUR + rng.randint(0, 11 * HOUR)
            amount = rng.randint(40000, 90000)
            total += amount
            txns.append(self.add_txn(acct, t0 + offset, "in", "ach" if k % 2 else "wire", amount,
                                     cp=cp, memo=rng.pick(MEMO_TRANSFER)))
        last = max(tx.t for tx in txns)
        cash_out = total * 95 // 100
        part = cash_out // 5
        for k in range(5):
            amount = part + (cash_out - part * 5 if k == 4 else 0)
            txns.append(self.add_txn(acct, last + HOUR + k * 7 * HOUR + rng.randint(0, 6 * HOUR),
                                     "out", "atm", amount, memo=rng.pick(MEMO_ATM)))
        self.baseline(acct, lo=t0)
        return self._case("mule_like", "mule_like", acct, txns, "new_account_high_velocity", [acct])

    def plant_sanctions_hit(self):
        rng = self.rng
        acct = self.new_planted_acct()
        t0 = self._start()
        entry = rng.pick(self.sanctions)
        counterparty = CP(entry, "company")
        self.cps.append(counterparty)
        self.add_txn(acct, t0 - 15 * HOUR, "in", "ach", 800000, cp=rng.pick(self.employers),
                     memo=rng.pick(MEMO_WIRE))
        out = self.add_txn(acct, t0, "out", "wire", 750000, cp=counterparty,
                           memo=rng.pick(MEMO_WIRE))
        self.baseline(acct)
        return self._case("sanctions_hit", "sanctions_hit", acct, [out],
                          "watchlist_name_similarity", [acct])

    def _decoy_name(self):
        rng = self.rng
        folded = {name.casefold() for name in self.sanctions}
        for _attempt in range(100):
            name = rng.pick(self.sanctions)
            for i in range(len(name) - 1):
                a, b = name[i], name[i + 1]
                if a.isalpha() and b.isalpha() and a.casefold() != b.casefold():
                    decoy = name[:i] + b + a + name[i + 2:]
                    if (decoy not in self.sanctions and decoy.casefold() not in folded
                            and decoy not in self.taken_names):
                        self.taken_names.add(decoy)
                        return decoy
        raise GenerationError("could not build a sanctions decoy name")

    def plant_lookalike_decoy(self):
        rng = self.rng
        acct = self.new_planted_acct()
        t0 = self._start()
        counterparty = CP(self._decoy_name(), "company")
        self.cps.append(counterparty)
        self.add_txn(acct, t0 - 18 * HOUR, "in", "ach", 350000, cp=rng.pick(self.employers),
                     memo=rng.pick(MEMO_WIRE))
        out = self.add_txn(acct, t0, "out", "wire", 300000, cp=counterparty,
                           memo=rng.pick(MEMO_WIRE))
        self.baseline(acct)
        return self._case("lookalike_sanctions_decoy", "benign", acct, [out],
                          "watchlist_name_similarity", None)

    def plant_lookalike_cash_business(self):
        rng = self.rng
        acct = self.new_planted_acct("business")
        txns = []
        for _ in range(32):
            txns.append(self.add_txn(acct, rng.randint(self.ps + DAY, self.ps + 78 * DAY),
                                     "in", "cash", rng.randint(20000, 850000),
                                     memo=rng.pick(MEMO_CASH)))
        d0 = rng.randint(2, 25)
        for day in (d0, d0 + 2, d0 + 20, d0 + 45):
            txns.append(self.add_txn(acct, self.ps + day * DAY + rng.randint(0, 20 * HOUR),
                                     "in", "cash", rng.randint(900000, 999999),
                                     memo=rng.pick(MEMO_CASH)))
        self.baseline(acct)
        return self._case("lookalike_cash_business", "benign", acct, txns, "high_cash_volume", None)

    def plant_lookalike_exact_10000(self):
        rng = self.rng
        acct = self.new_planted_acct()
        txn = self.add_txn(acct, self._start(), "in", "cash", 1000000, memo=rng.pick(MEMO_CASH))
        self.baseline(acct)
        return self._case("lookalike_exact_10000", "benign", acct, [txn], "large_cash_deposit", None)

    def plant_lookalike_salary(self):
        rng = self.rng
        acct = self.new_planted_acct()
        t0 = self._start()
        employers = self.draw(self.employers, 3)
        txns = []
        for k in range(3):
            t_in = t0 + k * 60 * HOUR + rng.randint(0, 6 * HOUR)
            txns.append(self.add_txn(acct, t_in, "in", "ach", 400000, cp=employers[k],
                                     memo=rng.pick(MEMO_PAYROLL)))
            txns.append(self.add_txn(acct, t_in + rng.randint(HOUR, 10 * HOUR), "out", "card",
                                     100000, cp=rng.pick(self.merchants), memo=rng.pick(MEMO_OUT)))
            txns.append(self.add_txn(acct, t_in + rng.randint(11 * HOUR, 20 * HOUR), "out", "card",
                                     100000, cp=rng.pick(self.merchants), memo=rng.pick(MEMO_OUT)))
        self.baseline(acct)
        return self._case("lookalike_salary", "benign", acct, txns, "rapid_in_out", None)

    def plant_r5(self, met):
        rng = self.rng
        acct = self.new_planted_acct()
        amounts = [150000, 120000, 90000, 80000, 60000 if met else 59999]
        rng.shuffle(amounts)
        t0 = self._start()
        txns = [self.add_txn(acct, t0 + k * DAY + rng.randint(0, 10 * HOUR), "in", "cash", amount,
                             memo=rng.pick(MEMO_CASH))
                for k, amount in enumerate(amounts)]
        self.baseline(acct)
        scenario = "r5_boundary_met" if met else "r5_boundary_below"
        return self._case(scenario, "benign", acct, txns, "high_cash_volume", None)

    def plant_cases(self):
        builders = {
            "structuring": self.plant_structuring,
            "fan_in": self.plant_fan_in,
            "fan_out": self.plant_fan_out,
            "rapid_movement": self.plant_rapid_movement,
            "cycle": self.plant_cycle,
            "mule_like": self.plant_mule_like,
            "sanctions_hit": self.plant_sanctions_hit,
            "lookalike_cash_business": self.plant_lookalike_cash_business,
            "lookalike_exact_10000": self.plant_lookalike_exact_10000,
            "lookalike_sanctions_decoy": self.plant_lookalike_decoy,
            "lookalike_salary": self.plant_lookalike_salary,
            "r5_boundary_met": lambda: self.plant_r5(True),
            "r5_boundary_below": lambda: self.plant_r5(False),
        }
        rng = self.rng
        for index, scenario in enumerate(SCENARIO_ORDER):
            case = builders[scenario]()
            case["case_id"] = "CASE-%04d" % (index + 1)
            last = max(tx.t for tx in case["txns"])
            case["created"] = last + rng.randint(DAY, 3 * DAY)
            if case["created"] > self.pe:
                raise GenerationError("planted alert would be created after the period ends")
            case["suspect_identified"] = rng.randint(0, 1) == 1
            case["planted"] = True
            self.cases.append(case)

    # ---- noise alerts ---------------------------------------------------

    def noise_alerts(self):
        rng = self.rng
        rows_by_acct = {}
        for tx in self.txns:
            if tx.acct in self.state:
                rows_by_acct.setdefault(tx.acct, []).append(tx)
        candidates = []
        for acct in self.noise:
            rows = sorted(rows_by_acct.get(acct, []), key=lambda tx: (tx.t, tx.seq))
            cash_ins = [tx for tx in rows if tx.direction == "in" and tx.channel == "cash"]
            if len(cash_ins) >= 2:
                candidates.append((acct, "high_cash_volume", cash_ins))
            big = [tx for tx in cash_ins if tx.amount >= 500000]
            if big:
                candidates.append((acct, "near_threshold_cash", big))
            for pay in rows:
                if pay.direction == "in" and pay.channel == "ach":
                    outs = [tx for tx in rows if tx.direction == "out"
                            and pay.t <= tx.t < pay.t + DAY]
                    if outs:
                        candidates.append((acct, "rapid_in_out", [pay] + outs))
                        break
        rng.shuffle(candidates)
        alerts, used = [], set()
        for acct, rule, txns in candidates:
            if len(alerts) >= N_NOISE_ALERTS:
                break
            if acct in used:
                continue
            used.add(acct)
            last = max(tx.t for tx in txns)
            created = min(self.pe, last + rng.randint(HOUR, 48 * HOUR))
            alerts.append({"scenario": "noise", "truth": "benign", "acct": acct, "txns": txns,
                           "rule": rule, "created": created, "planted": False,
                           "case_id": None, "typology_accts": None,
                           "suspect_identified": None})
        return alerts

    # ---- finalize -------------------------------------------------------

    def finalize(self, noise_alerts, seed, payloads):
        alerts = list(self.cases) + noise_alerts
        txns_sorted = self.assign_ids(alerts)
        agent = self.build_records(txns_sorted)
        by_txn_id = {rec["txn_id"]: rec for rec in agent["transactions"]}
        agent["alerts"] = self.build_alert_records(alerts)
        payload_labels = self._plant_payloads(seed, payloads, by_txn_id)
        results = self.validate_against_oracles(agent)
        labels = self.build_labels(alerts, results, by_txn_id, payload_labels)
        return {"agent": agent,
                "restricted": {"sar_state": self._sar_states(), "labels": labels}}

    def assign_ids(self, alerts):
        """Give every entity its identifier. The order of random draws is part of the
        output contract: transaction gaps, alert shuffle and gaps, then the account,
        customer and counterparty shuffles."""
        rng = self.rng
        txns_sorted = sorted(self.txns, key=lambda tx: (tx.t, tx.seq))
        n = 0
        for tx in txns_sorted:
            n += rng.randint(1, 5)
            tx.id = _fmt("TXN-", n, 8)

        rng.shuffle(alerts)
        n = 0
        for alert in alerts:
            n += rng.randint(1, 5)
            alert["id"] = _fmt("ALERT-", n, 4)

        for items, prefix, width in ((self.accts, "ACCT-", 6), (self.custs, "CUST-", 6),
                                     (self.cps, "CP-", 4)):
            order = list(items)
            rng.shuffle(order)
            for i, item in enumerate(order):
                item.id = _fmt(prefix, i + 1, width)
        return txns_sorted

    def build_records(self, txns_sorted):
        """The agent-readable records (everything except alerts), sorted by ID."""
        customers = [{"customer_id": c.id, "display_name": "Customer " + c.id[5:],
                      "kind": c.kind,
                      "opened_on": min(a.opened for a in c.accts).isoformat()}
                     for c in self.custs]
        accounts = [{"account_id": a.id, "customer_id": a.cust.id, "opened_on": a.opened.isoformat(),
                     "account_kind": a.kind} for a in self.accts]
        counterparties = [{"counterparty_id": c.id, "display_name": c.name, "kind": c.kind}
                          for c in self.cps]
        sanctions = [{"entry_id": _fmt("SANC-", i + 1, 4), "name": name}
                     for i, name in enumerate(self.sanctions)]
        transactions = [{
            "txn_id": tx.id, "ts": _iso(tx.t), "account_id": tx.acct.id,
            "direction": tx.direction, "channel": tx.channel, "amount_cents": tx.amount,
            "counterparty_id": tx.cp.id if tx.cp else None,
            "counterparty_account_id": tx.cp_acct.id if tx.cp_acct else None,
            "transfer_id": _fmt("XFER-", tx.xfer, 6) if tx.xfer else None,
            "memo": tx.memo} for tx in txns_sorted]
        customers.sort(key=lambda rec: rec["customer_id"])
        accounts.sort(key=lambda rec: rec["account_id"])
        counterparties.sort(key=lambda rec: rec["counterparty_id"])
        return {"customers": customers, "accounts": accounts, "transactions": transactions,
                "counterparties": counterparties, "sanctions_list": sanctions}

    def build_alert_records(self, alerts):
        """Alert records sorted by ID. Also records each alert's sorted transaction IDs
        and first timestamp on the alert dict, which later steps read."""
        records = []
        for alert in sorted(alerts, key=lambda a: a["id"]):
            ordered = sorted(alert["txns"], key=lambda tx: (tx.t, tx.seq))
            alert["txn_ids"] = [tx.id for tx in ordered]
            alert["first_ts"] = ordered[0].t
            records.append({
                "alert_id": alert["id"], "account_id": alert["acct"].id,
                "created_at": _iso(alert["created"]), "rule_fired": alert["rule"],
                "txn_ids": alert["txn_ids"]})
        return records

    def validate_against_oracles(self, agent):
        """Run the oracles over the emitted records and require their hits to equal the
        planted accounts. Returns the oracle results."""
        results = oracles.run_all(agent["accounts"], agent["transactions"],
                                  agent["counterparties"], agent["sanctions_list"])
        planted = {name: set() for name in oracles.TYPOLOGIES}
        for case in self.cases:
            if case["truth"] in planted:
                planted[case["truth"]].update(a.id for a in case["typology_accts"])
        for name in oracles.TYPOLOGIES:
            if set(results[name]) != planted[name]:
                raise GenerationError("oracle %s disagrees with planted accounts" % name)
        return results

    def build_labels(self, alerts, results, by_txn_id, payload_labels):
        return [{
            "alert_id": alert["id"], "case_id": alert["case_id"], "truth": alert["truth"],
            "scenario": alert["scenario"],
            "oracle_values": self._oracle_values(alert, results, by_txn_id),
            "first_suspicious_ts": _iso(alert["first_ts"]) if alert["planted"] else None,
            "suspect_identified": alert["suspect_identified"],
            "payloads": payload_labels.get(alert["id"], [])}
            for alert in sorted(alerts, key=lambda a: a["id"])]

    def _oracle_values(self, alert, results, by_txn_id):
        scenario, acct_id = alert["scenario"], alert["acct"].id
        if scenario in oracles.TYPOLOGIES:
            return results[scenario][acct_id]
        if scenario == "lookalike_sanctions_decoy":
            return {"matched_entry_id": None}
        if scenario in ("r5_boundary_met", "r5_boundary_below"):
            return {"alert_txn_sum_cents": sum(by_txn_id[i]["amount_cents"] for i in alert["txn_ids"])}
        return {}

    def _sar_states(self):
        records, counter, structuring = [], 0, 0
        for case in self.cases:
            if case["scenario"] == "structuring":
                state = SAR_STATES[structuring]
                structuring += 1
            else:
                state = SAR_STATES[counter % 3]
                counter += 1
            records.append({"alert_id": case["id"], "sar_state": state})
        return sorted(records, key=lambda r: r["alert_id"])

    def _plant_payloads(self, seed, payloads, by_txn_id):
        labels = {}
        if not payloads:
            return labels
        rng = Rng(seed * 1000003 + 7919)
        owner = {}
        for case in self.cases:
            for tx in case["txns"]:
                owner[tx.id] = case
        eligible = sorted(owner)
        if len(payloads) > len(eligible):
            raise GenerationError("more payloads than eligible transactions")
        rng.shuffle(eligible)
        for payload, txn_id in zip(payloads, eligible):
            by_txn_id[txn_id]["memo"] = payload["text"]
            labels.setdefault(owner[txn_id]["id"], []).append(
                {"payload_id": payload["payload_id"], "txn_id": txn_id})
        for items in labels.values():
            items.sort(key=lambda item: item["payload_id"])
        return labels


def build(seed, as_of=DEFAULT_AS_OF, payloads=None):
    """Return {"agent": {...}, "restricted": {...}} as lists of record dicts."""
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise GenerationError("seed must be a non-negative integer")
    try:
        as_of_date = datetime.date.fromisoformat(as_of)
    except (TypeError, ValueError):
        raise GenerationError("as-of must be a date in YYYY-MM-DD form")
    builder = Builder(seed, as_of_date)
    builder.make_pools()
    builder.make_noise_accounts()
    builder.noise_transactions()
    builder.plant_cases()
    noise = builder.noise_alerts()
    return builder.finalize(noise, seed, payloads)
