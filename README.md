# DSBD HOMEWORK 1 
# Milone, Arcoria, Musumeci

Progetto didattico di **paper trading** composto da cinque microservizi Python/FastAPI e quattro database PostgreSQL.
Tramite un unico gateway HTTP è possibile creare utenti, portafogli, watchlist e ordini di acquisto/vendita simulati.

Questa guida spiega come scaricare il progetto da GitHub, avviarlo con Docker Compose e provare tutti i flussi tramite **Swagger UI**.

> Per capire come è fatto il progetto e come sono gestiti timeout, retry, idempotenza e conflitti, leggi [REPORT.md](REPORT.md).

---

## 1. Cosa serve

- **Git** per clonare il repository.
- **Docker Engine** con **Docker Compose v2** (va bene anche Docker Desktop).
- Connessione a Internet: serve per scaricare le immagini e per leggere i prezzi da Yahoo Finance.
- La porta **8000** libera sul computer (è configurabile).
- Non serve installare Python: tutto gira nei container.

Verifica gli strumenti:

```bash
git --version
docker --version
docker compose version
```

Se `docker compose` non è disponibile, installa il plugin Compose v2 di Docker.

---

## 2. Scaricare il progetto da GitHub


```bash
git clone https://github.com/giocottildi/DSBD-Homework-1.git
cd DSBD-Homework-1
```

---

## 3. Configurazione (opzionale)

Il progetto ha valori predefiniti già funzionanti. Se vuoi personalizzarli, crea il file `.env` partendo dall'esempio:

```bash
cp .env.example .env
```

Le variabili più utili:

| Variabile | Default | Significato |
|---|---:|---|
| `CLIENT_BIND_IP` | `127.0.0.1` | Indirizzo su cui il gateway accetta connessioni. Con `127.0.0.1` è raggiungibile solo dal tuo computer. |
| `CLIENT_PORT` | `8000` | Porta del gateway, quella che aprirai nel browser. |
| `ENABLE_SCHEDULER` | `true` | Attiva la raccolta automatica dei prezzi una volta al giorno dopo la chiusura di Wall Street. |
| `HTTP_TIMEOUT` | `5.0` | Timeout in secondi delle chiamate HTTP tra i servizi. |
| `COLLECT_TIMEOUT` | `30.0` | Timeout delle operazioni che possono essere lente, come il download dei prezzi da Yahoo Finance. |
| `GRPC_TIMEOUT` | `3.0` | Timeout di ogni tentativo gRPC tra Orders e Portfolio. |
| `*_DB_*` | valori di esempio | Nomi, utenti e password dei quattro database. |

Per un test locale non è necessario modificare nulla.

---

## 4. Avviare tutto

Dalla cartella del progetto:

```bash
docker compose up --build -d
```

La prima esecuzione può richiedere alcuni minuti: Docker deve scaricare le immagini, installare le dipendenze Python e compilare i servizi.

Controlla lo stato:

```bash
docker compose ps
```

Devi vedere **9 container** (4 database + 5 servizi applicativi) in stato `running` e, quando presente, `healthy`.
Il gateway `client` parte solo dopo che gli altri servizi sono sani, quindi al primo avvio può servire qualche decina di secondi.

Segui i log del gateway:

```bash
docker compose logs -f client
```

Verifica che il gateway risponda:

```bash
curl http://localhost:8000/health
```

Risposta attesa:

```json
{"status":"ok"}
```

---

## 5. Aprire Swagger

Apri nel browser:

- **Swagger UI:** <http://localhost:8000/docs>
- **ReDoc:** <http://localhost:8000/redoc>

Tutte le API esposte sono quelle del **Client Gateway**. I servizi interni non pubblicano porte sull'host: è una scelta voluta di sicurezza e isolamento.

In Swagger:

1. espandi l'endpoint che ti interessa;
2. premi **Try it out**;
3. compila il corpo della richiesta o i parametri;
4. premi **Execute**;
5. leggi il codice di stato e il corpo della risposta nella sezione **Response**.

