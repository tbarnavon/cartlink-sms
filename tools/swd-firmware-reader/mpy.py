"""Minimal MicroPython raw-REPL client that does not reset the board on open.

  python mpy.py put swd.py            upload a file
  python mpy.py run "code"            run code, stream output
  python mpy.py get stm32.bin out.bin download a file
"""
import os, sys, time, binascii
import serial

PORT = os.environ.get("MPY_PORT", "COM5")  # serial port of the ESP32


def open_port():
    s = serial.Serial()
    s.port = PORT
    s.baudrate = 115200
    s.timeout = 0.2
    s.dtr = False
    s.rts = False
    s.open()
    return s


def raw_enter(s):
    s.write(b"\r\x03\x03")
    time.sleep(0.2)
    s.reset_input_buffer()
    s.write(b"\x01")
    t = time.time()
    buf = b""
    while time.time() - t < 5:
        buf += s.read(256)
        if buf.endswith(b"raw REPL; CTRL-B to exit\r\n>"):
            return
    raise RuntimeError("raw REPL not reached: %r" % buf[-200:])


def raw_exec(s, code, stream=True, timeout=600):
    raw = code.encode()
    for i in range(0, len(raw), 128):      # small chunks: the REPL input buffer is limited
        s.write(raw[i:i + 128])
        s.flush()
        time.sleep(0.01)
    s.write(b"\x04")
    ok = b""
    t = time.time()
    while len(ok) < 2 and time.time() - t < 5:
        ok += s.read(2 - len(ok))
    if ok != b"OK":
        raise RuntimeError("exec refused: %r" % (ok + s.read(200)))
    out = b""
    t = time.time()
    while time.time() - t < timeout:
        chunk = s.read(256)
        if not chunk:
            continue
        out += chunk
        if stream:
            sys.stdout.write(chunk.replace(b"\x04", b"").decode("utf-8", "replace"))
            sys.stdout.flush()
        if out.count(b"\x04") >= 2:
            break
    body, err = out.split(b"\x04")[:2]
    return body, err


def main():
    s = open_port()
    raw_enter(s)
    cmd = sys.argv[1]
    if cmd == "put":
        data = open(sys.argv[2], "rb").read()
        name = sys.argv[3] if len(sys.argv) > 3 else sys.argv[2].replace("\\", "/").split("/")[-1]
        raw_exec(s, "f=open(%r,'wb')" % name, False)
        for i in range(0, len(data), 512):
            raw_exec(s, "f.write(%r)" % data[i:i + 512], False)
        raw_exec(s, "f.close()", False)
        print("uploaded", name, len(data), "bytes")
    elif cmd == "run":
        _, err = raw_exec(s, sys.argv[2], True, timeout=float(sys.argv[3]) if len(sys.argv) > 3 else 600)
        if err:
            print(err.decode("utf-8", "replace"))
    elif cmd == "get":
        code = ("import ubinascii\nf=open(%r,'rb')\nwhile True:\n b=f.read(512)\n if not b: break\n"
                " print(ubinascii.hexlify(b).decode())\nf.close()" % sys.argv[2])
        body, err = raw_exec(s, code, False)
        if err:
            raise SystemExit(err.decode())
        data = b"".join(binascii.unhexlify(l.strip()) for l in body.split() if l.strip())
        open(sys.argv[3], "wb").write(data)
        print("downloaded", len(data), "bytes ->", sys.argv[3])
    s.write(b"\x02")
    s.close()


if __name__ == "__main__":
    main()
