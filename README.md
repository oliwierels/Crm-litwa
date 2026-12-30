# 33bots CRM — Litwa 🇱🇹 i Niemcy 🇩🇪

Jeden CRM dla dwóch rynków — kopia polskiego CRM (Moja-apka), z interfejsem po polsku **i** po litewsku
(przełącznik 🇵🇱 PL / 🇱🇹 LT w lewym dolnym rogu, zapamiętany na urządzeniu).

**Przełącznik rynku** (🇱🇹 Litwa / 🇩🇪 Niemcy) jest na górze menu — jeden link, dwa CRM-y. Każdy lead ma swój
rynek: widok pokazuje tylko leady oglądanego rynku (z ich zadaniami, ofertami, umowami, mailami, kampaniami
i skrzynką zapytań). Link do leada z drugiego rynku sam przełącza widok. Wszystko, co idzie do klienta, jest
**w języku rynku leada** — po litewsku albo po niemiecku, nigdy po angielsku: maile, oferta (mail + PDF;
CRM odrzuca ofertę w innym języku i Claude musi ją przepisać), umowa DOCX, instrukcja bazy wiedzy (PDF),
formularz dla klienta, wycena, wiadomość WhatsApp/Viber, follow-upy, przypomnienia, faktura, kampanie.
Teksty i ustawienia rynków są w `market.py`.

Co jest inne niż w polskim CRM:
- **EUR** domyślnie (wartości leadów, kalkulator, statystyki, umowy, faktury),
- **maile do klientów po litewsku**: follow-up, oferta z Claude (mail + PDF), umowa (DOCX po litewsku,
  kwota słownie po litewsku), instrukcja bazy wiedzy (PDF po litewsku), przypomnienia, prośba o opinię,
  faktura, kampanie,
- każdy nowy lead dostaje automatycznie litewskiego maila z linkiem do krótkiego formularza
  (z o.latek@33bots.lt — `SMTP_PASS_LT`),
- umowa i faktura: odwrotne obciążenie VAT (0%, faktura „np” w inFakt) — klient z Litwy to firma z UE,
- **przeniesienie z polskiego CRM**: zakładka „Z polskiego CRM” przenosi litewskie leady razem z historią.

Tłumaczenie interfejsu: `i18n.py` (silnik) + `lt_strings.py` (słownik PL → LT). Szablony są takie same
jak w polskim CRM, więc poprawki z Moja-apka da się przenosić 1:1. Brakujący tekst zostaje po polsku —
wystarczy dopisać parę do `lt_strings.py`.

## Railway — nowy serwis

1. New Project → Deploy from GitHub repo → `oliwierels/crm-lt`, potem **Create → Database → PostgreSQL**.
2. Variables serwisu CRM:

