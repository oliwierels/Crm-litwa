# Pracownicy AI (wspólne dla CRM PL i CRM LT/DE)

Kod: `parts/pracownicy_ai.py` (limity, weryfikator, artefakty, narzędzia i konektor agenta),
`parts/pracownicy_ai_zlecenia.py` (zlecenia opracowywane z Claude'em i widoki). Widoki: `templates/crm/pracownicy.html`,
`pracownik.html`, `pracownik_zlecenie.html`, `pracownik_artefakt.html`, `_dyktowanie.html`, `_aiw_potrzeba.html`,
`_aiw_styles.html`.
Testy: `tests/test_pracownicy_ai.py`. Zakładka w menu: **Pracownicy AI**.

## Po co

Pracownik AI (Pracownik 1, 2, 3…) dostaje **zlecenia** i realizuje je sam, bez zatwierdzania każdego maila: szuka firm,
pisze, odpisuje, robi follow-upy, wycenia z kalkulatora CRM, wysyła oferty PDF i tworzy w CRM artefakty. W kodzie
**nie ma jednego procesu** (np. „outreach do agencji”) — jak pracować, ustala każde zlecenie.

## Strony w CRM — z perspektywy osoby, która zarządza pracownikami

Nie są kopią karty leada. Najpierw to, co wymaga człowieka, potem jak idzie, a szczegóły dopiero na żądanie.

- **Pracownicy AI** (lista):
  - „Czeka na Was”: potrzeby (⛔ blokujące najpierw), pytania Claude'a, plany do zatwierdzenia, LinkedIn do wysłania,
    szkice; każda pozycja ma przycisk prosto do miejsca, gdzie się ją załatwia;
  - liczby z 7 dni dla wszystkich (wysłane, odpowiedzi i % odpowiedzi, zainteresowane, oferty, poprawki weryfikatora,
    odbite maile);
  - karty pracowników: stan jednym słowem (pracuje / przygotowanie / bez zlecenia / wstrzymany / wstrzymany
    automatycznie), główny cel z tempem i prognozą („nie zdąży przed…”), maile dziś / limit, ostatnie ważne zdarzenie;
  - z boku: sukcesy z 14 dni i weryfikator.
- **Strona pracownika** — zakładki:
  - **Przegląd**: stan i przycisk Uruchom / Wstrzymaj, braki widziane przez CRM, „Czeka na Ciebie” (potrzeby
    załatwiane od razu: Załatw → odpowiedź dla pracownika), cele z tempem, prognozą i „zdąży / nie zdąży”, ostatni
    raport, liczby (dziś i 7 dni), „Co ważnego” (tylko sukcesy i problemy, bez rutyny), LinkedIn, nowe artefakty;
  - **Zlecenia** (nowe zlecenie z dyktowaniem, cele z przyciskami Osiągnięty / Zakończ / Wznów);
  - **Firmy**, **Artefakty**;
  - **Dziennik** (filtry: maile, raporty, eksperymenty, problemy) i historia załatwionych potrzeb;
  - **Ustawienia** (limity, rozgrzewka, własna skrzynka, podłączenie agenta, zasady stałe).

Lista i przegląd liczą to samo co narzędzia agenta (`aiw_goal_info`, `aiw_kpis`, `aiw_action_items`, `aiw_head`
w `parts/pracownicy_ai_zlecenia.py`), więc człowiek i pracownik widzą te same liczby.

## Zlecenie: pomysł → pytania → plan → przygotowanie → realizacja

1. **Pomysł** — opisujesz albo dyktujesz (🎤, rozpoznawanie mowy przeglądarki) swoimi słowami, bez szablonu.
2. **✨ Opracuj z Claude'em** — Claude pisze, jak to rozumie, i zadaje pytania doprecyzowujące (warunki, rabaty, grupa
   docelowa, region, ton, co jest sukcesem, czego unikać). Odpowiadasz (też dyktując) — do 3 rund — albo „plan teraz”.
   Claude widzi **stan CRM**: skrzynkę nadawcy (jest hasło? czy CRM czyta z niej odpowiedzi?), rozgrzewkę i limity,
   SPF/DKIM/DMARC domeny nadawcy.
3. **Plan** — cel główny, mierzalne cele (liczone przez CRM z etapów firm albo zgłaszane przez pracownika), **zakres
   i źródła** („wszystkie agencje w Polsce” = szacunek całego rynku, np. ~3000, i gdzie szukać — szukanie trwa w tle
   równolegle z wysyłką), zadania z **umiejętnościami** (jak robić to dobrze) i **zasadami** do każdego zadania, zasady
   całego zlecenia, ryzyka, **wąskie gardła** i jak je obchodzimy, **segment kreatywny** (udział czasu i eksperymenty:
   hipoteza, jak sprawdzić, miara), pomysły, artefakty, raportowanie i **przygotowanie przed startem**.
   Uwagi do planu → Claude go przerabia.
