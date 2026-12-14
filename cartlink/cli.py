"""CartLink SMS - command-line interface."""
import argparse
import hashlib
import os
import sys
import time

from . import __version__
from . import protocol as P


def bar(label):
    t0 = time.time()

    def p(done, total):
        rate = done / max(time.time() - t0, 1e-3) / 1024
        sys.stdout.write("\r  %s %3d%%  %d/%d Ko  %.0f Ko/s " % (label, 100 * done // total,
                                                                 done // 1024, total // 1024, rate))
        sys.stdout.flush()
        if done >= total:
            sys.stdout.write("\n")
    return p


def confirm(args, what):
    if not args.yes and input("  %s Tape OUI pour continuer : " % what).strip().upper() != "OUI":
        raise SystemExit("annulé")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cartlink-cli", description="CartLink SMS %s - dump / flash / SRAM" % __version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("info", help="infos dumper / flash / en-tête")
    s.add_argument("--mapper", default="sega", choices=P.MAPPERS)
    s = sub.add_parser("dump", help="dumper la ROM (Master System, ou Game Gear via adaptateur)")
    s.add_argument("file", help="fichier de sortie ; sans extension, .sms ou .gg est ajouté selon le jeu")
    s.add_argument("--size", type=int, help="Ko (défaut : 512 puis suppression des miroirs)")
    s.add_argument("--mapper", default="sega", choices=P.MAPPERS)
    s = sub.add_parser("flash", help="effacer + écrire + vérifier (cartouches flash)")
    s.add_argument("file")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("erase", help="effacer la flash")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("sram-dump", help="lire la sauvegarde")
    s.add_argument("file")
    s.add_argument("--size", type=int, default=8, help="Ko (8, 16 ou 32)")
    s = sub.add_parser("sram-write", help="écrire la sauvegarde")
    s.add_argument("file")
    sub.add_parser("install-driver", help="installer le pilote WinUSB du dumper (demande l'accès admin)")
    args = ap.parse_args(argv)

    try:
        if args.cmd == "info":
            i = P.op_info(P.MAPPERS[args.mapper][0])
            man, dev = i["flash_id"]
            print("Flash   : %02X %02X  %s" % (man, dev, i["flash_name"] or "non reconnue (cartouche ROM ?)"))
            h = i["header"]
            print("En-tête : " + ("produit %s v%d, %s, %s Ko, checksum 0x%04X"
                                  % (h["product"], h["version"], h["region"], h["size_kb"], h["checksum"])
                                  if h else "pas de 'TMR SEGA'"))
        elif args.cmd == "dump":
            rom = P.op_dump(P.MAPPERS[args.mapper][0], args.size, bar("lecture"))
            ext = P.rom_extension(rom)
            path = args.file if os.path.splitext(args.file)[1] else args.file + ext
            print("Jeu %s" % ("Game Gear" if ext == ".gg" else "Master System"))
            open(path, "wb").write(rom)
            print("Enregistré %s (%d Ko)  sha1=%s" % (path, len(rom) // 1024, hashlib.sha1(rom).hexdigest()))
            ok = P.checksum_ok(rom, P.header_info(rom))
            if ok is not None:
                print("Checksum en-tête :", "OK" if ok else "DIFFÉRENT")
        elif args.cmd == "flash":
            data = open(args.file, "rb").read()
            confirm(args, "La cartouche va être EFFACÉE puis réécrite.")
            P.op_flash(data, bar("flash"))
        elif args.cmd == "erase":
            confirm(args, "La cartouche va être EFFACÉE.")
            P.op_erase()
        elif args.cmd == "sram-dump":
            data = P.op_sram_dump(args.size, bar("sram"))
            open(args.file, "wb").write(data)
            print("Enregistré", args.file)
        elif args.cmd == "install-driver":
            from . import driver
            print("Pilote :", driver.install_driver())
        elif args.cmd == "sram-write":
            P.op_sram_write(open(args.file, "rb").read(), bar("sram"))
            print("SRAM écrite et vérifiée")
    except (P.USBError, OSError, RuntimeError) as e:
        raise SystemExit("Erreur : %s" % e)


if __name__ == "__main__":
    main()
