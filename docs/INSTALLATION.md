# ICS Hub v1.3.2 – Installationsguide

## 1. Förbered Raspberry Pi

Använd Raspberry Pi OS Lite eller Desktop (64-bit, Bookworm eller senare)
på exempelvis Pi Zero 2 W, Pi 4 eller Pi 5. Pi:n behöver nätverksåtkomst
till kalenderkällorna, internet vid installationen och ett konto med sudo.
En fast IP-adress eller ett stabilt DNS-namn rekommenderas.

Vi har verifierat Git-installation, tjänstestart, SFTP-publicering och uppdatering av en kalenderprenumeration på iPhone med v1.3.1 på en fysisk Raspberry Pi. Förstagångsinställningen i v1.3.2 återstår att testa på hårdvara.

## 2. Installera

### Fristående installationsscript (inget GitHub-konto krävs på Pi)

Kopiera [ICS-Hub-v1.3.2-install.sh](https://raw.githubusercontent.com/Sajlor/ics-hub/main/releases/ICS-Hub-v1.3.2-install.sh) till Pi:n från en betrodd källa och kör:

```bash
bash ICS-Hub-v1.3.2-install.sh --check
sudo bash ICS-Hub-v1.3.2-install.sh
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
en engångskod för konfigurering och en systemd-tjänst som startar
automatiskt vid omstart. Befintliga inställningar bevaras vid uppgradering.

```bash
hostname -I
sudo systemctl status ics-hub
```

Vid nyinstallation öppnar du Pi:ns nätverksadress som visas i terminalen.
Ange engångskoden och välj ett eget lösenord (minst 12 utskrivbara ASCII-tecken).
Logga därefter in som **admin** med det nya lösenordet. Ingen SSH-tunnel behövs
på ett betrott lokalt nät. Om installationen ännu inte är konfigurerad kan du
visa koden igen på Pi:n:

```bash
sudo cat /var/lib/ics-hub/setup-code
```

Koden förbrukas efter konfigurering. Befintliga lösenord bevaras vid uppgradering.
HTTP är okrypterat; använd ett betrott lokalt nät och exponera aldrig port 8080
mot internet. För fjärradministration används HTTPS eller en privat tunnel.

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

Installera v1.3.2 manuellt (konfigurationsändringarna kräver en manuell uppgradering). Därefter finns Configuration → Software updates för kompatibla uppdateringar via HTTPS eller SSH-tunnel. System- och beroendeändringar kräver fristående installerare. Vid manuell uppdatering:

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
- [ ] Verifiera lösenordsskydd och två kalenderkällor med testdata.
- [ ] Lägg till, ändra och radera en händelse i källan och verifiera utgående ICS.
- [ ] Simulera nätverksbortfall: synkfel ska inte radera senast giltiga poster.
- [ ] Verifiera återkommande händelser, heldagar och tidszoner.
- [ ] Verifiera uppdatering hos de verkliga kalenderklienterna.
- [ ] Kontrollera att eventuell extern åtkomst använder HTTPS och rätt nätverksregler.
- [ ] Testa återställning från backup före produktionsdrift.

## Valfri extern publicering

Se [guide för SFTP-publicering](PUBLISHING.md) för att publicera utvalda kalendrar externt utan inkommande portöppningar till Pi. Aktivera inte publiceringen förrän webbhotellets åtkomstskydd och anslutning har verifierats.

### Kontrollera prenumerationen

1. Skapa en separat testkalender med en påhittad händelse. Kontrollera att inga riktiga kalendrar är valda för extern publicering.
2. Följ [publiceringsguiden](PUBLISHING.md). Kontrollera webbhotellets loggar och säkerhetskopior innan du delar en länk. Alla som har länken kan läsa kalendern.
3. Prenumerera på den externa länken i Kalender på iPhone. Ändra händelsens rubrik i källan och behåll samma UID. Kontrollera att ändringen visas utan att du behöver lägga till prenumerationen igen.
4. Stäng av extern publicering för testkalendern. Kontrollera att inga borttagningar väntar och att den gamla länken ger HTTP 404. Välj sedan de kalendrar som ska publiceras.
