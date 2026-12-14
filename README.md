# CartLink SMS

Logiciel de dump / flash pour le dumper de cartouches **Master System** d'ICHIGO
(carte STM32 + 2×74HC273) équipé du firmware « SMSdumper v2 » (USB `0483:5740`).
Les cartouches **Game Gear** se lisent aussi, avec un adaptateur GG → SMS (voir plus bas).

Le firmware n'avait pas de logiciel PC publié : son protocole USB a été reconstruit en
lisant le firmware du STM32 (via SWD, voir `tools/swd-firmware-reader`) puis en le
désassemblant.

- Interface graphique : `CartLink-SMS.exe`
- Ligne de commande : `cartlink-cli.exe`

## Installation

1. Télécharger les `.exe` dans les **Releases** (ou les *artifacts* du dernier build Actions).
2. **Pilote, une seule fois** : dans `CartLink-SMS.exe`, bouton **« Installer le pilote »**
   (ou `cartlink-cli install-driver`) puis accepter la demande administrateur de Windows.
   Le dumper peut être branché ou non. L'état est détecté : le bouton devient
   « Réinstaller le pilote » quand un pilote WinUSB est déjà présent (CartLink ou Zadig).

   Comme Zadig, l'installation signe le pilote avec un certificat créé sur place (« CartLink
   SMS - pilote WinUSB local », dans les autorités racines de la machine) dont la clé
   privée est détruite aussitôt : il ne peut rien signer d'autre. Le pilote lui-même est
   le WinUSB de Windows.

   Alternative manuelle : [Zadig](https://zadig.akeo.ie), *Options → List All Devices*,
   **SMSdumper v2.dev** (`0483 5740`), pilote **WinUSB**, *Install Driver*.

## Utilisation

Interface graphique : lancer `CartLink-SMS.exe`.

| Action | Détail |
|---|---|
| Lire les infos | puce flash détectée + en-tête `TMR SEGA` (produit, région, taille, checksum) |
| Dumper la ROM | « Auto » = lit 512 Ko puis retire les miroirs ; ou taille fixe |
| Flasher un fichier | cartouches flash seulement : effacement, contrôle de virginité, écriture, vérification |
| SRAM | lecture / écriture de la sauvegarde (registre `0xFFFC`) |

Ligne de commande :

```
cartlink-cli info
cartlink-cli dump jeu.sms [--size 256] [--mapper sega|mark3|codemasters|korean|4pak]
cartlink-cli flash jeu.sms
cartlink-cli erase
cartlink-cli sram-dump save.sav [--size 8]
cartlink-cli sram-write save.sav
cartlink-cli install-driver
```

Testé sur le matériel : dump 512 Ko en 1,4 s (checksum OK) ; flash 512 Ko sur
SST 39SF040 : effacement 0,8 s, écriture ~8 s, vérification OK ; flash 512 Ko sur
Winbond W29C040 : effacement 0,8 s, écriture ~12 s, vérification OK.

Winbond W29C040 : si « Lire les infos » affiche une puce non reconnue (`5A 5A`) ou
que le dump ne contient que `DA 46 DA 80...`, la puce est restée en mode
identification : éteindre puis rallumer le dumper (bouton) suffit.
Non testé sur le matériel : SRAM et mappers autres que Sega.

## Game Gear

Une cartouche Game Gear est électriquement une cartouche Master System (même bus Z80,
même mapper Sega) : il suffit d'un adaptateur **passif** qui relie le connecteur GG au
slot SMS du dumper, par exemple le PCB d'adaptateur GG → SMS de
[raphnet](https://www.raphnet-tech.com/products/sms_cartridge_reader_programmer/index.php)
ou celui de Charles MacDonald (voir les forums SMS Power!). Le firmware n'a pas de mode
Game Gear dédié et n'en a pas besoin.

- Mapper **Sega** pour presque tous les jeux, **Codemasters** pour les jeux Codemasters
  (Micro Machines, etc.).
- Le jeu est reconnu Game Gear par son en-tête (région 5, 6 ou 7) : le dump propose
  alors l'extension `.gg` (la CLI l'ajoute si le nom de fichier n'a pas d'extension).
- Le checksum de l'en-tête n'est pas vérifié par les Game Gear japonaises : un
  « DIFFÉRENT » sur un jeu GG japonais n'indique pas forcément un mauvais dump ;
  comparer le SHA-1 avec une base de données (No-Intro).
- Flash : les cartouches GG flash (repro) se flashent comme les SMS si leur puce est
  dans la liste reconnue.

Non testé sur le matériel avec un adaptateur GG.

## Depuis les sources

Python 3.10+ sous Windows, aucune dépendance :

```
python -m cartlink info          # CLI
python cartlink_gui.py           # GUI
python -m unittest               # tests (sans matériel)
pip install pyinstaller
pyinstaller --onefile --windowed --name CartLink-SMS cartlink_gui.py
```

## Build automatique

`.github/workflows/build.yml` : à chaque push sur `main`, tests + build des deux `.exe`
(téléchargeables dans les *artifacts* du run). Un tag `vX.Y.Z` publie en plus une Release
avec les `.exe`.

## Protocole USB (reconstruit depuis le firmware)

Commande de 64 octets sur l'endpoint `0x01` :
`[cmd, param, 0, 0, 0, 0, début u32 LE, fin u32 LE, ...]`. Données entrantes sur `0x82`,
sortantes sur `0x02`.

| cmd | rôle |
|---|---|
| `0x10` | réveil, `param` = mapper (0 Sega, 1 Mark III, 2 coréen, 3 4 PAK, 5 Codemasters) → `"SMSDumper"` |
| `0x11` | lecture ROM début..fin → paquets de 64 octets sur `0x82` |
| `0x12` | lecture SRAM → `0x82` |
| `0x13` | écriture SRAM : données sur `0x02`, 64 octets par paquet, sans acquittement |
| `0x14` | écriture flash : données sur `0x02` (appeler `0x18` avant) |
| `0x15` | effacement flash : paquets d'état jusqu'à l'octet 0 = `0xFF` (appeler `0x18` avant) |
| `0x18` | identifiant de la flash → `[fabricant, puce]` (`BF B7` = SST 39SF040) |

## Outils

`tools/swd-firmware-reader` : lecture de la flash d'un STM32 en SWD avec un ESP32-S3 sous
MicroPython (bit-bang ; câblage GPIO15 → SCLK, GPIO16 ↔ DIO, GND ↔ GND). Ce dépôt ne
contient ni firmware, ni ROM, ni sauvegarde.