| Zmienna | Wartość |
|---|---|
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` (Add Reference) |
| `SECRET_KEY` | dowolny długi losowy ciąg (co najmniej 32; bez stałego klucza każdy restart wylogowuje) |
| `CRM_PASSWORD` | hasło zespołu do CRM, co najmniej 12 znaków — najlepiej to samo co w CRM PL. Bez niego każdy, kto zna adres, wejdzie do CRM (strażnik pokazuje czerwony alarm). Logowanie pamięta urządzenie 30 dni; 8 błędnych prób z jednego adresu albo 100 ze wszystkich razem = 15 min blokady nowych logowań; zmiana hasła wylogowuje wszystkich. Bez logowania działają tylko formularz dla klienta, Viber, webhook WhatsApp i konektor MCP (chroni go `MCP_SECRET`) — `parts/logowanie.py` |
| `PUBLIC_URL` | (opcjonalnie) adres tego CRM, np. `https://web-production-8c630.up.railway.app` — wartość inna niż prawdziwy adres `https://…` jest ignorowana |
| `SMTP_HOST`, `SMTP_PORT` | serwer poczty cyber_Folks (465 albo 587) |
| `SMTP_USER_LT`, `SMTP_PASS_LT` | `o.latek@33bots.lt` + hasło — auto-mail z formularzem |
| `SMTP_USER_OLIWIER`, `SMTP_PASS_OLIWIER` | `o.latek@33bots.lt` + hasło — oferty i follow-upy Oliwiera |
| `SMTP_PASS_BARTEK` (+ `SMTP_USER_BARTEK`) | skrzynka Bartka, jeśli ma wysyłać z CRM |
| `INBOX_IMAP_USER`, `INBOX_IMAP_PASS` | `kontakt@33bots.lt` + hasło — zapytania z maila wpadają jako leady |
| `ANTHROPIC_API_KEY` | ten sam klucz co w polskim CRM |
| `CLICKUP_API_TOKEN`, `CLICKUP_LIST_ID` | osobna lista ClickUp dla Litwy (opcjonalnie) |
| `CLICKUP_LIST_ID_DE` (+ opcjonalnie `CLICKUP_API_TOKEN_DE`, gdy lista jest w innym workspace ClickUp) | lista ClickUp z niemieckimi leadami z reklam Meta. Leady trafiają do rynku Niemcy jako „ClickUp DE” — na tablicę i do okna alarmu jak każde inne (do klienta nic nie wychodzi samo); zaległe taski sprzed podłączenia listy bez okna alarmu |
| `INFAKT_API_KEY` | ten sam co w polskim CRM (faktury z tej samej JDG) |
| `PL_DATABASE_URL` | adres bazy **polskiego** CRM — do przeniesienia litewskich leadów (patrz niżej) |
| `CRM_DEFAULT_LANG` | `pl` (domyślnie) albo `lt` — język dla nowych urządzeń |
| `CALC_BASE_8H_LT` / `_DE`, `CALC_KM_RATE_…`, `CALC_LODGING_…`, `CALC_MIN_PRICE_…`, `CALC_ROUND_UP_FROM_…` | cennik kalkulatora w EUR, osobno dla Litwy i Niemiec — bez zmiennych działa cennik z `market.py`: Litwa 2 100 € za 8 h / 0,75 €/km / nocleg 70 € / minimum 1 900 €, Niemcy 2 500 € / 0,75 €/km / 120 € / 1 900 €; do oferty pełne setki, od 25 € reszty w górę. Dla Litwy działają też stare nazwy bez końcówki (`CALC_BASE_8H` itd.). `CALC_ROUND_TO` niczego nie zmienia |

3. Settings → Networking → Generate Domain.

## 👥 Zespół: rangi, zlecone zadania, raport dnia

Ten sam kod co w CRM PL (`team.py`, `parts/raporty_dnia.py`) — opis w README CRM PL. Różnice tutaj:

- **raport dnia jest domyślnie wyłączony** (`DAY_REPORTS=1` w Railway go włącza) — zespół składa jeden raport dziennie,
  w CRM PL; tu działa zlecanie zadań (menu → Zespół), rangi i liczby dnia z tego CRM (także narzędzie `team_reports`),
- rangi zapisują się w bazie tego CRM osobno — zmianę rangi trzeba zrobić w obu CRM.

## 🤖 Pracownicy AI (menu → Pracownicy AI)

Ten sam kod co w CRM PL (`parts/pracownicy_ai.py`, opis i kroki przed pilotażem: `docs/PRACOWNICY_AI.md`): pracownik
pracuje według zleceń opracowanych z Claude'em (pomysł → pytania → plan z zadaniami, umiejętnościami i zasadami →
zatwierdzenie), tworzy artefakty, a każdy mail i ofertę przed wysyłką czyta weryfikator; limity (godziny, maile
dziennie, odstępy, „nie kontaktować”, klienci zespołu) pilnuje kod. Tu nie ma przykładowego „Pracownika 1” — nowy pracownik pisze w języku
rynku wybranego na karcie (LT / DE). Każdy startuje wstrzymany.

## Następny krok ustawia człowiek (od 23.11.2026)

