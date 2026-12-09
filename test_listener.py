from __future__ import annotations

import json
import socket
import struct

LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 5005

BUMPER_MASKS = (0x02, 0x04, 0x08, 0x10, 0x20)
BINARY_MAGIC = b"PB"
STRUCT_PAYLOAD_FMT = "<dIBBB24H3ff"
STRUCT_PAYLOAD_SIZE = struct.calcsize(STRUCT_PAYLOAD_FMT)


def decode_mask(mask_val: int) -> list[bool]:
  return [bool(mask_val & m) for m in BUMPER_MASKS]


def parse_binary_packet(raw: bytes) -> dict:
  body = raw[len(BINARY_MAGIC) :]
  unpacked = struct.unpack(STRUCT_PAYLOAD_FMT, body)
  ts = unpacked[0]
  seq = unpacked[1]
  bmp_f_raw = unpacked[3]
  bmp_r_raw = unpacked[4]
  sonars = list(unpacked[5:29])
  ox, oy, otheta = unpacked[29], unpacked[30], unpacked[31]
  volt = unpacked[32]

  return {
      "seq": seq,
      "ts": round(ts, 3),
      "v": round(volt, 2),
      "odom": [round(ox, 2), round(oy, 2), round(otheta, 2)],
      "bmp_f": [1 if b else 0 for b in decode_mask(bmp_f_raw)],
      "bmp_r": [1 if b else 0 for b in decode_mask(bmp_r_raw)],
      "sonar_count": len(sonars),
      "sonar_22": sonars[22],
  }


def main() -> None:
  sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
  sock.bind((LISTEN_HOST, LISTEN_PORT))
  print(
      f"[LISTENER] Mendengarkan di {LISTEN_HOST}:{LISTEN_PORT}... Tekan Ctrl+C untuk keluar."
  )

  received = 0
  try:
    while True:
      payload, addr = sock.recvfrom(4096)
      received += 1

      if payload.startswith(BINARY_MAGIC) and len(payload) == len(
          BINARY_MAGIC
      ) + STRUCT_PAYLOAD_SIZE:
        data = parse_binary_packet(payload)
        mode = f"BIN:{len(payload)}B"
      else:
        data = json.loads(payload.decode("utf-8"))
        mode = f"JSON:{len(payload)}B"

      print(
          f"[RX #{received} | {mode} dari {addr[0]}:{addr[1]}] "
          f"seq={data.get('seq')} | V={data.get('v')}V | "
          f"odom={data.get('odom')} | bmp_f={data.get('bmp_f')} | bmp_r={data.get('bmp_r')}",
          flush=True,
      )
  except KeyboardInterrupt:
    print("\n[LISTENER] Dihentikan.")
  finally:
    sock.close()


if __name__ == "__main__":
  main()