4. **✅ Zatwierdź → Przygotowanie** — potrzeby z planu (osobna skrzynka do outreachu, dostęp do bazy, decyzja o rabacie…)
   i braki, które CRM widzi sam (skrzynka bez hasła, CRM nie czyta skrzynki, brak klucza Anthropic), trafiają na listę
   do odhaczenia. ⛔ = blokuje wysyłkę: w tym czasie pracownik już szuka i przygotowuje, ale nie wysyła. Po odhaczeniu
   wszystkich ⛔ zlecenie rusza samo (albo „▶ Start mimo braków”).
5. **W realizacji** — pracownik pracuje według planu; bez zatwierdzonego zlecenia nic nie wyśle.

Model: zmienna `AI_WORKER_MODEL` (domyślny w `parts/pracownicy_ai.py`). Opracowanie idzie w tle, strona odświeża się sama.

## Potrzeby i prośby pracownika (wąskie gardła)

Pracownik nie utyka po cichu: gdy coś go blokuje albo spowalnia (dostęp, skrzynka, konektor, dane, decyzja handlowa),
zgłasza to narzędziem `zglos_potrzebe`. Potrzeby (z planu, z CRM i od pracownika) są na karcie pracownika i na stronie
zlecenia; licznik w menu „Pracownicy AI” robi się żółty. Odhaczasz „✓ Zrobione” albo „Pomijamy” z odpowiedzią —
pracownik widzi ją w `moje_zadanie`.

## Weryfikator — przed każdą wysyłką

Każdy mail i każda oferta pracownika najpierw trafia do weryfikatora (Claude, `AI_WORKER_CHECK_MODEL`, domyślnie jak
wyżej). Widzi zasady zlecenia, zasady stałe, notatki o firmie, wcześniejszą korespondencję, wyceny z kalkulatora
i treść PDF. Odrzuca: wymyślone fakty, ceny spoza wycen, rabaty i obietnice spoza zasad, zły adresat / język / podpis,
wstawki szablonu, sprzeczność z korespondencją, dane wewnętrzne, nachalność, pisanie do kogoś, kto prosił o spokój.
Odrzucone — nic nie wychodzi, pracownik dostaje uwagi („✏️ do poprawki” w dzienniku) i poprawia. Weryfikator nie
działa (brak klucza, błąd) — wysyłka czeka. Statystyki: karta „Weryfikator” na liście pracowników.

## Twarde limity (kod, nie model — nie da się obejść)

| Zasada | Domyślnie |
|---|---|
| Wstrzymany pracownik nic nie wysyła ani nie zmienia. Nowy zawsze startuje wstrzymany. | — |
| Bez zatwierdzonego zlecenia — nic nie wychodzi | — |
| Godziny i dni pracy (czas polski) | 9:00–17:00, pon–pt |
| Maile dziennie do firm, które jeszcze nie odpisały (odpowiedzi w rozmowie nie liczą się) | 15 |
| Odstęp między dowolnymi dwoma mailami | 10 min |
| Maile do jednej firmy bez jej odpowiedzi / przerwa między nimi | 3 / co 4 dni |
| „Nie kontaktować”: odpowiedź „NIE”, „nie piszcie”, „proszę usunąć” itp. → CRM sam zmienia etap; adres zablokowany dla wszystkich pracowników | — |
| Adres, który jest już w CRM jako lead (dowolny etap) — tym klientem zajmuje się zespół | blokada |
| Zimny mail ma nagłówek List-Unsubscribe; follow-up idzie w wątku naszego maila, odpowiedź w wątku klienta | — |
| **Rozgrzewka skrzynki**: limit dzienny rośnie stopniowo od pierwszego dnia wysyłki | od 8, +4 dziennie, do limitu |
| **Odbicia**: zwrotka serwera z adresem firmy → etap „zły adres”; 5+ odbić i ≥ 8% wysłanych w 7 dni → pracownik sam się wstrzymuje i prosi o sprawdzenie | — |
| **Własna skrzynka** pracownika bez hasła (`SMTP_PASS_PRACOWNIK<id>`) — nic nie wychodzi (żadnej cichej wysyłki ze wspólnej skrzynki) | — |