Ten sam kod co w CRM PL (`parts/nastepny_krok.py`): CRM nie dodaje już zadań sam; karta aktywnego leada bez zadania
pokazuje okno „Ustal następny krok” (✕ / Zamknij / Esc — zamknięte nie wraca do końca dnia); wygrany lead traci otwarte zadania (dalej Customer Journey), leady na Ofercie
zachowują swoje. Dawne automaty wracają po `AUTO_TASKS=1`. Litewska lista ClickUp (`CLICKUP_LIST_ID`) wpada do
zakładki „Z ClickUp” — tam leady się zatwierdza; do klienta nic nie wychodzi przed zatwierdzeniem.

## 🚨 Nowe leady — obsłużyć tego samego dnia

Każdy nowy lead (osobno dla Litwy i Niemiec) wyskakuje w oknie, które zasłania CRM na każdej stronie, aż zostanie
obsłużony: z okna można otworzyć leada, kliknąć „📞 Zadzwoniłem”, „📵 Nie odebrał → mail” albo „✉️ Mail z prośbą
o dane” (Claude pisze maila w języku klienta, Ty sprawdzasz i wysyłasz), „📄 Oferta z Claude” albo „✅ Obsłużony”.
Lead znika też sam, gdy z CRM pójdzie do niego mail, oferta, wycena albo WhatsApp, albo gdy zadanie „telefon” jest
odhaczone. Okno można odłożyć najwyżej na 10 minut; nowy lead = sygnał dźwiękowy, licznik w tytule karty
i (po włączeniu) powiadomienie przeglądarki. `LEAD_ALERT_DAYS` — z ilu dni wstecz brać leady przy pierwszym
uruchomieniu (domyślnie 2).

## 📋 Przegląd poczty przez Claude'a

Codziennie o `MAIL_REVIEW_HOURS` (domyślnie 12 i 15, czas polski) Claude przegląda odebrane i wysłane ze wszystkich
skrzynek rynku (ostatnie `MAIL_REVIEW_DAYS`, domyślnie 14 dni) i wypisuje sprawy, które czekają na nas:
nieodpisane maile, prośby o umowę / spotkanie / ofertę, przypomnienia klientów, obietnice bez pokrycia.
Od `MAIL_TASKS_SHOW_FROM` (domyślnie 16:00) sprawy pokazują się w tym samym oknie co nowe leady. „✍️ Odpowiedz
z Claude” otwiera odpowiedź z gotowym szkicem; wysłana odpowiedź (także z Outlooka) zamyka sprawę.
Lista i przycisk „🔍 Przejrzyj pocztę teraz” są też w Poczcie. Model: `MAIL_REVIEW_AI_MODEL`
(domyślnie `claude-opus-5-5`), `MAIL_REVIEW=0` wyłącza przegląd.

## Oferta PDF z czatu Claude

`prepare_offer` zapisuje szkic (mail + PDF) w zakładce Oferty. Wysyła go człowiek przyciskiem „Wyślij” albo Claude
narzędziem `send_offer` (`offer_id` i adres ze szkicu), gdy dostał polecenie lub stałą zgodę. Każda oferta wychodzi tylko
raz; druga na ten sam adres w ciągu 24 h wymaga `again=true`. Ten sam kod co w CRM PL (`parts/oferty_pomocnicze.py`).

## Poczta: ✨ Claude napisze maila

W okienku odpowiedzi / nowego maila: wpisz polecenie (np. „odpisz, że 12 grudnia jest wolny, cena jak w CRM”) albo wklej
starego maila — Claude pisze maila po polsku (lewa strona) i od razu w języku klienta (prawa). Widzi maila, na który
odpowiadasz, wątek i dane leada (cenę z kalkulatora, daty, miejsce). Nic nie wychodzi bez kliknięcia „Wyślij”.
Wersję w złym języku CRM odrzuca i Claude pisze ją jeszcze raz. Model: `MAIL_REPLY_AI_MODEL` (domyślnie `claude-opus-5-5`).

## Niemcy 🇩🇪 (ten sam serwis, te same zmienne + kilka nowych)

