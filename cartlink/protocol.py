"""USB protocol of the « SMSdumper v2 » firmware (ICHIGO Master System dumper board;
Game Gear cartridges through a passive GG -> SMS slot adapter).

Reverse-engineered from the board's STM32 firmware.
  64-byte command packets on EP 0x01, data IN on EP 0x82, data OUT on EP 0x02.
  byte 0      command
  byte 1      parameter (mapper on WAKEUP)
  bytes 6-9   start address  (u32 little-endian)
  bytes 10-13 end address    (u32 little-endian, exclusive)

  0x10 WAKEUP      param = mapper mode, answers "SMSDumper"
  0x11 READ ROM    streams (end-start)/64 packets of 64 bytes
  0x12 READ SRAM   same, through register 0xFFFC
  0x13 WRITE SRAM  then (end-start)/64 data packets on EP 0x02, no ack
  0x14 WRITE FLASH then (end-start)/64 data packets on EP 0x02, no ack (0x18 first)
  0x15 ERASE FLASH status packets until byte 0 == 0xFF (0x18 first)
  0x18 FLASH ID    answers [manufacturer, device]
"""
import struct
import time

from .winusb import WinUSBDevice, EP_CMD_OUT, EP_DATA_IN, EP_DATA_OUT, USBError

CMD_WAKEUP, CMD_READ, CMD_READ_SRAM, CMD_WRITE_SRAM = 0x10, 0x11, 0x12, 0x13
CMD_WRITE_FLASH, CMD_ERASE, CMD_FLASH_ID = 0x14, 0x15, 0x18

# value sent with WAKEUP (decoded from the firmware's mapper table)
MAPPERS = {
    "sega": (0, "Sega (standard)"),
    "mark3": (1, "Sega - Mark III / anciennes cartouches"),
    "codemasters": (5, "Codemasters"),
    "korean": (2, "Coréen"),
    "4pak": (3, "4 PAK All Action"),
}

FLASH_CHIPS = {
    (0xBF, 0xB5): ("SST 39SF010", 128), (0xBF, 0xB6): ("SST 39SF020", 256),
    (0xBF, 0xB7): ("SST 39SF040", 512),
    (0x01, 0x20): ("AMD 29F010", 128), (0x01, 0xA4): ("AMD 29F040", 512),
    (0x37, 0x86): ("AMIC A29040", 512), (0xC2, 0xA4): ("MX 29F040", 512),
    (0xDA, 0x46): ("Winbond W29C040", 512), (0xDA, 0x45): ("Winbond W29C020", 256),
    (0xDA, 0xC1): ("Winbond W29EE011", 128),
}

# What a chip stuck in "product ID" mode returns on every read (manufacturer, device, ...)
def looks_like_id_mode(data, man, dev):
    return len(data) >= 4 and data[0] == man and data[1] == dev and data[4:6] == bytes((man, dev))

SIZE_CODES = {0xA: 8, 0xB: 16, 0xC: 32, 0xD: 48, 0xE: 64, 0xF: 128, 0x0: 256, 0x1: 512, 0x2: 1024}
REGIONS = {3: "SMS Japon", 4: "SMS Export", 5: "GG Japon", 6: "GG Export", 7: "GG International"}


def _noop(*_):
    pass


def packet(cmd, param=0, start=0, end=0):
    p = bytearray(64)
    p[0], p[1] = cmd, param
    struct.pack_into("<II", p, 6, start, end)
    return bytes(p)