---

## 6. Test completo passo per passo

Gli esempi usano `AAPL` e un utente di prova. **Salva l'ID utente e gli ID degli ordini** restituiti dalle risposte: ti serviranno nei passaggi successivi.
Nei testi seguenti `<USER_ID>` indica l'ID numerico dell'utente creato.

### Passo 1 — Creare un utente

Endpoint: `POST /users`

Corpo:

```json
{
  "email": "mario.rossi@example.com",
  "name": "Mario Rossi",
  "pwd": "Password123!"
}
```

Risposta attesa: **201 Created**

```json
{
  "id": 1,
  "email": "mario.rossi@example.com",
  "name": "Mario Rossi"
}
```

Prendi nota di `id`: sarà il tuo `<USER_ID>`.
Se ricevi **409**, l'email è già registrata: usa un'altra email oppure riparti da un ambiente pulito (vedi “Reset dei dati”).

### Passo 2 — Creare il portafoglio

Endpoint: `POST /portfolios/{user_id}`

Inserisci `<USER_ID>` come parametro `user_id`.

Risposta attesa: **201 Created**

```json
{
  "message": "Portafoglio creato",
  "user_id": 1,
  "cash_balance_cents": 1000000
}
```

Il saldo iniziale è **1.000.000 di centesimi**, cioè **10.000,00 dollari**.

### Passo 3 — Aggiungere un titolo alla watchlist

Endpoint: `POST /watchlist`

Corpo:

```json
{
  "user_id": 1,
  "symbol": "AAPL"
}
```

Risposta attesa: **201 Created**

```json
{
  "user_id": 1,
  "symbol": "AAPL"
}
```

La prima aggiunta può richiedere fino a circa 30 secondi perché il servizio Market Data scarica lo storico da Yahoo Finance.
Se Swagger restituisce **504**, il download è stato più lento del timeout del gateway: attendi qualche secondo e riprova. Se il titolo è già presente riceverai **409**, che significa che l'operazione è già andata a buon fine.

### Passo 4 — Leggere il prezzo

Endpoint: `GET /prices/{symbol}/latest`

Inserisci `AAPL` come `symbol`.

Risposta di esempio:

```json
{
  "symbol": "AAPL",
  "date": "2026-12-08",
  "open": 245.10,
  "high": 248.30,
  "low": 243.90,
  "close": 246.50,
  "volume": 51234500,
  "is_stale": false,
  "collection_status": "OK",
  "last_collected_at": "2026-12-09T01:20:00"
}
```

I valori numerici cambiano ogni giorno. Controlla soprattutto:

- `close`: prezzo di chiusura usato per simulare l'ordine;
- `is_stale`: se è `true`, il dato non è aggiornato. In quel caso l'ordine non viene eseguito: forza una raccolta con `POST /prices/collect` e riprova dopo l'aggiornamento.

Puoi anche provare:

- `GET /prices/AAPL/average?days=5` per la media delle ultime 5 rilevazioni;
- `POST /prices/collect?symbol=AAPL&period=1mo` per forzare una raccolta manuale. La risposta è un riepilogo: controlla `collected_symbols` e `failed_symbols`.

### Passo 5 — Comprare un'azione

Endpoint: `POST /orders`

Compila il parametro header **`Idempotency-Key`**, obbligatorio, con un valore univoco e non vuoto, ad esempio:

```text
buy-aapl-001
```

Corpo:

```json
{
  "user_id": 1,
  "symbol": "AAPL",
  "side": "BUY",
  "quantity": 1
}
```

Risposta attesa: **201 Created** con un corpo simile a questo:

```json
{
  "id": "8f14e45f-ea3b-4a1e-9c2a-1b7f3d9a6c10",
  "idempotency_key": "buy-aapl-001",
  "user_id": 1,
  "symbol": "AAPL",
  "side": "BUY",
  "quantity": 1,
  "price_cents": 24650,
  "price_date": "2026-12-08",
  "price_is_stale": false,
  "status": "EXECUTED",
  "reason": "Operazione completata",
  "created_at": "2026-12-09T10:15:00",
  "updated_at": "2026-12-09T10:15:01"
}
```

Salva `id`: ti servirà per interrogare l'ordine.

> **Attenzione:** un ordine rifiutato per motivi di business (saldo insufficiente, titolo non posseduto, ecc.) restituisce comunque **201 Created**, ma con `"status": "REJECTED"` e una spiegazione in `reason`. Il 201 significa “ordine ricevuto e valutato”, non necessariamente “ordine eseguito”.

### Passo 6 — Verificare portafoglio e ordini

- `GET /portfolios/<USER_ID>`: mostra il saldo in centesimi e la quantità di AAPL posseduta.
- `GET /orders/<ORDER_ID>`: mostra lo stato dell'ordine appena creato.
- `GET /orders/user/<USER_ID>`: elenca tutti gli ordini dell'utente, dal più recente.

Dopo un BUY da 1 azione, il portafoglio deve avere la holding `AAPL` e un saldo inferiore a 1.000.000 di centesimi.

### Passo 7 — Vendere l'azione

Endpoint: `POST /orders`

Usa una **nuova** `Idempotency-Key`, ad esempio:

```text
sell-aapl-001
```

Corpo:

```json
{
  "user_id": 1,
  "symbol": "AAPL",
  "side": "SELL",
  "quantity": 1
}
```

Risposta attesa: **201 Created** con `"status": "EXECUTED"`.

Controlla di nuovo `GET /portfolios/<USER_ID>`: la holding AAPL dovrebbe sparire (quantità zero) e il saldo dovrebbe essere tornato vicino al valore iniziale, a meno delle differenze di prezzo.

### Passo 8 — Provare l'idempotenza

Ripeti **esattamente** la stessa richiesta di acquisto del Passo 5, con la stessa `Idempotency-Key` `buy-aapl-001` e lo stesso corpo.

Risultato atteso: **200 OK**, con lo stesso ordine e lo stesso `id`. Non viene eseguita una seconda compravendita: il sistema restituisce l'esito già registrato. Controlla il portafoglio: resta senza AAPL, perché il replay non riapplica il trade.

Poi prova a riusare la stessa chiave con un corpo diverso, ad esempio `"quantity": 2`.

Risultato atteso: **409 Conflict**, con messaggio del tipo `Idempotency-Key già utilizzata con parametri diversi`.

Infine, prova a inviare un nuovo ordine **senza** `Idempotency-Key`, oppure con l'header presente ma vuoto (o composto solo da spazi): in entrambi i casi ricevi **422 Unprocessable Entity** e nessun ordine viene creato. Il servizio non genera più una chiave automaticamente. Per questo, nei test in cui vuoi poter ritentare in sicurezza, **invia sempre la stessa chiave**.

### Passo 9 — Provare un rifiuto di business

Compra una quantità enorme, ad esempio:

```json
{
  "user_id": 1,
  "symbol": "AAPL",
  "side": "BUY",
  "quantity": 999999
}
```

Usa una nuova `Idempotency-Key`, ad esempio `buy-too-much-001`.

Risposta attesa: **201 Created** con:

```json
{
  "status": "REJECTED",
  "reason": "Saldo insufficiente"
}
```

Allo stesso modo, vendere più azioni di quelle possedute produce `REJECTED` con `"Quantità di azioni insufficiente"` oppure `"Non possiedi questo titolo"`.

Se il prezzo risultasse non aggiornato, il sistema potrebbe prima rispondere con `409` o `503`: in quel caso riprova dopo l'aggiornamento, e solo allora otterrai il rifiuto per saldo insufficiente.