| Zmienna | Wartość |
|---|---|
| `MAIL_PASSWORD` | wspólne hasło skrzynek — wystarczy ono dla o.latek@ i kontakt@ w 33bots.lt **i** 33bots.de (Poczta, wysyłka, import zapytań) |
| `MAILBOXES_DE` | (opcjonalnie) inna lista skrzynek DE po przecinku — domyślnie `o.latek@33bots.de,kontakt@33bots.de` |
| `INBOX_IMAP_USER_DE`, `INBOX_IMAP_PASS_DE` | (opcjonalnie) inna skrzynka zapytań DE — domyślnie kontakt@33bots.de z `MAIL_PASSWORD` |
| `CALC_BASE_8H_DE`, `CALC_KM_RATE_DE`, `CALC_LODGING_DE`, `CALC_MIN_PRICE_DE` | cennik DE (domyślnie 2500 € / 0,75 € / 120 € / minimum 1 900 €) — km od granicy Frankfurt/Oder albo Görlitz (bliższa) |
| `WHATSAPP_TEMPLATE_DE` (+ `WHATSAPP_TEMPLATE_LANG_DE`) | zatwierdzony szablon WhatsApp po niemiecku (4 pola: data, godziny, miejsce, cena) |
| `NOTIFY_EMAILS_DE` | (opcjonalnie) gdzie wysłać powiadomienie o wypełnionym formularzu DE — domyślnie o.latek@33bots.de |

**Niemcy: nic nie wychodzi do klienta automatycznie** (w kodzie, niezależnie od zmiennych). Nowy lead DE dostaje
w CRM gotową cenę, wygenerowany mail z wyceną po niemiecku (do poprawienia w leadzie i wysłania jednym kliknięciem)
oraz wiadomość na WhatsApp/Viber; oferta z Claude też czeka na sprawdzenie w „Oferty”. Automat (mail od razu
po wpadnięciu leada i po wypełnieniu formularza) działa tylko dla Litwy.

Nadawca maila do klienta: skrzynka opiekuna leada w domenie rynku (o.latek@33bots.de), a gdy osoba jej nie ma —
kontakt@ rynku podpisana jej imieniem. Umowa DE: osobny wzór (Customer Journey → ustawienia, przy włączonym
rynku Niemcy), prawo niemieckie, kwota słownie po niemiecku, reverse charge.

## Osobny adres dla Niemiec i Litwy (od 16.12.2026)

Ten sam serwis, ta sama baza i to samo logowanie, ale rynek wynika z adresu:
**`…/de/crm/`** — zawsze tylko Niemcy, **`…/lt/crm/`** — zawsze tylko Litwa. Pod takim adresem nie ma przełącznika
rynku, wszystkie linki zostają w tym rynku, a lead z drugiego rynku otwiera się pod jego adresem. Można mieć LT i DE
otwarte w dwóch kartach bez mieszania. Stary adres `…/crm/` z przełącznikiem działa jak dawniej.

## 📇 Listy z Excela (Kampanie → Listy z Excela)

Piszesz do ludzi z pliku (np. wystawcy targów) prosto z CRM, zamiast z Claude'a i Excela:

1. Wgrywasz plik .xlsx albo CSV. CRM sam znajduje kolumny z e-mailem, osobą, firmą, telefonem i miastem, a cały wiersz
   zachowuje dla Claude'a. Od razu pomija adresy, które już są leadami, dostały mail z innej listy, są automatami
   (no-reply) albo powtarzają się w pliku (powód widać przy osobie).
2. **✨ Claude: napisz maile** — osobny mail do każdej osoby w języku rynku (w DE po niemiecku, forma „Sie”), według
   instrukcji listy i danych z wiersza. Przy każdym możesz poprawić tekst albo dać Claude'owi uwagę („krócej”).
3. Sprawdzasz i **zatwierdzasz** (pojedynczo albo „Zatwierdź wszystkie sprawdzone”).
4. Wysyłka: **✉️ Wyślij teraz** przy osobie albo **🚀 Start kolejki** — tylko zatwierdzone, powoli (domyślnie 5 na godzinę,
   9–17, pon–pt, najwyżej 40 dziennie z listy i 60 ze wszystkich list, `LIST_DAILY_MAX`). Każdy adres dostaje najwyżej
   jeden mail. Na końcu CRM dopisuje zdanie o wypisaniu się („NEIN”) i nagłówek List-Unsubscribe.
