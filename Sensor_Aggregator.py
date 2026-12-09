from __future__ import annotations

from dataclasses import dataclass, field
import json
import queue
import socket
import struct
import threading
import time
from typing import Any

from Watchdog_PeopleBot import jalankan_watchdog

# Pengaturan pengiriman ke aplikasi/modul lain lewat UDP localhost
USE_UDP = True
UDP_HOST = "127.0.0.1"
UDP_PORT = 5005
# Pilihan format: "json" (mudah dibaca/debug) atau "binary" (79 byte, paling ringkas)
UDP_FORMAT = "binary"

BUMPER_MASKS: tuple[int, ...] = (0x02, 0x04, 0x08, 0x10, 0x20)
DEAD_SONAR_IDS: frozenset[int] = frozenset({22})

# Header biner 2 byte ("PB") agar penerima tahu paket ini memakai format struct
BINARY_MAGIC = b"PB"
STRUCT_PAYLOAD_FMT = "<dIBBB24H3ff"  # 79 byte
STRUCT_PACKER = struct.Struct(STRUCT_PAYLOAD_FMT)


@dataclass(slots=True)
class UnifiedSensorPacket:
  seq: int
  timestamp_epoch: float
  sonar_mm: list[int] = field(default_factory=lambda: [0] * 24)
  sonar_healthy: list[bool] = field(default_factory=lambda: [True] * 24)
  bumper_front: list[bool] = field(default_factory=lambda: [False] * 5)
  bumper_rear: list[bool] = field(default_factory=lambda: [False] * 5)
  bumper_front_raw: int = 0
  bumper_rear_raw: int = 0
  odom_x_raw: float = 0.0
  odom_y_raw: float = 0.0
  odom_theta_deg: float = 0.0
  voltage_v: float = 0.0

  def to_compact_dict(self) -> dict[str, Any]:
    return {
        "seq": self.seq,
        "ts": round(self.timestamp_epoch, 3),
        "sonar": self.sonar_mm,
        "sonar_ok": [1 if ok else 0 for ok in self.sonar_healthy],
        "bmp_f": [1 if b else 0 for b in self.bumper_front],
        "bmp_r": [1 if b else 0 for b in self.bumper_rear],
        "odom": [
            round(self.odom_x_raw, 2),
            round(self.odom_y_raw, 2),
            round(self.odom_theta_deg, 2),
        ],
        "v": round(self.voltage_v, 2),
    }

  def to_json_bytes(self) -> bytes:
    return json.dumps(
        self.to_compact_dict(), separators=(",", ":")
    ).encode("utf-8")

  def to_binary_bytes(self) -> bytes:
    flags = (1 if any(self.bumper_front) else 0) | (
        2 if any(self.bumper_rear) else 0
    )
    sonars_clamped = [
        max(0, min(65535, int(v))) for v in self.sonar_mm[:24]
    ] + [0] * max(0, 24 - len(self.sonar_mm))
    packed = STRUCT_PACKER.pack(
        float(self.timestamp_epoch),
        self.seq & 0xFFFFFFFF,
        flags,
        self.bumper_front_raw & 0xFF,
        self.bumper_rear_raw & 0xFF,
        *sonars_clamped[:24],
        float(self.odom_x_raw),
        float(self.odom_y_raw),
        float(self.odom_theta_deg),
        float(self.voltage_v),
    )
    return BINARY_MAGIC + packed


def decode_bumper_mask(mask_val: int) -> list[bool]:
  return [bool(mask_val & m) for m in BUMPER_MASKS]


