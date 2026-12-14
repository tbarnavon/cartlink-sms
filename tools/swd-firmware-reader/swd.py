# SWD (ARM Serial Wire Debug) bit-bang for MicroPython / ESP32-S3
# Reads the flash of an STM32 (Cortex-M3) through the AHB-AP.
#
# Wiring:  ESP32 GPIO15 -> SWCLK (SCLK) | ESP32 GPIO16 <-> SWDIO (DIO) | GND <-> GND
# (do NOT connect the 3V3 pins together: each board has its own power)
from machine import Pin
import time

PIN_CLK = 15
PIN_DIO = 16

CLK = Pin(PIN_CLK, Pin.OUT, value=0, drive=Pin.DRIVE_0)  # low drive: clean edges on long wires
DIO = Pin(PIN_DIO, Pin.OUT, value=1, drive=Pin.DRIVE_0)

ACK_OK, ACK_WAIT, ACK_FAULT = 1, 2, 4


def set_pins(clk, dio):
    """Change the pin assignment (e.g. to test swapped SCLK/DIO wires)."""
    global CLK, DIO, PIN_CLK, PIN_DIO
    Pin(PIN_CLK, Pin.IN)
    Pin(PIN_DIO, Pin.IN)
    PIN_CLK, PIN_DIO = clk, dio
    CLK = Pin(clk, Pin.OUT, value=0, drive=Pin.DRIVE_0)
    DIO = Pin(dio, Pin.OUT, value=1, drive=Pin.DRIVE_0)


class SWDError(Exception):
    pass


def _out():
    DIO.init(Pin.OUT)


def _in():
    DIO.init(Pin.IN, Pin.PULL_UP)


def _wbits(v, n):
    c = CLK
    d = DIO
    for i in range(n):
        d((v >> i) & 1)
        c(1)
        c(0)


def _rbits(n):
    c = CLK
    d = DIO
    v = 0
    for i in range(n):
        if d():
            v |= 1 << i
        c(1)
        c(0)
    return v


def _trn():
    CLK(1)
    CLK(0)


def _parity(v):
    v ^= v >> 16
    v ^= v >> 8
    v ^= v >> 4
    v ^= v >> 2
    v ^= v >> 1
    return v & 1


def line_reset():
    _out()
    _wbits(0xFFFFFFFF, 32)
    _wbits(0xFFFFFF, 24)        # >50 clocks high
    _wbits(0xE79E, 16)          # JTAG -> SWD switch sequence
    _wbits(0xFFFFFFFF, 32)
    _wbits(0xFFFFFF, 24)
    _wbits(0, 16)               # idle


def _xfer(apndp, rnw, addr, data=0, retries=100):
    a2 = (addr >> 2) & 1
    a3 = (addr >> 3) & 1
    req = 1 | (apndp << 1) | (rnw << 2) | (a2 << 3) | (a3 << 4) \
        | (((apndp + rnw + a2 + a3) & 1) << 5) | (1 << 7)
    for _ in range(retries):
        _out()
        _wbits(req, 8)
        _in()
        _trn()
        ack = _rbits(3)
        if ack == ACK_OK:
            if rnw:
                v = _rbits(32)
                p = _rbits(1)
                _trn()
                _out()
                _wbits(0, 8)
                if p != _parity(v):
                    raise SWDError("parity error")
                return v
            _trn()
            _out()
            _wbits(data, 32)
            _wbits(_parity(data), 1)
            _wbits(0, 8)
            return None
        _trn()
        _out()
        _wbits(0, 8)
        if ack == ACK_WAIT:
            continue
        if ack == ACK_FAULT:
            raise SWDError("FAULT")
        raise SWDError("no ACK (0x%x) - check wiring / target" % ack)
    raise SWDError("WAIT timeout")


def dp_read(a):
    return _xfer(0, 1, a)


def dp_write(a, v):
    _xfer(0, 0, a, v)


def ap_write(a, v):
    _xfer(1, 0, a, v)


def ap_read(a):
    _xfer(1, 1, a)              # posted read
    return dp_read(0x0C)        # RDBUFF


def connect():
    """Returns IDCODE. Raises SWDError if the target does not answer."""
    line_reset()
    idcode = dp_read(0x00)
    dp_write(0x00, 0x1E)                    # ABORT: clear sticky errors
    dp_write(0x08, 0x00000000)              # SELECT AP0 bank0
    dp_write(0x04, 0x50000000)              # CSYSPWRUPREQ | CDBGPWRUPREQ
    for _ in range(100):
        if dp_read(0x04) & 0xA0000000 == 0xA0000000:
            break
    else:
        raise SWDError("debug power-up failed")
    ap_write(0x00, 0x23000012)              # CSW: 32-bit, auto-increment
    return idcode


def rd32(addr):
    ap_write(0x04, addr)
    return ap_read(0x0C)


def wr32(addr, v):
    ap_write(0x04, addr)
    ap_write(0x0C, v)


DHCSR = 0xE000EDF0
DEMCR = 0xE000EDFC
AIRCR = 0xE000ED0C


def halt():
    wr32(DHCSR, 0xA05F0003)                 # DBGKEY | C_HALT | C_DEBUGEN
    wr32(DEMCR, 0x00000001)                 # VC_CORERESET: halt after each reset
    return rd32(DHCSR)


def resume_and_reset():
    wr32(DEMCR, 0)
    wr32(DHCSR, 0xA05F0000)
    try:
        wr32(AIRCR, 0x05FA0004)             # SYSRESETREQ
    except SWDError:
        pass