class Dumper:
    """One open connection to the board. Use as a context manager."""

    def __init__(self):
        self.dev = WinUSBDevice()
        self.dev.set_timeout(EP_DATA_IN, 3000)
        self.dev.set_timeout(EP_CMD_OUT, 3000)
        self.dev.set_timeout(EP_DATA_OUT, 10000)
        self._drain()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def close(self):
        self.dev.close()

    def _drain(self):
        self.dev.set_timeout(EP_DATA_IN, 100)
        try:
            while self.dev.read(EP_DATA_IN, 64):
                pass
        except TimeoutError:
            pass
        self.dev.set_timeout(EP_DATA_IN, 3000)

    # --- raw commands -----------------------------------------------------
    def wakeup(self, mapper=0):
        self.dev.write(EP_CMD_OUT, packet(CMD_WAKEUP, mapper))
        r = self.dev.read(EP_DATA_IN, 64)
        if not r.startswith(b"SMSDumper"):
            raise USBError("réponse inattendue du dumper : %r" % r[:16])

    def flash_id(self):
        self.dev.write(EP_CMD_OUT, packet(CMD_FLASH_ID, 0))
        r = self.dev.read(EP_DATA_IN, 64)
        return r[0], r[1]

    def prime_mapper(self):
        """Puts the Sega mapper banks on pages 0 / 1 / 2.

        The firmware sends the flash command cycles (5555, 2AAA, AAAA) through the
        cartridge bus without setting the banks: 5555 needs page 1 in bank 1 and the
        Winbond exit (AAAA) needs an even page in bank 2. After a dump, bank 2 is left
        on the last page read, the Winbond never leaves ID mode and every command fails.
        The firmware only writes a bank register when the page differs from the last
        one written, so reading pages 0, 1, 2 in this order forces all three.
        Requires wakeup(0) (Sega mapper)."""
        for a in (0x0000, 0x4000, 0x8000):
            self._stream(CMD_READ, a, a + 64)

    def safe_flash_id(self):
        """Flash ID with the banks primed, then checks the chip really left ID mode."""
        self.prime_mapper()
        man, dev = self.flash_id()
        self.prime_mapper()
        probe = self._stream(CMD_READ, 0, 64)
        if chip_name(man, dev) and looks_like_id_mode(probe, man, dev):
            raise USBError("la puce %s est restée en mode identification : éteins puis rallume le "
                           "dumper (bouton) avec la cartouche dedans, puis recommence" % chip_name(man, dev))
        return man, dev

    def _stream(self, cmd, start, end, progress=_noop, base=0, total=None):
        self.dev.write(EP_CMD_OUT, packet(cmd, 0, start, end))
        out = bytearray()
        want = end - start
        while len(out) < want:
            chunk = self.dev.read(EP_DATA_IN, min(4096, want - len(out)))
            if not chunk:
                raise USBError("lecture vide")
            out += chunk
            progress(base + len(out), total or want)
        return bytes(out)

    def read_rom(self, start, end, progress=_noop):
        out = bytearray()
        for a in range(start, end, 0x4000):          # one mapper page per request
            out += self._stream(CMD_READ, a, min(a + 0x4000, end), progress, len(out), end - start)
        return bytes(out)

    def read_sram(self, size, progress=_noop):
        return self._stream(CMD_READ_SRAM, 0, size, progress)

    def write_sram(self, data, progress=_noop):
        self.dev.write(EP_CMD_OUT, packet(CMD_WRITE_SRAM, 0, 0, len(data)))
        for i in range(0, len(data), 64):
            self.dev.write(EP_DATA_OUT, data[i:i + 64])
            progress(i + 64, len(data))

    def erase(self, timeout=60):
        self.dev.write(EP_CMD_OUT, packet(CMD_ERASE, 0))
        t0 = time.time()
        self.dev.set_timeout(EP_DATA_IN, 2000)
        while time.time() - t0 < timeout:
            try:
                r = self.dev.read(EP_DATA_IN, 64)
            except TimeoutError:
                continue
            if r and r[0] == 0xFF:
                time.sleep(0.3)      # a second 0xFF packet may follow: flush it
                self._drain()
                return time.time() - t0
        raise USBError("l'effacement ne s'est pas terminé")

    def write_flash(self, data, progress=_noop):
        self.dev.write(EP_CMD_OUT, packet(CMD_WRITE_FLASH, 0, 0, len(data)))
        for i in range(0, len(data), 64):
            self.dev.write(EP_DATA_OUT, data[i:i + 64])
            progress(i + 64, len(data))


# --- helpers ---------------------------------------------------------------
def pad64(data):
    return data + b"\xff" * (-len(data) % 64)


def chip_name(man, dev):
    c = FLASH_CHIPS.get((man, dev))
    return c[0] if c else None


def header_info(rom):
    for off in (0x7FF0, 0x3FF0, 0x1FF0):
        if len(rom) >= off + 16 and rom[off:off + 8] == b"TMR SEGA":
            h = rom[off:off + 16]
            return {
                "offset": off,
                "checksum": struct.unpack("<H", h[10:12])[0],
                "product": "%X" % (h[12] | (h[13] << 8) | ((h[14] >> 4) << 16)),
                "version": h[14] & 0xF,
                "region": REGIONS.get(h[15] >> 4, "?"),
                "size_kb": SIZE_CODES.get(h[15] & 0xF),
            }
    return None


