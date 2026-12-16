# Migracje bazy — proces sprzedaży (P1–P3)

Migracje wykonuje `ensure_schema()` przy starcie aplikacji. Dodają **tylko nowe kolumny** (nic nie usuwają, nie
nadpisują danych leadów). Stare leady mają w nowych polach `NULL` i nie są blokowane wstecz — bramki działają
dopiero przy zmianie etapu albo wysyłce oferty.

## P1 — bramki etapów

| Tabela | Kolumna | Typ | Do czego |
|---|---|---|---|
| leads | client_type | VARCHAR(20) | typ klienta: firma / prywatna / agencja / partner |
| leads | country | VARCHAR(4) | kraj (PL, LT, DE, RO…); pusty = podpowiedź z danych leada |
| leads | lost_reason | VARCHAR(30) | powód straty |
| leads | lost_comment | TEXT | komentarz do powodu straty (opcjonalny) |
| leads | win_confirmation | VARCHAR(20) | podstawa wygranej: umowa / mail |
| leads | call_answers | TEXT (JSON) | odpowiedzi z telefonu potwierdzającego |
| leads | response_alert_at | TIMESTAMP | kiedy zgłoszono przekroczony czas reakcji (P2) |
| activities | outcome | VARCHAR(20) | wynik kontaktu: odebral / nie_odebral / odpisal / bez_odpowiedzi |
| stage_history | reason, note | VARCHAR(30), TEXT | powód / podstawa przy tej zmianie etapu |

Cofnięcie (PostgreSQL; najpierw wdrożyć poprzednią wersję kodu):

```sql
ALTER TABLE leads DROP COLUMN client_type, DROP COLUMN country, DROP COLUMN lost_reason, DROP COLUMN lost_comment,
  DROP COLUMN win_confirmation, DROP COLUMN call_answers, DROP COLUMN response_alert_at;
ALTER TABLE activities DROP COLUMN outcome;
ALTER TABLE stage_history DROP COLUMN reason, DROP COLUMN note;
```

Awaryjne wyłączenie bramek bez cofania kodu: zmienna `STAGE_GATES=0` w Railway.

## P2 i P3

Bez nowych kolumn poza powyższymi — nowe wskaźniki liczą się z istniejących danych (historia etapów, zadania,
`handled_at`, oferty). Ustawienia (cele, kurs EUR) są w tabeli `app_settings` (klucze `sales_targets`, `fx_EUR`);
cofnięcie: `DELETE FROM app_settings WHERE key IN ('sales_targets', 'fx_EUR', 'fx_EUR_date');`.

## Sprawy z poczty: sprawdzanie, czy już załatwione

Dwie nowe kolumny w `mail_tasks` (dodawane przy starcie przez `ensure_schema`):
`checked_at` (kiedy agent sprawdził sprawę w poczcie i CRM) i `check_note` (co znalazł).
Cofnięcie:

```sql
ALTER TABLE mail_tasks DROP COLUMN checked_at, DROP COLUMN check_note;
```

Sprawy zamknięte przez agenta mają `done_how = 'zrobione — widać w poczcie'`; przywrócenie wszystkich naraz:
`UPDATE mail_tasks SET status = 'open', done_at = NULL, done_how = 'przywrócona ręcznie' WHERE done_how = 'zrobione — widać w poczcie';`

## Testy produktów (leady z formularzy Meta)

Nowa tabela `product_test_leads` (tworzy ją `db.create_all()` przy starcie — w obu CRM, w CRM LT/DE zostaje pusta, bo bez
zmiennych `META_*` funkcja jest wyłączona). Kod: `parts/testy_produktow.py`, widok `templates/crm/testy_produktow.html`.

| Kolumna | Typ | Do czego |
|---|---|---|
| id | INTEGER | klucz |
| product | VARCHAR(80) | produkt (Glambot, z `META_FORM_PRODUCTS` albo „Inny”) |
| market | VARCHAR(2) | rynek (pl) |
| meta_lead_id | VARCHAR(40), UNIQUE | id leada w Meta — brak duplikatów |
| meta_form_id, form_name | VARCHAR(40), VARCHAR(300) | formularz Meta |
| ad_name, campaign_name, platform | VARCHAR(300), VARCHAR(300), VARCHAR(20) | reklama, kampania, fb / ig |
| full_name, email, phone | VARCHAR(200), VARCHAR(200), VARCHAR(60) | dane kontaktowe |
| answers | TEXT (JSON) | wszystkie `field_data` z polskimi nazwami pytań |
| meta_created_at, received_at | TIMESTAMP | kiedy wypełniono formularz / kiedy wpadło do CRM |
| status | VARCHAR(20) | nowy / w_kontakcie / oferta / odrzucony / przeniesiony |
| notes | TEXT | notatka zespołu |
| converted_lead_id | INTEGER | lead utworzony przyciskiem „Przenieś do leadów” |