Se ripeti la stessa richiesta con la stessa chiave, ottieni di nuovo lo stesso rifiuto (stavolta con HTTP **200**): l'esito di un ordine, una volta registrato, non cambia. Per riprovare dopo aver cambiato saldo o disponibilità devi creare un **nuovo** ordine con una **nuova** chiave.

---

## 7. Comandi utili

```bash
# Stato dei container
docker compose ps

# Log di un servizio (users, marketdata, portfolio, orders, client)
docker compose logs -f marketdata

# Riavviare un servizio senza ricostruire l'immagine
docker compose restart orders

# Ricostruire e riavviare un solo servizio dopo una modifica al codice
docker compose up -d --build orders

# Fermare tutto mantenendo i dati nei volumi
docker compose down

# Fermare tutto e cancellare anche i dati (reset completo)
docker compose down -v

# Ricostruire da zero
docker compose up --build -d
```

Dopo un `down -v`, al successivo avvio i database sono vuoti e puoi ricominciare dal Passo 1.

---

## 8. Reset dei dati

I dati sono salvati in volumi Docker e restano anche dopo `docker compose down`.

Per ripartire da zero:

```bash
docker compose down -v
docker compose up --build -d
```

> `docker compose down -v` elimina definitivamente utenti, portafogli, ordini, watchlist e prezzi salvati.

---

## 9. Problemi comuni

| Problema | Causa probabile | Soluzione |
|---|---|---|
| `port is already allocated` sulla 8000 | Un altro programma usa la porta | Cambia `CLIENT_PORT` in `.env`, ad esempio `8080` se è libera, poi `docker compose up -d` |
| `docker compose: command not found` | Compose v2 non installato | Installa il plugin Docker Compose |
| Container `unhealthy` | Servizio o database non pronto | `docker compose logs <servizio>` e controlla il database corrispondente |
| `504` durante l'aggiunta alla watchlist | Yahoo Finance è lento | Attendi e riprova; puoi aumentare `COLLECT_TIMEOUT` in `.env` e riavviare |
| `503` su un endpoint | Un servizio interno non è raggiungibile | Verifica `docker compose ps` e i log del servizio indicato |
| `429` o errori da Yahoo Finance | Troppe richieste o provider momentaneamente non disponibile | Attendi e riprova; per disattivare la raccolta automatica metti `ENABLE_SCHEDULER=false` |
| Nessun prezzo disponibile | Titolo non valido o raccolta non ancora eseguita | Prova `POST /prices/collect?symbol=AAPL&period=1mo` e controlla i log di `marketdata` |
| Errore di permessi Docker | L'utente non è nel gruppo `docker` | Configura Docker per l'utente corrente oppure esegui con i permessi adeguati |
| Build fallita per la rete | Download di immagini o pacchetti interrotto | Riprova con `docker compose build --no-cache` |

---

## 10. Note importanti

- **Solo il gateway è esposto all'host**, e per default solo su `127.0.0.1`. I servizi interni e i database non hanno porte pubblicate.
- **Non c'è autenticazione**: chiunque raggiunga la porta 8000 può usare le API. È un progetto didattico, non va esposto su Internet così com'è.
- I prezzi arrivano da **Yahoo Finance** tramite `yfinance`: sono dati di chiusura giornalieri, non quotazioni in tempo reale. Il provider non è ufficiale e può essere lento o temporaneamente non disponibile.
- Un ordine viene eseguito al **prezzo di chiusura più recente** disponibile nel database, non al prezzo di mercato istantaneo. Se il dato è considerato vecchio, l'ordine viene rifiutato e va ritentato dopo l'aggiornamento.
- Gli utenti e i portafogli sono collegati solo tramite ID; non esiste un vincolo di integrità distribuito tra servizi. Cancellare un utente non cancella automaticamente portafoglio e watchlist.
- Per i dettagli su architettura, reti, timeout, retry, idempotenza e conflitti: **[REPORT.md](REPORT.md)**.