def line_level():
    """Electrical check of both wires: with pull-up then pull-down.
    'follows pulls' = nothing drives the wire (floating / not connected / SWD off);
    'held 0' or 'held 1' = something drives it (the STM32 pin is connected)."""
    res = []
    for p in (PIN_CLK, PIN_DIO):
        pin = Pin(p, Pin.IN, Pin.PULL_UP)
        time.sleep_us(50)
        up = pin()
        pin.init(Pin.IN, Pin.PULL_DOWN)
        time.sleep_us(50)
        down = pin()
        res.append("GPIO%d:%s" % (p, "follows pulls" if (up, down) == (1, 0)
                                  else "held %d" % up if up == down else "odd"))
    set_pins(PIN_CLK, PIN_DIO)
    return " ".join(res)


def catch(timeout_s=60):
    """Keeps trying to connect. Press the STM32 RST button (or power-cycle the
    SMS board): during the first second after reset the pins are still SWD, the
    core is halted right away, before the firmware can disable SWD."""
    t0 = time.time()
    n = 0
    a, b = PIN_CLK, PIN_DIO
    acks = {}
    last = time.ticks_ms()
    while time.time() - t0 < timeout_s:
        if time.ticks_diff(time.ticks_ms(), last) >= 1000:
            last = time.ticks_ms()
            print("[%3ds] attempts=%d answers=%s DIO idle: %s"
                  % (time.time() - t0, n, acks, line_level()))
            acks = {}
        set_pins(a, b) if n % 2 == 0 else set_pins(b, a)
        try:
            idc = connect()
            print("pins: CLK=GPIO%d DIO=GPIO%d" % (PIN_CLK, PIN_DIO))
            print("CONNECTED IDCODE=0x%08x" % idc)
            # keep asserting halt until the core reports S_HALT (bit 17)
            for i in range(5000):
                st = halt()
                if st & (1 << 17):
                    print("CORE HALTED after %d tries, DHCSR=0x%08x" % (i + 1, st))
                    return idc
            print("connected but core not halted, DHCSR=0x%08x" % st)
            return idc
        except SWDError as e:
            k = "%s/%d" % (str(e)[:12], n % 2)
            acks[k] = acks.get(k, 0) + 1
            n += 1
    print("TIMEOUT after %d attempts" % n, acks)
    set_pins(a, b)
    return None


def info():
    obr = rd32(0x4002201C)                  # FLASH_OBR
    size_kb = rd32(0x1FFFF7E0) & 0xFFFF     # flash size register
    devid = rd32(0xE0042000)                # DBGMCU_IDCODE
    print("DBGMCU_IDCODE=0x%08x flash=%dKB FLASH_OBR=0x%08x RDP=%s"
          % (devid, size_kb, obr, "ON (protected!)" if obr & 2 else "off"))
    return size_kb, obr


def _read_block(addr, nwords=256):
    out = bytearray(nwords * 4)
    ap_write(0x04, addr)
    _xfer(1, 1, 0x0C)                        # prime posted read
    for i in range(nwords):
        v = _xfer(1, 1, 0x0C) if i < nwords - 1 else dp_read(0x0C)
        j = i * 4
        out[j] = v & 0xFF
        out[j + 1] = (v >> 8) & 0xFF
        out[j + 2] = (v >> 16) & 0xFF
        out[j + 3] = (v >> 24) & 0xFF
    return out


def dump_robust(path="stm32.bin", base=0x08000000, size=65536, retries=30):
    """Each 1KB block is read twice (must match) and retried with reconnect on error."""
    t0 = time.time()
    errors = 0
    with open(path, "wb") as f:
        for blk in range(base, base + size, 1024):
            for attempt in range(retries):
                try:
                    a = _read_block(blk)
                    b = _read_block(blk)
                    if a == b:
                        f.write(a)
                        break
                    errors += 1
                    print("mismatch @0x%08x, retry" % blk)
                except SWDError as e:
                    errors += 1
                    print("error @0x%08x (%s), reconnect" % (blk, e))
                    for _ in range(200):
                        try:
                            connect()
                            break
                        except SWDError:
                            pass
            else:
                raise SWDError("block 0x%08x failed %d times" % (blk, retries))
            print("%dKB" % ((blk - base) // 1024 + 1))
    print("DONE %d bytes in %ds, %d errors recovered -> %s" % (size, time.time() - t0, errors, path))


def dump(path="stm32.bin", base=0x08000000, size=None):
    if size is None:
        size = info()[0] * 1024
        if size == 0 or size > 512 * 1024:
            size = 64 * 1024
    buf = bytearray(4)
    t0 = time.time()
    with open(path, "wb") as f:
        for blk in range(base, base + size, 1024):   # TAR auto-inc is safe within 1KB
            ap_write(0x04, blk)
            _xfer(1, 1, 0x0C)                        # prime posted read
            for i in range(256):
                v = _xfer(1, 1, 0x0C) if i < 255 else dp_read(0x0C)
                buf[0] = v & 0xFF
                buf[1] = (v >> 8) & 0xFF
                buf[2] = (v >> 16) & 0xFF
                buf[3] = (v >> 24) & 0xFF
                f.write(buf)
            print("%dKB" % ((blk - base) // 1024 + 1))
    print("DONE %d bytes in %ds -> %s" % (size, time.time() - t0, path))
