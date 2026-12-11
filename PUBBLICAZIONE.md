# Pubblicazione automatica: cosa serve

Il codice è già pronto. Per accendere una piattaforma basta aggiungere le sue chiavi tra i segreti
di GitHub: da quel momento il sistema pubblica da solo, senza altre modifiche.
Un account per lingua e per canale: i nomi dei segreti si scelgono in `channels/<nome>/channel.yaml`.

Dove si aggiungono i segreti: GitHub > repository > **Settings > Secrets and variables > Actions > New repository secret**.

Per verificare: **Actions > 0 - Controllo > Run workflow > cosa: pubblicazione**. Il referto arriva su Telegram in un minuto e non consuma quota AI.

| Piattaforma | Stato | Cosa pubblica |
|---|---|---|
| Instagram | Funziona appena aggiungi il token | 3 Reel e 2 caroselli al giorno per account (i più forti; il resto arriva comunque su Telegram) |
| YouTube | Pronto; per la visibilita' pubblica serve l'approvazione di Google | Solo Shorts, con coda e limite giornaliero per canale |
| TikTok | Non automatizzabile gratis, vedi sotto | Gli short continuano ad arrivare su Telegram |

I numeri al giorno si cambiano in `config.yaml`, sezione `publish`.

---

## 1. Instagram (si può fare subito)

**Account**
1. Crea i due account Instagram (italiano e inglese).
2. In ognuno: Impostazioni > Tipo di account > **Passa a un account professionale** (Creator o Business). Con un account personale l'API non funziona.

**App Meta** (una sola, vale per entrambi gli account)
1. Vai su developers.facebook.com, accedi con un account Facebook e registrati come sviluppatore.
2. **Crea app** e scegli il caso d'uso che riguarda Instagram (gestione di messaggi e contenuti).
3. Nel menu dell'app apri **Instagram > Configurazione API con accesso tramite Instagram**.
4. In **Genera token di accesso** aggiungi il primo account Instagram, accedi e consenti. Devono essere attive le autorizzazioni `instagram_business_basic` e `instagram_business_content_publish`.
5. Premi **Genera token** e copialo subito: viene mostrato una volta sola.
6. Ripeti i punti 4 e 5 con il secondo account.

**Segreti da aggiungere su GitHub**
- `IG_TOKEN_IT`: token dell'account italiano
- `IG_TOKEN_EN`: token dell'account inglese

Il token dura 60 giorni, ma il sistema lo rinnova da solo ogni settimana. Se un giorno il rinnovo non riesce ti arriva un avviso su Telegram.

Per un account tuo non serve la revisione dell'app da parte di Meta. I nomi dei menu sulla pagina di Meta cambiano spesso: se non trovi una voce, mandami una schermata.

---

## 2. YouTube (solo Shorts, via API ufficiale)

Su YouTube vanno **solo gli short**. I video lunghi arrivano su Telegram e li carichi tu.

### Cos'e' l'"audit" di Google
Un progetto Google che usa l'API YouTube per caricare video e' "non verificato" finche' Google non lo controlla (modulo *YouTube API Services - Audit and Quota Extension Form*). Un progetto non verificato carica **solo video privati, per sempre**: non si possono piu' rendere pubblici. Per questo `mode` in `config.yaml` e' `off`: nessun upload finche' non sei pronto.
- `off` = non carica nulla. `private` = prove. `public` = dopo l'approvazione.
- Il limite di upload e' **per progetto Google**, non per canale: controllalo in Cloud Console > API e servizi > YouTube Data API v3 > Quote. Con piu' canali nello stesso progetto il limite e' condiviso (se serve, un progetto per gruppo di canali e `client_id_secret` diverso nel `channel.yaml`).

### Passo per passo (una volta sola)
1. Con l'account Google che gestisce i canali apri console.cloud.google.com > **Nuovo progetto** (nome: "video-auto").
2. **API e servizi > Libreria** > cerca **YouTube Data API v3** > **Abilita**.
3. **Schermata di consenso OAuth**: tipo *Esterno*, nome app a scelta, la tua email; ambito `youtube.upload` e `youtube.readonly`. Poi **Pubblica l'app** (stato *In produzione*; in *Test* il token scade ogni 7 giorni).
4. **Credenziali > Crea credenziali > ID client OAuth > Applicazione web**, URI di reindirizzamento `https://developers.google.com/oauthplayground`. Copia **ID client** e **Segreto client**.
5. **Quote**: annota il limite giornaliero mostrato. Per alzarlo serve l'audit.

### Un token per ogni canale YouTube
Per ogni canale di destinazione (es. canale italiano, canale inglese, ogni nuovo canale):
1. developers.google.com/oauthplayground > ingranaggio > **Use your own OAuth credentials** > incolla ID e segreto client.
2. Ambiti: `https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly`
3. **Authorize APIs** > nella schermata di Google **scegli il canale giusto** (se e' un account brand compare nell'elenco) > **Exchange authorization code for tokens** > copia il **Refresh token**.

### Segreti su GitHub (Settings > Secrets and variables > Actions)
Mai scriverli in chat o nei file: solo qui.
- Comuni: `YT_CLIENT_ID`, `YT_CLIENT_SECRET`
- Un refresh token per canale, col nome che scrivi in `channels/<nome>/channel.yaml` > `youtube.targets.<lingua>.refresh_token_secret` (es. `YT_RT_NOME_CANALE_IT`). Coin Ticker 360 usa `YT_REFRESH_TOKEN_IT` e `YT_REFRESH_TOKEN_EN`.
- Telegram del canale: `telegram.chat_secret` (es. `TG_CHAT_NOME_CANALE`); il bot puo' essere lo stesso.

### Come funziona la coda
Ogni short pronto entra in coda. A ogni giro (15 min) escono quelli permessi dal limite giornaliero del canale (`max_uploads_per_day`, predefinito 3), **i piu' recenti per primi**. Il resto resta in coda; dopo 48 ore (`queue_max_age_hours`) viene scartato. Se YouTube risponde che la quota o il limite sono finiti, la coda si ferma e riprova dopo il reset. Stato: `data/<canale>/state/yt_queue.json`; i file stanno sul branch `upload-queue-<canale>`.

Verifica: **Actions > 0 - Controllo > canale: nome > cosa: pubblicazione**.

---

## 3. TikTok (non automatizzabile con le API gratuite)

TikTok lascia visibili solo all'autore i video pubblicati da un'app che non ha superato il suo controllo, e per superarlo chiede un'app con schermate per l'utente (scelta della privacy, consenso, anteprima) che un sistema automatico senza interfaccia non ha. Una richiesta fatta per questo progetto verrebbe con ogni probabilità respinta, quindi non l'ho costruita.

Le strade realistiche sono due:
- continuare a pubblicare a mano gli short che arrivano su Telegram;
- usare un servizio di pubblicazione con app già approvata (a pagamento, circa 24-29 $ al mese) solo per TikTok.

---

## Spegnere tutto

In `config.yaml`: `publish: enabled: false`. I contenuti continuano ad arrivare su Telegram.
