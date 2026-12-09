# REPORT — Architettura del progetto
# Milone, Arcoria, Musumeci

Questo documento descrive in modo semplice come è organizzato il progetto, come comunicano i servizi, quali timeout e retry sono stati scelti, come funziona l'idempotenza e che cosa succede quando due richieste entrano in conflitto.

Per avviare il progetto e provarlo con Swagger, vedi [README.md](README.md).

Il progetto è un **paper trading**: le compravendite sono simulate, non vengono inviati ordini a un broker reale. I prezzi arrivano da Yahoo Finance e sono salvati in database locali.

---

## 1. Vista d'insieme

Il sistema è composto da:

- **5 container applicativi**: `client`, `users`, `marketdata`, `portfolio`, `orders`;
- **4 database PostgreSQL**, uno per ciascuno dei servizi con stato: `users-db`, `marketdata-db`, `portfolio-db`, `orders-db`;
- **1 rete Docker condivisa** per le chiamate tra servizi (`services_net`);
- **4 reti Docker dedicate**, una per ogni database.

Tutte le chiamate tra servizi sono **sincrone**: HTTP oppure gRPC. Non ci sono code, message broker o job distribuiti. Ogni servizio con stato ha il proprio database e non legge mai direttamente quello di un altro servizio.

```mermaid
flowchart LR
    SW["Swagger / browser"] -->|"HTTP :8000"| GW["client gateway<br/>:8000"]
    GW -->|"HTTP"| US["users<br/>:8002"]
    GW -->|"HTTP"| MD["marketdata<br/>:8001"]
    GW -->|"HTTP"| PF["portfolio<br/>HTTP :8003<br/>gRPC :50051"]
    GW -->|"HTTP"| OR["orders<br/>:8004"]

    MD -->|"HTTP"| US
    PF -->|"HTTP"| US
    OR -->|"HTTP"| MD
    OR -->|"HTTP"| PF
    OR -->|"gRPC"| PF

    MD -->|"HTTPS"| YF[(Yahoo Finance)]

    US --- UDB[(users-db)]
    MD --- MDB[(marketdata-db)]
    PF --- PDB[(portfolio-db)]
    OR --- ODB[(orders-db)]
```

Il diagramma mostra le dipendenze logiche. Le reti Docker che realizzano fisicamente queste comunicazioni sono descritte nella sezione 3.

### Moduli in breve

