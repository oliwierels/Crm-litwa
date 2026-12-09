# Pracownicy AI (wspólne dla CRM PL i CRM LT/DE)

Kod: `parts/pracownicy_ai.py` (limity, weryfikator, artefakty, narzędzia i konektor agenta),
`parts/pracownicy_ai_zlecenia.py` (zlecenia opracowywane z Claude'em i widoki). Widoki: `templates/crm/pracownicy.html`,
`pracownik.html`, `pracownik_zlecenie.html`, `pracownik_artefakt.html`, `_dyktowanie.html`.
Testy: `tests/test_pracownicy_ai.py`. Zakładka w menu: **Pracownicy AI**.

## Po co

Pracownik AI (Pracownik 1, 2, 3…) dostaje **zlecenia** i realizuje je sam, bez zatwierdzania każdego maila: szuka firm,
pisze, odpisuje, robi follow-upy, wycenia z kalkulatora CRM, wysyła oferty PDF i tworzy w CRM artefakty. W kodzie
**nie ma jednego procesu** (np. „outreach do agencji”) — jak pracować, ustala każde zlecenie.

## Zlecenie: pomysł → pytania → plan → zatwierdzenie

1. **Pomysł** — opisujesz albo dyktujesz (🎤, rozpoznawanie mowy przeglądarki) swoimi słowami, bez szablonu.
2. **✨ Opracuj z Claude'em** — Claude pisze, jak to rozumie, i zadaje pytania doprecyzowujące (warunki, rabaty, grupa
   docelowa, region, ton, co jest sukcesem, czego unikać). Odpowiadasz (też dyktując) — do 3 rund — albo „plan teraz”.
3. **Plan** — cel główny, mierzalne cele (liczone przez CRM z etapów firm albo zgłaszane przez pracownika), zadania
   z **umiejętnościami** (jak robić to dobrze) i **zasadami** do każdego zadania, zasady całego zlecenia, ryzyka i jak je
   ograniczamy, pomysły do przetestowania (swoboda i kreatywność), artefakty do prowadzenia, raportowanie.
   Uwagi do planu → Claude go przerabia.
4. **✅ Zatwierdź** — dopiero teraz pracownik dostaje zlecenie (`moje_zadanie`), a cele pojawiają się na jego karcie.
   Bez zatwierdzonego zlecenia pracownik nic nie wyśle.

Model: `AI_WORKER_MODEL` (domyślnie `claude-opus-5-5`). Opracowanie idzie w tle, strona odświeża się sama.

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
`nowe_odpowiedzi`, `wyslij_mail`, `wycena`, `wyslij_oferte`, `zapisz_wpis` (raport / notatka / LinkedIn),
`zapisz_postep`, `zapisz_artefakt`, `moje_artefakty`, `pobierz_artefakt`. Nie ma zwykłego `send_email`, `update_lead`.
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
