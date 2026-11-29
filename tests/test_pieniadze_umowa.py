"""Ścieżki z pieniędzmi w Customer Journey (journey.py — ten sam plik w CRM PL i LT/DE): kwoty słownie w trzech
językach, VAT i brutto w umowie, umowa DOCX z kwotami, pozycja i mail faktury, kwota w groszach dla inFakt, NIP."""
import io
from datetime import date

import pytest
from docx import Document

import journey

TODAY = date(2026, 11, 29)


def make_nip(prefix):
    """Poprawny NIP z 9 cyfr (suma kontrolna jak w journey.nip_valid)."""
    s = sum(int(a) * w for a, w in zip(prefix, (6, 5, 7, 2, 3, 4, 5, 6, 7))) % 11
    assert s != 10, "wybierz inne cyfry"
    return f"{prefix}{s}"


@pytest.mark.parametrize("amount,words", [
    (1, "jeden złoty 00/100"),
    (2, "dwa złote 00/100"),
    (5, "pięć złotych 00/100"),
    (12, "dwanaście złotych 00/100"),
    (21, "dwadzieścia jeden złotych 00/100"),
    (22, "dwadzieścia dwa złote 00/100"),
    (1000, "tysiąc złotych 00/100"),
    (2000, "dwa tysiące złotych 00/100"),
    (5000, "pięć tysięcy złotych 00/100"),
    (6027, "sześć tysięcy dwadzieścia siedem złotych 00/100"),
    (6150.5, "sześć tysięcy sto pięćdziesiąt złotych 50/100"),
    (12000, "dwanaście tysięcy złotych 00/100"),
    (1234567.89, "milion dwieście trzydzieści cztery tysiące pięćset sześćdziesiąt siedem złotych 89/100"),
])
def test_amount_in_polish_words(amount, words):
    assert journey.amount_words(amount, "PLN") == words


def test_amount_in_words_other_currencies_and_languages():
    assert journey.amount_words(1300, "EUR") == "tysiąc trzysta euro 00/100"
    assert journey.lt_amount_words(1300) == "vienas tūkstantis trys šimtai eurų 00 ct"
    assert journey.lt_amount_words(1300.5) == "vienas tūkstantis trys šimtai eurų 50 ct"
    assert journey.lt_amount_words(1) == "vienas euras 00 ct"
    assert journey.lt_amount_words(2) == "du eurai 00 ct"
    assert journey.lt_amount_words(11) == "vienuolika eurų 00 ct"
    assert journey.lt_amount_words(21) == "dvidešimt vienas euras 00 ct"
    assert journey.de_amount_words(2100) == "zweitausendeinhundert Euro 00/100"
    assert journey.amount_words_for("de", 2100) == journey.de_amount_words(2100)
    assert journey.amount_words_for("lt", 1300) == journey.lt_amount_words(1300)
    assert journey.amount_words_for("pl", 1300, "PLN") == "tysiąc trzysta złotych 00/100"


def test_money_format_and_amount_parsing():
    assert journey.money(4900) == "4 900,00"
    assert journey.money(1234567.5) == "1 234 567,50"
    assert journey.parse_amount("6 500,50") == 6500.5
    assert journey.parse_amount("6 500") == 6500
    assert journey.parse_amount("6500") == 6500
    for bad in ("0", "-5", "abc", "", None):
        assert journey.parse_amount(bad) is None, bad
    # kwota dla inFakt w groszach — bez błędów zaokrągleń
    assert journey.to_grosze("6500,50") == 650050
    assert journey.to_grosze("19.99") == 1999
    assert journey.to_grosze("0,1") == 10
    assert journey.to_grosze("x") is None


def test_contract_pl_vat_and_gross():
    ctx = journey.contract_context({"cena_netto": "5000", "daty_wydarzenia": "12.12.2026, 13.12.2026",
                                    "nazwa_wydarzenia": "Gala **Roku**"}, 42, TODAY)
    assert ctx["cena_netto"] == "5 000,00" and ctx["cena_netto_slownie"] == "pięć tysięcy złotych 00/100"
    assert ctx["vat_stawka"] == "23%" and ctx["vat_kwota"] == "1 150,00"
    assert ctx["cena_brutto"] == "6 150,00" and ctx["cena_brutto_slownie"] == "sześć tysięcy sto pięćdziesiąt złotych 00/100"
    assert ctx["waluta"] == "zł" and ctx["numer_umowy"] == "42/2026"
    assert ctx["liczba_dni"] == "2" and ctx["data_wydarzenia"] == "12.12.2026"
    assert "**" not in ctx["nazwa_wydarzenia"], "dane nie zmieniają pogrubień w umowie"
    ctx = journey.contract_context({"cena_netto": "4065", "vat": "8"}, 1, TODAY)
    assert ctx["vat_stawka"] == "8%" and ctx["vat_kwota"] == "325,20" and ctx["cena_brutto"] == "4 390,20"
    ctx = journey.contract_context({"cena_netto": "5000", "vat": "0"}, 1, TODAY)
    assert ctx["vat_kwota"] == "0,00" and ctx["cena_brutto"] == "5 000,00", "PL: 0% widać w umowie"
    blank = journey.contract_context({}, 1, TODAY)
    assert blank["cena_netto"] == journey.DOTS and blank["cena_brutto"] == journey.DOTS, "bez kwoty — do uzupełnienia"