| Modulo | Porta | Database | Responsabilità principale |
|---|---:|---|---|
| `client` | 8000 (esposta all'host) | nessuno | Unico punto di accesso esterno; inoltra le richieste ai servizi interni. |
| `users` | 8002 | `users_db` | Registrazione utenti, verifica esistenza, eliminazione; email univoca; password con hash e salt. |
| `marketdata` | 8001 | `marketdata_db` | Watchlist, prezzi giornalieri, stato delle raccolte, scheduler quotidiano, chiamata a Yahoo Finance. |
| `portfolio` | 8003 HTTP + 50051 gRPC | `portfolio_db` | Saldo in centesimi, holdings, applicazione delle compravendite, registro dei trade già applicati. |
| `orders` | 8004 | `orders_db` | Ciclo di vita dell'ordine, controllo prezzo, orchestrazione delle chiamate, idempotenza degli ordini. |

Il saldo iniziale di ogni portafoglio è **1.000.000 di centesimi**, cioè **10.000,00 dollari**. Non ci sono endpoint per depositare o prelevare denaro.

---

## 2. Cosa fa ogni modulo

### 2.1 Client Gateway

Il gateway è l'unico container con una porta pubblicata sull'host. Non contiene logica di business e non ha un database: riceve la richiesta, la inoltra al servizio competente e restituisce status code e corpo della risposta.

Endpoint esposti:

- utenti: `POST /users`, `DELETE /users/{email}`;
- portafogli: `POST /portfolios/{user_id}`, `GET /portfolios/{user_id}`;
- watchlist: `POST /watchlist`, `GET /watchlist/{user_id}`, `DELETE /watchlist/{user_id}/{symbol}`;
- prezzi: `POST /prices/collect`, `GET /prices/{symbol}/latest`, `GET /prices/{symbol}/average`;
- ordini: `POST /orders`, `GET /orders/{order_id}`, `GET /orders/user/{user_id}`.

Il gateway **non fa retry**: se la chiamata verso un servizio interno va in timeout o non riesce a connettersi, traduce l'errore in `504` o `503`. Se invece il servizio risponde con un codice HTTP, il gateway restituisce quello status e il corpo così come sono. I retry sono gestiti dai servizi che conoscono il significato dell'operazione.

### 2.2 Users

Gestisce l'anagrafica degli utenti. L'email è univoca a livello di database; la password viene salvata come hash PBKDF2-HMAC-SHA256 con salt casuale, mai in chiaro. La risposta pubblica non contiene la password.

Oltre alla creazione e alla cancellazione, espone due verifiche di esistenza: per email e per ID. Gli altri servizi usano quella per ID. Non esiste un endpoint di login: il progetto non implementa autenticazione o sessioni.

### 2.3 Market Data

Gestisce:

- la **watchlist** per utente;
- i **prezzi giornalieri** (open, high, low, close, volume);
- lo **stato dell'ultima raccolta** per simbolo (`OK`, `FAILED`, `NEVER`);
- la raccolta manuale e quella automatica.

I prezzi vengono letti da **Yahoo Finance** tramite la libreria `yfinance`, che usa la rete e non un'API ufficiale con garanzie di servizio. La raccolta automatica gira in un thread separato e controlla ogni 60 secondi se sono le 16:15 o più di New York, in un giorno feriale, e se non ha già raccolto quel giorno. In pratica raccoglie una volta al giorno dopo la chiusura del mercato.

Quando un utente aggiunge un simbolo alla watchlist e non esistono ancora prezzi per quel simbolo, il servizio scarica circa un mese di storico. Il download può essere lento e può fallire; per questo l'endpoint di aggiunta ha un timeout più lungo degli altri.

Il prezzo restituito da `GET /prices/{symbol}/latest` è l'ultimo prezzo giornaliero salvato. Il campo `is_stale` indica se il dato è considerato non aggiornato rispetto all'ultima chiusura attesa del mercato americano. Se una raccolta è fallita, il dato viene considerato vecchio.

### 2.4 Portfolio

Gestisce il denaro e le azioni possedute. Ha due interfacce nello stesso processo:

- **HTTP**, per creare e leggere un portafoglio;
- **gRPC**, per applicare una compravendita (`ApplyTrade`).

La creazione di un portafoglio verifica tramite HTTP che l'utente esista. Il saldo e le quantità sono protetti da vincoli del database: il saldo non può essere negativo e la quantità di una holding non può essere negativa. Esiste inoltre un vincolo di unicità sulla coppia `(portafoglio, simbolo)`.

La tabella `applied_trades` registra ogni `order_id` già valutato. Serve per rendere idempotente l'applicazione di un trade: lo stesso ordine non può essere applicato due volte.

Il server gRPC usa un pool di 10 thread; ogni chiamata apre una propria sessione SQLAlchemy e la propria transazione. HTTP e gRPC condividono lo stesso database, ma non la stessa transazione: ogni richiesta ha la sua.

### 2.5 Orders

È il servizio che orchestra un ordine. Non applica direttamente le compravendite: raccoglie le informazioni necessarie e poi chiama Portfolio via gRPC.

Un ordine passa per questi controlli:

1. salva l'ordine in stato `PENDING`, con una chiave di idempotenza;
2. se è una **vendita**, legge il portafoglio per un controllo preliminare di disponibilità;
3. legge l'ultimo prezzo da Market Data;
4. se il prezzo manca, prova a farlo raccogliere;
5. se il prezzo è vecchio, prova ad aggiornarlo e rifiuta l'ordine con `409` o `503`;
6. chiama Portfolio via gRPC passando lo stesso `order_id`;
7. salva l'esito come `EXECUTED`, `REJECTED` oppure `RETRYABLE`.

Il controllo di disponibilità fatto da Orders è solo una **pre-verifica** per evitare chiamate inutili. La decisione definitiva su saldo e quantità spetta sempre a Portfolio, che la esegue sotto lock del database.

---

## 3. Reti Docker definite dall'utente

In Docker Compose le reti definite nel file non sono la rete predefinita di Docker: sono **reti definite dall'utente**. La differenza importante è che una rete definita dall'utente fornisce un **DNS interno**: i container possono usare i nomi dei servizi (`users`, `marketdata`, `users-db`, …) invece degli indirizzi IP. Inoltre isolano il traffico e permettono di decidere quali container possono parlarsi.

Il progetto usa due livelli di rete.

### 3.1 `services_net`

È la rete condivisa dai cinque container applicativi:

- `client`;
- `users`;
- `marketdata`;
- `portfolio`;
- `orders`.

Serve per le chiamate HTTP e gRPC tra servizi. È una rete normale, perché `marketdata` deve poter uscire verso Internet per raggiungere Yahoo Finance. Anche il gateway ha bisogno di essere raggiungibile dall'host tramite la porta pubblicata.

Di conseguenza anche gli altri container applicativi hanno potenzialmente accesso a Internet, non solo `marketdata`. Nella pratica solo `marketdata` fa chiamate esterne; se si volesse limitare ulteriormente, si potrebbe aggiungere una rete di uscita separata solo per quel servizio.

### 3.2 Reti dei database

Ogni database ha una propria rete dedicata:

| Rete | Container collegati |
|---|---|
| `users_db_net` | `users`, `users-db` |
| `marketdata_db_net` | `marketdata`, `marketdata-db` |
| `portfolio_db_net` | `portfolio`, `portfolio-db` |
| `orders_db_net` | `orders`, `orders-db` |

Ogni database è collegato **solo** al servizio che lo possiede e le sue porte non sono pubblicate. L'isolamento tra i database è garantito dalla separazione delle reti; i container dei database hanno comunque accesso in uscita verso Internet.

### 3.3 Perché questa separazione

Le scelte sono state fatte per questi motivi:

1. **Minimo privilegio**: `users` non può raggiungere il database di `portfolio`, e viceversa. Se un servizio viene compromesso, non può leggere o modificare direttamente i dati degli altri.
2. **Isolamento dei guasti**: un problema di rete o un carico anomalo su un database non passa automaticamente agli altri.
3. **DNS stabile**: i nomi `users-db`, `marketdata-db`, ecc. funzionano grazie alle reti definite dall'utente, senza configurare IP fissi.
4. **Nessuna esposizione inutile**: solo `client` pubblica una porta sull'host. Gli altri servizi e i database restano raggiungibili solo all'interno delle reti Docker.
5. **Database-per-service**: ogni servizio con stato è proprietario del proprio schema e delle proprie credenziali. Non ci sono query dirette verso il database di un altro servizio.


All'avvio, `depends_on` con `condition: service_healthy` fa partire i servizi solo dopo che i database (e le dipendenze applicative) sono sani. Questo ordina l'avvio, ma **non** sostituisce i retry a runtime: se un servizio cade dopo l'avvio, le chiamate successive devono gestire l'errore.

---

## 4. Chiamate principali

### 4.1 Tabella delle chiamate

| Da | A | Cosa viene chiamato | Protocollo | Timeout per tentativo | Tentativi |
|---|---|---|---|---:|---:|
| `client` | `users`, `marketdata`, `portfolio`, `orders` | Inoltro delle API | HTTP | 5 s; 30 s per watchlist, collect e ordini | 1 |
| `marketdata` | `users` | `GET /users/id/{user_id}/exists` | HTTP | 5 s (default codice 3 s) | 3 |
| `portfolio` | `users` | `GET /users/id/{user_id}/exists` | HTTP | 5 s (default codice 3 s) | 3 |
| `orders` | `portfolio` | `GET /portfolios/{user_id}` | HTTP | 5 s | 3 |
| `orders` | `marketdata` | `GET /prices/{symbol}/latest` | HTTP | 5 s | 3 |
| `orders` | `marketdata` | `POST /prices/collect` | HTTP | 30 s (default codice 15 s) | 3 |
| `orders` | `portfolio` | `ApplyTrade` | gRPC | 3 s | 3 |
| `marketdata` | Yahoo Finance | Download storico prezzi | HTTPS (libreria `yfinance`) | 10 s | 3 |
| Ogni servizio con stato | proprio database | Query e transazioni | SQLAlchemy / PostgreSQL | nessun timeout applicativo esplicito | nessun retry applicativo |

I valori “5 s” sono quelli impostati in `docker-compose.yml` tramite `HTTP_TIMEOUT`. Se la variabile non viene impostata, alcuni servizi usano un default di 3 s nel codice. Il timeout del provider Yahoo è invece fissato a 10 s nel codice.

### 4.2 Flusso di un ordine

Il diagramma seguente mostra il percorso principale di `POST /orders`, includendo la pre-verifica di vendita, la lettura del prezzo e la chiamata gRPC a Portfolio. I retry non sono disegnati per non rendere il diagramma illeggibile: sono descritti nella sezione 5.

```mermaid
sequenceDiagram
    autonumber
    participant U as Utente / Swagger
    participant G as Client Gateway
    participant O as Orders
    participant M as Market Data
    participant P as Portfolio
    participant Y as Yahoo Finance

    U->>G: POST /orders + Idempotency-Key
    G->>O: inoltra la richiesta
    O->>O: crea o riprende l'ordine (PENDING)

    opt Vendita
        O->>P: GET /portfolios/user_id
        P-->>O: saldo e holdings
    end

    O->>M: GET /prices/symbol/latest
    alt Prezzo assente
        O->>M: POST /prices/collect
        M->>Y: scarica lo storico
        Y-->>M: prezzi
        M-->>O: esito della raccolta
        O->>M: GET /prices/symbol/latest
    end

    alt Prezzo non aggiornato
        O->>M: POST /prices/collect (5d)
        O-->>G: 409 oppure 503 (ordine RETRYABLE)
        G-->>U: stesso esito
    else Prezzo valido
        O->>P: gRPC ApplyTrade(order_id, ...)
        P->>P: lock, verifica saldo/quantità, commit
        P-->>O: TradeResponse
        O->>O: salva EXECUTED o REJECTED
        O-->>G: 201 oppure 200
        G-->>U: risposta
    end
```

### 4.3 Dettagli utili

- **Prezzo usato**: l'ultimo prezzo di chiusura disponibile, non una quotazione in tempo reale. Viene convertito in centesimi con arrotondamento `ROUND_HALF_UP`.
- **Prezzo già risolto**: se un ordine è già passato dalla fase di prezzo ed è diventato `RETRYABLE` per un errore temporaneo successivo, al retry riusa lo stesso `price_cents`. Questo evita di cambiare prezzo a metà ordine.
- **Prezzo vecchio**: se `is_stale` è vero, Orders tenta una raccolta. Se la raccolta riesce restituisce `409` (“riprova”); se fallisce restituisce `503`. In nessun caso esegue il trade su un prezzo dichiarato vecchio.
- **Simbolo assente**: se Market Data non ha prezzi, Orders prova a raccoglierli. Se il simbolo non esiste o il provider non restituisce dati, l'ordine viene rifiutato; se il problema è temporaneo, diventa `RETRYABLE`.
- **Vendita**: la pre-verifica di Orders può solo anticipare un rifiuto. Se il portafoglio cambia tra la pre-verifica e la chiamata gRPC, è Portfolio a decidere, sotto lock, se la vendita è ancora possibile.
- **Acquisto**: non c'è una pre-verifica del saldo in Orders; il controllo viene fatto direttamente da Portfolio durante `ApplyTrade`.

---

## 5. Timeout, retry e semantica dei fallimenti

### 5.1 Regola generale

Il sistema ritenta **solo gli errori transitori**:

- problemi di rete o timeout;
- risposte HTTP `5xx`;
- errori gRPC `UNAVAILABLE` e `DEADLINE_EXCEEDED`.

Non ritenta:

- `4xx`, perché sono errori deterministici della richiesta;
- errori di business, come saldo insufficiente o titolo non posseduto;
- errori gRPC non transitori, come `INVALID_ARGUMENT` o `INTERNAL`.

Questo evita di ripetere un'operazione che non può funzionare e riduce il rischio di eseguire due volte un'operazione non idempotente.

### 5.2 Timeout e retry in dettaglio

| Componente | Comportamento |
|---|---|
| **Client Gateway** | Una sola chiamata all'upstream. Timeout HTTP 5 s, oppure 30 s per watchlist, collect e creazione ordini. Timeout → `504`; connessione fallita → `503`; gli altri status vengono restituiti così come sono. |
| **Users** | Non chiama altri servizi. Le sue operazioni sono protette dai vincoli del database. |
| **Market Data → Users** | Fino a 3 tentativi, timeout 5 s ciascuno, retry su errore di rete o `5xx`, attese di 0,3 s e 0,6 s. Se tutti falliscono: `503`. |
| **Market Data → Yahoo Finance** | Fino a 3 tentativi, timeout 10 s ciascuno, attese di 0,5 s e 1,0 s. Un errore definitivo produce `502` (o un simbolo fallito nella risposta di collect). |
| **Portfolio → Users** | Stesso schema di Market Data: 3 tentativi, 5 s, retry su rete/`5xx`, poi `503`. |
| **Orders → Market Data / Portfolio (HTTP)** | 3 tentativi, 5 s ciascuno, retry su rete/`5xx`, attese di 0,3 s e 0,6 s. Dopo l'ultimo fallimento: `503`. Per `POST /prices/collect` il timeout sale a 30 s per tentativo. |
| **Orders → Portfolio (gRPC)** | 3 tentativi, timeout 3 s ciascuno, nuovo channel per tentativo, retry solo su `UNAVAILABLE` e `DEADLINE_EXCEEDED`, attese di 0,3 s e 0,6 s. Gli altri errori gRPC non vengono ritentati. |
| **Database** | Non c'è un retry applicativo sulle query. Le transazioni sono locali al servizio; il database è protetto da vincoli, lock e rollback. |
| **Scheduler Market Data** | Controlla ogni 60 s, ma raccoglie una sola volta al giorno dopo le 16:15 di New York nei giorni feriali. Un errore viene assorbito e il giorno viene comunque marcato come tentato: non c'è un retry automatico fino al giorno successivo. La raccolta manuale resta disponibile. |

I 3 tentativi sono **tentativi totali** (il primo più due retry), non “3 retry dopo il primo”.

Per lo spegnimento, Portfolio concede alle RPC gRPC in corso fino a 5 secondi (`stop(grace=5)`); Market Data segnala lo stop allo scheduler e attende al massimo 2 secondi (`join(timeout=2)`). Sono timeout di **shutdown**, non di richiesta: servono a non lasciare il container appeso mentre il processo termina.

### 5.3 Perché il timeout del gateway non coincide con quello dei servizi

Il gateway taglia la richiesta a 5 s o 30 s. Un ordine, però, può dover fare più chiamate in sequenza: controllo portafoglio, lettura prezzo, eventuale raccolta, nuova lettura, chiamata gRPC. Nel caso peggiore il backend può impiegare più di 30 s.

Questo significa che il gateway può rispondere `504` **mentre il servizio Orders sta ancora lavorando**. Non è un errore di correttezza: l'operazione può completarsi dopo. Per questo il client deve:

1. conservare la stessa `Idempotency-Key`;
2. riprovare più tardi con la stessa chiave;
3. controllare lo stato dell'ordine con `GET /orders/{order_id}` oppure `GET /orders/user/{user_id}`.

Se il client cambia chiave a ogni retry, può creare ordini duplicati. La chiave è il modo con cui il sistema riconosce “questa è la stessa richiesta di prima”.

### 5.4 Semantica dei fallimenti degli ordini

Ogni ordine salvato ha uno di questi stati:

| Stato | Significato | Cosa dovrebbe fare il client |
|---|---|---|
| `PENDING` | L'ordine è stato creato ed è in elaborazione. È lo stato iniziale. | Attendere; non creare un nuovo ordine con una chiave diversa. |
| `RETRYABLE` | C'è stato un errore temporaneo (servizio non raggiungibile, timeout, prezzo vecchio). L'ordine può essere ritentato. | Ripetere la stessa richiesta con la stessa `Idempotency-Key`. |
| `EXECUTED` | Portfolio ha applicato la compravendita con successo. | Nessuna azione; l'ordine è concluso. |
| `REJECTED` | Rifiuto definitivo: saldo insufficiente, titolo non posseduto, quantità insufficiente, simbolo inesistente, errore gRPC non transitorio. | Non ritentare con la stessa chiave: l'esito resterebbe lo stesso. Serve un nuovo ordine, se ha senso. |

Codici HTTP principali di `POST /orders`:

| Situazione | HTTP | Note |
|---|---:|---|
| Ordine nuovo, eseguito o rifiutato per business | `201` | Anche un rifiuto business è `201`: l'ordine è stato ricevuto e valutato. Guardare `status`. |
| Replay di un ordine già `EXECUTED` o `REJECTED` con la stessa chiave e lo stesso corpo | `200` | Restituisce l'ordine esistente, senza rieseguire nulla. |
| Stessa `Idempotency-Key` con parametri diversi | `409` | Conflitto di idempotenza. |
| Stessa chiave mentre l'ordine è ancora `PENDING` | `409` | “Ordine già in elaborazione”. |
| Dipendenza temporaneamente non disponibile, timeout, prezzo vecchio | `503` o `409` | L'ordine viene salvato come `RETRYABLE`; riprovare con la stessa chiave. |
| Gateway che non riceve risposta in tempo | `504` | Il backend può continuare; controllare lo stato e riprovare con la stessa chiave. |

Altri casi:

- **Portfolio non raggiungibile via gRPC**: `UNAVAILABLE` o `DEADLINE_EXCEEDED` dopo i retry → ordine `RETRYABLE`, HTTP `503`.
- **Portfolio risponde con un rifiuto business**: `TradeResponse.success = false` → ordine `REJECTED`, HTTP `201`.
- **Portfolio risponde con `INVALID_ARGUMENT`** (per esempio stesso `order_id` con parametri diversi) o con un errore non transitorio → ordine `REJECTED`.
- **Market Data non raggiungibile**: dopo i retry → ordine `RETRYABLE`, HTTP `503`.
- **Raccolta prezzi fallita**: `POST /prices/collect` restituisce normalmente `200` con un riepilogo; il simbolo finisce in `failed_symbols`. Orders interpreta l'errore: se è temporaneo lo rende `RETRYABLE`, altrimenti `REJECTED`.
- **Errore interno non gestito**: `500`; nel caso di Portfolio via gRPC diventa `INTERNAL`, che Orders tratta come non transitorio e quindi `REJECTED`.

### 5.5 Fallimenti degli altri servizi

| Servizio / endpoint | Situazione | Risposta |
|---|---|---|
| Users `POST /users` | Email già presente | `409` |
| Users `DELETE /users/{email}` | Utente assente | `404` |
| Users, qualsiasi endpoint | Payload non valido (es. email malformata) | `422` (validazione Pydantic) |
| Portfolio `POST /portfolios/{user_id}` | Portafoglio già esistente | `409` |
| Portfolio `POST /portfolios/{user_id}` | Utente assente | `404` |
| Portfolio `POST /portfolios/{user_id}` | Users non raggiungibile dopo i retry | `503` |
| Portfolio gRPC `ApplyTrade` | Rifiuto business (saldo, quantità, portafoglio) | `TradeResponse.success = false`, non è un errore di trasporto |
| Portfolio gRPC `ApplyTrade` | Parametri non validi | `TradeResponse.success = false` |
| Portfolio gRPC `ApplyTrade` | Stesso `order_id` con parametri diversi | gRPC `INVALID_ARGUMENT` |
| Portfolio gRPC `ApplyTrade` | Errore imprevisto | gRPC `INTERNAL` |
| Market Data `POST /watchlist` | Titolo già in watchlist | `409` |
| Market Data `POST /watchlist` | Utente assente | `404` |
| Market Data `POST /watchlist` | Provider prezzi fallito | `502` |
| Market Data `POST /watchlist` | Users non raggiungibile dopo i retry | `503` |
| Market Data `POST /watchlist` | Errore nel salvataggio dei prezzi | `500` |
| Market Data `POST /prices/collect` | Simbolo inesistente o provider fallito | `200` con il simbolo in `failed_symbols` |
| Market Data `GET /prices/{symbol}/latest` | Nessun prezzo salvato | `404` |
| Market Data `GET /prices/{symbol}/latest` | Prezzo presente ma vecchio | `200` con `is_stale = true` |
| Market Data `GET /prices/{symbol}/average` | `days <= 0` | `400` |
| Market Data `GET /prices/{symbol}/average` | Nessun prezzo salvato | `404` |

La distinzione importante è tra **errore di trasporto** (il servizio non risponde, timeout, 5xx) e **rifiuto di business** (il servizio risponde e dice che l'operazione non è valida). Il primo può essere ritentato; il secondo no, perché ripeterlo produce lo stesso risultato.


---

## 6. Idempotenza

### 6.1 Che cosa significa

Un'operazione è **idempotente** se ripeterla produce lo stesso effetto finale della prima esecuzione. Non significa che la risposta sia identica in ogni dettaglio: significa che non vengono creati duplicati e che lo stato finale non cambia.

In un sistema a microservizi l'idempotenza è necessaria perché una risposta può andare persa: il client non sa se la richiesta è fallita prima, durante o dopo il commit. Se ritenta alla cieca, può duplicare l'operazione.

### 6.2 Dove è stata implementata

| Operazione | Meccanismo | Cosa succede se viene ripetuta |
|---|---|---|
| `POST /orders` | Header `Idempotency-Key` + colonna univoca `orders.idempotency_key` | Stessa chiave e stesso corpo: restituisce l'ordine esistente. Stessa chiave e corpo diverso: `409`. |
| `POST /orders` mentre l'ordine è `PENDING` | Controllo dello stato + lock sulla riga | `409`: non parte una seconda esecuzione. |
| `POST /orders` su ordine `RETRYABLE` | Ripresa dello stesso record, stesso `order_id`, stesso prezzo se già risolto | L'ordine viene ritentato, non duplicato. |
| `ApplyTrade` (gRPC) | Tabella `applied_trades` con `order_id` univoco | Stessi parametri: restituisce l'esito salvato con `already_applied = true`. Parametri diversi: `INVALID_ARGUMENT`. |
| `POST /users` | Email univoca nel database | La seconda richiesta con la stessa email riceve `409`; non viene creato un doppione. |
| `POST /portfolios/{user_id}` | `user_id` univoco nel database | La seconda richiesta riceve `409`; non viene creato un secondo portafoglio. |
| `POST /watchlist` | Vincolo univoco `(user_id, symbol)` | La seconda richiesta riceve `409`; il titolo non viene aggiunto due volte. |
| `POST /prices/collect` | Controllo delle date già presenti + vincolo univoco `(symbol, date)` | Normalmente non inserisce duplicati. In caso di due raccolte davvero simultanee, una può fallire per violazione del vincolo. Se la chiamata è `/prices/collect`, l'errore compare in `failed_symbols`; se è l'aggiunta alla watchlist, può arrivare un `500`. I dati non vengono duplicati. |
| `DELETE /users/{email}` e `DELETE /watchlist/...` | Effetto della cancellazione | La prima elimina, la seconda restituisce `404`. L'effetto finale è lo stesso (la risorsa non c'è più), anche se la risposta cambia. |
| `GET` | Nessuna modifica | Sono operazioni safe e idempotenti per definizione. |

### 6.3 Idempotenza degli ordini lato Orders

La chiave di idempotenza è l'header HTTP `Idempotency-Key`, rigorosamente **obbligatorio**. Il valore viene ripulito con `strip()` e non può essere vuoto: se l'header è assente, il server risponde 422 tramite la validazione di FastAPI; se è presente ma vuoto o composto solo da spazi, l'endpoint risponde `422` con il messaggio `Idempotency-Key non può essere vuota`. In entrambi i casi nessun ordine viene creato. Il valore viene poi salvato nella colonna `orders.idempotency_key`, che ha un vincolo di unicità.

Il comportamento è:
1. **chiave mancante o vuota**: `422 Unprocessable Entity`; l'ordine non viene creato.
2. **chiave già presente e corpo uguale**:
   - se l'ordine è `EXECUTED` o `REJECTED`, viene restituito l'ordine salvato con HTTP `200`;
   - se è `PENDING`, viene restituito `409` perché una lavorazione è già in corso;
   - se è `RETRYABLE`, l'ordine viene riportato a `PENDING` e la lavorazione riprende con lo stesso `order_id`.
3. **chiave già presente ma corpo diverso**: `409`, perché la stessa chiave non può identificare due richieste diverse.
4. **chiave nuova**: viene creato un nuovo ordine con un nuovo UUID.

Il confronto del corpo considera `user_id`, `symbol`, `side` e `quantity`. Il prezzo non fa parte del confronto perché è determinato dal sistema.

Due richieste simultanee con la stessa chiave nuova possono arrivare insieme. In quel caso:

- il vincolo univoco sul database fa vincere un solo inserimento;
- l'altra richiesta intercetta la violazione, ricarica l'ordine e restituisce `409` se è ancora `PENDING`, oppure `200` se nel frattempo è già diventato terminale.

Il `SELECT ... FOR UPDATE` sulla chiave esistente serializza le richieste che trovano già una riga. Il vincolo univoco è la protezione finale per le richieste che provano a inserire contemporaneamente la prima riga.

> **Importante:** l'header `Idempotency-Key` è obbligatorio e il server non genera mai una chiave automaticamente. Se il client non lo invia, o lo invia vuoto, riceve `422` e nessun ordine viene creato. Per questo i retry devono riusare sempre la stessa chiave.

### 6.4 Idempotenza della compravendita lato Portfolio

Orders genera un `order.id` UUID e lo passa a Portfolio nel campo `order_id` della chiamata gRPC. Portfolio salva ogni esito nella tabella `applied_trades`:

- `order_id` è univoco;
- vengono salvati anche `success`, `message`, saldo risultante e parametri dell'operazione;
- **anche i rifiuti vengono salvati**.

Il flusso di `ApplyTrade` è:

1. controllo veloce: se `order_id` esiste già, confronta i parametri e restituisce l'esito salvato;
2. altrimenti acquisisce un lock pessimistico sulla riga del portafoglio (`SELECT ... FOR UPDATE`);
3. **ricontrolla** `applied_trades` dopo il lock, perché due chiamate possono essere arrivate insieme;
4. se non esiste, applica la modifica a saldo e holding e inserisce il record in `applied_trades` nella **stessa transazione**;
5. se i parametri sono diversi da quelli già registrati, solleva `OrderConflictError`, che diventa gRPC `INVALID_ARGUMENT`.

La combinazione “lock del portafoglio + ricontrollo + vincolo univoco” copre il caso classico: la prima chiamata esegue e committa, la seconda aspetta il lock, poi vede il record già presente e restituisce l'esito senza riapplicare nulla. Se la prima chiamata è andata persa dopo il commit, il retry riceve `already_applied = true` e l'ordine viene marcato correttamente come eseguito.

Salvare anche i rifiuti è deliberato: se un ordine è stato rifiutato per saldo insufficiente, un retry con lo stesso `order_id` non deve diventare improvvisamente eseguibile perché nel frattempo è cambiato il saldo. Lo stesso `order_id` rappresenta la stessa decisione.

### 6.5 Perché la chiave esterna è l'`order_id`

Orders non usa una seconda chiave casuale per Portfolio: usa lo stesso `order.id` che ha già salvato nel proprio database. In questo modo:

- il retry di Orders dopo un timeout gRPC riusa lo stesso identificativo;
- Portfolio riconosce la replica e non applica due volte la transazione;
- il collegamento tra i due database resta verificabile tramite un ID comune.

L'`order_id` è quindi l'elemento che lega l'idempotenza di Orders a quella di Portfolio.

---

## 7. Conflitti tra richieste: chi decide?

In questo progetto un “conflitto” è una situazione in cui due richieste provano a modificare la stessa risorsa, oppure usano la stessa chiave di idempotenza. La decisione non viene presa da un lock in memoria di Python: viene presa dal **database**, tramite vincoli di unicità, lock di riga e transazioni. In generale vince la prima richiesta che riesce a committare; la seconda vede lo stato aggiornato e viene gestita di conseguenza.

### 7.1 Tabella dei conflitti principali

| Situazione | Esempio | Chi decide | Esito |
|---|---|---|---|
| Due richieste con la stessa `Idempotency-Key` nuova, simultanee | Due `POST /orders` identici | Vincolo univoco su `orders.idempotency_key`; la prima insert committa, la seconda ricarica la riga | Una crea l'ordine; l'altra riceve `200` se l'ordine è già terminale, `409` se è ancora `PENDING`. |
| Stessa chiave, corpo diverso | Stessa `Idempotency-Key`, quantità diversa | Confronto dei parametri dell'ordine salvato | `409`; nessuna seconda esecuzione. |
| Due ordini dello stesso utente, simultanei | Due BUY o un BUY e un SELL | Lock pessimistico sulla riga `portfolios` (`SELECT ... FOR UPDATE`) | Le operazioni vengono serializzate. La seconda rivaluta saldo e holdings dopo la prima e può essere rifiutata. |
| Due vendite dello stesso titolo | Due SELL da 10 azioni quando ne possiedi 10 | Lock su portafoglio e poi sulla holding | La prima vende; la seconda vede la quantità ridotta o la holding assente e riceve `REJECTED`. |
| Stesso `order_id` inviato due volte a Portfolio | Replay dopo timeout gRPC | `applied_trades.order_id` univoco + lock del portafoglio | Stessi parametri: replay dell'esito. Parametri diversi: `INVALID_ARGUMENT`. |
| Due creazioni dello stesso portafoglio | Due `POST /portfolios/1` | `portfolios.user_id` univoco | La prima crea; la seconda riceve `409`. |
| Due registrazioni con la stessa email | Due `POST /users` con la stessa email | `users.email` univoco | La prima crea; la seconda riceve `409`. |
| Due aggiunte dello stesso titolo alla watchlist | Due `POST /watchlist` con stesso utente e simbolo | `watchlist (user_id, symbol)` univoco | La prima inserisce; la seconda riceve `409`. |
| Due raccolte dello stesso simbolo e della stessa data | Scheduler e raccolta manuale insieme | `stock_prices (symbol, date)` univoco | I dati non vengono duplicati; la raccolta perdente può fallire: `failed_symbols` se passa da `/prices/collect`, `500` se passa dall'aggiunta alla watchlist. |
| Due letture dello stesso prezzo | Due `GET /prices/AAPL/latest` | Nessun conflitto: sono letture | Entrambe restituiscono lo stesso dato (o lo stesso `404`). |
| Ordine mentre il prezzo è vecchio | BUY con `is_stale = true` | Market Data calcola `is_stale`; Orders rifiuta | `409` se l'aggiornamento riesce, `503` se fallisce; nessun trade. |
| Cancellazione utente e creazione portafoglio | `DELETE /users/1` e `POST /portfolios/1` insieme | Non c'è un lock distribuito | Può restare un portafoglio orfano: la verifica di esistenza è fatta solo al momento della creazione. |

### 7.2 La regola: vince il primo commit

Quando due transazioni toccano la stessa riga:

1. la prima acquisisce il lock o inserisce la riga;
2. la seconda aspetta o fallisce sul vincolo;
3. quando la prima committa, la seconda vede lo stato aggiornato e decide se l'operazione è ancora valida.

Per il denaro questo è il comportamento corretto: non si può spendere due volte lo stesso saldo. Il secondo ordine non “sovrascrive” il primo; viene semplicemente rivalutato contro lo stato risultante.

### 7.3 Lock ordering e deadlock

In Portfolio l'ordine di acquisizione dei lock è coerente:

1. prima la riga del **portafoglio**;
2. poi l'eventuale riga della **holding**.

Sia i BUY sia i SELL seguono questo ordine. Un ordine di lock coerente riduce il rischio di deadlock tra due transazioni che toccano lo stesso portafoglio e lo stesso titolo.

Il lock è un lock pessimistico di riga. In PostgreSQL, che è il database usato da Docker Compose, `SELECT ... FOR UPDATE` blocca la riga fino al commit o al rollback. 

### 7.4 Chi è l'autorità finale

Ci sono due livelli di controllo:

- **Orders** fa una pre-verifica, soprattutto per le vendite, e gestisce lo stato dell'ordine e l'idempotenza;
- **Portfolio** è l'autorità finale su saldo e holdings, perché applica la modifica sotto lock e dentro una transazione.

Quindi, se la pre-verifica di Orders dice “ok” ma nel frattempo il saldo è cambiato, è Portfolio a rifiutare. Se Orders e Portfolio hanno visioni diverse, vince Portfolio, perché è il servizio che possiede i dati finanziari.

---

## 8. Limiti e scelte 

1. **Nessuna autenticazione o autorizzazione.** Chi raggiunge la porta 8000 può usare tutte le API. Il bind predefinito è `127.0.0.1`, quindi non è esposto alla rete locale o a Internet.
2. **Nessun worker di retry automatico.** Un ordine `RETRYABLE` resta tale finché il client non ripete la richiesta con la stessa `Idempotency-Key`. Non c'è un job che lo riprende da solo.
3. **Nessuna cancellazione a cascata tra servizi.** Eliminare un utente non elimina portafoglio, watchlist e ordini: non ci sono foreign key tra database diversi.
