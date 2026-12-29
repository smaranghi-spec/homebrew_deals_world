# 🍺 Homebrew Deals Bot — Worldwide Affiliate Deals & Alert Bot

Bot Telegram completo e **pronto per la monetizzazione worldwide** nel settore **Homebrewing** (produzione di birra, idromele e sidro fatta in casa).

Combina:
1. **Canale Telegram Auto-Poster**: scopre automaticamente offerte da fonti globali (US, EU, UK, Canada, Australia, Worldwide), filtra i falsi positivi (es. *Nintendo Homebrew* o *macOS Homebrew*), riscrive i link con i tuoi codici affiliati, deduplica tramite SQLite e pubblica post formattati con foto, prezzo, sconto %, codice coupon e pulsante CTA.
2. **Bot Interattivo per gli Utenti (in Inglese per audience globale)**: gli utenti possono scegliere la propria **regione** (`GLOBAL`, `US`, `EU`, `UK`, `CA`, `AU`), selezionare le **categorie** di interesse, sfogliare le offerte con `/deals`, cercare con `/search` e impostare **alert istantanei in DM** per parole chiave (`/watch grainfather`, `/watch fermzilla`).
3. **Pannello Admin**: pubblica al volo qualsiasi offerta manuale con `/post <url>` (il bot estrae titolo/immagine, applica il link affiliato e pubblica nel canale + invia alert), avvia scansioni immediate con `/scan` e monitora statistiche con `/admin`.

---

## 📁 Struttura del Progetto

```text
homebrew_deals_bot/
├── main.py                              # Entrypoint CLI (live, --once, --dry-run, --demo)
├── requirements.txt                     # Dipendenze minimali Python 3.12
├── .env.example                         # Configurazione token Telegram + affiliazioni
├── Dockerfile & docker-compose.yml      # Deploy 24/7 (VPS, Railway, Render, Fly.io)
├── deploy/github-actions-cron.yml       # Alternativa 100% gratuita su GitHub Actions
├── config/
│   └── sources.json                     # 10 fonti worldwide configurabili (RSS + Reddit)
├── src/homebrew_bot/
│   ├── config.py & models.py            # Impostazioni e modelli di dominio
│   ├── storage/database.py              # SQLite + anti-duplicati (URL hash, ASIN, fuzzy title)
│   ├── services/
│   │   ├── affiliate.py                 # Motore affiliazione multi-regione (Amazon 8 paesi, eBay, AliExpress, Awin/AvantLink/CJ)
│   │   ├── classifier.py                # Filtro anti-rumore, categorie, prezzi, sconti, coupon, quality score
│   │   ├── formatter.py                 # Formattazione HTML Telegram sicura + pulsanti inline
│   │   ├── metadata.py                  # Estrazione OpenGraph per /post <url>
│   │   └── pipeline.py                  # Pipeline completa fetch -> filter -> affiliate -> publish -> DM alerts
│   ├── sources/
│   │   ├── rss_collector.py             # Parser RSS 2.0 / Atom (zero dipendenze C)
│   │   └── reddit_collector.py          # Monitor Reddit JSON + fallback RSS
│   └── bot/
│       ├── handlers.py                  # Comandi utente, admin e callback inline
│       └── app.py                       # Telegram Application + JobQueue schedulato
└── tests/                               # Suite di test automatici
```

---

## 🚀 Setup Rapido in 5 Minuti