5. Odpowiedź (mail od tej osoby w Poczcie) → status „odpisał(a)” i dzwonek 📇; **➕ Zrób leada** zakłada leada z historią.

Maile idą ze skrzynki osoby w domenie rynku (`o.latek@33bots.de` itd.). Claude potrzebuje `ANTHROPIC_API_KEY`.

Każda lista ma dwie zakładki:

- **📋 Arkusz** (otwiera się domyślnie) wygląda jak Excel: te same kolumny, w tej samej kolejności.
  - Klikasz komórkę i wpisujesz; zapisuje się od razu (Enter — w dół, Tab — w prawo, Esc — cofnij).
  - Status ma podpowiedzi jak lista rozwijana, a nad tabelą są filtry po statusach i szukanie.
  - Pod tabelą: ➕ nowa firma i ➕ nowa kolumna. U góry: ⬇️ Pobierz Excel i ⬆️ Dograj nowszy Excel.
  - Wpisanie „Nie kontaktować” w Statusie pomija firmę przy mailach; inny status ją przywraca.
- **✉️ Maile**: Claude pisze maile, ty sprawdzasz i wysyłasz (opis wyżej). Trafiają tu firmy z adresem, a w DE także
  z wpisaną zgodą.

**Lista rośnie**:

- **Uzupełnij z pliku**: wgrywasz nową wersję tego samego Excela.
  - Tę samą osobę CRM rozpoznaje po e-mailu, a bez e-maila po firmie.
  - Nowe osoby i nowe kolumny są dopisywane, znane osoby uzupełniane.
  - Nikt nie jest usuwany, a zgoda wpisana w CRM zostaje.
- **Dodaj ręcznie**: firma, osoba, e-mail, telefon i dowolne pola „Kolumna: wartość”.
- Przy każdej osobie przycisk **✏️ Edytuj dane i zgodę**.
- Z czatu z Claude'em (konektor CRM):
  - `contact_lists` pokazuje listy i osoby;
  - `contact_list_upsert` dopisuje albo uzupełnia osoby i niczego nie wysyła.
- Firmy bez adresu zostają na liście jako „bez e-maila”. Claude pisze tylko tam, gdzie jest adres.
- Status z pliku „Nie kontaktować” albo „kein Interesse” pomija osobę.

**Niemcy: mail tylko po zgodzie.** Na rynkach z `LIST_CONSENT_MARKETS` (domyślnie `de`) mail z listy wychodzi tylko do
osoby z wpisaną zgodą (kiedy, kanał, kto), czyli kolumną „Zgoda na mail” w pliku albo polem przy osobie. Bez zgody nie
działa „Wyślij”, „Zatwierdź” ani kolejka.

## Przeniesienie litewskich leadów z polskiego CRM

`PL_DATABASE_URL`: jeśli polski CRM jest w innym projekcie Railway, skopiuj z jego Postgresa
**DATABASE_PUBLIC_URL** (zakładka Variables bazy). Potem w LT CRM: menu Rinkodara/Marketing →
**Z polskiego CRM** → „Przenieś teraz”. Lead jest najpierw zapisywany tutaj (z zadaniami, komentarzami,
historią etapów, ofertami, Customer Journey i dokumentami), dopiero potem usuwany z polskiego CRM.
Po pierwszym przeniesieniu nowe litewskie leady z polskiego CRM przenoszą się same co 10 minut.

## WhatsApp — wysyłka ceny z CRM (oficjalne WhatsApp Cloud API)

1. business.facebook.com → konto Meta Business (najlepiej zweryfikowane).
2. developers.facebook.com → Create App → typ Business → dodaj produkt **WhatsApp** → podepnij **osobny numer**
   (nie może być jednocześnie w zwykłej aplikacji WhatsApp).
3. Business Settings → System Users → nowy użytkownik (Admin) → Generate token z uprawnieniami
   `whatsapp_business_messaging` i `whatsapp_business_management` → to jest **stały token**.
