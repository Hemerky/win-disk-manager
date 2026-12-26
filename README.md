# Win Disk Manager

*La stessa interfaccia di [PS5 Disk Manager](https://github.com/Hemerky/ps5-disk-manager), per i dischi di un PC con Windows 11.*

- **Panoramica**: spazio libero, programmi e file più grandi, spazio recuperabile.
- **File**: come Esplora file, ma ogni cartella mostra quanto pesa. Lista o mappa.
- **Programmi**: programmi installati e giochi Steam, Epic e Xbox con il peso della loro cartella.
- **Pulizia**: temporanei, cache, vecchi installer, download interrotti, file doppi (da 50 MB).

## Avvio

**Eseguibile (non serve Python):** scarica `WinDiskManager.exe` dalla pagina
[Releases](https://github.com/Hemerky/win-disk-manager/releases/latest) e fai doppio clic. Non è
firmato: al primo avvio SmartScreen può avvisarti (*Ulteriori informazioni → Esegui comunque*).

**Da sorgente:** installa [Python](https://www.python.org/downloads/) 3.10 o più recente e fai doppio
clic su `avvia.bat`.

L'app si apre in una finestra propria (usa Edge, già presente in Windows 11). Al primo avvio scegli
i dischi da leggere. Chiudendo la finestra si chiude anche l'app.

Alcune cartelle di sistema non sono leggibili da un utente normale. Per contarle, avvia con
clic destro → *Esegui come amministratore*.

## Sicurezza

- Prima di ogni azione l'app rilegge il disco e mostra cosa verrà toccato. Se un elemento cambia
  dopo la conferma, non viene toccato.
- Windows, il registro del profilo, `Program Files`, `Users` e le altre cartelle principali sono
  bloccati. Cartelle di programmi, `AppData` e OneDrive chiedono di scrivere una parola di conferma.
- *Elimina* manda nel Cestino, salvo scelta diversa. Fanno eccezione i dischi USB, che non hanno un
  Cestino, e *Svuota* in Pulizia: lì l'eliminazione è definitiva, e la finestra di conferma lo dice.
- Verso un altro disco i dati vengono copiati e controllati prima di eliminare l'originale. I
  permessi NTFS personalizzati non vengono copiati.
- Collegamenti e junction non vengono seguiti né in lettura né in eliminazione.
- L'interfaccia risponde solo su `127.0.0.1` e richiede un token diverso a ogni avvio.

Impostazioni, dati salvati e registro delle azioni (`actions.log`) stanno in
`%LOCALAPPDATA%\Win Disk Manager`.

## Limiti

- Le app del Microsoft Store non sono elencate: Windows tiene chiusa la loro cartella.
- I file con più nomi (hard link, frequenti in `C:\Windows`) vengono contati più volte.
- I dischi di rete non sono supportati.

## Sviluppo

```bash
python -m pytest tests/test_windisk.py
python -m windisk --root C=CARTELLA --root D=ALTRA_CARTELLA   # dischi finti, anche su Linux e macOS
```

Lo script `.github/workflows/windows.yml` esegue i test su Windows, crea l'eseguibile e lo prova.
Quando si pubblica una release, le allega l'eseguibile.

## Licenza

La stessa di PS5 Disk Manager, da cui deriva l'interfaccia: vedi [LICENSE](LICENSE).