Ustawienia w `app_settings` (klucze `meta_leads_*`: błędy, ostatni webhook / pobranie, formularze, strona, subskrypcja,
ponowienia). Powiadomienia w dzwonku: `notices.kind = 'produkt'`. Leady przeniesione do lejka to zwykłe wiersze `leads`
(źródło „Meta – … (test)”) — cofnięcie ich nie usuwa.

Cofnięcie (najpierw wdrożyć poprzednią wersję kodu albo usunąć zmienne `META_*` z Railway):

```sql
DROP TABLE product_test_leads;
DELETE FROM app_settings WHERE key LIKE 'meta_leads%';
DELETE FROM notices WHERE kind = 'produkt';
```

## Listy z Excela — `contact_lists`, `contact_list_items` (16.12.2026)

Dwie nowe tabele (tworzy je `db.create_all()` przy starcie w obu CRM; w menu zakładka jest w CRM LT/DE: Kampanie →
Listy z Excela). Kod: `parts/listy_kontaktow.py`, widoki `templates/crm/listy.html`, `templates/crm/lista.html`.
Nowa biblioteka: `openpyxl==3.1.5` (czytanie plików .xlsx).

`contact_lists` — jedna lista z pliku:

| Kolumna | Typ | Do czego |
|---|---|---|
| id | INTEGER | klucz |
| name, filename | VARCHAR(200) | nazwa listy, nazwa wgranego pliku |
| market | VARCHAR(2) | rynek (język maili, skrzynka nadawcy, filtr widoku) |
| sender_id | INTEGER | od kogo idą maile |
| instruction | TEXT | o czym i do kogo piszemy (dla Claude'a) |
| columns | TEXT (JSON) | kolumny z pliku |
| status | VARCHAR(20) | kolejka: szkic / trwa / pauza / koniec |
| rate_per_hour, hour_from, hour_to, daily_max | INTEGER | tempo kolejki (domyślnie 5/h, 9–17, 40 dziennie) |
| created_by, created_at, started_at, last_sent_at | INTEGER, TIMESTAMP | kto, kiedy |

`contact_list_items` — jedna osoba z listy:

| Kolumna | Typ | Do czego |
|---|---|---|
| id, list_id | INTEGER | klucz, lista |
| email, name, company, phone, city | VARCHAR | dane rozpoznane w pliku |
| data | TEXT (JSON) | cały wiersz z pliku |
| status | VARCHAR(20) | nowy / szkic / gotowy / wyslany / odpisal / blad / pominiety |
| subject, body | VARCHAR(300), TEXT | mail (napisany przez Claude'a, poprawiony przez człowieka) |
| note | VARCHAR(300) | powód pominięcia, błąd, uwaga Claude'a |
| drafted_at, approved_at, sent_at, replied_at | TIMESTAMP | kiedy napisany / zatwierdzony / wysłany / odpowiedź |
| message_id, reply_snippet | VARCHAR(400), VARCHAR(600) | nasz Message-ID, początek odpowiedzi |
| lead_id | INTEGER | lead zrobiony z tej osoby |

Powiadomienia o odpowiedziach: `notices.kind = 'lista'`. Leady zrobione z odpowiedzi to zwykłe wiersze `leads`
(źródło „Lista: …”) — cofnięcie ich nie usuwa. Zmienne (opcjonalne): `LIST_DAILY_MAX` (domyślnie 60 maili dziennie ze
wszystkich list), `LIST_AI_MODEL`, `CONTACT_LISTS=0` wyłącza kolejkę i sprawdzanie odpowiedzi.

Cofnięcie (najpierw wdrożyć poprzednią wersję kodu albo ustawić `CONTACT_LISTS=0`):

```sql
DROP TABLE contact_list_items;
DROP TABLE contact_lists;
DELETE FROM notices WHERE kind = 'lista';
```

### Kolumna `contact_list_items.consent` (16.12.2026)

`consent VARCHAR(200)` — zgoda na mail z rozmowy (kiedy, kanał, kto), np. „12.01, telefon (Bartek)”. Dodaje ją przy
starcie `ALTER TABLE contact_list_items ADD COLUMN consent VARCHAR(200)` (tylko gdy tabela jest, a kolumny nie ma);
dotychczasowe wiersze mają NULL. Na rynkach z `LIST_CONSENT_MARKETS` (domyślnie `de`) mail z listy nie wyjdzie, dopóki
pole jest puste — ani przyciskiem, ani z kolejki. Wgranie kolejnej wersji pliku (Uzupełnij) i narzędzie konektora
`contact_list_upsert` tylko dopisują i uzupełniają wiersze, niczego nie kasują; wpisanej w CRM zgody plik nie nadpisuje.

Cofnięcie (najpierw poprzednia wersja kodu; zgody wpisane w CRM przepadną):

```sql
ALTER TABLE contact_list_items DROP COLUMN consent;
```