4. WhatsApp Manager → Message templates → **Create template**: kategoria Utility, nazwa `pasiulymas_kaina`,
   język **Lithuanian (lt)**, treść (dokładnie 4 pola):

```
Laba diena! Dėkojame, kad užpildėte formą. Humanoidinio roboto Unitree G1 nuoma jūsų renginiui {{1}} ({{2}}, {{3}}) kainuotų {{4}} € be PVM.

Į kainą įskaičiuota: atvykimas, asmeninis operatorius, roboto pritaikymas jūsų renginiui ir techninė pagalba vietoje.

Ar rezervuojame šią datą?
```
   Przykłady do zgłoszenia: {{1}} = 2026-12-12, {{2}} = 18:00–22:00, {{3}} = Šiaulių arena, {{4}} = 2 000.

5. Railway → Variables:

| Zmienna | Wartość |
|---|---|
| `WHATSAPP_TOKEN` | stały token z kroku 3 |
| `WHATSAPP_PHONE_ID` | Phone number ID (WhatsApp → API Setup) |
| `WHATSAPP_TEMPLATE` | `pasiulymas_kaina` |
| `WHATSAPP_VERIFY_TOKEN` | dowolne hasło, np. `33bots-wa-2026` |
| `WHATSAPP_APP_SECRET` | App secret (App settings → Basic) — sprawdzanie podpisu webhooka |

6. Webhook (żeby odpowiedzi klientów wpadały do CRM): WhatsApp → Configuration → Callback URL
   `https://<adres LT CRM>/whatsapp/webhook`, Verify token = `WHATSAPP_VERIFY_TOKEN`, subskrybuj pole **messages**.

Przy leadzie: „🚀 Wyślij przez WhatsApp” — pierwsza wiadomość idzie jako szablon; gdy klient odpisze, odpowiedź
trafia do komentarzy leada (+ zadanie „Odpowiedz…”), a przez 24 h CRM wysyła już zwykły tekst z okienka.

## Automatyczna oferta mailem (nowe leady — tylko Litwa)

**Cena minimalna: 1 900 € netto** (`CALC_MIN_PRICE_LT`, Niemcy `CALC_MIN_PRICE_DE`) — krótkie wydarzenia blisko granicy
nie wychodzą taniej; 8 h + dalszy dojazd rośnie normalnie (np. Kłajpeda ≈ 2 600 €).

Nowy lead z godzinami i miejscem w CRM (np. „iki 4 valandų”, „Miejsce wydarzenia – Šiaulių arena”) od razu dostaje
normalny mail z ofertą po litewsku — cena (kalkulator: od granicy, nocleg, zaokrąglenie do setek od 25 €), co robi robot
(powitanie gości, rozmowa na podstawie bazy wiedzy, taniec, zdjęcia), co jest w cenie, zdjęcia z realizacji —
i **PDF oferty w załączniku** (ten sam wygląd co oferty z CRM; zapisany w „Oferty”). Bez żadnych formularzy i linków.
Lead przechodzi na „Oferta”, wartość = cena, drugi krok: follow-up mailem za 3 dni. Brak godzin albo miejsca →
nic nie wychodzi samo, lead czeka w oknie nowych leadów na człowieka. Niemcy: ten sam mail i PDF po niemiecku,
ale tylko ręcznie z karty leada.

| Zmienna | Znaczenie |
|---|---|
| `SMTP_USER_OLIWIER` + `SMTP_PASS_OLIWIER` | `o.latek@33bots.lt` — wycena od Oliwiera |
| `SMTP_USER_BARTEK` + `SMTP_PASS_BARTEK` | `b.wysocki@33bots.lt` — wycena od Bartosza (tylko adres .lt jest brany) |
| `LT_QUOTE_SENDER` | `oliwier` albo `bartek` — zawsze ta osoba (domyślnie opiekun leada) |
| `LT_AUTO_QUOTE` | `0` wyłącza automatyczną wycenę (zostaje mail z formularzem) |