def checksum_ok(rom, h):
    """Checks the header checksum the way the BIOS does: the declared size, without
    the 16-byte header at 0x7FF0. None when it cannot be checked."""
    if not h or not h["size_kb"] or h["offset"] != 0x7FF0:
        return None
    size = h["size_kb"] * 1024
    if len(rom) < size:
        return None
    if size <= 0x8000:
        total = sum(rom[:size - 16])
    else:
        total = sum(rom[:0x7FF0]) + sum(rom[0x8000:size])
    return (total & 0xFFFF) == h["checksum"]


def is_game_gear(h):
    """True when the header region code says Game Gear (5, 6, 7)."""
    return bool(h) and h["region"].startswith("GG")


def rom_extension(rom):
    """.gg for a Game Gear game (header region 5-7), .sms otherwise."""
    return ".gg" if is_game_gear(header_info(rom)) else ".sms"


def trim_mirrors(rom):
    """Smallest power-of-two size whose repetition gives the whole dump."""
    size = 8 * 1024
    while size < len(rom):
        if all(rom[i:i + size] == rom[:size] for i in range(size, len(rom), size)):
            return rom[:size]
        size *= 2
    return rom


# --- high-level operations (used by the GUI and the CLI) --------------------
def op_info(mapper=0):
    with Dumper() as d:
        d.wakeup(0)
        man, dev = d.safe_flash_id()
        d.wakeup(mapper)
        head = d.read_rom(0, 0x8000)
    return {"flash_id": (man, dev), "flash_name": chip_name(man, dev),
            "flash_kb": FLASH_CHIPS.get((man, dev), (None, None))[1], "header": header_info(head)}


def op_dump(mapper=0, size_kb=None, progress=_noop):
    with Dumper() as d:
        d.wakeup(mapper)
        rom = d.read_rom(0, (size_kb or 512) * 1024, progress)
    return rom if size_kb else trim_mirrors(rom)


def op_erase(log=print):
    with Dumper() as d:
        d.wakeup(0)
        man, dev = d.safe_flash_id()
        if not chip_name(man, dev):
            raise USBError("aucune flash compatible détectée (%02X %02X)" % (man, dev))
        log("Effacement de la %s..." % chip_name(man, dev))
        t = d.erase()
        log("Effacée en %.1f s" % t)


def op_flash(data, progress=_noop, log=print):
    data = pad64(data)
    with Dumper() as d:
        d.wakeup(0)
        man, dev = d.safe_flash_id()
        chip = FLASH_CHIPS.get((man, dev))
        if not chip:
            raise USBError("aucune flash compatible détectée (%02X %02X) : est-ce une cartouche flash ?"
                           % (man, dev))
        if len(data) > chip[1] * 1024:
            raise USBError("fichier trop gros pour cette puce (%d Ko max)" % chip[1])
        log("Puce : %s (%d Ko)" % chip)
        log("Effacement...")
        log("Effacée en %.1f s" % d.erase())
        d.wakeup(0)
        blank = d.read_rom(0, chip[1] * 1024)
        if blank != b"\xff" * len(blank):
            raise USBError("la flash n'est pas vierge après effacement : rien n'a été écrit")
        log("Vérification de l'effacement OK")
        d.safe_flash_id()             # the write routine needs the detected chip type
        log("Écriture de %d Ko..." % (len(data) // 1024))
        d.write_flash(data, lambda a, b: progress(a, 2 * b))
        # Page-write chips (Winbond W29C0x0) still program their last page for up
        # to ~10 ms after the last byte: reading too early returns status bits.
        time.sleep(0.2)
        log("Vérification...")
        back = bytearray(d.read_rom(0, len(data), lambda a, b: progress(b + a, 2 * b)))
        for p in range(0, len(data), 0x4000):          # one retry per mismatching page
            if back[p:p + 0x4000] != data[p:p + 0x4000]:
                time.sleep(0.05)
                back[p:p + 0x4000] = d.read_rom(p, min(p + 0x4000, len(data)))
    bad = [p // 0x4000 for p in range(0, len(data), 0x4000) if back[p:p + 0x4000] != data[p:p + 0x4000]]
    if bad:
        raise USBError("vérification échouée sur les pages %s" % ", ".join(map(str, bad)))
    log("Vérification OK")


def op_sram_dump(size_kb=8, progress=_noop):
    with Dumper() as d:
        d.wakeup(0)
        return d.read_sram(size_kb * 1024, progress)


def op_sram_write(data, progress=_noop):
    data = pad64(data)
    with Dumper() as d:
        d.wakeup(0)
        d.write_sram(data, progress)
        back = d.read_sram(len(data))
    if back != data:
        raise USBError("vérification de la SRAM échouée")


def device_present():
    from .winusb import find_device_paths
    return bool(find_device_paths())
