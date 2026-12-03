# Coin Ticker 360

Un canale faceless di notizie di borsa, in italiano e in inglese, che si produce da solo.
Gira gratis su GitHub, anche a computer spento. Tu ricevi tutto su Telegram, approvi e pubblichi.

## Cosa fa

| Quando | Cosa succede |
|---|---|
| Ogni 3 ore | Guarda i video nuovi dei canali. Per ogni video trovato crea subito gli short (uno per ogni parte saliente) e un carosello, in italiano e in inglese. |
| Ogni giorno, 04:30 UTC (11:30 Bangkok) | **Video lungo giornaliero** che combina tutti i video degli autori del giorno. |
| Sabato, 07:00 UTC (14:00 Bangkok) | **Video lungo di riepilogo** della settimana e carosello di riepilogo. |

### Il pensiero di Jeremy Lefebvre nel tempo

Per i video lunghi di Jeremy Lefebvre (sezione `thesis` di `config.yaml`) la lettura annota anche **il suo portafoglio**: titoli mostrati a schermo, acquisti e vendite, tesi per ogni titolo, cosa pensa del mercato. I servizi dei telegiornali che commenta restano in una riga. Poi ogni video viene confrontato con quelli precedenti: l'ultimo vale di più, ma ogni cambio di idea resta registrato con il suo perché.

- Su Telegram, a ogni video: cosa ha comprato o venduto e cosa ha cambiato idea.
- `data/thesis/portafoglio_jeremy.xlsx`: posizioni e tesi, movimenti, cambi di idea, visione del mercato, video analizzati. Ti arriva su Telegram ogni sabato.
- Le Clips sono escluse: sono pezzi dei video lunghi pubblicati 2-3 giorni dopo.
- I video nuovi non costano ore in più: si usa la stessa lettura della raccolta.
- Storico iniziale: `data/thesis/plan.json` (ultimi 5 giorni tutti, prima un video a settimana, due nelle settimane movimentate, per circa 4 mesi). Si legge con le ore di Gemini avanzate (massimo 4 al giorno, 3 restano sempre alla raccolta). Per rifare l'elenco: `pip install yt-dlp && python scripts/thesis_plan.py`.

Il tono della voce narrante viene scelto ogni giorno in base al mercato (pacato, da telegiornale, incalzante, energico).
Ogni canale ha il suo stile (`style` in `config.yaml`): per Michael Pizzino short e caroselli raccontano i livelli chiave e il pensiero dell'autore; per Jason Pizzino niente livelli, ma i suoi ragionamenti, i salti nel passato per spiegare il presente e le correlazioni, senza FOMO. Il video del carosello ha un copione parlato suo, che completa le slide invece di rileggerle.
I video che riguardano solo l'Italia (per esempio le tasse italiane di Marco Casario) entrano nell'edizione italiana e restano fuori da quella inglese.

### Sugli orari

Il servizio gratuito di GitHub non è puntuale: può partire con ritardo, anche di ore, e saltare dei turni.
Per questo c'è un solo automatismo, **Market Pulse (automatico)**, che scatta ogni 15 minuti, guarda l'orologio e fa quello che manca. Basta che uno qualsiasi degli scatti arrivi. Se GitHub è molto in ritardo il video del giorno esce comunque (fino a 9 ore dopo) e resta il video di *quel* giorno, senza togliere il posto a quello successivo. Gli orari si cambiano in `config.yaml`, sezione `schedule`.

## Come si usa

Non devi fare nulla: parte da solo. Per avviarlo a mano apri **Actions** su GitHub, scegli la voce e premi **Run workflow**:

- **Market Pulse (automatico)**: fa subito quello che è in scadenza in questo momento.
- **0 - Controllo**: prova chiavi, AI, canali, voce e prezzi, e ti manda il referto su Telegram.
- **1 - Raccolta (a mano)**: analizza subito i video nuovi.
- **2 - Produzione (a mano)**: crea subito il giornaliero (o il settimanale). Con *force* lo rifà anche se già consegnato. Con *silent* fa una prova senza inviare nulla su Telegram: i file restano negli Artifacts della run.

## Perché adesso regge

La versione precedente non ha mai consegnato un video. I motivi, e cosa è cambiato:

- **Quota Gemini.** Il piano gratuito concede circa 20 richieste al giorno ai modelli *flash* e circa 500 ai modelli *flash-lite*. Prima si usava *flash* per tutto e la quota finiva con la raccolta. Ora *flash-lite* guarda i video e *flash* resta libero per i copioni (ne servono 4 al giorno).
- **Riserve vere.** Se un modello è sovraccarico (errore 503) o ha finito la quota (429) si passa subito al successivo: 3.8, 3.6, poi i *lite*, poi le AI di riserva. I nomi dei modelli vengono letti da Google a ogni giro, quindi un cambio di nome non rompe nulla.
- **Niente si perde.** Un video che non si riesce ad analizzare resta in coda per il giro dopo. La produzione salva ogni passaggio: se si ferma, viene ritentata ogni 40 minuti circa e completa solo quello che manca. Quello che è pronto ti arriva subito.
- **Video nuovi da due fonti.** I feed RSS di YouTube dai server GitHub spesso non rispondono: ora i video nuovi si leggono anche dalle pagine dei canali, e basta che una delle due fonti funzioni.
- **Video lunghi.** Vengono letti a pezzi da 40 minuti e con pochi fotogrammi (conta l'audio), così restano dentro i limiti gratuiti.
- **Numeri verificati.** I prezzi arrivano da Yahoo Finance e l'AI può citare solo quelli. Le voci non confermate vengono chiamate "rumor". Promozioni, sponsor e clickbait degli autori vengono scartati.

## Chiavi (Settings > Secrets and variables > Actions)

| Segreto | A cosa serve | |
|---|---|---|
| `GEMINI_API_KEY` | Guarda i video e scrive i copioni | già presente |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Consegna su Telegram | già presenti |
| `MISTRAL_API_KEY` | AI di riserva per i copioni (gratis su console.mistral.ai) | facoltativo, consigliato |
| `GROQ_API_KEY` | Altra AI di riserva (gratis su console.groq.com) | facoltativo |

Le riserve entrano in gioco solo se tutti i modelli Gemini sono occupati. Basta aggiungere il segreto: nessun'altra modifica.

## Impostazioni

Tutto in `config.yaml`: canali, feed di notizie, lunghezza dei video, numero di short, voci, colori e nome del canale.
Gli orari sono nella sezione `schedule`, nel tuo fuso.

## Pubblicazione automatica

Instagram (Reel e caroselli) e YouTube (video lungo e Shorts) vengono pubblicati da soli, un account per lingua, appena aggiungi le chiavi. YouTube resta spento finché Google non approva il progetto. Tutti i passaggi sono in [PUBBLICAZIONE.md](PUBBLICAZIONE.md).

## Account X

Per ora spenti: X non offre più un accesso gratuito per leggere i post. L'elenco degli account è già in `config.yaml`, pronto per quando lo attiveremo con il filtro anti-clickbait.

## Se qualcosa non va

- **Messaggio "produzione incompleta"**: non serve fare nulla, viene ritentata da sola. Se a fine giornata manca ancora, avvia *0 - Controllo*.
- **Video senza grafici**: Yahoo Finance non ha risposto in quel momento. Il video esce lo stesso.
- **File oltre 50 MB**: Telegram non lo accetta; lo trovi in Actions > la run > Artifacts (14 giorni).
- **Un autore manca**: guarda il riassunto della raccolta su Telegram; i video non di mercato vengono esclusi apposta.

## Struttura

```
config.yaml          impostazioni
mp/collect.py        raccolta ogni 4 ore (coda, tentativi, riassunto su Telegram)
mp/youtube.py        video nuovi dei canali (pagine + RSS)
mp/watch.py          da video a nota: contenuto, tono, previsioni, rumor
mp/llm.py            scelta del modello, riserve, rispetto delle quote
mp/news.py           notizie RSS, prezzi verificati, calendario economico
mp/writer.py         copione lungo, poi short e caroselli ricavati dal copione
mp/tts.py            voce (Edge TTS, riserva gTTS) con tempi delle parole
mp/draw.py           grafica di video, short, caroselli, miniatura
mp/video.py          montaggio con ffmpeg
mp/motion.py         short animati (hook, battute, colore per canale di origine)
mp/social.py         short e carosello di ogni video, appena trovato
mp/thesis.py         pensiero e portafoglio di un autore nel tempo (Excel + Telegram)
mp/produce.py        video lungo giornaliero e recap settimanale
mp/publish.py        pubblicazione automatica su Instagram e YouTube
mp/doctor.py         controllo generale
scripts/due.py       decide a ogni scatto cosa c'è da fare
data/                note, notizie, copioni e stato (aggiornati dal bot)
```

Prove senza internet:

```
python -m tests.test_logic
python -m tests.test_thesis
MP_FAKE_TTS=1 MP_FAKE_PRICES=1 python -m mp.produce daily --offline
```

Regole che il sistema segue: non riusa mai spezzoni dei video degli autori, li cita come fonte e riassume con parole sue; ogni video chiude con "non è consulenza finanziaria".
