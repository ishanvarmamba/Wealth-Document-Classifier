#!/usr/bin/env python3
"""Make a labelled set of synthetic Canadian wealth-management documents.

Everything here is fake. Names and addresses come from Faker, the firms, funds and
securities are invented, and account and social insurance numbers are masked. A fixed
seed means the same command always produces the same files.

    python make_docs.py                  # 36 documents: 6 of each type
    python make_docs.py --per-type 10    # a bigger set
    python make_docs.py --seed 7         # a different set

Each of the five main types gets standard documents plus one deliberately tricky one
(for example a statement with a tax section). The "other" type mixes look-alikes such as
a cover letter that mentions tax slips. Tricky documents are what make the eval honest.

Writes data/docs/doc_001.txt ... and data/labels.csv (doc_id, doc_type, variant, tricky).
"""
from __future__ import annotations

import argparse
import csv
import random
from datetime import date, timedelta
from pathlib import Path

from faker import Faker

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"

DOC_TYPES = ["statement", "tax_slip", "trade_confirm", "kyc_form", "beneficiary_form", "other"]

# Invented names. Any resemblance to a real firm or security is accidental.
FIRMS = [
    "Northfield Wealth Partners",
    "Maple Harbour Investments",
    "Granite Bay Securities",
    "Lakeshore Private Wealth",
    "Cedarview Capital Management",
]
FUNDS = [
    "Northfield Canadian Equity Fund, Series F",
    "Maple Harbour Global Balanced Fund",
    "Granite Bay Canadian Bond ETF",
    "Lakeshore US Dividend Pool",
    "Cedarview High Interest Savings Fund",
    "Northfield Short-Term Income Fund",
]
STOCKS = [
    ("Borealis Rail Corp.", "BRLR"),
    ("Tundra Telecom Inc.", "TNDT"),
    ("Prairie Grain Holdings Ltd.", "PGHL"),
    ("Snowline Copper Mines Ltd.", "SNCM"),
    ("Harbourfront Residential REIT", "HFRT"),
]
ACCOUNT_TYPES = ["RRSP", "TFSA", "RRIF", "Non-registered", "Spousal RRSP", "RESP", "FHSA"]
RELATIONSHIPS = ["Spouse", "Child", "Sibling", "Parent", "Friend"]

# What makes each tricky document tricky (written to labels.csv).
TRICKY_NOTES = {
    "statement": "statement with a tax information section",
    "tax_slip": "RRSP contribution receipt instead of a numbered-box slip",
    "trade_confirm": "fund switch that mentions tax slips and statements",
    "kyc_form": "account application with a beneficiary section",
    "beneficiary_form": "client letter asking to change a beneficiary",
}
OTHER_KINDS = [  # (kind, variant note, tricky?)
    ("cover_letter", "cover letter that mentions tax slips", True),
    ("newsletter", "market commentary newsletter", False),
    ("meeting_notes", "meeting notes that discuss KYC and beneficiaries", True),
    ("invoice", "management fee invoice", False),
    ("address_change", "request to change contact details only", True),
    ("privacy_notice", "privacy notice", False),
]


def money(x: float) -> str:
    return f"-${abs(x):,.2f}" if x < 0 else f"${x:,.2f}"


def long_date(d: date) -> str:
    return f"{d:%B} {d.day}, {d.year}"  # avoids %-d, which fails on Windows


