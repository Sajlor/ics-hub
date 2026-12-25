# ICS Hub v1.3.1 – Installationsguide

## 1. Förbered Raspberry Pi

Använd Raspberry Pi OS Lite eller Desktop (64-bit, Bookworm eller senare)
på exempelvis Pi Zero 2 W, Pi 4 eller Pi 5. Pi:n behöver nätverksåtkomst
till kalenderkällorna, internet vid installationen och ett konto med sudo.
En fast IP-adress eller ett stabilt DNS-namn rekommenderas.

Version 1.3.0 installerades på en Raspberry Pi med en behörighetskorrigering. Nyinstallation av v1.3.1 och fullständigt acceptanstest återstår.

## 2. Installera

### Fristående installationsscript (inget GitHub-konto krävs på Pi)

Kopiera `ICS-Hub-v1.3.1-install.sh` till Pi:n från en betrodd källa och kör:

```bash
bash ICS-Hub-v1.3.1-install.sh --check
sudo bash ICS-Hub-v1.3.1-install.sh
```

Internet behövs fortfarande för apt- och pip-beroenden. Samma script kan
användas vid uppgradering; ta en backup först. Se [fristående installerare](STANDALONE.md).

### Alternativ: installation från Git

Öppna en terminal via SSH eller direkt på Pi:n:

```bash
sudo apt update
sudo apt install -y git
git clone https://github.com/Sajlor/ics-hub.git
cd ics-hub
sudo bash install.sh
```

Det publika distributionsrepositoryt kan klonas utan GitHub-inloggning.

Installationen skapar en separat användare, Python-miljö, datalagring,
ett initialt administratörslösenord och en systemd-tjänst som startar
automatiskt vid omstart. Befintliga inställningar bevaras vid uppgradering.

```bash
hostname -I
sudo systemctl status ics-hub
```

Vid nyinstallation utan SSH kan du välja administratörslösenord direkt i Pi:ns terminal:

```bash
sudo bash ICS-Hub-v1.3.1-install.sh --set-password
```

Ange ett nytt lösenord två gånger, och öppna därefter Pi:ns nätverksadress. Alternativet gäller endast nyinstallationer. Vid inloggning i webbläsaren kan du öppna `http://127.0.0.1:8080` direkt på Pi:n eller skapa en privat SSH-tunnel från din dator:
`ssh -L 8080:127.0.0.1:8080 user@<pi-ip>`.
SSH använder Raspberry Pi OS-kontots lösenord, inte ICS Hub-lösenordet. Öppna `http://127.0.0.1:8080` och logga in med **admin / Sajl0r**.
Byt direkt till ett lösenord med minst 12 utskrivbara ASCII-tecken.
Standardlösenordet accepteras inte över LAN eller reverse proxy; efter
bytet lagras en saltad lösenordshash i databasen. Befintliga lösenord
bevaras vid uppgradering. Efter bytet kan du öppna Webconfig på
`http://<pi-ip>:8080` på ditt betrodda LAN.

## 3. Webconfig

1. Välj **Add source**, ange namn och ICS-prenumerationsadress.
2. Välj hämtningsintervall (1–1440 minuter); standard är 5 minuter.
3. Ange eventuellt prefix, t.ex. [WRC]. Klicka Save source.
4. Klicka Sync eller vänta på nästa schemalagda hämtning. Status ska bli Healthy.
5. Standardkalendern Merged calendar omfattar alla aktiva källor. Använd Add
   output för egna kombinationer.
6. Klicka Copy URL och prenumerera på adressen i kalenderprogrammet.
   Välj prenumeration via URL, inte en engångsimport av en ICS-fil.
7. Preview visar händelsekomponenter, inte varje förekomst i en återkommande serie.

Kalenderklienten bestämmer själv hur ofta den hämtar din publicerade ICS.
Google och andra molnklienter kan behöva en externt nåbar HTTPS-adress
eftersom de inte kommer åt ditt lokala nätverk.

## 4. Konfiguration och lösenord

```bash
sudoedit /etc/ics-hub/hub.env
sudo systemctl restart ics-hub
```