class SensorAggregator:

  def __init__(self, max_queue_size: int = 32) -> None:
    self._lock = threading.Lock()
    self._seq = 0
    self._latest: UnifiedSensorPacket | None = None
    self.packet_queue: queue.Queue[UnifiedSensorPacket] = queue.Queue(
        maxsize=max_queue_size
    )

  def ingest(self, raw_data: dict[str, Any]) -> UnifiedSensorPacket:
    sonars_dict: dict[Any, Any] = raw_data.get("sonars") or {}
    sonar_mm: list[int] = []
    sonar_healthy: list[bool] = []

    for idx in range(24):
      val = int(sonars_dict.get(idx, sonars_dict.get(str(idx), 0)) or 0)
      sonar_mm.append(val)
      is_ok = (idx not in DEAD_SONAR_IDS) and (val > 0)
      sonar_healthy.append(is_ok)

    bmp_f_raw = int(raw_data.get("bumper_depan", 0) or 0)
    bmp_r_raw = int(raw_data.get("bumper_belakang", 0) or 0)

    odom_tuple = raw_data.get("odom") or (0, 0, 0.0)
    ox = float(odom_tuple[0] if len(odom_tuple) > 0 else 0.0)
    oy = float(odom_tuple[1] if len(odom_tuple) > 1 else 0.0)
    otheta = float(odom_tuple[2] if len(odom_tuple) > 2 else 0.0)

    ts = float(raw_data.get("timestamp") or time.time())
    volt = float(raw_data.get("voltase", 0.0) or 0.0)

    with self._lock:
      self._seq += 1
      pkt = UnifiedSensorPacket(
          seq=self._seq,
          timestamp_epoch=ts,
          sonar_mm=sonar_mm,
          sonar_healthy=sonar_healthy,
          bumper_front=decode_bumper_mask(bmp_f_raw),
          bumper_rear=decode_bumper_mask(bmp_r_raw),
          bumper_front_raw=bmp_f_raw,
          bumper_rear_raw=bmp_r_raw,
          odom_x_raw=ox,
          odom_y_raw=oy,
          odom_theta_deg=otheta,
          voltage_v=volt,
      )
      self._latest = pkt

    # Buang paket lama bila antrean penuh agar loop serial tidak terhambat
    if self.packet_queue.full():
      try:
        self.packet_queue.get_nowait()
      except queue.Empty:
        pass
    try:
      self.packet_queue.put_nowait(pkt)
    except queue.Full:
      pass

    return pkt

  def get_latest(self) -> UnifiedSensorPacket | None:
    with self._lock:
      return self._latest


class UdpBroadcaster(threading.Thread):
  """Mengambil paket dari queue di thread terpisah lalu mengirim lewat UDP."""

  def __init__(
      self,
      src_queue: queue.Queue[UnifiedSensorPacket],
      host: str = UDP_HOST,
      port: int = UDP_PORT,
      fmt: str = UDP_FORMAT,
  ) -> None:
    super().__init__(daemon=True)
    self.src_queue = src_queue
    self.addr = (host, port)
    self.fmt = fmt.lower()
    self._stop_event = threading.Event()
    self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

  def stop(self) -> None:
    self._stop_event.set()

  def run(self) -> None:
    while not self._stop_event.is_set():
      try:
        pkt = self.src_queue.get(timeout=0.2)
      except queue.Empty:
        continue

      try:
        payload = (
            pkt.to_binary_bytes()
            if self.fmt == "binary"
            else pkt.to_json_bytes()
        )
        self._sock.sendto(payload, self.addr)
      except OSError:
        time.sleep(0.05)

    self._sock.close()


aggregator = SensorAggregator()


def on_sip_data(data: dict[str, Any]) -> None:
  pkt = aggregator.ingest(data)

  front_ids = list(range(0, 8)) + list(range(16, 24))
  valid_front = [
      pkt.sonar_mm[i]
      for i in front_ids
      if pkt.sonar_healthy[i] and pkt.sonar_mm[i] > 0
  ]
  min_front = min(valid_front) if valid_front else -1

  print(
      f"[#{pkt.seq}] V={pkt.voltage_v:.2f}V | "
      f"Odom=({pkt.odom_x_raw:.1f}, {pkt.odom_y_raw:.1f}, {pkt.odom_theta_deg:.1f} deg) | "
      f"FrontMin={min_front}mm | "
      f"BmpF={pkt.bumper_front} BmpR={pkt.bumper_rear} | "
      f"Sonar22_ok={pkt.sonar_healthy[22]}",
      flush=True,
  )


if __name__ == "__main__":
  broadcaster: UdpBroadcaster | None = None
  if USE_UDP:
    broadcaster = UdpBroadcaster(
        aggregator.packet_queue,
        host=UDP_HOST,
        port=UDP_PORT,
        fmt=UDP_FORMAT,
    )
    broadcaster.start()
    print(
        f"[UDP] Mengirim data format '{UDP_FORMAT}' ke {UDP_HOST}:{UDP_PORT}",
        flush=True,
    )

  try:
    jalankan_watchdog(on_sip_data=on_sip_data, tampilkan_ui=False)
  finally:
    if broadcaster is not None:
      broadcaster.stop()
      broadcaster.join(timeout=1.0)