### 1. Crea il Bot e il Canale su Telegram
1. Apri Telegram e scrivi a **[@BotFather](https://t.me/BotFather)** -> `/newbot`.
2. Scegli nome e username (es. `HomebrewDealsWorldBot`) e copia il **Bot Token**.
3. Crea un **Canale Pubblico Telegram** (es. `@HomebrewDealsWorld`).
4. Aggiungi il tuo bot come **Amministratore** del canale con il permesso **Pubblica messaggi (Post Messages)**.
5. Scopri il tuo ID numerico Telegram scrivendo a **[@userinfobot](https://t.me/userinfobot)** (ti serve per i comandi admin).

### 2. Installa le dipendenze e configura `.env`
```powershell
cd homebrew_deals_bot
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```
Modifica `.env` inserendo:
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHANNEL_ID` (es. `@HomebrewDealsWorld` oppure `-100...`)
- `ADMIN_USER_IDS` (il tuo ID numerico)
- I tuoi tag affiliati (Amazon, AliExpress, eBay, Awin/AvantLink — puoi aggiungerli anche gradualmente).

### 3. Testa in Locale Senza Spammare il Canale
- **Demo offline immediata (senza token né internet)**:
  ```powershell
  python main.py --demo
  ```
- **Dry-run reale sui feed live (stampa i post in console senza inviarli su Telegram)**:
  ```powershell
  python main.py --dry-run
  ```

### 4. Avvia il Bot in Produzione
```powershell
python main.py
```

---

## 💰 Come Monetizzare Worldwide

Il modulo `services/affiliate.py` sostituisce automaticamente eventuali vecchi tag di tracking e applica i tuoi link affiliati in base al dominio e al paese:

| Programma | Copertura | Configurazione `.env` |
|---|---|---|
| **Amazon Associates** (con OneLink consigliato) | US, UK, DE, IT, FR, ES, CA, AU | `AMAZON_TAG_US`, `AMAZON_TAG_UK`, `AMAZON_TAG_DE`, `AMAZON_TAG_IT`, ecc. + `GENIUSLINK_DOMAIN` opzionale |
| **AvantLink / Awin / ShareASale / Impact / CJ** | MoreBeer, Northern Brewer, Braumarkt, The Malt Miller, BrewHardware | `MERCHANT_AFFILIATE_TEMPLATES` (JSON dominio -> template `{url}`) |
| **AliExpress Portals / Admitad** | Worldwide (attrezzatura inox, fermentatori, valvole, KegLand) | `ALIEXPRESS_DEEPLINK_TEMPLATE` |
| **eBay Partner Network** | US, UK, DE, IT, FR, ES, CA, AU | `EBAY_CAMPID` |
| **Referral / UTM custom** | Qualsiasi negozio homebrewing | `MERCHANT_QUERY_PARAMS` |

> **Consiglio compliance**: lascia sempre attivo `AFFILIATE_DISCLOSURE` nel `.env` per rispettare le policy di Amazon Associates e la normativa FTC/EU.

---

## 🤖 Comandi del Bot

### Comandi Utente (Target Worldwide - EN)
- `/start` — Onboarding interattivo (scelta regione e categorie)
- `/deals` — Ultime offerte filtrate per regione e categoria (con paginazione)
- `/search <parola>` — Cerca tra tutte le offerte indicizzate (es. `/search corny keg`)
- `/watch <parola>` — Ricevi un DM istantaneo appena esce un'offerta con questa parola (es. `/watch grainfather`)
- `/unwatch <parola>` — Rimuovi un alert parola chiave
- `/region` — Cambia regione (`GLOBAL`, `US`, `EU`, `UK`, `CA`, `AU`)
- `/categories` — Scegli quali categorie seguire
- `/alerts` — Attiva/disattiva notifiche DM
- `/stats` — Statistiche del catalogo

### Comandi Admin (solo `ADMIN_USER_IDS`)
- `/admin` — Dashboard con utenti, alert attivi, fonti e configurazione
- `/scan` — Forza una scansione immediata di tutte le fonti e pubblica nel canale
- `/post <url> [| Titolo | Prezzo | Regione]` — Pubblica un'offerta manuale in 5 secondi con link affiliato automatico
- `/toggle_autopost` — Metti in pausa o riattiva la pubblicazione automatica nel canale

---

## ☁️ Deploy

### Opzione A — Server 24/7 con Docker (VPS / Railway / Render / Fly.io)
Consigliato per avere **sia il canale automatico sia il bot interattivo sempre online**:
```bash
docker compose up -d --build
```
Su **Railway** o **Render**, collega la repository puntando alla cartella `homebrew_deals_bot` (rileva automaticamente il `Dockerfile`), monta un volume persistente su `/app/data` e imposta le variabili d'ambiente del `.env`.

### Opzione B — Canale Auto-Poster 100% Gratuito (GitHub Actions)
Se vuoi iniziare a **costo zero** solo con la pubblicazione automatica nel canale ogni 2 ore:
1. Copia `deploy/github-actions-cron.yml` in `.github/workflows/homebrew-deals-cron.yml`.
2. Inserisci `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHANNEL_ID` e i tag affiliati nei **GitHub Repository Secrets**.
3. Il workflow esegue `python main.py --once` ogni 2 ore e conserva il database SQLite in cache per evitare duplicati.

---

## 🧪 Test Automatici
```powershell
python -m unittest discover -s tests -v
```
