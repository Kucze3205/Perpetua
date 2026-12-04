# PROTOTYP (do wyrzucenia): tokeny i Peak context — ticket #421

Gałąź `prototype/421-token-views`, nigdy nie wchodzi do `main`. Rysuje tabele tak, jak GitHub pokaże je w **Loop status**
(sekcja „Active roles”) i w **Session summary** (karta Summary runu).

Dane: prawdziwe raporty sesji z iteracji 20 — Policymaker #386 i Orchestrator #387 (`tokens_in`, `cache_read`,
`cache_write`, `tokens_out`, `peak_context`). Trzeci wiersz to reviewer #954 z ConnectWithLabview (wejście z analizy #398:
114 nowych + 2 458 830 cache read + 129 273 cache write); jego Output i model są przykładowe. Liczby formatuje obecny `k()`
z `loop_status.py` (stąd `2588.2k`).

---

## Część 1: Loop status → Active roles

### Dziś (`main`)

| Role | Model | Effort | Input | Output | Cache hit |
|---|---|---|---:|---:|---:|
| orchestrator #387 | haiku-5-5 | low | 66.4k | 2.3k | 88% |
| policymaker #386 | haiku-5-5 | low | 102.4k | 2.9k | 92% |
| reviewer #954 | opus-5-5 | high | 2588.2k | 41.2k | 95% |

### Wariant A — dwie kolumny obok „Input” (Input zostaje sumą)

| Role | Model | Effort | Input | Cache read | Cache write | Output | Cache hit |
|---|---|---|---:|---:|---:|---:|---:|
| orchestrator #387 | haiku-5-5 | low | 66.4k | 58.3k | 8.2k | 2.3k | 88% |
| policymaker #386 | haiku-5-5 | low | 102.4k | 94.0k | 8.4k | 2.9k | 92% |
| reviewer #954 | opus-5-5 | high | 2588.2k | 2458.8k | 129.3k | 41.2k | 95% |

Czytanie: Input = wszystko, co model przeczytał; obok, z czego się składa. „Nowe” (8, 10, 114) trzeba policzyć w głowie.

### Wariant B — „Input” rozbite na New / Cache read / Cache write (bez sumy)

| Role | Model | Effort | New | Cache read | Cache write | Output | Cache hit |
|---|---|---|---:|---:|---:|---:|---:|
| orchestrator #387 | haiku-5-5 | low | 8 | 58.3k | 8.2k | 2.3k | 88% |
| policymaker #386 | haiku-5-5 | low | 10 | 94.0k | 8.4k | 2.9k | 92% |
| reviewer #954 | opus-5-5 | high | 114 | 2458.8k | 129.3k | 41.2k | 95% |

Czytanie: każda liczba to osobny koszt; sumy wejścia nie ma (to był powód commita `696d489`: samo „New” = 10 wyglądało na
tysiące). Tak wyglądała tabela zaakceptowana w prototypie #335 (Tokens in · Tokens out · Cache read · Cache write).

### Wariant C — jedna kolumna „Input” z rozbiciem w komórce

| Role | Model | Effort | Input (new · read · write) | Output | Cache hit |
|---|---|---|---:|---:|---:|
| orchestrator #387 | haiku-5-5 | low | **66.4k**<br>8 · 58.3k · 8.2k | 2.3k | 88% |
| policymaker #386 | haiku-5-5 | low | **102.4k**<br>10 · 94.0k · 8.4k | 2.9k | 92% |
| reviewer #954 | opus-5-5 | high | **2588.2k**<br>114 · 2458.8k · 129.3k | 41.2k | 95% |

Czytanie: tabela tak wąska jak dziś, suma na pierwszym planie, rozbicie pod nią.

---

## Część 2: Session summary (pierwsze dwie tabele)

Session summary pokazuje jedną sesję — Policymaker #386.

### Dziś (`main`)

| Model | Effort | Turns | Time | Peak context |
|---|---|---:|---:|---:|
| claude-haiku-5-5 | low | 7 | 15s | 22 901 |

| Input | Output | Cache hit |
|---:|---:|---:|
| 102 410 | 2 866 | **92%** |

### Wariant A

| Input | Cache read | Cache write | Output | Cache hit |
|---:|---:|---:|---:|---:|
| 102 410 | 94 010 | 8 390 | 2 866 | **92%** |

### Wariant B

| New | Cache read | Cache write | Output | Cache hit |
|---:|---:|---:|---:|---:|
| 10 | 94 010 | 8 390 | 2 866 | **92%** |

### Wariant C

| Input (new · read · write) | Output | Cache hit |
|---:|---:|---:|
| **102 410**<br>10 · 94 010 · 8 390 | 2 866 | **92%** |

---

## Część 3: Peak context, gdy go nie zmierzono

Na `main` Peak context liczy `stream_filter.py` ze strumienia Claude CLI. Bez strumienia (sesja padła przed pierwszym
wywołaniem API, przyszły dostawca sesji bez takiego strumienia — decyzja #406) raport ma `peak_context: null`, a Session
summary pokazuje dziś **0**. Ta sama sesja, trzy sposoby:

### Dziś: 0

| Model | Effort | Turns | Time | Peak context |
|---|---|---:|---:|---:|
| claude-haiku-5-5 | low | 7 | 15s | 0 |

### (1) Kreska — „nie zmierzono”

| Model | Effort | Turns | Time | Peak context |
|---|---|---:|---:|---:|
| claude-haiku-5-5 | low | 7 | 15s | – |

### (2) Estymata z bajtów, oznaczona „~”

| Model | Effort | Turns | Time | Peak context |
|---|---|---:|---:|---:|
| claude-haiku-5-5 | low | 7 | 15s | ~7 900 |

Skąd liczba: jedyne bajty, które silnik zna bez strumienia, to pakiet startowy (kontrakt, bootstrap, zadeklarowane
dokumenty; 4 bajty na token — to samo co w komentarzu `startup-budget`). Dla #386 komentarz `startup-budget` podał 7 919 tokenów,
a zmierzony szczyt to 22 901 — estymata to około 35% prawdy: nie widzi niczego, co sesja przeczytała później, ani narzędzi i promptu CLI.
Estymata zawsze zaniża, i to tym bardziej, im dłużej sesja pracuje.
