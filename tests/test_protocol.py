"""Hardware-free tests of the protocol helpers (run: python -m unittest)."""
import struct
import unittest

from cartlink import protocol as P


def fake_rom(size_kb=32):
    rom = bytearray(b"\x00" * (size_kb * 1024))
    for i in range(0x7FF0):
        rom[i] = i & 0xFF
    chk = sum(rom[:0x7FF0]) & 0xFFFF
    rom[0x7FF0:0x7FF8] = b"TMR SEGA"
    struct.pack_into("<H", rom, 0x7FFA, chk)
    rom[0x7FFC], rom[0x7FFD], rom[0x7FFE], rom[0x7FFF] = 0x67, 0x50, 0x01, 0x4C
    return bytes(rom)


class ProtocolTest(unittest.TestCase):
    def test_packet_layout(self):
        p = P.packet(P.CMD_READ, 0, 0x4000, 0x8000)
        self.assertEqual(len(p), 64)
        self.assertEqual(p[0], 0x11)
        self.assertEqual(struct.unpack_from("<II", p, 6), (0x4000, 0x8000))

    def test_header(self):
        rom = fake_rom()
        h = P.header_info(rom)
        self.assertEqual(h["product"], "5067")
        self.assertEqual(h["region"], "SMS Export")
        self.assertEqual(h["size_kb"], 32)
        self.assertTrue(P.checksum_ok(rom, h))

    def test_game_gear_header(self):
        rom = bytearray(fake_rom())
        rom[0x7FFF] = 0x7C                                    # region 7 = GG International
        self.assertTrue(P.is_game_gear(P.header_info(bytes(rom))))
        self.assertEqual(P.rom_extension(bytes(rom)), ".gg")
        self.assertEqual(P.rom_extension(fake_rom()), ".sms")

    def test_checksum_128k(self):
        rom = bytearray(fake_rom()) + bytearray(range(256)) * 384   # 32 KB + 96 KB
        chk = (sum(rom[:0x7FF0]) + sum(rom[0x8000:])) & 0xFFFF
        struct.pack_into("<H", rom, 0x7FFA, chk)
        rom[0x7FFF] = 0x6F                                    # GG Export, 128 KB
        h = P.header_info(bytes(rom))
        self.assertEqual(h["size_kb"], 128)
        self.assertTrue(P.checksum_ok(bytes(rom), h))
        rom[0x9000] ^= 1
        self.assertFalse(P.checksum_ok(bytes(rom), h))

    def test_trim_mirrors(self):
        rom = fake_rom()
        self.assertEqual(P.trim_mirrors(rom * 16), rom)       # 512 KB of a mirrored 32 KB game
        two_halves = rom + bytes(len(rom))                     # not a repetition: kept whole
        self.assertEqual(P.trim_mirrors(two_halves), two_halves)

    def test_pad64(self):
        self.assertEqual(len(P.pad64(b"\x01" * 65)), 128)
        self.assertEqual(P.pad64(b"\x01")[1:], b"\xff" * 63)

    def test_chip_names(self):
        self.assertEqual(P.chip_name(0xBF, 0xB7), "SST 39SF040")
        self.assertIsNone(P.chip_name(0x5A, 0x5A))


if __name__ == "__main__":
    unittest.main()