Szukanie nie ma limitu: limity dotyczą wysyłki. Pracownik widzi „zapas firm” (na ile dni wysyłki starczy lista) i szuka
dalej, gdy spada. Weryfikator przy pierwszym mailu do firmy pilnuje też dostarczalności (bez skracaczy linków,
załączników, WIELKICH LITER, spamowych haseł; krótko i osobiście).

## Własna skrzynka pracownika

Przy dużym outreachu zalecana osobna skrzynka (najlepiej osobna domena) — zimne maile nie psują reputacji skrzynek
zespołu. Karta pracownika → „Własna skrzynka” + nazwa nadawcy (np. „Zespół 33Bots”); w Railway `SMTP_PASS_PRACOWNIK<id>`
(opcjonalnie `SMTP_HOST_PRACOWNIK<id>`, `SMTP_USER_PRACOWNIK<id>`) i skrzynka w `MAILBOXES`, żeby CRM czytał odpowiedzi.
Oferty PDF mają w stopce kontakt do opiekuna pracownika (człowieka).

## Artefakty

Pracownik tworzy w CRM, co mu pomaga i ile chce (`zapisz_artefakt`, aktualizacja = nowa wersja): raporty, tabele (CSV),
analizy (markdown), strony HTML (np. wykresy), grafiki i pliki (base64, do 5 MB — np. PNG wygenerowany kodem w sandboxie
agenta). Strony HTML i pliki otwierają się w **piaskownicy** (bez dostępu do CRM, ciasteczek i API).

## Lista firm i leady

Opcjonalna — gdy zlecenie dotyczy kontaktu z firmami: nowa → napisano → odpowiedź → zainteresowana → oferta → umowa
(albo odmowa / nie kontaktować). Firma „zainteresowana” (i dalej) dostaje leada w CRM ze źródłem „Pracownik AI: …” —
od tego miejsca widzi ją cały zespół.

## Konektor agenta

`/mcp-pracownik/<id>` z nagłówkiem `Authorization: Bearer <klucz pracownika>`. Każdy pracownik ma **własny klucz**
(karta pracownika → Podłączenie agenta → 🔑, „Nowy klucz” unieważnia stary). Klucz otwiera tylko konektor tego
pracownika — nie innych pracowników i nie zwykły konektor `/mcp/<osoba>` (ten ma `MCP_SECRET`), więc agent nie obejdzie
limitów ani weryfikatora. Agent widzi tylko narzędzia swojego pracownika: `moje_zadanie`, `lista_firm`, `dodaj_firmy`, `zmien_firme`,
`nowe_odpowiedzi`, `wyslij_mail`, `wycena`, `wyslij_oferte`, `zapisz_wpis` (raport / eksperyment / notatka /
LinkedIn), `zglos_potrzebe`, `zapisz_postep`, `zapisz_artefakt`, `moje_artefakty`, `pobierz_artefakt`. Nie ma zwykłego
`send_email`, `update_lead`.
Adres konektora i instrukcja agenta (system prompt) są na karcie pracownika. W zwykłym konektorze: `ai_workers`
(tylko odczyt — zlecenia, cele, dziennik, raporty, artefakty, statystyki weryfikatora).

## LinkedIn

Pracownik nie wysyła nic na LinkedInie (regulamin LinkedIna, pkt 8.2, zabrania botów). Przygotowuje gotowe wiadomości
(`zapisz_wpis`, typ `linkedin`), człowiek wysyła je ręcznie i klika „✓ Wysłane” na karcie pracownika.

## Pilotaż (styczeń) — przed startem

1. „Pracownik 1” ma szkic zlecenia (agencje, umowa ramowa): **✨ Opracuj z Claude'em**, odpowiedz na pytania, popraw
   i zatwierdź plan. Sprawdź nadawcę (skrzynka z hasłem SMTP w Railway).
2. Prawnik: pierwszy mail do firmy bez wcześniejszej zgody — art. 398 Prawa komunikacji elektronicznej (zgoda na
   marketing bezpośredni, także B2B). Jego odpowiedź wpisz jako odpowiedź na pytanie Claude'a / uwagę do planu.
3. Agent w Claude Managed Agents (beta): model + instrukcja z karty pracownika, serwer MCP = adres konektora (klucz
   pracownika w vault), narzędzia MCP z polityką `always_allow` (limity i weryfikator są w CRM), web search i sandbox z kodem
   włączone, **scheduled deployment** (np. dni robocze 9:20 i 13:20 czasu polskiego) i **budżet sesji** w USD.
4. „▶ Uruchom” na karcie pracownika. Codziennie: dziennik, raport, artefakty; „⏸ Wstrzymaj” zatrzymuje wszystko od razu.