| Inställning | Standard |
| --- | --- |
| ICS_HUB_USER | admin |
| ICS_HUB_PASSWORD | Initialt lösenord; åsidosätts av databasens hash efter lösenordsbyte |
| ICS_HUB_HOST | 0.0.0.0 |
| ICS_HUB_PORT | 8080 |
| ICS_HUB_DB | /var/lib/ics-hub/hub.db |

Vid extern åtkomst används HTTPS-reverse proxy eller privat tunnel. För
en proxy på samma maskin, bind appen till 127.0.0.1. Exponera aldrig
administrationen direkt på internet via okrypterad HTTP. Avgränsa åtkomst
till port 8080 med nätverksregler. URL:erna till publicerade kalendrar är
hemliga: vem som helst med länken kan läsa kalendern. Rotera läckta länkar
med Reset link och prenumerera sedan med den nya adressen. Stäng av eller
maskera proxyloggar för hemliga prenumerationsadresser.

## 5. Drift

```bash
sudo systemctl status ics-hub
sudo journalctl -u ics-hub -f
sudo systemctl restart ics-hub
curl -fsS http://127.0.0.1:8080/healthz
```

Vid nätverksfel eller ogiltig ICS behålls den senaste giltiga kalendern.
När källan återigen ger en giltig fullständig kalender ersätts snapshoten
och borttagna poster försvinner. En giltig tom kalender tömmer den källans
händelser. Om en post även finns i en annan aktiv källa ligger den kvar.

## 6. Backup och uppdatering

Databasen innehåller källor, kalenderhändelser, publicerade länkar och loggar.
Miljöfilen innehåller lösenord. Skydda backupen och lägg den aldrig i Git.

```bash
sudo systemctl stop ics-hub
sudo install -d -m 0700 /root/ics-hub-backup
sudo cp -a /var/lib/ics-hub/. /root/ics-hub-backup/data/
sudo cp -a /etc/ics-hub/hub.env /root/ics-hub-backup/
sudo systemctl start ics-hub
```

Installera v1.3.1 manuellt (behörighetskorrigeringen ändrar systeminstallationen). Därefter finns Configuration → Software updates för kompatibla uppdateringar via HTTPS eller SSH-tunnel. System- och beroendeändringar kräver fristående installerare. Vid manuell uppdatering:

```bash
cd ~/ics-hub
git pull --ff-only
sudo bash install.sh
```

Inställningar och databas bevaras. För återställningskommandon, se
[den engelska guiden](INSTALLATION.en.md#5-backup-and-restore).

## 7. Felsökning

| Problem | Åtgärd |
| --- | --- |
| 401 i Webconfig | Kontrollera användarnamnet och det nya lösenordet; se engelsk guide för lokal återställning |
| Source error | Kontrollera källans URL, DNS, nätverk och certifikat |
| Händelse syns fortfarande hos klienten | Kontrollera Preview; klienten kan ha ett långt uppdateringsintervall |
| Händelser saknas | Kontrollera att källan är aktiv och vald i output |
| Port 8080 upptagen | Ändra ICS_HUB_PORT och starta om |
| Publicerad länk läckt | Reset link, uppdatera alla prenumeranter |

## 8. Acceptanstest

- [ ] Kontrollera installation samt automatisk uppstart efter omstart.
- [ ] Verifiera lösenordsskydd och två riktiga kalenderkällor.
- [ ] Lägg till, ändra och radera en händelse i källan och verifiera utgående ICS.
- [ ] Simulera nätverksbortfall: synkfel ska inte radera senast giltiga poster.
- [ ] Verifiera återkommande händelser, heldagar och tidszoner.
- [ ] Verifiera uppdatering hos de verkliga kalenderklienterna.
- [ ] Kontrollera att eventuell extern åtkomst använder HTTPS och rätt nätverksregler.
- [ ] Testa återställning från backup före produktionsdrift.

## Valfri extern publicering

Se [guide för SFTP-publicering](PUBLISHING.md) för att publicera utvalda kalendrar externt utan inkommande portöppningar till Pi. Aktivera inte publiceringen förrän webbhotellets åtkomstskydd och anslutning har verifierats.