def test_contract_lt_de_reverse_charge():
    ctx = journey.contract_context({"cena_netto": "1300"}, 7, TODAY, code="lt")
    assert ctx["waluta"] == "EUR" and ctx["vat_stawka"] == "0%" and ctx["vat_kwota"] == ""
    assert ctx["cena_brutto"] == "1 300,00" and ctx["cena_brutto_slownie"] == "vienas tūkstantis trys šimtai eurų 00 ct"
    ctx = journey.contract_context({"cena_netto": "2100"}, 7, TODAY, code="de")
    assert ctx["cena_netto_slownie"] == "zweitausendeinhundert Euro 00/100" and ctx["vat_kwota"] == ""


@pytest.mark.parametrize("code", ["pl", "lt", "de"])
def test_contract_docx_has_amounts_and_no_empty_fields(code):
    net = {"pl": "5000", "lt": "1300", "de": "2100"}[code]
    ctx = journey.contract_context({"cena_netto": net, "daty_wydarzenia": "12.12.2026"}, 42, TODAY, code=code)
    template = journey.default_template(code)
    data = journey.render_docx(template, ctx)
    text = "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)
    for t in Document(io.BytesIO(data)).tables:
        text += "\n" + "\n".join(c.text for row in t.rows for c in row.cells)
    assert f"{ctx['cena_netto']} {ctx['waluta']}" in text, "kwota netto z walutą"
    for field in ("cena_netto_slownie", "cena_brutto", "cena_brutto_slownie", "numer_umowy", "data_wydarzenia"):
        if "{{ " + field + " }}" in template:
            assert ctx[field] in text, field
    assert "{{" not in text and "}}" not in text, "żadne pole wzoru nie zostało niewypełnione"


def test_invoice_line_and_mail():
    days = [date(2026, 12, 12), date(2026, 12, 13)]
    pl = journey.invoice_service_name(None, days[:1], "Gala", code="pl")
    assert pl == "Usługa udostępnienia robota humanoidalnego Unitree G1 wraz z obsługą operatora „Gala” — 12.12.2026"
    lt = journey.invoice_service_name("Unitree G1", days, code="lt")
    assert lt.startswith("Humanoidinio roboto Unitree G1 nuoma") and " / Wynajem robota humanoidalnego" in lt
    assert lt.endswith("12.12.2026, 13.12.2026")
    de = journey.invoice_service_name("Unitree G1", days[:1], code="de")
    assert de.startswith("Vermietung des humanoiden Roboters") and "/ Wynajem robota" in de
    for text in (pl, lt, de):
        assert "rental" not in text.lower() and "service" not in text.lower(), "nigdy po angielsku"
    owner = {"full_name": "Bartosz Wysocki", "email": "bartek@example.com", "phone": "+48 600 000 000"}
    pay = date(2026, 12, 27)
    subject, body = journey.invoice_email("5/12/2026", days, pay, owner, code="pl")
    assert subject == "Faktura 5/12/2026 — 33Bots" and "Termin płatności: 27.12.2026" in body and "Bartosz Wysocki" in body
    subject, body = journey.invoice_email("", days, pay, owner, code="lt")
    assert subject == "Sąskaita faktūra – 33Bots" and "Mokėjimo terminas: 2026-12-27" in body
    subject, body = journey.invoice_email("7/2026", days, pay, owner, code="de")
    assert subject == "Rechnung 7/2026 – 33Bots" and "Zahlungsziel: 27.12.2026" in body


def test_nip_checksum_and_never_our_own():
    client = make_nip("526025027")
    assert journey.nip_valid(client) and journey.nip_valid(f"{client[:3]}-{client[3:6]}-{client[6:8]}-{client[8:]}")
    assert not journey.nip_valid(client[:9] + str((int(client[9]) + 1) % 10)), "zła cyfra kontrolna"
    assert not journey.nip_valid("123") and not journey.nip_valid("")
    own = sorted(journey.OWN_NIPS)[0]
    assert journey.nip_valid(own)
    text = f"Wykonawca: NIP {own}\nZamawiający: NIP: PL {client}"
    assert journey.find_nip(text) == client, "nasz NIP z umowy nigdy nie trafia na fakturę klienta"
    assert journey.find_nip(f"NIP {own}") == ""