def next_business_day(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def one_line(address: str) -> str:
    return address.replace("\n", ", ")


class Maker:
    """Builds one document at a time from a seeded Faker and random generator."""

    def __init__(self, seed: int) -> None:
        self.fake = Faker("en_CA")
        self.fake.seed_instance(seed)
        self.rng = random.Random(seed)

    # ---- small helpers -------------------------------------------------------
    def pick(self, items):
        return self.rng.choice(items)

    def amount(self, low: float, high: float) -> float:
        return round(self.rng.uniform(low, high), 2)

    def account_no(self) -> str:
        return f"***-***{self.rng.randint(0, 9999):04d}"

    def phone(self) -> str:
        return f"({self.pick(['416', '647', '905', '613', '514', '604', '403', '902'])}) 555-{self.rng.randint(1000, 9999)}"

    def sin(self) -> str:
        return f"*** *** {self.rng.randint(0, 999):03d}"

    def weekday_in_2026(self) -> date:
        d = date(2026, 1, 5) + timedelta(days=self.rng.randint(0, 320))
        while d.weekday() >= 5:
            d += timedelta(days=1)
        return d

    def shares(self, k: int) -> list[int]:
        return {1: [100], 2: self.pick([[50, 50], [60, 40], [70, 30]]), 3: self.pick([[40, 30, 30], [34, 33, 33], [50, 25, 25]])}[k]

    # ---- statement -----------------------------------------------------------
    def statement(self, i: int, tricky: bool) -> str:
        firm, name, account = self.pick(FIRMS), self.fake.name(), self.pick(ACCOUNT_TYPES)
        start, end = self.pick([
            (date(2026, 1, 1), date(2026, 3, 31)),
            (date(2026, 4, 1), date(2026, 6, 30)),
            (date(2026, 7, 1), date(2026, 9, 30)),
        ])
        securities = self.rng.sample(FUNDS + [s for s, _ in STOCKS], k=self.rng.randint(3, 5))
        # Keep balances plausible: FHSA contributions are capped, TFSA and RESP balances are usually smaller.
        target = {"FHSA": (5_000, 40_000), "TFSA": (15_000, 140_000), "RESP": (10_000, 90_000)}.get(account, (40_000, 650_000))
        total = self.rng.uniform(*target)
        weights = [self.rng.random() + 0.2 for _ in securities]
        rows, closing = [], 0.0
        for security, weight in zip(securities, weights):
            price = self.amount(8, 140)
            qty = max(1, int(total * weight / sum(weights) / price))
            closing += qty * price
            rows.append(f"{security[:42]:<44}{qty:>8,}{price:>10,.2f}{qty * price:>15,.2f}")
        deposits = self.amount(0, 6000)
        withdrawals = self.amount(200, 3000) if account in ("RRIF", "Non-registered") else 0.0
        opening = closing * self.rng.uniform(0.92, 1.03)
        change = closing - opening - deposits + withdrawals
        title = self.pick(["INVESTMENT ACCOUNT STATEMENT", "QUARTERLY ACCOUNT STATEMENT", "Your Account Statement"])
        fund = self.pick(FUNDS)
        lines = [
            firm.upper(),
            one_line(self.fake.address()),
            "",
            title,
            f"Statement period: {long_date(start)} to {long_date(end)}",
            "",
            "Prepared for:",
            name,
            self.fake.address(),
            "",
            f"Account type: {account:<18}Account number: {self.account_no()}",
            f"Your advisor: {self.fake.name():<18}Phone: {self.phone()}",
            "",
            "ACCOUNT SUMMARY",
            f"Opening market value{money(opening):>32}",
            f"Deposits and contributions{money(deposits):>26}",
            f"Withdrawals{money(withdrawals):>41}",
            f"Change in market value{money(change):>30}",
            f"Closing market value{money(closing):>32}",
        ]
        if tricky:
            lines += [
                "",
                "TAX INFORMATION",
                "Your 2026 tax slips (T3, T5 and T5008, as applicable) will be mailed by March 31, 2027.",
                f"Income earned year to date: interest {money(self.amount(10, 900))}, "
                f"eligible dividends {money(self.amount(50, 2500))}, "
                f"capital gains distributions {money(self.amount(0, 700))}.",
            ]
        lines += [
            "",
            f"HOLDINGS ON {long_date(end).upper()}",
            f"{'Security':<44}{'Quantity':>8}{'Price':>10}{'Market value':>15}",
            *rows,
            "",
            "ACTIVITY THIS PERIOD",
            f"{start + timedelta(days=14)}  {'Contribution':<58}{money(deposits):>12}",
            f"{start + timedelta(days=50)}  {'Dividend reinvested: ' + fund:<58}{money(self.amount(20, 300)):>12}",
            f"{end}  {'Management fee':<58}{'-' + money(self.amount(15, 160)):>12}",
            "",
            "Please review this statement and tell us about any errors within 45 days.",
            "Investments are not guaranteed, their values change often, and past performance may not be repeated.",
        ]
        return "\n".join(lines)

    # ---- tax slip --------------------------------------------------------------
    def tax_slip(self, i: int, tricky: bool) -> str:
        firm, name = self.pick(FIRMS), self.fake.name()
        if tricky:
            first_60 = self.amount(500, 9000)
            rest = self.amount(0, 7000)
            spousal = self.rng.random() < 0.4
            return "\n".join([
                firm.upper(),
                one_line(self.fake.address()),
                "",
                "OFFICIAL RECEIPT FOR INCOME TAX PURPOSES",
                "RRSP CONTRIBUTION RECEIPT, 2025 TAX YEAR",
                "",
                f"Annuitant: {name}",
                f"Annuitant's social insurance number: {self.sin()}",
                f"Contributor: {self.fake.name() + ' (spouse)' if spousal else 'Same as annuitant'}",
                f"Plan: {'Spousal RRSP' if spousal else 'Self-directed RRSP'}    Plan number: {self.account_no()}",
                "",
                f"Contributions made in the rest of 2025{money(rest):>24}",
                f"Contributions made in the first 60 days of 2026{money(first_60):>15}",
                f"Total contributions{money(rest + first_60):>43}",
                "",
                "Use this receipt to claim your RRSP deduction. Keep it for your records.",
            ])

        kind = ["T5", "T3", "T5008"][i % 3]
        header = ["CANADA REVENUE AGENCY  /  AGENCE DU REVENU DU CANADA"]
        if kind == "T5":
            eligible = self.amount(50, 4000)
            header += ["T5 (2025)  STATEMENT OF INVESTMENT INCOME  /  ÉTAT DES REVENUS DE PLACEMENT"]
            parties = [f"Payer: {firm}, {one_line(self.fake.address())}"]
            boxes = [
                ("13", "Interest from Canadian sources", self.amount(20, 2500)),
                ("18", "Capital gains dividends", self.amount(0, 900)),
                ("24", "Actual amount of eligible dividends", eligible),
                ("25", "Taxable amount of eligible dividends", eligible * 1.38),
                ("26", "Dividend tax credit for eligible dividends", eligible * 1.38 * 0.150198),
            ]
        elif kind == "T3":
            eligible = self.amount(40, 3000)
            header += ["T3 (2025)  STATEMENT OF TRUST INCOME ALLOCATIONS AND DESIGNATIONS"]
            parties = [
                f"Trust: {self.pick(FUNDS)}",
                f"Trust account number: T{self.rng.randint(10_000_000, 99_999_999)}",
            ]
            boxes = [
                ("21", "Capital gains", self.amount(0, 5000)),
                ("26", "Other income", self.amount(0, 1200)),
                ("49", "Actual amount of eligible dividends", eligible),
                ("50", "Taxable amount of eligible dividends", eligible * 1.38),
                ("51", "Dividend tax credit for eligible dividends", eligible * 1.38 * 0.150198),
            ]
        else:
            stock, _ = self.pick(STOCKS)
            qty = self.rng.randrange(50, 2001, 50)
            cost = qty * self.amount(5, 80)
            header += ["T5008 (2025)  STATEMENT OF SECURITIES TRANSACTIONS  /  ÉTAT DES OPÉRATIONS SUR TITRES"]
            parties = [f"Payer: {firm}, {one_line(self.fake.address())}"]
            boxes = [
                ("15", "Type code of securities: SHS", None),
                ("16", "Quantity of securities", float(qty)),
                ("17", f"Identification of securities: {stock}", None),
                ("20", "Cost or book value", cost),
                ("21", "Proceeds of disposition or settlement amount", cost * self.rng.uniform(0.7, 1.5)),
            ]
        box_lines = []
        for box, label, value in boxes:
            if value is None:
                box_lines.append(f"Box {box}  {label}")
            elif box == "16":
                box_lines.append(f"Box {box}  {label:<46}{int(value):>12,}")
            else:
                box_lines.append(f"Box {box}  {label:<46}{money(value):>12}")
        return "\n".join([
            *header,
            "",
            *parties,
            f"Recipient: {name}",
            self.fake.address(),
            f"Recipient's social insurance number: {self.sin()}",
            f"Account number: {self.account_no()}",
            "",
            *box_lines,
            "",
            "Keep this slip for your records. Report these amounts on your income tax and benefit return.",
        ])

    # ---- trade confirmation -------------------------------------------------
    def trade_confirm(self, i: int, tricky: bool) -> str:
        firm, name = self.pick(FIRMS), self.fake.name()
        trade_day = self.weekday_in_2026()
        settle = next_business_day(trade_day)  # Canada moved to T+1 settlement in 2024
        if tricky:
            fund_out, fund_in = self.rng.sample(FUNDS, k=2)
            units = self.amount(50, 900)
            nav_out, nav_in = self.amount(9, 40), self.amount(9, 40)
            value = units * nav_out
            return "\n".join([
                firm.upper(),
                "SWITCH CONFIRMATION",
                "",
                f"Account holder: {name}",
                f"Account: Non-registered    Account number: {self.account_no()}",
                f"Trade date: {trade_day}    Settlement date: {settle}",
                "",
                f"Switched out of: {fund_out}",
                f"  Units: {units:,.3f}   Net asset value per unit: {money(nav_out)}   Value: {money(value)}",
                f"Switched into: {fund_in}",
                f"  Units: {value / nav_in:,.3f}   Net asset value per unit: {money(nav_in)}",
                "Switch fee: $0.00",
                "",
                "In a non-registered account, a switch between funds is a disposition for tax purposes.",
                "It will be reported on your T5008 slip and will appear on your next account statement.",
            ])
        stock, ticker = self.pick(STOCKS)
        action = self.pick(["BOUGHT", "SOLD"])
        qty, price = self.rng.randrange(25, 1001, 25), self.amount(5, 95)
        gross = qty * price
        commission = self.pick([9.99, 6.95, 0.0, 24.95])
        net = gross + commission if action == "BOUGHT" else gross - commission
        return "\n".join([
            firm.upper(),
            self.pick(["TRADE CONFIRMATION", "CONFIRMATION OF TRANSACTION", "Trade Confirmation"]),
            "Please keep this confirmation for your records.",
            "",
            f"Account holder: {name}",
            f"Account type: {self.pick(ACCOUNT_TYPES)}    Account number: {self.account_no()}",
            f"Trade date: {trade_day}    Settlement date: {settle}",
            "",
            f"We {action.lower()} for your account:",
            f"Quantity: {qty:,}",
            f"Security: {stock} ({ticker})    Market: TSX",
            f"Price: {money(price)}",
            f"Gross amount: {money(gross)}",
            f"Commission: {money(commission)}",
            f"Net amount: {money(net)}",
            f"Order type: {self.pick(['Market', 'Limit'])}    Capacity: Agent",
            "",
            "This trade is subject to the rules and customs of the marketplace where it was executed.",
            "Please tell your advisor about any error within 10 days of receiving this confirmation.",
        ])

    # ---- KYC form -------------------------------------------------------------
    def kyc_form(self, i: int, tricky: bool) -> str:
        firm, name = self.pick(FIRMS), self.fake.name()
        title = "NEW ACCOUNT APPLICATION" if tricky else self.pick([
            "KNOW YOUR CLIENT (KYC) UPDATE",
            "CLIENT PROFILE AND KYC INFORMATION",
            "RISK PROFILE QUESTIONNAIRE AND KYC UPDATE",
        ])
        dob = date(1950, 1, 1) + timedelta(days=self.rng.randint(0, 17000))
        lines = [
            firm.upper(),
            title,
            "",
            f"Account type: {self.pick(ACCOUNT_TYPES)}    Account number: {self.account_no() if not tricky else 'to be assigned'}",
            "",
            "Section 1. Personal information",
            f"Full name: {name}",
            f"Date of birth: {dob}",
            f"Address: {one_line(self.fake.address())}",
            f"Phone: {self.phone()}    Email: {self.fake.email()}",
            f"Occupation: {self.fake.job()}    Employer: {self.fake.company()}",
            "",
            "Section 2. Financial situation",
            f"Annual income: {self.pick(['Under $50,000', '$50,000 to $99,999', '$100,000 to $199,999', '$200,000 or more'])}",
            f"Net worth, excluding your home: {self.pick(['Under $250,000', '$250,000 to $999,999', '$1,000,000 to $4,999,999'])}",
            f"Liquid assets: {self.pick(['Under $100,000', '$100,000 to $499,999', '$500,000 or more'])}",
            "",
            "Section 3. Investment knowledge",
            f"Knowledge: {self.pick(['Limited', 'Moderate', 'Good', 'Sophisticated'])}",
            "",
            "Section 4. Risk profile and objectives",
            f"Risk tolerance: {self.pick(['Low', 'Low to medium', 'Medium', 'Medium to high', 'High'])}",
            f"Time horizon: {self.pick(['Less than 3 years', '3 to 5 years', '6 to 10 years', 'More than 10 years'])}",
            f"Objectives: {self.pick(['Growth 70%, income 30%', 'Income 60%, growth 40%', 'Capital preservation 50%, income 50%'])}",
            "",
            "Section 5. Trusted contact person",
            f"Name: {self.fake.name()}    Relationship: {self.pick(RELATIONSHIPS)}    Phone: {self.phone()}",
            "",
            "Section 6. Politically exposed persons and third parties",
            "Are you a politically exposed person, or a family member or close associate of one?  No",
            "Will anyone other than you give instructions for this account?  No",
        ]
        if tricky:
            lines += [
                "",
                "Section 7. Beneficiary (TFSA and RRSP only, optional)",
                f"Name: {self.fake.name()}    Relationship: {self.pick(RELATIONSHIPS)}    Share: 100%",
            ]
        lines += [
            "",
            f"Section {8 if tricky else 7}. Declaration",
            "I confirm that the information in this form is complete and accurate, and I will tell you",
            "about any material change.",
            "Client signature: ______________________    Date: ____________",
            "Advisor signature: _____________________",
        ]
        return "\n".join(lines)

    # ---- beneficiary form -----------------------------------------------------
    def beneficiary_form(self, i: int, tricky: bool) -> str:
        firm, name = self.pick(FIRMS), self.fake.name()
        plan = self.pick(["RRSP", "TFSA", "RRIF"])
        if tricky:
            new_beneficiary = self.fake.name()
            return "\n".join([
                f"{self.fake.city()}, {long_date(self.weekday_in_2026())}",
                "",
                f"To: Client Services, {firm}",
                f"Re: My {plan}, account {self.account_no()}",
                "",
                f"Please change the beneficiary of this account to {new_beneficiary}, my "
                f"{self.pick(RELATIONSHIPS).lower()}, for 100% of the account, effective immediately.",
                "This replaces any beneficiary I named for this account before.",
                "",
                "Thank you,",
                "",
                name,
                "(signed)",
            ])
        people = [self.fake.name() for _ in range(self.rng.randint(1, 3))]
        lines = [
            firm.upper(),
            self.pick(["DESIGNATION OF BENEFICIARY", "BENEFICIARY DESIGNATION FOR REGISTERED PLANS", "CHANGE OF BENEFICIARY FORM"]),
            "",
            f"Plan type: {plan}    Plan number: {self.account_no()}",
            f"{'Holder' if plan == 'TFSA' else 'Annuitant'}: {name}",
        ]
        if plan == "TFSA":
            lines.append(f"Successor holder (spouse or common-law partner only): {self.pick([self.fake.name(), 'None'])}")
        if plan == "RRIF":
            lines.append(f"Successor annuitant (spouse or common-law partner only): {self.pick([self.fake.name(), 'None'])}")
        lines += ["", "Primary beneficiaries", f"{'Name':<30}{'Relationship':<16}{'Share':>6}"]
        for person, share in zip(people, self.shares(len(people))):
            lines.append(f"{person:<30}{self.pick(RELATIONSHIPS):<16}{share:>5}%")
        lines += [
            "",
            f"Contingent beneficiary: {self.fake.name()}",
            "",
            "I revoke any earlier beneficiary designation for this plan.",
            "Residents of Quebec: beneficiary designations for this plan must be made in a will.",
            "",
            "Signature of holder or annuitant: ______________________    Date: ____________",
            "Witness: ______________________",
        ]
        return "\n".join(lines)

    # ---- other -----------------------------------------------------------------
    def other(self, i: int, kind: str) -> str:
        firm, name, advisor = self.pick(FIRMS), self.fake.name(), self.fake.name()
        when = long_date(self.weekday_in_2026())
        if kind == "cover_letter":
            return "\n".join([
                firm.upper(), when, "", name, self.fake.address(), "",
                f"Dear {name.split()[0]},",
                "",
                f"Your 2025 tax package is enclosed. It includes your T5 and T5008 slips for account {self.account_no()},",
                "and a summary of the income and dispositions reported on them.",
                "",
                "If you hold registered plans with us, RRSP contribution receipts were mailed separately.",
                "Please call your advisor if you have any questions.",
                "",
                "Sincerely,",
                "Client Services",
            ])
        if kind == "newsletter":
            return "\n".join([
                f"{firm.upper()}: MARKET PERSPECTIVES, FALL 2026",
                "",
                "Markets were volatile this quarter as investors weighed interest rates and trade policy.",
                "Our portfolio managers kept a balanced stance and continue to favour quality companies.",
                "",
                "Planning reminders",
                "- RRSP season: contributions in the first 60 days of a year can be deducted on the previous year's return.",
                "- Your quarterly statement is now available online.",
                "- Check your TFSA contribution room in CRA My Account before you contribute.",
                "",
                "This newsletter is for information only and is not investment advice.",
            ])
        if kind == "meeting_notes":
            return "\n".join([
                "ANNUAL REVIEW: MEETING NOTES",
                f"Client: {name}    Advisor: {advisor}    Date: {when}",
                "",
                "Discussion",
                "- Client confirmed that their risk tolerance and time horizon have not changed.",
                "- Client wants to name a new trusted contact person. We will send a KYC update form for e-signature.",
                "- Reviewed the TFSA beneficiary. No change for now.",
                "- Agreed to top up the RRSP before the contribution deadline.",
                "",
                "Action items",
                f"- {advisor}: send the KYC update form this week.",
                "- Client: confirm the trusted contact person's phone number.",
            ])
        if kind == "invoice":
            aum = self.amount(250_000, 2_500_000)
            fee = aum * 0.011 / 4
            return "\n".join([
                firm.upper(),
                f"INVOICE    Invoice number: INV-2026-{self.rng.randint(10000, 99999)}    Date: {when}",
                "",
                f"Bill to: {name}",
                "Description: Discretionary portfolio management fee, third quarter of 2026",
                f"Average assets under management: {money(aum)}    Annual fee rate: 1.10%",
                f"Fee for the quarter: {money(fee)}",
                f"HST (13%): {money(fee * 0.13)}",
                f"Total: {money(fee * 1.13)}",
                "",
                f"The total will be debited from account {self.account_no()} within 10 business days.",
            ])
        if kind == "address_change":
            return "\n".join([
                when, "",
                f"To: Client Services, {firm}",
                "Re: Change of address",
                "",
                "Please update my mailing address and phone number on all of my accounts.",
                f"Old address: {one_line(self.fake.address())}",
                f"New address: {one_line(self.fake.address())}",
                f"New phone number: {self.phone()}",
                "",
                "Thank you,",
                name,
            ])
        return "\n".join([  # privacy_notice
            firm.upper(),
            "PRIVACY NOTICE: HOW WE COLLECT, USE AND SHARE YOUR PERSONAL INFORMATION",
            "",
            "We collect personal information to open and service your accounts, to meet our know-your-client",
            "obligations under securities rules, and to meet tax reporting requirements.",
            "We share it only with service providers who help us run your accounts, and as the law requires.",
            "You can ask to see or correct the personal information we hold about you at any time.",
            "",
            f"Questions? Contact our Privacy Officer at privacy@{firm.split()[0].lower()}.example.",
        ])


def build(per_type: int, seed: int) -> list[tuple[str, str, bool, str]]:
    """Return (doc_type, variant, tricky, text) for every document, in a shuffled order."""
    maker = Maker(seed)
    items = []
    for doc_type in DOC_TYPES[:-1]:
        make = getattr(maker, doc_type)
        for i in range(per_type):
            tricky = i == per_type - 1
            variant = TRICKY_NOTES[doc_type] if tricky else "standard"
            items.append((doc_type, variant, tricky, make(i, tricky)))
    for i in range(per_type):
        kind, note, tricky = OTHER_KINDS[i % len(OTHER_KINDS)]
        items.append(("other", note, tricky, maker.other(i, kind)))
    maker.rng.shuffle(items)
    return items


def write_corpus(data_dir: Path = DATA_DIR, per_type: int = 6, seed: int = 42) -> int:
    docs_dir = data_dir / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    for old in docs_dir.glob("doc_*.txt"):
        old.unlink()
    items = build(per_type, seed)
    with open(data_dir / "labels.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["doc_id", "doc_type", "variant", "tricky"])
        for n, (doc_type, variant, tricky, text) in enumerate(items, start=1):
            doc_id = f"doc_{n:03d}"
            (docs_dir / f"{doc_id}.txt").write_text(text + "\n", encoding="utf-8")
            writer.writerow([doc_id, doc_type, variant, "yes" if tricky else "no"])
    return len(items)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--per-type", type=int, default=6, help="documents per type (default 6)")
    parser.add_argument("--seed", type=int, default=42, help="random seed (default 42)")
    args = parser.parse_args()
    n = write_corpus(DATA_DIR, args.per_type, args.seed)
    print(f"Wrote {n} documents to {DATA_DIR / 'docs'} and the right answers to {DATA_DIR / 'labels.csv'}.")


if __name__ == "__main__":
    main()
