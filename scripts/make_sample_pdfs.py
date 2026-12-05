"""Writes the two invented sample documents (laptop guide, gym terms) to data/samples/.
The FamilySpan policy guide there was supplied separately. Every name, price and rule is made up."""
from pathlib import Path

from fpdf import FPDF

OUT = Path(__file__).resolve().parent.parent / "data" / "samples"

LAPTOP = ("Lumenbook", "LB-02", [
    ("1. The Lumenbook range", [
        "Lumenbook Air 13, Lumenbook Pro 14 and Lumenbook Studio 16 are sold by Lumen Devices. "
        "All three ship with a charger, a USB-C cable and a printed quick-start card.",
        ("Model", "Screen", "RAM", "Storage", "Price"),
        ("Air 13", "13.3 in, 60 Hz", "8 GB", "256 GB", "Rs. 54,990"),
        ("Pro 14", "14.2 in, 120 Hz", "16 GB", "512 GB", "Rs. 89,990"),
        ("Studio 16", "16.0 in, 120 Hz", "32 GB", "1 TB", "Rs. 1,49,990"),
        "RAM is soldered and cannot be upgraded on any model. Storage can be replaced on the Studio 16 only.",
    ]),
    ("2. Battery and charging", [
        "Rated battery life for video playback: Air 13, 15 hours; Pro 14, 12 hours; Studio 16, 9 hours. "
        "Real use is usually lower. The Pro 14 and Studio 16 charge from 0 to 50 percent in 30 minutes "
        "with the supplied 100 W charger. The Air 13 ships with a 45 W charger and does not fast charge.",
        "Battery health below 80 percent of original capacity within 12 months is covered by the warranty.",
    ]),
    ("3. Warranty and service", [
        "Every Lumenbook has a 12 month limited warranty from the date of invoice. Lumen Care adds a second "
        "year for Rs. 4,999 on the Air 13, Rs. 7,999 on the Pro 14 and Rs. 11,999 on the Studio 16, and must be "
        "bought within 30 days of purchase.",
        "Accidental damage, liquid damage and screen cracks are not covered by the warranty. "
        "Lumen Care Plus (Rs. 9,999 on the Pro 14) adds one accidental damage claim per year, with a Rs. 2,500 excess.",
    ]),
    ("4. Returns", [
        "A Lumenbook can be returned within 10 days of delivery if it is unused, in its box and with all "
        "accessories. Opened or used laptops can be exchanged for another Lumenbook within 10 days, but not refunded. "
        "Refunds go to the original payment method within 7 business days of the laptop reaching the warehouse.",
        "Software licences, once activated, are not refundable.",
    ]),
    ("5. Ports and wireless", [
        "Air 13: 2 x USB-C, headphone jack. Pro 14: 2 x USB-C, 1 x USB-A, HDMI, headphone jack, SD card slot. "
        "Studio 16: 3 x USB-C, 1 x USB-A, HDMI, headphone jack, SD card slot. All models support Wi-Fi 6E. "
        "Only the Studio 16 has a dedicated graphics card.",
        "Support: chat and phone, 9 am to 9 pm every day. The warranty desk does not accept walk-ins.",
    ]),
])

GYM = ("Voltrail Fitness", "VF-07", [
    ("1. Membership plans", [
        "Voltrail Fitness has three plans. All plans include access to every Voltrail club in your home city.",
        ("Plan", "Monthly fee", "Joining fee", "Minimum term", "Guest passes"),
        ("Flex", "Rs. 2,499", "Rs. 1,500", "1 month", "0"),
        ("Core", "Rs. 1,799", "Rs. 999", "6 months", "2 per month"),
        ("Annual", "Rs. 1,299", "Rs. 0", "12 months", "4 per month"),
        "Fees are charged on the 1st of each month by auto-debit. A failed debit adds a Rs. 300 late fee.",
    ]),
    ("2. Access and hours", [
        "Clubs are open 5 am to 11 pm on weekdays and 6 am to 9 pm on weekends and public holidays. "
        "The pool and steam room are available at Voltrail Premier clubs only and are not part of the Flex plan.",
        "Members must be 16 or older. Members aged 16 and 17 need a parent or guardian to sign the form, "
        "and may not use the free-weights area without a trainer.",
    ]),
    ("3. Freezing and cancelling", [
        "A membership can be frozen for up to 60 days in any 12 months, at Rs. 200 per month, with at least "
        "7 days' written notice. Flex members cannot freeze.",
        "Cancelling needs 30 days' written notice. During the minimum term, cancelling early costs the fees for "
        "the remaining months, capped at 3 months. The joining fee is never refunded.",
        "A medical cancellation with a doctor's certificate waives the early-cancellation charge. "
        "Moving more than 25 km away from every Voltrail club also qualifies.",
    ]),
    ("4. Personal training and classes", [
        "Group classes are included in Core and Annual plans. On Flex, each class costs Rs. 250. "
        "Personal training sessions cost Rs. 1,200 for one hour, or Rs. 10,000 for a pack of 10 sessions. "
        "Training packs expire 6 months after purchase.",
        "Class bookings open 48 hours ahead and can be cancelled up to 4 hours before. "
        "A no-show costs one guest pass or Rs. 150.",
    ]),
    ("5. Lockers, guests and conduct", [
        "Day lockers are free; a personal locker costs Rs. 400 per month. Voltrail is not responsible for "
        "belongings left in day lockers overnight. Guests must be 16 or older, carry photo ID and sign in at the desk.",
        "Support: members@voltrail.invalid, Monday to Saturday, 10 am to 7 pm.",
    ]),
])


def build(spec, name: str) -> None:
    brand, code, sections = spec
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    for n, (heading, items) in enumerate(sections, 1):
        pdf.add_page()
        pdf.set_font("Helvetica", size=8)
        pdf.cell(0, 6, f"{brand.upper()} / {code}  -  Fictional test specimen  -  Page {n} of {len(sections)}", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 10, heading, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", size=10)
        rows = []
        for it in items:
            if isinstance(it, tuple):
                rows.append(it)
                continue
            if rows:
                with pdf.table() as t:
                    for r in rows:
                        t.row(r)
                rows = []
            pdf.multi_cell(0, 6, it, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        if rows:
            with pdf.table() as t:
                for r in rows:
                    t.row(r)
        pdf.set_font("Helvetica", "I", 8)
        pdf.ln(3)
        pdf.multi_cell(0, 5, "Fictional test specimen. This document describes an invented product and cannot be used to buy anything.")
    OUT.mkdir(parents=True, exist_ok=True)
    pdf.output(str(OUT / name))


if __name__ == "__main__":
    build(LAPTOP, "lumen-lumenbook.pdf")
    build(GYM, "voltrail-gym-terms.pdf")
    print("written to", OUT)
